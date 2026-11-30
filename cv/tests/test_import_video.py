import os
import tempfile
import unittest
from pathlib import Path

import cv2

from cv.eval.import_video import import_video


class ImportTests(unittest.TestCase):
    def test_failed_import_leaves_existing_data_intact(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dest = Path(tmp)/"bad.mp4", Path(tmp)/"set"
            src.write_bytes(b"invalid recording")
            with self.assertRaises(ValueError):
                import_video(src, dest)
            self.assertFalse(dest.exists())
            dest.mkdir()
            with self.assertRaises(FileExistsError):
                import_video(src, dest)
            self.assertEqual(src.read_bytes(), b"invalid recording")

    @unittest.skipUnless(os.getenv("ULYTAU_TEST_CLIP"), "requires local control recording")
    def test_import_private_original_and_first_frame(self):
        src = Path(os.environ["ULYTAU_TEST_CLIP"])
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)/"set"
            meta = import_video(src, dest)
            self.assertEqual((dest/meta["clip"]).read_bytes(), src.read_bytes())
            self.assertEqual((dest/meta["clip"]).stat().st_mode & 0o777, 0o600)
            self.assertEqual(cv2.imread(str(dest/"first.jpg")).shape[:2], (meta["height"], meta["width"]))
