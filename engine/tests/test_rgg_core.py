import hashlib
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from engine import rgg_core as core
from engine import rgg_controller as ctrl
from engine.rgg_controller import RggSession


class TestRggCore(unittest.TestCase):
    def test_no_tkinter_and_data_dir(self):
        self.assertTrue(os.path.basename(core.DATA_DIR) == "data")
        self.assertTrue(core.find_aria2c() is not None)

    def test_1g1r_and_language_region(self):
        sess = RggSession()
        sess.raw_file_entries = [
            ("Super Mario World (Europe) (Rev 1).sfc", "512K", None),
            ("Super Mario World (USA) (Rev 2).sfc", "512K", None),
            ("Super Mario World (USA) (Beta).sfc", "512K", None),
            ("Mother 3 (Japan).gba", "32M", None),
            ("Mother 3 (Japan) [T-En by Tomato v1.3].gba", "32M", None),
        ]
        sess.apply_selection(mode="1G1R", region_filter="All Regions", language_filter="All Languages")
        snap = sess.get_state_snapshot()
        selected_names = {r["filename"] for r in snap["rows"] if r["selected"]}
        self.assertIn("Super Mario World (USA) (Rev 2).sfc", selected_names)
        self.assertNotIn("Super Mario World (Europe) (Rev 1).sfc", selected_names)
        self.assertNotIn("Super Mario World (USA) (Beta).sfc", selected_names)

        # Region filter test
        sess.apply_selection(mode="1G1R", region_filter="Europe", language_filter="All Languages")
        eu_names = {r["filename"] for r in sess.get_state_snapshot()["rows"] if r["selected"]}
        self.assertIn("Super Mario World (Europe) (Rev 1).sfc", eu_names)

    def test_bencode_and_subset_torrent(self):
        sample = {
            b"announce": b"https://tracker.example/announce",
            b"info": {
                b"name": b"TestSet",
                b"piece length": 16384,
                b"pieces": b"\x00" * 40,
                b"files": [
                    {b"length": 1024, b"path": [b"Game A (USA).zip"]},
                    {b"length": 2048, b"path": [b"Game B (Japan).zip"]},
                ],
            },
        }
        raw = core.bencode(sample)
        decoded, _ = core.bdecode(raw)
        self.assertEqual(decoded[b"info"][b"name"], b"TestSet")
        subset = core.make_subset_torrent(raw, {"Game A (USA).zip"})
        dec_sub, _ = core.bdecode(subset)
        self.assertIn(b"info", dec_sub)

    def test_dat_parser_and_export(self):
        xml = (
            '<?xml version="1.0"?>'
            '<datafile><header><name>TestDAT</name></header>'
            '<game name="Test Game (USA)"><rom name="Test Game (USA).nes" size="40960" md5="abcd1234"/></game>'
            '</datafile>'
        )
        with tempfile.NamedTemporaryFile("w", suffix=".dat", delete=False, encoding="utf-8") as tf:
            tf.write(xml)
            tf_path = tf.name
        try:
            entries, dname = core.parse_dat_file(tf_path)
            self.assertEqual(dname, "TestDAT")
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0][0], "Test Game (USA).nes")
        finally:
            os.remove(tf_path)

    def test_aria2_helpers_and_torrent_file_id_map(self):
        self.assertIsNone(ctrl._format_aria2_speed("0"))
        self.assertIsNone(ctrl._format_aria2_speed("0M"))
        self.assertEqual(ctrl._format_aria2_speed("10"), "10M")
        self.assertEqual(ctrl._format_aria2_speed("10MiB"), "10M")
        self.assertEqual(ctrl._format_aria2_speed("500k"), "500K")

        m1 = ctrl.ARIA2C_PROG.search("[#a94b06 128KiB/512KiB(25%) CN:12 SD:4 DL:64KiB ETA:6s]")
        self.assertIsNotNone(m1)
        self.assertEqual(ctrl._parse_aria2_bytes(m1.group(1)), 128 * 1024)
        self.assertEqual(m1.group(4), "12")
        self.assertEqual(m1.group(5), "4")
        self.assertEqual(m1.group(7), "6s")

        m2 = ctrl.ARIA2C_PROG.search("[#a94b06 0B/32KiB(0%) CN:44 SD:6 DL:0B]")
        self.assertIsNotNone(m2)
        self.assertIsNone(m2.group(7))

        sample = {
            b"announce": b"https://tracker.example/announce",
            b"info": {
                b"name": b"Minerva_Myrient",
                b"piece length": 16384,
                b"pieces": b"\x00" * 20,
                b"files": [
                    {b"length": 100, b"path": [b".pad", b"100"]},
                    {b"length": 512, b"path": [b"No-Intro", b"Atari", b"Game (USA).zip"]},
                ],
            },
        }
        raw = core.bencode(sample)
        id_map = core.torrent_file_id_map(raw)
        self.assertIn("Game (USA).zip", id_map)
        self.assertEqual(id_map["Game (USA).zip"][0], 2)
        self.assertEqual(hashlib.sha1(core.bencode(core.bdecode(raw)[0][b"info"])).hexdigest(),
                         hashlib.sha1(core.bencode(sample[b"info"])).hexdigest())

    def test_group_generator_bfs_unpacks_tuple(self):
        sess = RggSession()
        def fake_minerva(u):
            if u.endswith("/browse/No-Intro"):
                return ({"https://minerva-archive.org/browse/No-Intro/Atari%202600"}, 0)
            return (set(), 12)

        with patch.object(core, "_minerva_group_listing", side_effect=fake_minerva):
            sess.start_group_scan("Minerva", "https://minerva-archive.org/browse/No-Intro/")
            deadline = time.time() + 5
            while sess.gg_scanning and time.time() < deadline:
                time.sleep(0.05)
        self.assertFalse(sess.gg_scanning)
        self.assertTrue(any("Atari 2600" in r["name"] for r in sess.gg_results))

    def test_http_pool_download_and_skip(self):
        payload = b"NEON_TEST_ROM_PAYLOAD_" * 100

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                sess = RggSession()
                sess.urls = [f"http://127.0.0.1:{port}/roms/"]
                sess.raw_file_entries = [("TestRom (USA).zip", str(len(payload)), f"http://127.0.0.1:{port}/roms/TestRom%20(USA).zip")]
                sess.apply_selection(mode="All files")
                sess.start_download(dest_override=td)
                deadline = time.time() + 10
                while sess.dl_running and time.time() < deadline:
                    time.sleep(0.05)
                self.assertEqual(sess.dl_stats["done"], 1)
                self.assertEqual(sess.dl_stats["failed"], 0)
                self.assertTrue(os.path.isfile(os.path.join(td, "TestRom (USA).zip")))

                # Second run with Size verify skips
                sess.start_download(dest_override=td)
                deadline = time.time() + 10
                while sess.dl_running and time.time() < deadline:
                    time.sleep(0.05)
                self.assertEqual(sess.dl_stats["skipped"], 1)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_generic_http_directory_index_fallback(self):
        html_index = (
            "<html><head><title>Index of /ps2/</title></head><body>"
            '<a href="../">Parent Directory</a>'
            '<a href="readme.txt">readme.txt</a>'
            '<a href="Game%20One%20(USA).iso">Game One (USA).iso</a>'
            '<a href="Game%20Two%20(USA).chd">Game Two (USA).chd</a>'
            "</body></html>"
        )
        with patch.object(core, "fetch_page", return_value=html_index):
            entries, title = core.fetch_archive_filenames("https://mirror.example/ps2/")
        names = [e[0] for e in entries]
        self.assertEqual(names, ["Game One (USA).iso", "Game Two (USA).chd"])
        self.assertEqual(entries[0][2], "https://mirror.example/ps2/Game%20One%20(USA).iso")


if __name__ == "__main__":
    unittest.main()
