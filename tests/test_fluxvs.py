"""Unit tests for scripts/fluxvs.py: the decisions, with made-up inputs. No server, no network.

    python3 -m unittest -q tests/test_fluxvs.py
"""

import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "scripts", "fluxvs.py")


def load(tmp):
    """fluxvs with its paths inside tmp."""
    os.environ["FLUX_SERVER_DIR"] = os.path.join(tmp, "server")
    os.environ["FLUX_DATA_DIR"] = os.path.join(tmp, "data")
    os.environ.pop("FLUX_DIR", None)
    spec = importlib.util.spec_from_file_location("fluxvs_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# The shape of the worldconfig resource the base mods embed (VSSurvivalMod.dll, 1.22.7), with
# the comments and CRLFs the real one has, inside unrelated bytes.
WORLDCONFIG = b"""\x00\x01garbage{ "unrelated": 1 }\x00
{\r\n    "playstyles": [\r\n        {\r\n            "code": "surviveandbuild",\r\n            "langCode": "preset-surviveandbuild",\r\n
            "listOrder": 5,\r\n            "worldType": "standard",\r\n            "worldConfig": { "temporalStorms": "sometimes" }\r\n        },\r\n
        {\r\n            "code": "exploration", // the relaxed one\r\n            "langCode": "preset-exploration",\r\n            "listOrder": 6,\r\n
            "worldType": "standard",\r\n            "worldConfig": { "creatureHostility": "passive", "temporalStorms": "off" }\r\n        }\r\n    ],\r\n
    "worldConfigAttributes": [\r\n
        { "category": "temporalstability", "code": "temporalStorms", "dataType": "dropdown", "values": ["off", "rare"], "names": ["Off", "Rare"], "default": "rare" },\r\n
        { "category": "worldgen", "code": "worldWidth", "dataType": "dropdown", "values": ["1024000", "256000"], "names": ["1 mil blocks", "256k blocks"], "default": "1024000", "onlyDuringWorldCreate": true },\r\n
        { "category": "survivalchallenges", "code": "allowFireSpread", "dataType": "bool", "default": "true" },\r\n
    ]\r\n}\x00\x00more garbage"""

LANG = {
    "playstyle-preset-surviveandbuild": "Standard",
    "playstyle-desc-preset-surviveandbuild": "The default survival experience.",
    "playstyle-preset-exploration": "Exploration",
    "worldattribute-temporalStorms": "Temporal storms",
    "worldattribute-temporalStorms-desc": "How often temporal storms should occur",
    "worldconfig-temporalStorms-Rare": "Rarely",
    "worldconfig-category-temporalstability": "Temporal stability",
}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.vs = load(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class Versions(Base):
    INDEX = ["1.22.7", "1.22.6", "1.22.0", "1.22.0-rc.8", "1.21.7", "1.21.6", "1.20.12"]

    def test_latest_is_the_newest_release(self):
        self.assertEqual(self.vs.pick_version("latest", self.INDEX), "1.22.7")
        self.assertEqual(self.vs.pick_version("", self.INDEX), "1.22.7")

    def test_a_minor_line_takes_its_newest_patch(self):
        self.assertEqual(self.vs.pick_version("1.21", self.INDEX), "1.21.7")

    def test_an_exact_version(self):
        self.assertEqual(self.vs.pick_version("1.22.6", self.INDEX), "1.22.6")
        self.assertEqual(self.vs.pick_version("v1.20.12", self.INDEX), "1.20.12")

    def test_unknown_versions_resolve_to_nothing(self):
        self.assertIsNone(self.vs.pick_version("1.99", self.INDEX))
        self.assertIsNone(self.vs.pick_version("1.22.9", self.INDEX))

    def test_a_release_sorts_above_its_candidates(self):
        self.assertGreater(self.vs.version_key("1.22.0"), self.vs.version_key("1.22.0-rc.8"))
        self.assertGreater(self.vs.version_key("1.20.12"), self.vs.version_key("1.20.9"))

    def test_mod_versions_compare_as_numbers(self):
        k = self.vs.version_key_loose
        self.assertGreater(k("2.0.0"), k("2.0.0-rc.1"))
        self.assertGreater(k("1.14.10"), k("1.14.9"))
        self.assertGreater(k("v2.0.0-rc.1"), k("1.14.3"))


class LenientJson(Base):
    def test_comments_and_trailing_commas(self):
        text = '﻿{ "a": 1, // one\n "url": "http://x//y", /* block */ "b": [1, 2,], }'
        self.assertEqual(self.vs.lenient_json(text), {"a": 1, "url": "http://x//y", "b": [1, 2]})


class Catalog(Base):
    def install_fixture(self):
        d = os.path.join(self.tmp, "install")
        os.makedirs(os.path.join(d, "Mods"))
        os.makedirs(os.path.join(d, "assets", "game", "lang"))
        with open(os.path.join(d, "Mods", "VSSurvivalMod.dll"), "wb") as f:
            f.write(WORLDCONFIG)
        with open(os.path.join(d, "assets", "game", "lang", "en.json"), "w") as f:
            json.dump(LANG, f)
        return d

    def test_read_from_the_base_mod(self):
        cat = self.vs.build_catalog(self.install_fixture())
        self.assertEqual([p["code"] for p in cat["playstyles"]], ["surviveandbuild", "exploration"])
        self.assertEqual(cat["playstyles"][0]["name"], "Standard")
        self.assertEqual(cat["playstyles"][1]["worldConfig"], {"creatureHostility": "passive", "temporalStorms": "off"})
        storms = cat["attributes"][0]
        self.assertEqual(storms["name"], "Temporal storms")
        self.assertEqual(storms["categoryName"], "Temporal stability")
        self.assertEqual(storms["values"], [{"value": "off", "label": "Off"}, {"value": "rare", "label": "Rarely"}])
        self.assertFalse(storms["creationOnly"])
        self.assertTrue(cat["attributes"][1]["creationOnly"])
        fire = cat["attributes"][2]
        self.assertEqual(fire["type"], "bool")
        self.assertEqual([v["value"] for v in fire["values"]], ["true", "false"])

    def test_values_are_checked_against_it(self):
        cat = self.vs.build_catalog(self.install_fixture())
        self.assertEqual(self.vs.check_world_values({"temporalStorms": "off"}, cat), {"temporalStorms": "off"})
        with self.assertRaises(self.vs.Fail):
            self.vs.check_world_values({"temporalStorms": "sometimes"}, cat)
        with self.assertRaises(self.vs.Fail):
            self.vs.check_world_values({"nope": "1"}, cat)
        with self.assertRaises(self.vs.Fail):
            self.vs.check_world_values({"worldWidth": "256000"}, cat)
        self.assertEqual(self.vs.check_world_values({"worldWidth": "256000"}, cat, creating=True), {"worldWidth": "256000"})


class Config(Base):
    def base_cfg(self):
        return {"Port": 42420, "ServerName": "Vintage Story Server", "Password": None, "MaxClients": 16,
                "AdvertiseServer": False, "WhitelistMode": 0, "ModPaths": ["Mods"],
                "WorldConfig": {"SaveFileLocation": "/elsewhere/Saves/default.vcdbs", "Seed": None, "WorldName": "A new world",
                                "PlayStyle": "surviveandbuild", "WorldConfiguration": None}}

    def test_env_is_written(self):
        cfg = self.base_cfg()
        env = {"VS_PORT": "42431", "VS_NAME": " My server ", "VS_PASSWORD": "pw", "VS_MAX_CLIENTS": "8",
               "VS_ADVERTISE": "true", "VS_WHITELIST": "on"}
        self.vs.apply_config(cfg, env, save_exists=True)
        self.assertEqual(cfg["Port"], 42431)
        self.assertEqual(cfg["ServerName"], "My server")
        self.assertEqual(cfg["Password"], "pw")
        self.assertEqual(cfg["MaxClients"], 8)
        self.assertTrue(cfg["AdvertiseServer"])
        self.assertEqual(cfg["WhitelistMode"], self.vs.WHITELIST_ON)
        self.assertEqual(cfg["ModPaths"], ["Mods", self.vs.MODS])

    def test_an_empty_password_clears_it_and_unset_keeps_it(self):
        cfg = self.base_cfg()
        cfg["Password"] = "old"
        self.vs.apply_config(cfg, {}, save_exists=True)
        self.assertEqual(cfg["Password"], "old")
        self.vs.apply_config(cfg, {"VS_PASSWORD": ""}, save_exists=True)
        self.assertIsNone(cfg["Password"])

    def test_the_default_whitelist_becomes_off(self):
        cfg = self.base_cfg()
        notes = self.vs.apply_config(cfg, {}, save_exists=True)
        self.assertEqual(cfg["WhitelistMode"], self.vs.WHITELIST_OFF)
        self.assertTrue(any("WhitelistMode" in n for n in notes))
        cfg["WhitelistMode"] = self.vs.WHITELIST_ON
        self.vs.apply_config(cfg, {}, save_exists=True)
        self.assertEqual(cfg["WhitelistMode"], self.vs.WHITELIST_ON)

    def test_a_bad_player_count_keeps_the_old_one(self):
        cfg = self.base_cfg()
        notes = self.vs.apply_config(cfg, {"VS_MAX_CLIENTS": "lots"}, save_exists=True)
        self.assertEqual(cfg["MaxClients"], 16)
        self.assertTrue(any("VS_MAX_CLIENTS" in n for n in notes))

    def test_the_first_world_comes_from_the_deploy_form(self):
        cfg = self.base_cfg()
        env = {"VS_SEED": "777", "VS_PLAYSTYLE": "wilderness", "VS_WORLD_SIZE": "256000", "VS_WORLD_NAME": "Frontier"}
        self.vs.apply_config(cfg, env, catalog=None, save_exists=False)
        wc = cfg["WorldConfig"]
        self.assertEqual(wc["Seed"], "777")
        self.assertEqual(wc["PlayStyle"], "wildernesssurvival")
        self.assertEqual(wc["WorldName"], "Frontier")
        self.assertEqual(wc["WorldConfiguration"], {"worldWidth": "256000", "worldLength": "256000"})
        self.assertEqual(cfg["MapSizeX"], 256000)
        self.assertEqual(wc["SaveFileLocation"], os.path.join(self.vs.SAVES, "default.vcdbs"))

    def test_an_existing_world_ignores_the_world_env(self):
        cfg = self.base_cfg()
        self.vs.apply_config(cfg, {"VS_SEED": "777"}, save_exists=True)
        self.assertIsNone(cfg["WorldConfig"]["Seed"])
        self.assertEqual(cfg["WorldConfig"]["SaveFileLocation"], os.path.join(self.vs.SAVES, "default.vcdbs"))

    def test_a_new_world_from_the_panel_is_not_overwritten_by_the_env(self):
        cfg = self.base_cfg()
        self.vs.apply_new_world(cfg, {"name": "Frontier", "seed": "1", "playstyle": "exploration", "config": {"playerlives": "3"}}, None, now="20260101-000000")
        self.vs.apply_config(cfg, {"VS_SEED": "999", "VS_PLAYSTYLE": "creative"}, save_exists=False, new_world=True)
        wc = cfg["WorldConfig"]
        self.assertEqual((wc["Seed"], wc["PlayStyle"]), ("1", "exploration"))
        self.assertEqual(wc["WorldConfiguration"], {"playerlives": "3"})
        self.assertTrue(wc["SaveFileLocation"].endswith("/frontier-20260101-000000.vcdbs"))

    def test_creative_is_a_superflat_world(self):
        cfg = self.base_cfg()
        self.vs.apply_new_world(cfg, {"playstyle": "creative"}, None)
        self.assertEqual((cfg["WorldConfig"]["PlayStyle"], cfg["WorldConfig"]["WorldType"]), ("creativebuilding", "superflat"))

    def test_switching_to_a_save_forgets_the_last_world_s_seed(self):
        cfg = self.base_cfg()
        cfg["WorldConfig"]["Seed"] = "777"
        self.vs.point_at_save(cfg, "frontier-20260101-000000.vcdbs")
        self.assertIsNone(cfg["WorldConfig"]["Seed"])
        self.assertEqual(cfg["WorldConfig"]["WorldName"], "frontier")


class Console(Base):
    def test_the_player_list(self):
        text = ("List of online Players\n"
                "Playing [3] Tyron 203.0.113.9:51234 (45ms)\n"
                "Playing [7] Saraty 198.51.100.2:40000 (120ms) (95s inactive)\n")
        self.assertEqual(self.vs.parse_clients(text), [
            {"id": 3, "name": "Tyron", "address": "203.0.113.9:51234", "ping": 45, "idle": None},
            {"id": 7, "name": "Saraty", "address": "198.51.100.2:40000", "ping": 120, "idle": 95}])
        self.assertEqual(self.vs.parse_clients("List of online Players\n"), [])

    def test_stats_as_1_22_7_prints_them(self):
        text = ("Version: 1.22.7\nUptime: 0 days, 1 hours, 2 minutes, 3 seconds\nPlayers last online: 57 seconds ago\n"
                "Players online: 2 / 16\n\nMemory usage Managed/Total: 677.1Mb / 1007 Mb\nLast 2s Average Tick Time: 0.15 ms\n"
                "Last 2s Ticks/s: 30\nLoaded chunks: 16\n")
        st = self.vs.parse_stats(text)
        self.assertEqual(st["uptime"], 3723)
        self.assertEqual((st["online"], st["max_players"]), (2, 16))
        self.assertEqual(st["memory_mb"], 1007.0)
        self.assertEqual(st["tps"], 30.0)
        self.assertEqual(st["chunks"], 16)

    def test_the_calendar(self):
        t = self.vs.parse_time("Server time: 1. May, Year 0, 08:00\nGame Speed: 48 IRL minutes")
        self.assertEqual((t["day"], t["month"], t["year"], t["time"]), (1, "May", 0, "08:00"))

    def test_status_answers_complete_on_their_last_line(self):
        self.assertTrue(self.vs.status_answered("/stats", "x\nNetwork UDP: 0 Packets/s"))
        self.assertFalse(self.vs.status_answered("/stats", "Version: 1.22.7"))
        self.assertIsNone(self.vs.status_answered("/list clients", "List of online Players"))


class Mods(Base):
    def make_zip(self, name, modinfo):
        os.makedirs(self.vs.MODS, exist_ok=True)
        p = os.path.join(self.vs.MODS, name)
        with zipfile.ZipFile(p, "w") as z:
            if modinfo is not None:
                z.writestr("modinfo.json", modinfo)
            z.writestr("assets/x.json", "{}")
        return p

    def test_modinfo_is_read_leniently(self):
        p = self.make_zip("CarryOn-1.22.0_v2.0.0-rc.1.zip",
                          '{ "type": "code", "ModID": "carryon", "Name": "Carry On", "Version": "2.0.0-rc.1", // c\n'
                          ' "dependencies": { "game": "1.22.0", "carryonlib": "1.0.0-rc.1", }, }')
        m = self.vs.mod_entry(p, True)
        self.assertEqual((m["modid"], m["name"], m["version"]), ("carryon", "Carry On", "2.0.0-rc.1"))
        self.assertEqual(m["dependencies"], {"carryonlib": "1.0.0-rc.1"})

    def test_a_zip_without_modinfo_is_named_by_its_file(self):
        m = self.vs.mod_entry(self.make_zip("primitivesurvival_v3.9.1.zip", None), True)
        self.assertEqual(m["modid"], "primitivesurvival")
        self.assertFalse(m["hasModinfo"])

    def test_the_release_for_this_game_version(self):
        mod = {"releases": [
            {"modversion": "3.0.0", "mainfile": "u3", "tags": ["1.23.0"]},
            {"modversion": "2.1.0", "mainfile": "u21", "tags": ["1.22.0", "1.22.1"]},
            {"modversion": "2.0.0", "mainfile": "u20", "tags": ["1.22.7"]},
            {"modversion": "1.0.0", "mainfile": "u1", "tags": ["1.21.7"]},
        ]}
        self.assertEqual(self.vs.pick_release(mod, "1.22.7")["modversion"], "2.0.0")
        self.assertEqual(self.vs.pick_release(mod, "1.22.5")["modversion"], "2.1.0")
        self.assertIsNone(self.vs.pick_release(mod, "1.20.12"))
        self.assertEqual(self.vs.pick_release(mod, "1.22.7", want="1.0.0")["modversion"], "1.0.0")


class Backups(Base):
    def test_an_unchanged_world_is_not_backed_up_again(self):
        os.makedirs(self.vs.SAVES)
        save = os.path.join(self.vs.SAVES, "default.vcdbs")
        with open(save, "w") as f:
            f.write("x")
        old = time.time() - 100
        os.utime(save, (old, old))
        self.assertTrue(self.vs.backup_is_current(save, [{"created": int(time.time())}]))
        self.assertFalse(self.vs.backup_is_current(save, [{"created": int(old) - 50}]))
        self.assertFalse(self.vs.backup_is_current(save, []))

    def _backups(self, names_sizes):
        os.makedirs(self.vs.BACKUP_DIR, exist_ok=True)
        t = time.time() - 10000
        for i, (n, size) in enumerate(names_sizes):
            p = os.path.join(self.vs.BACKUP_DIR, n)
            with open(p, "wb") as f:
                f.write(b"x" * size)
            os.utime(p, (t + i * 100, t + i * 100))

    def test_stale_part_files_are_removed_but_a_fresh_one_is_not(self):
        self._backups([("20260101-000000-start.tar.gz.part", 10), ("20260101-010000-start.tar.gz.part", 10)])
        fresh = os.path.join(self.vs.BACKUP_DIR, "20260101-010000-start.tar.gz.part")
        os.utime(fresh, None)
        self.vs.clean_stale_backup_files()
        self.assertEqual(os.listdir(self.vs.BACKUP_DIR), ["20260101-010000-start.tar.gz.part"])

    def _volume(self, limit):
        """disk_usage as a volume of `limit` bytes holding only the backups folder."""
        real = self.vs.shutil.disk_usage
        self.addCleanup(setattr, self.vs.shutil, "disk_usage", real)

        def usage(_p):
            used = sum(os.path.getsize(os.path.join(self.vs.BACKUP_DIR, n)) for n in os.listdir(self.vs.BACKUP_DIR))
            return type("U", (), {"free": limit - used})()
        self.vs.shutil.disk_usage = usage

    def test_room_is_made_by_deleting_the_oldest_but_never_the_newest_or_before_restore(self):
        self._backups([("20260101-000000-before-restore.tar.gz", 100), ("20260101-010000-every-6h.tar.gz", 100),
                       ("20260101-020000-every-6h.tar.gz", 100), ("20260101-030000-every-6h.tar.gz", 100)])
        self._volume(450)
        self.vs.make_room_for_backup(150)
        left = os.listdir(self.vs.BACKUP_DIR)
        self.assertIn("20260101-000000-before-restore.tar.gz", left)
        self.assertIn("20260101-030000-every-6h.tar.gz", left)
        self.assertNotIn("20260101-010000-every-6h.tar.gz", left)
        self.assertIn("20260101-020000-every-6h.tar.gz", left)

    def test_the_backup_a_restore_will_read_is_never_deleted(self):
        self._backups([("20260101-000000-every-6h.tar.gz", 100), ("20260101-010000-every-6h.tar.gz", 100),
                       ("20260101-020000-every-6h.tar.gz", 100)])
        self._volume(320)
        self.vs.make_room_for_backup(110, protect="20260101-000000-every-6h.tar.gz")
        left = os.listdir(self.vs.BACKUP_DIR)
        self.assertIn("20260101-000000-every-6h.tar.gz", left)
        self.assertNotIn("20260101-010000-every-6h.tar.gz", left)

    def test_no_backup_is_better_than_one_that_fills_the_volume_and_nothing_is_deleted(self):
        self._backups([("20260101-000000-every-6h.tar.gz", 100), ("20260101-010000-every-6h.tar.gz", 100),
                       ("20260101-030000-every-6h.tar.gz", 100)])
        self._volume(305)
        with self.assertRaises(self.vs.Fail):
            self.vs.make_room_for_backup(1000)
        self.assertEqual(len(os.listdir(self.vs.BACKUP_DIR)), 3)

    def _old(self, names_sizes):
        os.makedirs(self.vs.OLD_BACKUP_DIR, exist_ok=True)
        t = time.time() - 10000
        for i, (n, size) in enumerate(names_sizes):
            p = os.path.join(self.vs.OLD_BACKUP_DIR, n)
            with open(p, "wb") as f:
                f.write(b"x" * size)
            os.utime(p, (t + i * 100, t + i * 100))

    def _free(self, free):
        real = self.vs.shutil.disk_usage
        self.addCleanup(setattr, self.vs.shutil, "disk_usage", real)
        self.vs.shutil.disk_usage = lambda _p: type("U", (), {"free": free, "total": 10 ** 12})()

    def test_old_backups_move_to_the_local_mount_with_their_dates(self):
        self._old([("20260101-000000-every-6h.tar.gz", 10), ("20260101-010000-start.tar.gz", 20),
                   ("20260101-020000-before-restore.tar.gz", 30), ("20260101-030000-start.tar.gz.part", 5)])
        before = os.stat(os.path.join(self.vs.OLD_BACKUP_DIR, "20260101-010000-start.tar.gz")).st_mtime
        self._free(10 ** 9)
        self.vs.BACKUP_RESERVE_BYTES = 0
        self.vs._move_old_backups()
        self.assertEqual(sorted(os.listdir(self.vs.BACKUP_DIR)), [
            "20260101-000000-every-6h.tar.gz", "20260101-010000-start.tar.gz", "20260101-020000-before-restore.tar.gz"])
        self.assertFalse(os.path.exists(self.vs.OLD_BACKUP_DIR))
        self.assertEqual(os.stat(os.path.join(self.vs.BACKUP_DIR, "20260101-010000-start.tar.gz")).st_mtime, before)

    def test_what_does_not_fit_is_removed_but_a_before_restore_stays_where_it_is(self):
        self._old([("20260101-000000-before-restore.tar.gz", 500), ("20260101-010000-every-6h.tar.gz", 500)])
        self._free(100)
        self.vs.BACKUP_RESERVE_BYTES = 0
        self.vs._move_old_backups()
        self.assertEqual(os.listdir(self.vs.BACKUP_DIR), [])
        self.assertEqual(os.listdir(self.vs.OLD_BACKUP_DIR), ["20260101-000000-before-restore.tar.gz"])

    def test_the_move_keeps_only_the_newest_ones_the_limit_allows(self):
        os.environ["FLUX_BACKUP_KEEP"] = "2"
        self.addCleanup(os.environ.pop, "FLUX_BACKUP_KEEP", None)
        self._old([(f"20260101-0{i}0000-every-6h.tar.gz", 10) for i in range(4)])
        self._free(10 ** 9)
        self.vs.BACKUP_RESERVE_BYTES = 0
        self.vs._move_old_backups()
        self.assertEqual(sorted(os.listdir(self.vs.BACKUP_DIR)), ["20260101-020000-every-6h.tar.gz", "20260101-030000-every-6h.tar.gz"])

    def test_the_games_backups_folder_becomes_a_link_to_the_local_mount(self):
        os.makedirs(self.vs.GAME_BACKUPS)
        for n, body in (("flux-1.vcdbs", b"x"), ("keep.vcdbs", b"y"), (".syncthing.flux-0.vcdbs.tmp", b"z")):
            with open(os.path.join(self.vs.GAME_BACKUPS, n), "wb") as f:
                f.write(body)
        self.vs._link_game_backups()
        self.assertEqual(os.readlink(self.vs.GAME_BACKUPS), "../server/gamebackups")
        self.assertEqual(os.listdir(self.vs.GAME_BACKUPS_LOCAL), ["keep.vcdbs"])
        self.vs._link_game_backups()  # again: nothing changes
        self.assertEqual(os.readlink(self.vs.GAME_BACKUPS), "../server/gamebackups")

    def test_the_layout_removes_every_stale_half_written_copy(self):
        self._backups([("20260101-000000-start.tar.gz.part", 10), ("20260101-010000-every-6h.tar.gz", 10)])
        os.makedirs(self.vs.GAME_BACKUPS_LOCAL)
        g = os.path.join(self.vs.GAME_BACKUPS_LOCAL, "flux-9.vcdbs")
        open(g, "wb").close()
        os.utime(g, (time.time() - 3600, time.time() - 3600))
        self.vs.ensure_backup_layout()
        self.assertEqual(os.listdir(self.vs.BACKUP_DIR), ["20260101-010000-every-6h.tar.gz"])
        self.assertEqual(os.listdir(self.vs.GAME_BACKUPS_LOCAL), [])

    def test_backups_never_take_more_than_their_share_of_the_volume(self):
        self._backups([("20260101-000000-before-restore.tar.gz", 100), ("20260101-010000-every-6h.tar.gz", 100),
                       ("20260101-020000-every-6h.tar.gz", 100), ("20260101-030000-every-6h.tar.gz", 100)])
        real = self.vs.shutil.disk_usage
        self.addCleanup(setattr, self.vs.shutil, "disk_usage", real)
        self.vs.shutil.disk_usage = lambda _p: type("U", (), {"total": 600, "free": 10 ** 9})()
        self.vs.trim_backups_to_budget(extra=0)  # 40% of 600 = 240
        self.assertEqual(sorted(os.listdir(self.vs.BACKUP_DIR)), ["20260101-000000-before-restore.tar.gz", "20260101-030000-every-6h.tar.gz"])

    def test_the_layout_leaves_a_half_written_copy_that_is_still_growing(self):
        self._backups([("20260101-000000-start.tar.gz.part", 10)])
        p = os.path.join(self.vs.BACKUP_DIR, "20260101-000000-start.tar.gz.part")
        os.utime(p, None)
        self.vs.ensure_backup_layout()
        self.assertEqual(os.listdir(self.vs.BACKUP_DIR), ["20260101-000000-start.tar.gz.part"])

    def test_the_move_never_drops_the_backup_a_restore_waits_for(self):
        os.environ["FLUX_BACKUP_KEEP"] = "1"
        self.addCleanup(os.environ.pop, "FLUX_BACKUP_KEEP", None)
        self._old([(f"20260101-0{i}0000-every-6h.tar.gz", 10) for i in range(3)])
        os.makedirs(self.vs.FLUX_DIR, exist_ok=True)
        with open(self.vs.RESTORE, "w") as f:
            f.write('{"file": "20260101-000000-every-6h.tar.gz"}')
        self._free(10 ** 9)
        self.vs.BACKUP_RESERVE_BYTES = 0
        self.vs._move_old_backups()
        self.assertEqual(sorted(os.listdir(self.vs.BACKUP_DIR)), ["20260101-000000-every-6h.tar.gz", "20260101-020000-every-6h.tar.gz"])

    def test_the_newest_is_not_dropped_to_make_room_for_older_ones(self):
        self._old([("20260101-000000-every-6h.tar.gz", 100), ("20260101-010000-every-6h.tar.gz", 100)])
        real = self.vs.shutil.disk_usage
        self.addCleanup(setattr, self.vs.shutil, "disk_usage", real)
        self.vs.shutil.disk_usage = lambda _p: type("U", (), {"free": 150 - sum(
            os.path.getsize(os.path.join(self.vs.BACKUP_DIR, n)) for n in os.listdir(self.vs.BACKUP_DIR))})()
        self.vs.BACKUP_RESERVE_BYTES = 0
        self.vs._move_old_backups()
        self.assertEqual(os.listdir(self.vs.BACKUP_DIR), ["20260101-010000-every-6h.tar.gz"])

    def test_a_start_after_a_crash_is_what_the_supervisor_says(self):
        f = self.vs.start_follows_crash
        self.assertTrue(f({"FLUX_START_AFTER_CRASH": "1"}))
        self.assertFalse(f({"FLUX_START_AFTER_CRASH": "0"}))
        self.assertFalse(f({}))

    def _crash_loop_world(self):
        os.makedirs(self.vs.SAVES, exist_ok=True)
        self.save = os.path.join(self.vs.SAVES, "default.vcdbs")
        self.vs.running = lambda: False
        # Unique names without waiting a second between backups.
        stamps = iter(f"20261205-{i:06d}" for i in range(100, 200))
        real = self.vs.time.strftime
        self.addCleanup(setattr, self.vs.time, "strftime", real)
        self.vs.time.strftime = lambda fmt, *a: next(stamps) if fmt == "%Y%m%d-%H%M%S" else real(fmt, *a)

    def _start(self, state, why="start"):
        # The game saves the world on every shutdown, a crash included.
        with open(self.save, "a") as f:
            f.write("x")
        self.starts = getattr(self, "starts", 0) + 1
        future = time.time() + 1000 + self.starts * 100
        os.utime(self.save, (future, future))
        crash = state.get("state") == "crashed" or (state.get("state") == "restarting" and not str(state.get("message")).startswith("planned"))
        os.environ["FLUX_START_AFTER_CRASH"] = "1" if crash and why == "start" else "0"
        self.addCleanup(os.environ.pop, "FLUX_START_AFTER_CRASH", None)
        os.makedirs(os.path.dirname(self.vs.CRASH_BACKUP), exist_ok=True)
        self.vs.cmd_backup([why])
        # The new backup is the newest one from now on, whatever the clock says.
        for i, b in enumerate(sorted(os.listdir(self.vs.BACKUP_DIR))):
            os.utime(os.path.join(self.vs.BACKUP_DIR, b), (future + i, future + i))

    def test_a_crash_loop_keeps_one_backup_and_never_rotates_the_older_ones_away(self):
        self._backups([(f"20261201-0{i}0000-every-6h.tar.gz", 10) for i in range(8)])
        self._crash_loop_world()
        before = set(os.listdir(self.vs.BACKUP_DIR))
        crash = {"state": "restarting", "message": "the server ended on its own (exit 0)"}
        for _ in range(11):
            self._start(crash)
        self._start({"state": "crashed", "message": "The server keeps stopping"})
        left = set(os.listdir(self.vs.BACKUP_DIR))
        # Only the oldest made room for the first after-crash backup (FLUX_BACKUP_KEEP=8); the
        # next eleven took its place.
        self.assertEqual(len(left), 8)
        self.assertEqual(len(before & left), 7)
        self.assertNotIn("20261201-000000-every-6h.tar.gz", left)
        self.assertEqual(len([n for n in left if n.endswith("-start.tar.gz")]), 1)

    def test_a_planned_start_or_a_periodic_backup_ends_the_run_of_crashes(self):
        self._crash_loop_world()
        os.makedirs(self.vs.BACKUP_DIR, exist_ok=True)
        crash = {"state": "restarting", "message": "the server ended on its own (exit 0)"}
        self._start(crash)
        self._start(crash)
        self.assertEqual(len(os.listdir(self.vs.BACKUP_DIR)), 1)
        self._start({"state": "running"}, why="every-6h")
        self.assertFalse(os.path.exists(self.vs.CRASH_BACKUP))
        self._start(crash)
        self._start(crash)
        self.assertEqual(len(os.listdir(self.vs.BACKUP_DIR)), 3)
        self._start({"state": "restarting", "message": "planned: the update to Vintage Story 1.22.8"})
        self._start(crash)
        self.assertEqual(len(os.listdir(self.vs.BACKUP_DIR)), 5)

    def test_a_before_restore_backup_is_never_replaced(self):
        self._crash_loop_world()
        self._backups([("20261201-000000-before-restore.tar.gz", 10)])
        self.vs.write_json(self.vs.CRASH_BACKUP, {"file": "20261201-000000-before-restore.tar.gz"})
        self._start({"state": "restarting", "message": "the server ended on its own (exit 0)"})
        self.assertIn("20261201-000000-before-restore.tar.gz", os.listdir(self.vs.BACKUP_DIR))
        self.assertEqual(len(os.listdir(self.vs.BACKUP_DIR)), 2)

    def test_a_failed_crash_backup_keeps_the_one_it_was_to_replace(self):
        self._crash_loop_world()
        with open(self.save, "w") as f:
            f.write("x" * 50)
        self._backups([("20261201-000000-every-6h.tar.gz", 100), ("20261201-010000-start.tar.gz", 100)])
        self.vs.write_json(self.vs.CRASH_BACKUP, {"file": "20261201-010000-start.tar.gz"})
        real_du, real_tar = self.vs.shutil.disk_usage, self.vs.tarfile.open
        self.addCleanup(setattr, self.vs.shutil, "disk_usage", real_du)
        self.addCleanup(setattr, self.vs.tarfile, "open", real_tar)
        self.vs.shutil.disk_usage = lambda _p: type("U", (), {"free": 10 ** 12, "total": 400})()
        self.vs.BACKUP_RESERVE_BYTES = 0

        def no_space(*_a, **_k):
            raise OSError(28, "No space left on device")
        self.vs.tarfile.open = no_space
        with self.assertRaises(OSError):
            self.vs.make_backup("start", False, replaces="20261201-010000-start.tar.gz", crash=True)
        self.assertIn("20261201-010000-start.tar.gz", os.listdir(self.vs.BACKUP_DIR))

    def test_a_crash_backup_older_than_the_run_window_is_kept(self):
        self._backups([("20261201-010000-start.tar.gz", 10)])
        self.vs.write_json(self.vs.CRASH_BACKUP, {"file": "20261201-010000-start.tar.gz"})
        b = self.vs.list_backups()
        self.assertEqual(self.vs.crash_backup_to_replace(b, True, now=b[0]["created"] + 3600), "20261201-010000-start.tar.gz")
        self.assertIsNone(self.vs.crash_backup_to_replace(b, True, now=b[0]["created"] + 7 * 3600))
        self.assertIsNone(self.vs.crash_backup_to_replace(b, False))

    def test_a_backup_from_the_panel_ends_the_run_of_crashes(self):
        self._crash_loop_world()
        with open(self.save, "w") as f:
            f.write("x")
        os.makedirs(self.vs.BACKUP_DIR, exist_ok=True)
        self.vs.write_json(self.vs.CRASH_BACKUP, {"file": "20261201-010000-start.tar.gz"})
        self.vs.make_backup("manual", False)
        self.assertFalse(os.path.exists(self.vs.CRASH_BACKUP))

    def test_the_panel_is_told_where_the_backups_are(self):
        self.assertEqual(self.vs.backup_dir_for_panel(), "server/backups")

    def test_names_from_the_panel_are_plain_file_names(self):
        self.assertEqual(self.vs.safe_name("20261018-210204-manual.tar.gz"), "20261018-210204-manual.tar.gz")
        for bad in ("../x", "/etc/passwd", "a/b", "", ".hidden"):
            with self.assertRaises(self.vs.Fail):
                self.vs.safe_name(bad)


class Cli(Base):
    def test_a_hub_command_failing_prints_json(self):
        old = sys.stdout
        sys.stdout = io.StringIO()
        try:
            with self.assertRaises(SystemExit) as e:
                self.vs.main(["restore", "../../etc/passwd"])
            printed = sys.stdout.getvalue()
        finally:
            sys.stdout = old
        self.assertEqual(e.exception.code, 1)
        self.assertIn("error", json.loads(printed))

    def test_usage(self):
        old = sys.stderr
        sys.stderr = io.StringIO()
        try:
            self.assertEqual(self.vs.main([]), 64)
        finally:
            sys.stderr = old


if __name__ == "__main__":
    unittest.main()
