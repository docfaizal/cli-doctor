import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cli_doctor as cd


class CliDoctorTests(unittest.TestCase):
    def test_sh_quote_handles_single_quotes(self) -> None:
        self.assertEqual(cd.sh_quote("it's ok"), "'it'\\''s ok'")
        self.assertEqual(cd.sh_quote("DCIM/Camera"), "'DCIM/Camera'")

    def test_forbidden_paths_are_blocked(self) -> None:
        self.assertTrue(cd.is_forbidden_path("/system/build.prop"))
        self.assertTrue(cd.is_forbidden_path("/vendor"))
        self.assertTrue(cd.is_forbidden_path("/dev/block/by-name/boot"))
        self.assertFalse(cd.is_forbidden_path("/data/media/0/DCIM/Camera"))

    def test_filename_timestamp_parsing(self) -> None:
        now = int(dt.datetime(2026, 12, 26, 12, 0, 0).timestamp())
        img = cd.parse_filename_epoch("IMG_20250814_193045.jpg", now_epoch=now)
        expected = int(dt.datetime(2025, 8, 14, 19, 30, 45).timestamp())
        self.assertEqual(img, expected)
        self.assertIsNotNone(cd.parse_filename_epoch("PXL_20241201_080512345.mp4", now_epoch=now))
        self.assertIsNotNone(cd.parse_filename_epoch("Screenshot_2026-01-15-10-20-30.png", now_epoch=now))
        self.assertIsNotNone(cd.parse_filename_epoch("IMG-20240520-WA0012.jpg", now_epoch=now))
        self.assertIsNone(cd.parse_filename_epoch("random_photo.jpg", now_epoch=now))

    def test_adb_devices_parser(self) -> None:
        raw = (
            "List of devices attached\n"
            "abc123\tdevice usb:1-1 product:rodin model:POCO_X7_Pro device:rodin\n"
            "def456\tunauthorized\n"
        )
        parsed = cd.parse_adb_devices(raw)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0], ("abc123", "device", "POCO X7 Pro"))
        self.assertEqual(parsed[1][1], "unauthorized")

    def test_debloat_list_excludes_critical_packages(self) -> None:
        pkgs = cd.load_debloat_list()
        ids = {p["id"] for p in pkgs}
        self.assertGreater(len(ids), 10)
        for forbidden in ("com.android.phone", "com.android.systemui", "com.miui.home", "com.android.providers.media"):
            self.assertNotIn(forbidden, ids)

    def test_progress_percent_bounds(self) -> None:
        self.assertEqual(cd.compute_percent(0, 10), 0.0)
        self.assertEqual(cd.compute_percent(5, 10), 50.0)
        self.assertEqual(cd.compute_percent(12, 10), 100.0)
        self.assertEqual(cd.compute_percent(0, 0), 100.0)

    def test_mediastore_verdict_classification(self) -> None:
        lvl, _, _ = cd.evaluate_mediastore_verdict(disk_count=200, indexed_count=198, nomedia_count=0, query_ok=True)
        self.assertEqual(lvl, "OK")
        lvl, _, _ = cd.evaluate_mediastore_verdict(disk_count=200, indexed_count=198, nomedia_count=2, query_ok=True)
        self.assertEqual(lvl, "SYNC")
        lvl, _, _ = cd.evaluate_mediastore_verdict(disk_count=200, indexed_count=160, nomedia_count=0, query_ok=True)
        self.assertEqual(lvl, "SYNC")
        lvl, _, _ = cd.evaluate_mediastore_verdict(disk_count=200, indexed_count=0, nomedia_count=0, query_ok=True)
        self.assertEqual(lvl, "REBUILD")
        lvl, _, _ = cd.evaluate_mediastore_verdict(disk_count=50, indexed_count=None, nomedia_count=0, query_ok=False)
        self.assertEqual(lvl, "REBUILD")

    def test_intentional_nomedia_classification(self) -> None:
        paths = [
            "/data/media/0/Pictures/.thumbnails/.nomedia",
            "/data/media/0/Movies/.thumbnails/.nomedia",
            "/data/media/0/Download/Backup/FMWhatsApp Audio/Private/.nomedia",
            "/data/media/0/Download/Backup/FMWhatsApp Audio/Sent/.nomedia",
            "/data/media/0/Pictures/Telegram/.nomedia",
            "/data/media/0/DCIM/Camera/.nomedia",
        ]
        unexpected, intentional = cd.split_nomedia_paths(paths)
        self.assertEqual(unexpected, ["/data/media/0/DCIM/Camera/.nomedia"])
        self.assertEqual(len(intentional), 5)

    def test_cleanup_ignores_thumbnails_nomedia_and_root_tmp(self) -> None:
        self.assertTrue(cd.is_ignored_cleanup_path("/data/media/0/.tmp"))
        self.assertTrue(cd.is_ignored_cleanup_path("/data/media/0/Pictures/.thumbnails/.nomedia"))
        self.assertTrue(cd.is_ignored_cleanup_path("/data/media/0/Movies/.thumbnails/foo.jpg"))
        self.assertFalse(cd.is_ignored_cleanup_path("/data/media/0/Download/leftover.tmp"))
        self.assertFalse(cd.is_ignored_cleanup_path("/data/media/0/Android/data/com.preff.kb.xm"))

    def test_selection_parser_and_human_size(self) -> None:
        self.assertEqual(cd.parse_selection("1,3-5", 6), [0, 2, 3, 4])
        self.assertEqual(cd.parse_selection("all", 3), [0, 1, 2])
        self.assertEqual(cd.parse_selection("none", 3), [])
        self.assertEqual(cd.human_size(512), "512 B")
        self.assertEqual(cd.human_size(2048), "2.0 KB")
        self.assertEqual(cd.human_size(5 * 1024 * 1024), "5.0 MB")


if __name__ == "__main__":
    unittest.main()
