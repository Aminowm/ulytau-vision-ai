"""Score an independently annotated set of visits. Emit counts without plate strings."""
import argparse
import json
import re
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path


def edits(reference, prediction):
    """Levenshtein distance, including insertions and deletions."""
    row = list(range(len(prediction) + 1))
    for i, expected in enumerate(reference, 1):
        next_row = [i]
        for j, actual in enumerate(prediction, 1):
            next_row.append(min(next_row[-1] + 1, row[j] + 1, row[j-1] + (actual != expected)))
        row = next_row
    return row[-1]


def ratio(n, d):
    return n / d if d else None


def evaluate(database, references):
    counts = Counter(visits=0, readable=0, matched_readable=0, issued_on_readable=0,
                     exact_on_readable=0, issued_on_unreadable=0,
                     reference_chars=0, edit_distance=0, no_output=0)
    reference_ids, matched = set(), set()
    for ref in references:
        ref_id, visit, expected = ref["reference_id"], ref["visit_id"], ref["plate"]
        if not ref_id or ref_id in reference_ids:
            raise ValueError("missing or duplicate reference ID")
        reference_ids.add(ref_id)
        if expected is not None and not re.fullmatch(r"[0-9A-Z]+", expected):
            raise ValueError("reference plate must be canonical, or null for unreadable")
        predicted = None
        if visit is not None:
            if visit in matched:
                raise ValueError("worker visit matched more than once")
            matched.add(visit)
            row = database.execute("SELECT body FROM records WHERE visit=? ORDER BY rowid DESC LIMIT 1",
                                   (visit,)).fetchone()
            if row is None:
                raise ValueError("unrecognized matched visit ID")
            plate = json.loads(row[0])["plate"]
            if plate["status"] == "read":
                predicted = plate["text"]
        counts["visits"] += 1
        counts["no_output"] += predicted is None
        if expected is None:
            counts["issued_on_unreadable"] += predicted is not None
        else:
            counts["reference_chars"] += len(expected)
            counts["edit_distance"] += edits(expected, predicted or "")
            counts["readable"] += 1
            counts["matched_readable"] += visit is not None
            counts["issued_on_readable"] += predicted is not None
            counts["exact_on_readable"] += predicted == expected
    worker_visits = database.execute("SELECT COUNT(DISTINCT visit) FROM records").fetchone()[0]
    counts["unmatched_worker_visits"] = worker_visits - len(matched)
    return dict(counts)


def metrics(c):
    cer = ratio(c["edit_distance"], c["reference_chars"])
    return {"exact_readable": ratio(c["exact_on_readable"], c["readable"]), "cer": cer,
            "character_accuracy": None if cer is None else 1 - cer,
            "no_output_all": ratio(c["no_output"], c["visits"]),
            "no_output_readable": ratio(c["readable"] - c["issued_on_readable"], c["readable"]),
            "false_read_unreadable": ratio(c["issued_on_unreadable"], c["visits"] - c["readable"]),
            "precision_on_issued_readable": ratio(c["exact_on_readable"], c["issued_on_readable"])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("database", type=Path)
    parser.add_argument("references", type=Path)
    args = parser.parse_args()
    with closing(sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        with args.references.open() as stream:
            counts = evaluate(db, (json.loads(row) for row in stream if row.strip()))
            print(json.dumps({**counts, "metrics": metrics(counts)}))
