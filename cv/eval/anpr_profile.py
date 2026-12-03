"""Measure one or two independent file workers. Only aggregates leave temporary storage."""
import argparse
import hashlib
import json
import multiprocessing
import platform
import resource
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np
import onnxruntime as ort

from cv.evidence.store import Store
from cv.ingest.video import frames
from cv.plate.kz_format import observed_plate
from cv.worker import CameraWorker


def distribution(values):
    return {"n": len(values), "total_ms": round(sum(values), 1),
            "p50_ms": round(float(np.median(values)), 2) if values else None,
            "p95_ms": round(float(np.percentile(values, 95)), 2) if values else None}


def timed(func, samples):
    def measure(*args):
        start = perf_counter()
        result = func(*args)
        samples.append((perf_counter() - start) * 1000)
        return result
    return measure


def profile(clip, models, interval, mode="baseline", provider="cpu", module="parking", barrier=None, vehicle_provider="cpu"):
    cfg = dict(vehicle_provider=vehicle_provider, camera_id="benchmark", module=module, anpr=mode, plate_provider=provider, source_kind="file", interval_ms=interval,
               settings_version=1, zones=[dict(id="lot", version=1, vertices=[
                   [.30,.54], [.60,.54], [.60,.85], [.30,.85]])])
    with tempfile.TemporaryDirectory() as private:
        store = Store(private)
        with closing(store.db) as db:
            begin = perf_counter()
            worker = CameraWorker(models, cfg, store, store.begin_epoch("benchmark"))
            load_s = perf_counter() - begin
            vehicle, ocr, lines, processing = [], [], [], []
            counts = Counter()
            quality = hashlib.sha256()
            detect = timed(worker.detector, vehicle)
            def detector(image):
                result = detect(image)
                for array in (result.xyxy, result.confidence, result.class_id):
                    quality.update(np.ascontiguousarray(array).tobytes())
                return result
            worker.detector = detector
            worker.ocr.read_line = timed(worker.ocr.read_line, lines)
            read = timed(worker.ocr.read_vehicle, ocr)

            def observe(*args):
                reading = read(*args)
                quality.update(json.dumps([reading.raw, reading.confidence, reading.sharpness],
                                          allow_nan=False).encode())
                counts["nonempty_raw"] += bool(reading.raw)
                counts["format_and_confidence"] += bool(observed_plate(reading, cfg))
                return reading

            worker.ocr.read_vehicle = observe
            if barrier is not None:
                barrier.wait(timeout=90)
            begin = perf_counter()
            usage = resource.getrusage(resource.RUSAGE_SELF)
            cpu_start = usage.ru_utime + usage.ru_stime
            for frame in frames(str(clip), datetime(2024, 1, 3, tzinfo=timezone.utc), interval_ms=interval):
                start = perf_counter()
                with db:
                    worker.process(frame)
                processing.append((perf_counter() - start) * 1000)
            with db:
                worker.finish("stream_gap")
            wall_s = perf_counter() - begin
            usage = resource.getrusage(resource.RUSAGE_SELF)
            cpu_s = usage.ru_utime + usage.ru_stime - cpu_start
            events = hashlib.sha256()
            for body, in db.execute('SELECT body FROM records ORDER BY rowid'):
                events.update(body.encode())
            return {"module": module, "begin": begin, "end": begin + wall_s, "frames": len(processing),
                    "cpu_seconds": round(cpu_s, 3), "cpu_percent_one_core": round(100*cpu_s/wall_s, 1),
                    "opencv_threads": cv2.getNumThreads(), "quality_sha256": quality.hexdigest(),
                    "events_sha256": events.hexdigest(),
                    "process_peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss *
                        (1 if platform.system() == "Darwin" else 1024),
                    "detections": worker.stats["detections"], "tracked_observations": worker.stats["tracked_observations"],
                    "init_s": round(load_s, 3), "wall_s": round(wall_s, 3),
                    "sampled_frames_per_wall_s": round(len(processing) / wall_s, 3),
                    "frame_processing": distribution(processing), "vehicle_inference": distribution(vehicle),
                    "ocr_per_vehicle": distribution(ocr), "read_line": distribution(lines), **counts}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clip", type=Path)
    parser.add_argument("models", type=Path)
    parser.add_argument("--interval-ms", type=int, default=400)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--mode", choices=["baseline", "yunet"], default="baseline")
    parser.add_argument("--provider", choices=["cpu", "coreml"], default="cpu", help="LPD-YuNet only")
    parser.add_argument("--cameras", type=int, choices=[1, 2], default=1)
    parser.add_argument("--vehicle-provider", choices=["cpu", "coreml"], default="cpu")
    args = parser.parse_args()
    if args.runs < 1 or not 0 < args.interval_ms < 2000:
        parser.error("expected runs >= 1 and 0 < interval-ms < 2000")
    with args.clip.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if args.mode == "baseline" and args.provider != "cpu":
        parser.error("provider applies to YuNet only")
    inputs = (args.clip, args.models, args.interval_ms, args.mode, args.provider)
    runs = []
    if args.cameras == 1:
        runs = [[profile(*inputs, vehicle_provider=args.vehicle_provider)] for _ in range(args.runs)]
    else:
        with multiprocessing.Manager() as manager, ProcessPoolExecutor(max_workers=2) as pool:
            for _ in range(args.runs):
                barrier = manager.Barrier(2)
                jobs = [pool.submit(profile, *inputs, module, barrier, args.vehicle_provider) for module in ("parking", "yellow")]
                runs.append([job.result() for job in jobs])
    results = []
    for streams in runs:
        duration = max(s.pop("end") for s in streams) - min(s.pop("begin") for s in streams)
        result = streams[0] if len(streams) == 1 else {"workers": streams}
        result["combined_frames_per_s"] = sum(s["frames"] for s in streams)/duration
        results.append(result)
    print(json.dumps({"clip_sha256": digest, "arch": platform.machine(), "os": platform.platform(),
                      "python": platform.python_version(), "opencv": cv2.__version__, "ort": ort.__version__,
                      "provider": "CoreML+CPU" if "coreml" in (args.provider, args.vehicle_provider) else "CPUExecutionProvider",
                      "vehicle_provider": args.vehicle_provider, "plate_provider": args.provider, "mode": args.mode, "interval_ms": args.interval_ms,
                      "runs": results}))
