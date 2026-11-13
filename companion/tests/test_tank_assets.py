"""Offline matte regressions. Run with the asset-processing dependencies installed."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from companion.tools import rebuild_tank_assets as assets
from companion.tools import clean_tank_preview


class MatteTests(unittest.TestCase):
    def test_preview_cleanup_rejects_a_duplicate_writer(self):
        with tempfile.TemporaryDirectory() as folder:
            dst = Path(folder) / "out.webm"
            lock = dst.with_suffix(".webm.lock")
            lock.write_text("existing worker")
            with patch.object(clean_tank_preview, "_clean") as encode:
                with self.assertRaises(FileExistsError):
                    clean_tank_preview.clean(Path("input.webm"), dst, "ffmpeg")
                encode.assert_not_called()
            self.assertEqual(lock.read_text(), "existing worker")
            lock.unlink()
            with patch.object(clean_tank_preview, "_clean", return_value={"frames": 1}):
                self.assertEqual(clean_tank_preview.clean(Path("input.webm"), dst, "ffmpeg"), {"frames": 1})
            self.assertFalse(lock.exists())

    def test_screen_mixture_has_soft_alpha_and_recovers_foreground_color(self):
        bg = np.array([145, 175, 130], dtype=np.float32)
        fg = np.array([45, 60, 110], dtype=np.float32)
        frame = np.broadcast_to(bg, (40, 50, 3)).copy()
        frame[8:32, 12:38] = fg
        frame[8:32, 11] = fg * .5 + bg * .5
        rgba = assets.key_frame(frame.astype(np.uint8), noise_floor=0)
        self.assertLess(abs(int(rgba[20, 11, 3]) - 128), 4)
        self.assertTrue(np.all(np.abs(rgba[20, 11, :3].astype(int) - fg) < 4))
        np.testing.assert_array_equal(rgba[20, 20], [45, 60, 110, 255])
        np.testing.assert_array_equal(rgba[0, 0], [0, 0, 0, 0])

    def test_white_and_blue_interior_survive_and_low_saturation_green_rim_does_not(self):
        frame = np.full((60, 60, 3), [145, 175, 130], dtype=np.uint8)
        frame[10:50, 10:50] = [40, 55, 95]
        frame[20:40, 20:40] = [245, 242, 240]
        # Pale screen contamination escaped the old saturation cutoff entirely.
        frame[9, 10:50] = [190, 215, 190]
        rgba = assets.key_frame(frame)
        np.testing.assert_array_equal(rgba[30, 30], [245, 242, 240, 255])
        np.testing.assert_array_equal(rgba[15, 30], [40, 55, 95, 255])
        self.assertLess(int(rgba[9, 30, 3]), 128)

    def test_empty_screen_is_fully_transparent(self):
        rgba = assets.key_frame(np.full((20, 20, 3), [145, 175, 130], dtype=np.uint8))
        self.assertFalse(rgba.any())

    def test_pale_green_hair_gap_is_removed_without_erasing_blue_or_white(self):
        rgba = np.full((40, 40, 4), [40, 55, 95, 255], dtype=np.uint8)
        rgba[12:28, 12:28] = [190, 215, 190, 255]
        rgba[2:8, 2:8] = [245, 242, 240, 255]
        cleaned = assets.remove_screen_residue(rgba.copy())
        np.testing.assert_array_equal(cleaned[20, 20], [0, 0, 0, 0])
        np.testing.assert_array_equal(cleaned[4, 4], rgba[4, 4])
        np.testing.assert_array_equal(cleaned[35, 35], rgba[35, 35])

    def test_failed_encode_keeps_previous_asset_and_removes_partial_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, mask, dst = root / "source.mp4", root / "mask.mkv", root / "out.webm"
            source.write_bytes(b"source")
            mask.write_bytes(b"mask")
            dst.write_bytes(b"previous asset")

            def fail(*args):
                args[2].write_bytes(b"partial")
                raise RuntimeError("decode failed")

            with patch.object(assets, "measure", return_value={}), patch.object(assets, "encode", side_effect=fail):
                _, status, ok = assets.build((source, mask, dst, assets.Settings("ffmpeg"), True))
            self.assertFalse(ok, status)
            self.assertEqual(dst.read_bytes(), b"previous asset")
            self.assertFalse(dst.with_suffix(".part.webm").exists())

    def test_parameter_change_rebuilds_instead_of_skipping_old_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, mask, dst = root / "source.mp4", root / "mask.mkv", root / "out.webm"
            source.write_bytes(b"source")
            mask.write_bytes(b"mask")
            settings = assets.Settings("ffmpeg")

            def encoded(*args):
                args[2].write_bytes(b"new asset")
                return 120

            with patch.object(assets, "measure", return_value={}), patch.object(assets, "encode", side_effect=encoded) as encoder:
                job = (source, mask, dst, settings, False)
                self.assertTrue(assets.build(job)[2])
                self.assertIn("SKIP", assets.build(job)[1])
                changed = (source, mask, dst, assets.Settings("ffmpeg", noise_floor=.1), False)
                self.assertTrue(assets.build(changed)[2])
                self.assertEqual(encoder.call_count, 2)


if __name__ == "__main__":
    unittest.main()
