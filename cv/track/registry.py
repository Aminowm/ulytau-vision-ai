from dataclasses import dataclass


@dataclass
class Seen:
    tracker: int
    box: tuple
    plate: str | None
    ms: int


def overlap(a, b):
    width = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    common = width * height
    area = (a[2]-a[0])*(a[3]-a[1]) + (b[2]-b[0])*(b[3]-b[1])
    return common / (area-common) if area > common else 0.


class Registry:
    """ByteTrack IDs belong to one camera epoch. Rebind only a unique pair."""
    def __init__(self, grace_ms=1500, iou=.5):
        self.grace_ms, self.iou = grace_ms, iou
        self.active = {}
        self.next_id = 1
        self.previous_ms = None
        self.conflicts = {}

    def match(self, observations, at):
        if self.previous_ms is not None and at <= self.previous_ms:
            raise ValueError("identity timestamps must increase")
        expired = {k for k, v in self.active.items() if at - v.ms > self.grace_ms}
        for k in expired:
            del self.active[k]
            self.conflicts.pop(k, None)
        assignments = {}
        unused = set(self.active)
        by_tracker = {v.tracker: k for k, v in self.active.items()}
        weak_conflicts = set()
        continued_conflicts = set()
        for i, obs in enumerate(observations):
            k = by_tracker.get(obs.tracker)
            # An upstream ID alone is not proof of physical continuity. Require
            # spatial overlap even on consecutive frames, and a unique tracker.
            if (k in unused and self.active[k].ms == self.previous_ms
                    and overlap(obs.box, self.active[k].box) >= .1
                    and sum(o.tracker == obs.tracker for o in observations) == 1
                    and not any(j != i and overlap(o.box, self.active[k].box) >= self.iou
                                for j, o in enumerate(observations))
                    and not any(other != k and overlap(obs.box, old.box) >= self.iou
                                for other, old in self.active.items())):
                if not self.compatible(obs, self.active[k]):
                    plate, count = self.conflicts.get(k, (None, 0))
                    count = count + 1 if plate == obs.plate else 1
                    self.conflicts[k] = obs.plate, count
                    continued_conflicts.add(k)
                    if count >= 2:
                        continue
                    weak_conflicts.add(i)
                else:
                    self.conflicts.pop(k, None)
                assignments[i] = k
                unused.remove(k)
        options = {
            i: [k for k in unused if self.compatible(obs, self.active[k])
                and overlap(obs.box, self.active[k].box) >= self.iou]
            for i, obs in enumerate(observations) if i not in assignments
        }
        for i, matches in options.items():
            if len(matches) == 1 and sum(matches[0] in candidates for candidates in options.values()) == 1:
                assignments[i] = matches[0]
        for i, obs in enumerate(observations):
            if i not in assignments:
                assignments[i] = self.next_id
                self.next_id += 1
            k = assignments[i]
            old = self.active.get(k)
            # Preserve identity hints internally; never rewrite the observation
            # with an inherited plate or a one-frame contradictory OCR guess.
            plate = old.plate if old and (not obs.plate or i in weak_conflicts) else obs.plate
            self.active[k] = Seen(obs.tracker, obs.box, plate, obs.ms)
        self.previous_ms = at
        # Only consecutive conflicts count. A gap/rebind must not reuse an old
        # single-frame hypothesis as the first vote of a later split.
        self.conflicts = {k: v for k, v in self.conflicts.items() if k in continued_conflicts}
        return [assignments[i] for i in range(len(observations))], expired

    @staticmethod
    def compatible(a, b):
        return not a.plate or not b.plate or a.plate == b.plate
