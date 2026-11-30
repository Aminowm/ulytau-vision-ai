import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cv.models import MANIFEST, asset


class AssetTests(unittest.TestCase):
    def test_pinned_models(self):
        for spec in MANIFEST.values():
            self.assertRegex(spec["revision"], r"^[a-f0-9]{40}$")
            self.assertIn("/resolve/" + spec["revision"] + "/", spec["url"])
            self.assertRegex(spec["sha256"], r"^[a-f0-9]{64}$")

    def test_local_validation(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "vehicle.onnx"
            digest = hashlib.sha256(b"test bytes").hexdigest()
            with patch.dict(MANIFEST["vehicle"], sha256=digest):
                with self.assertRaises(FileNotFoundError):
                    asset(root, "vehicle")
                path.write_bytes(b"test bytes")
                self.assertEqual(asset(root, "vehicle"), path)
                path.write_bytes(b"corrupt")
                with self.assertRaises(ValueError):
                    asset(root, "vehicle")
