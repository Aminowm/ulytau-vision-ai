"""Paired FILE-worker benchmark with output equivalence hashes; never a LIVE test.
Uses subprocess pipes (no Manager listening socket). CPU is per-process, 100%=one core.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('clip', type=Path)
    p.add_argument('models', type=Path)
    p.add_argument('--threads', type=int, nargs='+', default=[8, 1])
    p.add_argument('--runs', type=int, default=3)
    p.add_argument('--child', choices=['yellow', 'parking'])
    p.add_argument('--start-at', type=float)
    a = p.parse_args()
    if a.runs < 1 or any(n < 1 for n in a.threads): p.error('positive runs and threads required')
    if a.child:
        import cv2
        from cv.eval.anpr_profile import profile
        cv2.setNumThreads(a.threads[0])
        class Start:
            def wait(self, timeout):
                while time.time() < a.start_at: time.sleep(.01)
        result = profile(a.clip, a.models, 400, module=a.child, barrier=Start())
        print(json.dumps(result))
        return
    results = []
    for repeat in range(a.runs):
        # Alternate ordering to reduce warmup/order bias.
        for threads in (a.threads if repeat % 2 == 0 else list(reversed(a.threads))):
            start = time.time()+8
            commands = [[sys.executable, '-m', 'cv.eval.two_workers', str(a.clip), str(a.models),
                         '--threads', str(threads), '--child', m, '--start-at', str(start)]
                        for m in ('yellow','parking')]
            children = []
            try:
                children = [subprocess.Popen(c, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                            for c in commands]
                workers = []
                for child in children:
                    out, err = child.communicate(timeout=240)
                    if child.returncode: raise RuntimeError('benchmark child failed: '+err[-500:])
                    workers.append(json.loads(out))
                overlap = min(w['end'] for w in workers)-max(w['begin'] for w in workers)
                if overlap <= 0: raise RuntimeError('workers did not overlap')
                results.append(dict(run=repeat, threads=threads, workers=workers, overlap_seconds=overlap))
            finally:
                for child in children:
                    if child.poll() is None:
                        child.terminate()
                        child.wait(timeout=10)
    print(json.dumps(dict(source_kind='file', same_clip_two_workers=True, runs=results), indent=2))

if __name__ == '__main__':
    main()
