"""Recalculate the local HTTP experiment from a complete CSV using only Python."""

import csv
import math
import statistics
import sys
from collections import Counter
from pathlib import Path


def p95(values):
    return sorted(values)[math.ceil(0.95 * len(values)) - 1]


def summarize(rows):
    # Do not silently discard missing, failed or duplicate observations.
    expected = {(r, w, i) for r in range(1, 4) for w in (1, 2, 4) for i in range(1, 9)}
    expected.update((0, 4, i) for i in range(1, 5))
    keys = Counter((int(x["round"]), int(x["workers"]), int(x["sample"])) for x in rows)
    if keys != Counter(expected):
        raise ValueError("Incomplete series or duplicate observations")
    if any(x["status"] != "ok" or x["requests"] != "12" for x in rows):
        raise ValueError("Failed scenario. Inspect the raw file before drawing conclusions")
    for workers in (1, 2, 4):
        samples = [x for x in rows if int(x["workers"]) == workers and int(x["round"]) > 0]
        elapsed = 0
        for cycle in (1, 2, 3):
            batch = {float(x["batch_ms"]) for x in samples if int(x["round"]) == cycle}
            if len(batch) != 1 or not 0 < min(batch) < math.inf:
                raise ValueError("Inconsistent batch duration")
            elapsed += batch.pop()
        flows = [float(x["flow_ms"]) for x in samples]
        if any(not 0 < duration < math.inf for duration in flows):
            raise ValueError("Invalid flow duration")
        row = {"workers": workers, "flows": len(flows), "flows/s": 1000 * len(flows) / elapsed,
               "median_ms": statistics.median(flows), "p95_ms": p95(flows)}
        for step in ("dashboard", "start", "finish", "result", "pdf"):
            row[step + "_median_ms"] = statistics.median(float(x[step]) for x in samples)
        yield row


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python qa/load_report.py path/to/load.csv")
    with Path(sys.argv[1]).open(encoding="utf-8", newline="") as source:
        results = list(summarize(list(csv.DictReader(source))))
    print(*results[0], sep="\t")
    for result in results:
        print(*(round(x, 2) for x in result.values()), sep="\t")
