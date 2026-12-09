#!/usr/bin/env python3
"""
Master E2E Test Runner for Gurmeet Kaur London Job Directory.
Executes Tiers 1-4 opaque-box verification test suite.

Usage:
  python3 tests/run_tests.py [options]

Options:
  --tier <1|2|3|4>        Run only tests in the specified tier
  --skip-network          Skip external live HTTP checks (faster offline execution)
  --regular-chrome        Retry inconclusive links in a visible Chrome window
  --json-report <path>    Output structured test execution results to JSON file
  -v, --verbose           Detailed output per test
  -h, --help              Show this help message
"""

import argparse
import datetime
import json
import os
import sys
import time
import unittest
from collections import Counter

# Ensure project root is on sys.path
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from tests.test_tier1_features import TestTier1Features
from tests.test_tier2_boundaries import TestTier2Boundaries
from tests.test_tier3_cross_features import TestTier3CrossFeatures
from tests.test_tier4_scenarios import TestTier4Scenarios

TIER_MAP = {
    1: ("Tier 1 — Feature Coverage & Core Data Contract", TestTier1Features),
    2: ("Tier 2 — Boundary & Corner Cases", TestTier2Boundaries),
    3: ("Tier 3 — Cross-Feature Combinations & State Consistency", TestTier3CrossFeatures),
    4: ("Tier 4 — Real-World Scenarios & Deployment", TestTier4Scenarios),
}


class DetailedTestResult(unittest.TestResult):
    def __init__(self, stream=None, descriptions=None, verbosity=1):
        super().__init__(stream, descriptions, verbosity)
        self.verbosity = verbosity
        self.test_records = []

    def startTest(self, test):
        super().startTest(test)
        self._start_time = time.time()
        if self.verbosity > 1:
            desc = test.shortDescription() or test.id().split(".")[-1]
            sys.stdout.write(f"  • {desc} ... ")
            sys.stdout.flush()

    def addSuccess(self, test):
        super().addSuccess(test)
        self._record(test, "PASS")

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._record(test, "FAIL", str(err[1]))

    def addError(self, test, err):
        super().addError(test, err)
        self._record(test, "ERROR", str(err[1]))

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        audit = getattr(test, "vacancy_link_audit", None)
        status = "INCONCLUSIVE" if audit and audit["summary"]["unverified"] else "SKIP"
        self._record(test, status, reason)

    def _record(self, test, status, message=None):
        now = time.time()
        duration = now - getattr(self, "_start_time", now)
        record = {
            "id": test.id(),
            "name": test.shortDescription() or test.id().split(".")[-1],
            "status": status,
            "duration": round(duration, 3),
            "message": message,
        }
        audit = getattr(test, "vacancy_link_audit", None)
        if audit is not None:
            record["vacancy_link_audit"] = audit
        self.test_records.append(record)
        if self.verbosity > 1:
            color = {"PASS": 92, "FAIL": 91, "ERROR": 91, "SKIP": 93, "INCONCLUSIVE": 93}[status]
            detail = message if status == "SKIP" else f"{duration:.2f}s"
            sys.stdout.write(f"\033[{color}m{status}\033[0m ({detail})\n")


def print_vacancy_audit(audit):
    counts = audit["summary"]
    print("\n VACANCY LINK AUDIT")
    print(
        f"  {counts['http_open']} verified over HTTP, "
        f"{counts['browser_open']} verified in the browser, "
        f"{counts['manual_open']} verified from dated Chrome evidence, "
        f"{counts['broken']} broken, {counts['unverified']} unverified"
    )
    if 'regular_chrome' in audit:
        regular = audit['regular_chrome']
        print(
            f"  Regular Chrome retried {regular['attempted']} links, with "
            f"{regular['browser_open']} verified, {regular['broken']} broken, "
            f"{regular['unverified']} unverified"
        )
    if 'manual_chrome_error' in audit:
        print(f"  {audit['manual_chrome_error']}")
    for link in audit["links"]:
        if link["outcome"] in {"broken", "unverified"}:
            print(f"  {link['outcome'].upper()} [{link['id']}] {link['url']}")
            print(f"    {link['detail']}")
            if 'manual_chrome' in link:
                print(f"    Dated Chrome evidence: {link['manual_chrome']['detail']}")


def run_tier(tier_num: int, tier_name: str, test_class, verbosity: int = 1) -> DetailedTestResult:
    print(f"\n\033[1m[{tier_name}]\033[0m")
    suite = unittest.TestLoader().loadTestsFromTestCase(test_class)
    result = DetailedTestResult(verbosity=verbosity)
    suite.run(result)
    return result


