"""Import a local recording into a new private evaluation directory."""
import argparse
import hashlib
import json
import os
from pathlib import Path

import av
import cv2

from cv.evidence.store import atomic_bytes

FORMATS = {".mp4": "mov", ".mov": "mov", ".mkv": "matroska", ".webm": "matroska", ".avi": "avi"}


def import_video(source, directory):
    suffix = source.suffix.lower()
    if suffix not in FORMATS or not source.is_file():
        raise ValueError("expected a local MP4, MOV, MKV, WebM or AVI recording")
    # The caller supplies a fresh destination. Never modify a pre-existing dataset.
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    clip = directory / ("clip" + suffix)
    digest = hashlib.sha256()
    try:
        with source.open("rb") as src, os.fdopen(os.open(clip, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as dst:
            while chunk := src.read(1024*1024):
                digest.update(chunk)
                dst.write(chunk)
        with av.open(str(clip), format=FORMATS[suffix], options={"protocol_whitelist": "file"}) as container:
            if not container.streams.video:
                raise ValueError("no video stream")
            first = next(container.decode(video=0), None)
            if first is None or first.pts is None:
                raise ValueError("no timestamped video frame")
            ok, jpeg = cv2.imencode(".jpg", first.to_ndarray(format="bgr24"))
            if not ok:
                raise ValueError("cannot create reference frame")
            meta = dict(clip=clip.name, sha256=digest.hexdigest(), width=first.width, height=first.height)
        atomic_bytes(directory / "first.jpg", jpeg.tobytes())
        atomic_bytes(directory / "import.json", json.dumps(meta, indent=2).encode())
    except BaseException:
        for file in (clip, directory / "first.jpg", directory / "import.json"):
            file.unlink(missing_ok=True)
        directory.rmdir()
        raise
    return meta


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    import_video(args.source, args.directory)
    print("Локальная копия, первый кадр и import.json готовы.")
