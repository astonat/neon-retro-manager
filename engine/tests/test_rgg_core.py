import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from engine import rgg_core as core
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


if __name__ == "__main__":
    unittest.main()
