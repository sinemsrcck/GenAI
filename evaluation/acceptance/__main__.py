"""Run the acceptance tests of one task against an app folder.

    python -m evaluation.acceptance todo path/to/app
    python -m evaluation.acceptance --reference        # check every reference app
"""

import argparse
import sys

from evaluation.acceptance import REFERENCE_DIR, list_tasks, load_app, run_acceptance


def _print(result) -> None:
    print(f"{result['task_id']}: {result['passed_cases']}/{result['total_cases']} cases, "
          f"{result['criteria_met']}/{result['total_criteria']} criteria")
    if result["error"]:
        print(f"  error: {result['error']}")
    for case in (result["test_report"] or {}).get("cases", []):
        if case["status"] != "passed":
            print(f"  FAILED {case['id']} ({case['description']}): {case['message']}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("task", nargs="?", choices=list_tasks())
    parser.add_argument("app_dir", nargs="?")
    parser.add_argument("--reference", action="store_true", help="run every task on its reference app")
    args = parser.parse_args(argv)

    if args.reference:
        results = [run_acceptance(t, load_app(REFERENCE_DIR / t)) for t in list_tasks()]
    elif args.task and args.app_dir:
        results = [run_acceptance(args.task, load_app(args.app_dir))]
    else:
        parser.error("give TASK and APP_DIR, or --reference")
    for result in results:
        _print(result)
    return 0 if all(r["passed"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
