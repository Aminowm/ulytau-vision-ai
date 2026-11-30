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

    def match(self, observations, at):
        expired = {k for k, v in self.active.items() if at - v.ms > self.grace_ms}
        for k in expired:
            del self.active[k]
        assignments = {}
        unused = set(self.active)
        by_tracker = {v.tracker: k for k, v in self.active.items()}
        for i, obs in enumerate(observations):
            k = by_tracker.get(obs.tracker)
            if k is not None and self.active[k].ms == self.previous_ms and self.compatible(obs, self.active[k]):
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
            if old and not obs.plate:
                obs.plate = old.plate
            self.active[k] = obs
        self.previous_ms = at
        return [assignments[i] for i in range(len(observations))], expired

    @staticmethod
    def compatible(a, b):
        return not a.plate or not b.plate or a.plate == b.plate
