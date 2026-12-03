import re
import unicodedata
from collections import Counter, deque
from math import isfinite

import cv2
import numpy as np

LOOKALIKES = str.maketrans("АВЕКМНОРСТУХІ", "ABEKMHOPCTYXI")
DIGITS = str.maketrans("OIBSZ", "01852")
LETTERS = str.maketrans("01852", "OIBSZ")


def normalize(raw):
    text = unicodedata.normalize("NFKC", raw).upper().translate(LOOKALIKES)
    text = re.sub(r"[\s-]", "", text)
    if len(text) not in (7, 8):
        return None
    number = text[:3].translate(DIGITS)
    series = text[3:-2].translate(LETTERS)
    region = text[-2:].translate(DIGITS)
    if not (re.fullmatch("[0-9]{3}", number) and number != "000"
            and re.fullmatch("[A-Z]{2,3}", series) and re.fullmatch("[0-9]{2}", region)
            and 1 <= int(region) <= 20):
        return None
    return number + series + region


class Votes:
    def __init__(self, window=12, minimum=2, share=.7):
        self.history = deque(maxlen=window)
        self.minimum, self.share = minimum, share
        self.reconfirm = False
        self.candidate = None
        self.streak = 0

    def add(self, raw, confidence, sharpness):
        weight = confidence * sharpness
        self.history.append((normalize(raw), weight if isfinite(weight) and weight > 0 else 0))

    def observe(self, reading, ms=None, tracker=None):
        previous = self.result()
        self.add(reading.raw, reading.confidence if reading.confidence >= .65 else 0.,
                 reading.sharpness)
        plate = self.result()
        current, weight = self.history[-1]
        if previous and current and weight > 0 and current != previous:
            # Historical votes must not hide fresh contradictory evidence.
            self.reconfirm = True
        if self.reconfirm:
            if current and weight > 0:
                self.streak = self.streak + 1 if current == self.candidate else 1
                self.candidate = current
            else:
                self.streak = 0
                self.candidate = None
            if self.streak < self.minimum or current != plate:
                return None, 0
            self.reconfirm = False
            self.candidate, self.streak = None, 0
        support = sum(1 for p, weight in self.history if p and p == plate and weight > 0)
        return plate, support

    def result(self):
        scores, counts = Counter(), Counter()
        for plate, weight in self.history:
            if plate and weight:
                scores[plate] += weight
                counts[plate] += 1
        if scores:
            best, score = scores.most_common(1)[0]
            if counts[best] >= self.minimum and score > sum(scores.values()) * self.share:
                return best
        return None


def strict_plate(reading):
    """Accept observed ASCII symbols only. Never repair a digit, letter or region."""
    text = re.sub(r"[ -]", "", reading.raw).upper()
    if (reading.confidence >= .85 and reading.min_confidence >= .65 and reading.sharpness >= 2
            and reading.raw.isascii() and re.fullmatch(r"(?!000)[0-9]{3}[A-Z]{2,3}(?:0[1-9]|1[0-9]|20)", text)):
        return text
    return None


class IndependentVotes:
    """Require three spaced, distinct crops with one consistent reading in the recent window."""
    def __init__(self):
        self.history = deque()
        self.tracker = None

    def observe(self, reading, ms, tracker=None):
        if tracker != self.tracker or reading.reject_reason in ("ambiguous_owner", "multiple_plates"):
            self.history.clear()
            self.tracker = tracker
        while self.history and ms - self.history[0][0] > 2000:
            self.history.popleft()
        plate = strict_plate(reading)
        if plate and reading.crop is not None:
            gray = cv2.cvtColor(reading.crop, cv2.COLOR_BGR2GRAY)
            fingerprint = cv2.resize(gray, (24, 8), interpolation=cv2.INTER_AREA).astype(np.int16)
            duplicate = any(old == plate and np.abs(key - fingerprint).mean() <= 2
                            for _, old, key in self.history)
            # Always retain contradictory evidence, even on adjacent frames.
            if not duplicate and (not self.history or plate != self.history[-1][1]
                                  or ms - self.history[-1][0] >= 250):
                self.history.append((ms, plate, fingerprint))
        values = {value for _, value, _ in self.history}
        if len(values) == 1 and len(self.history) >= 3:
            return self.history[-1][1], len(self.history)
        return None, 0


def voting(config):
    return IndependentVotes() if config.get("anpr") == "yunet" else Votes()


def observed_plate(reading, config, baseline_minimum=.65):
    if config.get("anpr") == "yunet":
        return strict_plate(reading)
    return normalize(reading.raw) if reading.confidence >= baseline_minimum else None
