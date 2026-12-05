import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from engine.library_manager import (
    FolderOrganizer,
    classify_rom_file,
    get_system_rom_dirs,
    scan_multi_root_library,
)
from engine.emu_config import (
    detect_installed_emulators,
    render_emulator_config_output,
    update_toml_text,
)
from engine.ftp_manager import FtpManager
from engine.server import EventBus


class TestLibraryAndEmu(unittest.TestCase):
    def test_multi_root_scanner_cue_bin_and_ps3(self):
        with tempfile.TemporaryDirectory() as td:
            psx = os.path.join(td, "psx")
            ps3 = os.path.join(td, "ps3")
            os.makedirs(psx)
            os.makedirs(os.path.join(ps3, "Demon's Souls", "PS3_GAME"))
            with open(os.path.join(psx, "Ridge Racer (USA).cue"), "w") as f:
                f.write("FILE")
            with open(os.path.join(psx, "Ridge Racer (USA) (Track 1).bin"), "wb") as f:
                f.write(b"\x00" * 64)
            cfg = {"retrobat_root": "", "extra_rom_roots": [td], "custom_console_paths": {}}
            res = scan_multi_root_library(cfg)
            psx_roms = res["systems"]["psx"]["roms"]
            ps3_roms = res["systems"]["ps3"]["roms"]
            self.assertEqual(len(psx_roms), 1)
            self.assertEqual(psx_roms[0]["name"], "Ridge Racer (USA).cue")
            self.assertEqual(len(ps3_roms), 1)
            self.assertTrue(ps3_roms[0]["is_folder"])

    def test_dry_run_organizer_move_and_undo(self):
        with tempfile.TemporaryDirectory() as td:
            messy = os.path.join(td, "messy")
            target = os.path.join(td, "roms")
            hist = os.path.join(td, "history.json")
            os.makedirs(messy)
            os.makedirs(target)
            rom_a = os.path.join(messy, "Super Mario 64 (USA).z64")
            with open(rom_a, "wb") as f:
                f.write(b"N64TEST")

            self.assertEqual(classify_rom_file(rom_a), "n64")
            org = FolderOrganizer(hist)
            plan = org.preview_plan([messy], target, action="move", extract_zips=False)
            self.assertEqual(plan["summary"]["ready"], 1)
            self.assertTrue(os.path.exists(rom_a))  # dry run must not touch disk

            exec_res = org.execute_plan(plan["plan_id"])
            self.assertEqual(exec_res["executed"], 1)
            self.assertFalse(os.path.exists(rom_a))
            self.assertTrue(os.path.exists(os.path.join(target, "n64", "Super Mario 64 (USA).z64")))

            undo_res = org.undo_last()
            self.assertEqual(undo_res["undone"], 1)
            self.assertTrue(os.path.exists(rom_a))

    def test_toml_and_retrobat_emulators(self):
        out = update_toml_text('[GPU]\ngpu = "vulkan"\n', {"GPU": {"gpu": "d3d12", "vsync": False}})
        self.assertIn('gpu = "d3d12"', out)
        self.assertIn("vsync = false", out)

        if os.path.isdir(r"C:\RetroBat\emulators"):
            emus = detect_installed_emulators(r"C:\RetroBat")
            installed = [k for k, v in emus.items() if v["installed"]]
            self.assertGreaterEqual(len(installed), 13)
            _, fmt, exists, preview = render_emulator_config_output(
                r"C:\RetroBat",
                {"config_format": "yaml", "config_rel_path": "emulators/rpcs3/config/config.yml", "recommended_settings": {"Video": {"Resolution Scale": 200}}},
            )
            self.assertEqual(fmt, "yaml")
            self.assertTrue(exists)
            self.assertGreater(len(preview), 500)

    def test_empty_retrobat_and_event_bus_and_ftp_profiles(self):
        emus = detect_installed_emulators("")
        self.assertTrue(all(not v["installed"] for v in emus.values()))

        with tempfile.TemporaryDirectory() as td:
            messy = os.path.join(td, "messy")
            os.makedirs(messy)
            with open(os.path.join(messy, "Game (USA).z64"), "wb") as f:
                f.write(b"123")
            org = FolderOrganizer(os.path.join(td, "hist.json"))
            with self.assertRaises(ValueError):
                org.preview_plan([messy], "", config={"retrobat_root": "", "extra_rom_roots": [], "custom_console_paths": {}})

            ftp = FtpManager(os.path.join(td, "ftp.json"))
            profs = ftp.save_profile({"name": "MyPS3", "preset": "PS3 (webMAN / multiMAN)", "host": "192.168.1.50", "port": 21})
            self.assertEqual(len(profs), 1)
            self.assertEqual(profs[0]["host"], "192.168.1.50")
            profs = ftp.delete_profile("MyPS3")
            self.assertEqual(len(profs), 0)

        eb = EventBus()
        q = eb.subscribe()
        for i in range(600):
            eb.emit("rgg_dl_progress", {"i": i})
        self.assertIn(q, eb.clients)
        self.assertEqual(q.qsize(), 500)

    def test_recursive_ps2_subfolders_and_boxshelf_sync(self):
        with tempfile.TemporaryDirectory() as td:
            ps2 = os.path.join(td, "PS2")
            g1 = os.path.join(ps2, "007 - Agent Under Fire (USA)")
            g2 = os.path.join(ps2, "Ape Escape 2 (USA)")
            covers = os.path.join(ps2, "covers")
            th = os.path.join(ps2, "thread_26")
            os.makedirs(g1)
            os.makedirs(g2)
            os.makedirs(covers)
            os.makedirs(th)
            with open(os.path.join(g1, "007 - Agent Under Fire (USA).iso"), "wb") as f:
                f.write(b"ISO1")
            with open(os.path.join(g2, "Ape Escape 2 (USA).iso"), "wb") as f:
                f.write(b"ISO2")
            with open(os.path.join(ps2, "ps2-bios-usa.zip"), "wb") as f:
                f.write(b"BIOS")
            with open(os.path.join(ps2, "pscoverdl.1.1.zip"), "wb") as f:
                f.write(b"UTIL")
            with open(os.path.join(th, "partial.iso"), "wb") as f:
                f.write(b"TMP")

            bs_dir = os.path.join(td, "data", "boxshelf")
            os.makedirs(bs_dir)
            with open(os.path.join(bs_dir, "config.json"), "w", encoding="utf-8") as f:
                json.dump({"systems": {"ps2": {"romDirs": [ps2]}}}, f)

            old_env = os.environ.get("NEON_DATA_DIR")
            os.environ["NEON_DATA_DIR"] = os.path.join(td, "data")
            try:
                cfg = {"retrobat_root": "", "extra_rom_roots": [], "custom_console_paths": {}}
                dirs = get_system_rom_dirs(cfg, "ps2")
                self.assertIn(ps2, dirs)
                res = scan_multi_root_library(cfg)
                names = [r["name"] for r in res["systems"]["ps2"]["roms"]]
                self.assertEqual(names, ["007 - Agent Under Fire (USA).iso", "Ape Escape 2 (USA).iso"])
            finally:
                if old_env is None:
                    os.environ.pop("NEON_DATA_DIR", None)
                else:
                    os.environ["NEON_DATA_DIR"] = old_env


if __name__ == "__main__":
    unittest.main()
