"""Feature-by-feature results of real pipeline runs (Quizora, Library, ...), for the report.

evaluation/compare.py scores whole apps with the independent acceptance tests. Apps built
feature by feature are run from the Streamlit UI instead, which saves one final_result.json
per run (generated_projects/<id>/final_result.json, or the "final_result.json" download).
This module reads those files and writes:

- evaluation/feature_results.csv: one line per run x feature (feature tests, regression
  tests, seconds, tests deferred to the final check), plus the run's status, revision
  count and stop reason;
- evaluation/charts/feature_summary.md: the same as tables, one per run, ready to paste.

A feature that the Manager planned but the run never reached is listed as "not run".
Only numbers in the files are used; nothing is estimated.

    python -m evaluation.feature_runs Quizora-3=path/to/final_result.json Library-1=other.json
    python -m evaluation.feature_runs --append Quizora-4=path.json   # keep earlier runs in the CSV

A label is optional (path alone: the parent folder's name is used). The same label given
again replaces that run's lines.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Optional

EVAL_DIR = Path(__file__).resolve().parent
FEATURE_RESULTS_PATH = EVAL_DIR / "feature_results.csv"
FEATURE_SUMMARY_PATH = EVAL_DIR / "charts" / "feature_summary.md"
COLUMNS = ["run", "status", "revisions", "feature_id", "feature_title", "feature_passed", "feature_total",
           "regression_passed", "regression_total", "seconds", "deferred", "stop_reason"]


class FeatureRunError(Exception):
    """Raised when a final_result file cannot be read."""


def load_final_result(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FeatureRunError(f"Cannot read {str(path)!r}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("reports"), dict):
        raise FeatureRunError(f"{str(path)!r} is not a final_result (no 'reports' object).")
    return data


def stop_reason(final: dict) -> str:
    """Why the run ended, as the run itself said it: the 'Project stopped' log line or the
    last revision decision. Empty for a successful run."""
    if final.get("status") == "success":
        return ""
    for message in reversed(final.get("logs") or []):
        if isinstance(message, str) and message.startswith("Project ") and "finished" not in message:
            return message
    decision = final["reports"].get("revision_decision")
    if isinstance(decision, dict) and isinstance(decision.get("reason"), str):
        return decision["reason"]
    return ""


def _count(metrics: dict, key: str) -> tuple:
    counts = metrics.get(key)
    if isinstance(counts, dict):
        return counts.get("passed"), counts.get("total")
    return None, None  # no runner report for this feature


def _deferred(metrics: dict) -> str:
    """Ids of the tests this feature could not fix and left for the final check (orchestrator
    ``deferred_tests``), space-separated; empty when there are none."""
    tests = metrics.get("deferred_tests")
    if not isinstance(tests, list):
        return ""
    return " ".join(t["test_id"] for t in tests if isinstance(t, dict) and isinstance(t.get("test_id"), str))


def feature_rows(final: dict, run: str) -> list:
    """One row per planned feature, in the Manager's order. Features with metrics but not in the
    plan (should not happen) come after them; an app without features gives one 'ALL' row."""
    reports = final["reports"]
    metrics = [m for m in reports.get("feature_metrics") or [] if isinstance(m, dict)]
    by_id = {m.get("feature_id"): m for m in metrics}
    requirements = reports.get("requirements") if isinstance(reports.get("requirements"), dict) else {}
    planned = [f for f in requirements.get("features") or [] if isinstance(f, dict) and f.get("id")]
    common = {"run": run, "status": final.get("status", ""), "revisions": final.get("revisions", ""),
              "stop_reason": stop_reason(final)}

    rows = []
    for feature in planned + [{"id": m.get("feature_id"), "title": m.get("feature_title")}
                              for m in metrics if m.get("feature_id") not in {f["id"] for f in planned}]:
        m = by_id.get(feature["id"])
        if m is None:
            rows.append({**common, "feature_id": feature["id"], "feature_title": feature.get("title", ""),
                         "feature_passed": "", "feature_total": "", "regression_passed": "",
                         "regression_total": "", "seconds": "not run", "deferred": ""})
            continue
        fp, ft = _count(m, "feature_tests")
        rp, rt = _count(m, "regression_tests")
        seconds = m.get("elapsed_seconds")
        rows.append({**common, "feature_id": feature["id"], "feature_title": feature.get("title") or "",
                     "feature_passed": fp, "feature_total": ft, "regression_passed": rp, "regression_total": rt,
                     "seconds": round(seconds, 1) if isinstance(seconds, (int, float)) else "",
                     "deferred": _deferred(m)})
    if not rows:  # built in one step: the final test report is the whole result
        report = reports.get("test_report") if isinstance(reports.get("test_report"), dict) else {}
        cases = [c for c in report.get("cases") or [] if isinstance(c, dict)]
        rows.append({**common, "feature_id": "ALL", "feature_title": "(no features)",
                     "feature_passed": sum(c.get("status") == "passed" for c in cases) if cases else "",
                     "feature_total": len(cases) if cases else "", "regression_passed": "",
                     "regression_total": "", "seconds": "", "deferred": ""})
    return rows


def _label_and_path(arg: str) -> tuple:
    label, sep, path = arg.partition("=")
    if not sep:
        path = arg
        label = Path(arg).resolve().parent.name
    return label, Path(path)


def read_rows(path: Path) -> list:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_rows(rows: list, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def _ratio(passed, total) -> str:
    if passed in ("", None) or total in ("", None):
        return "-"
    return f"{passed}/{total}"


def _seconds_text(value) -> str:
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return str(value) if value else "-"
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes} min {rest} s" if minutes else f"{rest} s"


def summary_markdown(rows: list) -> str:
    """One table per run, in the order the runs first appear."""
    runs = list(dict.fromkeys(r["run"] for r in rows))
    parts = ["# Feature-by-feature results", ""]
    for run in runs:
        own = [r for r in rows if r["run"] == run]
        first = own[0]
        total = sum(float(r["seconds"]) for r in own
                    if str(r["seconds"]).replace(".", "", 1).isdigit())
        parts += [f"## {run}", "",
                  f"Status: {first['status']} · Revisions: {first['revisions']} · "
                  f"Total feature time: {_seconds_text(total)}"
                  + (f" · Stop reason: {first['stop_reason']}" if first["stop_reason"] else ""), "",
                  "| Feature | Feature tests | Regression tests | Time | Deferred |", "|---|---|---|---|---|"]
        for r in own:
            title = f"{r['feature_id']} – {r['feature_title']}" if r["feature_title"] else r["feature_id"]
            not_run = r["seconds"] == "not run"
            parts.append(f"| {title} | {'not run' if not_run else _ratio(r['feature_passed'], r['feature_total'])} "
                         f"| {'-' if not_run else _ratio(r['regression_passed'], r['regression_total'])} "
                         f"| {'-' if not_run else _seconds_text(r['seconds'])} | {r.get('deferred') or '-'} |")
        parts.append("")
    return "\n".join(parts)


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("runs", nargs="+", help="LABEL=path/to/final_result.json (or just the path)")
    parser.add_argument("--append", action="store_true", help="keep the runs already in the CSV")
    parser.add_argument("--csv", type=Path, default=FEATURE_RESULTS_PATH)
    parser.add_argument("--summary", type=Path, default=FEATURE_SUMMARY_PATH)
    args = parser.parse_args(argv)

    new_rows = []
    try:
        for arg in args.runs:
            label, path = _label_and_path(arg)
            new_rows += feature_rows(load_final_result(path), label)
    except FeatureRunError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    labels = {r["run"] for r in new_rows}
    kept = [r for r in read_rows(args.csv) if r["run"] not in labels] if args.append else []
    rows = kept + [{k: ("" if v is None else v) for k, v in r.items()} for r in new_rows]
    write_rows(rows, args.csv)
    args.summary.parent.mkdir(parents=True, exist_ok=True)
    text = summary_markdown(rows)
    args.summary.write_text(text, encoding="utf-8")
    print(text)
    print(f"Wrote {args.csv} and {args.summary}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
