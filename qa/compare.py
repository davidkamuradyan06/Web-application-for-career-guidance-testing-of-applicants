"""Paired smoke test on the same registration flow with a mocked SMS timeout."""

import csv
import os
import statistics
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = {
    "client": "accounts/test_regressions.py::DeliveryTests::test_timeout_keeps_verification_possible",
    "edge": "assessments/browser_checks.py::BrowserChecks::test_timeout_on_mobile",
}


def run_case(method):
    # Keep raw pytest metadata (host name, capture and absolute paths) out of the CSV.
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "case.xml"
        command = [
            sys.executable, "-m", "pytest", "-q", "--no-cov",
            "-o", "junit_duration_report=call", f"--junitxml={report}", CASES[method],
        ]
        start = time.perf_counter()
        subprocess.run(command, cwd=ROOT, env={**os.environ, "PYTEST_ADDOPTS": ""}, check=True)
        elapsed = time.perf_counter() - start
        tests = ET.parse(report).findall(".//testcase")
        if len(tests) != 1 or tests[0].find("skipped") is not None:
            raise RuntimeError(f"Expected one completed test for {method}")
        return elapsed, float(tests[0].attrib["time"])


def main():
    directory = ROOT / "artifacts" / "qa"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"comparison-{datetime.now():%Y%m%d-%H%M%S}.csv"
    methods = list(CASES)
    times = {key: [] for key in methods}
    print(path, flush=True)
    with path.open("x", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["round", "order", "method", "status", "wall_s", "call_s"])
        # Round 0 warms both paths. Four measured pairs balance the starting order.
        for number in range(5):
            order = methods if number == 0 or number % 2 else methods[::-1]
            for position, method in enumerate(order, 1):
                try:
                    wall, call = run_case(method)
                except (subprocess.CalledProcessError, RuntimeError):
                    writer.writerow([number, position, method, "failed", "", ""])
                    raise
                writer.writerow([number, position, method, "passed", f"{wall:.6f}", f"{call:.3f}"])
                output.flush()
                if number:
                    times[method].append(wall)
    for method, values in times.items():
        print(f"{method}: median {statistics.median(values):.3f} s (full command)")


if __name__ == "__main__":
    main()