def main():
    parser = argparse.ArgumentParser(description="Gurmeet London E2E Test Suite Runner")
    parser.add_argument("--tier", type=int, choices=[1, 2, 3, 4], help="Run only specified tier (1-4)")
    parser.add_argument("--skip-network", action="store_true", help="Skip live HTTP network checks")
    parser.add_argument("--regular-chrome", action="store_true", help="Retry inconclusive vacancy links in a visible Chrome window")
    parser.add_argument("--json-report", type=str, help="Path to write JSON test report")
    parser.add_argument("-v", "--verbose", action="store_true", default=True, help="Verbose test output")
    args = parser.parse_args()

    if args.skip_network:
        os.environ["SKIP_NETWORK"] = "1"
    TestTier1Features.regular_chrome = args.regular_chrome

    tiers_to_run = [args.tier] if args.tier else [1, 2, 3, 4]

    print("=" * 72)
    print(" GURMEET KAUR LONDON OPPORTUNITIES DIRECTORY — E2E TEST SUITE")
    print(f" Timestamp: {datetime.datetime.utcnow().isoformat()}Z")
    print(f" Directory: {PROJECT_ROOT}")
    print(f" Tiers:     {tiers_to_run}")
    print(f" Network:   {'Disabled (--skip-network)' if args.skip_network else 'Enabled'}")
    print("=" * 72)

    overall_start = time.time()
    tier_results = {}
    all_failures = []

    for t_num in tiers_to_run:
        name, cls = TIER_MAP[t_num]
        res = run_tier(t_num, name, cls, verbosity=2 if args.verbose else 1)
        tier_results[t_num] = res

        for test, msg in res.failures:
            if not getattr(test, "vacancy_link_audit", None):
                all_failures.append((f"Tier {t_num}", test, "FAIL", msg))
        for test, msg in res.errors:
            all_failures.append((f"Tier {t_num}", test, "ERROR", msg))

    total_time = time.time() - overall_start
    tier_counts = {
        tier: Counter(record["status"] for record in result.test_records)
        for tier, result in tier_results.items()
    }
    totals = sum(tier_counts.values(), Counter())
    if totals["FAIL"] or totals["ERROR"]:
        status, exit_code = "FAIL", 1
    elif totals["INCONCLUSIVE"]:
        status, exit_code = "INCONCLUSIVE", 2
    else:
        status, exit_code = "PASS", 0

    # Summary table
    print("\n" + "=" * 72)
    print(" SUITE EXECUTION SUMMARY")
    print("=" * 72)
    print(f"{'Tier':<10} {'Tests':<8} {'Passed':<8} {'Failed':<8} {'Errors':<8} {'Skipped':<8} {'Inconclusive':<12}")
    print("-" * 72)

    for t_num in tiers_to_run:
        r = tier_results[t_num]
        counts = tier_counts[t_num]
        print(
            f"Tier {t_num:<5} {r.testsRun:<8} {counts['PASS']:<8} {counts['FAIL']:<8} "
            f"{counts['ERROR']:<8} {counts['SKIP']:<8} {counts['INCONCLUSIVE']:<12}"
        )

    print("-" * 72)
    total_tests = sum(result.testsRun for result in tier_results.values())
    print(
        f"TOTAL      {total_tests:<8} {totals['PASS']:<8} {totals['FAIL']:<8} "
        f"{totals['ERROR']:<8} {totals['SKIP']:<8} {totals['INCONCLUSIVE']:<12}"
    )
    print(f"Duration:  {total_time:.2f}s")

    for result in tier_results.values():
        for record in result.test_records:
            if "vacancy_link_audit" in record:
                print_vacancy_audit(record["vacancy_link_audit"])

    # Detailed Failure Diagnostics
    if all_failures:
        print("\n" + "!" * 72)
        print(f" DETAILED FAILURE DIAGNOSTICS ({len(all_failures)} failure(s) detected)")
        print("!" * 72)
        for idx, (tier_label, test, outcome, msg) in enumerate(all_failures, 1):
            test_id = test.id() if hasattr(test, "id") else str(test)
            desc = test.shortDescription() if hasattr(test, "shortDescription") else ""
            print(f"\n[{idx}] {tier_label} :: {test_id}")
            if desc:
                print(f"    Description: {desc}")
            print(f"    Status: {outcome}")
            print("    Diagnostic Details:")
            for line in msg.strip().split("\n"):
                print(f"      {line}")
        print("\n" + "!" * 72)

    # Optional JSON report output
    if args.json_report:
        report_data = {
            "timestamp": datetime.datetime.utcnow().isoformat() + "Z",
            "duration_seconds": round(total_time, 3),
            "summary": {
                "total": total_tests,
                "passed": totals["PASS"],
                "failed": totals["FAIL"],
                "errors": totals["ERROR"],
                "skipped": totals["SKIP"],
                "inconclusive": totals["INCONCLUSIVE"],
                "status": status,
            },
            "tiers": {},
        }
        for t_num in tiers_to_run:
            r = tier_results[t_num]
            counts = tier_counts[t_num]
            report_data["tiers"][f"tier_{t_num}"] = {
                "tests_run": r.testsRun,
                "passed": counts["PASS"],
                "failed": counts["FAIL"],
                "errors": counts["ERROR"],
                "skipped": counts["SKIP"],
                "inconclusive": counts["INCONCLUSIVE"],
                "records": r.test_records,
            }
        try:
            with open(args.json_report, "w", encoding="utf-8") as f:
                json.dump(report_data, f, indent=2)
            print(f"\nJSON report written to: {args.json_report}")
        except Exception as e:
            print(f"\nFailed to write JSON report: {e}")

    # Final verdict
    if status == "PASS":
        print("\n\033[92m✔ ALL TESTS PASSED SUCCESSFULLY (Exit code 0)\033[0m\n")
    elif status == "INCONCLUSIVE":
        print("\n\033[93m! SUITE INCONCLUSIVE because some vacancy links could not be verified (Exit code 2)\033[0m\n")
    else:
        print(f"\n\033[91m✘ SUITE FAILED with {totals['FAIL']} failure(s) and {totals['ERROR']} error(s) (Exit code 1)\033[0m\n")
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
