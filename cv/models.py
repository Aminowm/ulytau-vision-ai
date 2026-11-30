"""Pinned public assets. Download is an explicit setup command, never part of inference."""
import argparse
import hashlib
import json
import os
import shutil
import tempfile
import urllib.request
from pathlib import Path

MANIFEST = json.loads((Path(__file__).resolve().parents[1] / "models/manifest.json").read_text())


def asset(directory, key, download=False):
    spec = MANIFEST[key]
    path = Path(directory) / (key + Path(spec["filename"]).suffix)
    if download and not path.exists():
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            try:
                with urllib.request.urlopen(spec["url"], timeout=90) as response:
                    shutil.copyfileobj(response, tmp)
                tmp.flush()
                verify(tmp.name, spec)
                os.replace(tmp.name, path)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
    verify(path, spec)
    return path


def verify(path, spec):
    with open(path, "rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != spec["sha256"]:
            raise ValueError(f"SHA-256 mismatch for {spec['name']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--yunet", action="store_true", help="include the optional plate detector")
    args = parser.parse_args()
    for key, spec in MANIFEST.items():
        if spec.get("optional") and not args.yunet:
            continue
        asset(args.directory, key, args.download)
        print(key, "OK")
