"""CLI entrypoint (`radar-audit`) to audit any local repository for LLM deprecation & cost risks."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from radar_agent.gateway.service import RadarGatewayEngine


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Audit a code repository for deprecated LLM models, breaking AI SDKs, and cost savings."
    )
    parser.add_argument("repo_path", nargs="?", default=".", help="Path to repository directory (default: .)")
    parser.add_argument(
        "--db",
        default=os.getenv("RADAR_LOCAL_DB") or "data/radar_local.db",
        help="SQLite database path for Radar catalog & events",
    )
    parser.add_argument("--in-mtok", type=float, default=200.0, help="Monthly input M tokens (default: 200)")
    parser.add_argument("--out-mtok", type=float, default=50.0, help="Monthly output M tokens (default: 50)")
    parser.add_argument("--cache-hit", type=float, default=0.3, help="Prompt cache hit ratio 0..0.95 (default: 0.3)")
    parser.add_argument("--exclude-tests", action="store_true", help="Exclude test/fixture directories")
    parser.add_argument("--json", dest="as_json", action="store_true", help="Print full structured JSON output")
    parser.add_argument("--markdown-out", default="", help="Optional path to save the Markdown report")
    parser.add_argument("--json-out", default="", help="Optional path to save the JSON report")
    parser.add_argument(
        "--write-step-summary",
        action="store_true",
        help="Append Markdown report to GITHUB_STEP_SUMMARY if set",
    )
    parser.add_argument(
        "--github-output",
        default="",
        help="Optional path to GitHub Actions GITHUB_OUTPUT file to export summary metrics",
    )
    parser.add_argument(
        "--fail-on-critical",
        action="store_true",
        help="Exit with code 2 if any CRITICAL deprecated model is found in non-test code (for CI gates)",
    )
    args = parser.parse_args(argv)

    engine = RadarGatewayEngine(
        db_path=Path(args.db),
        bootstrap=True,
        enable_scheduler_thread=False,
        demo_mode=False,
    )
    try:
        report = engine.audit_repo(
            args.repo_path,
            in_mtok=args.in_mtok,
            out_mtok=args.out_mtok,
            cache_hit_ratio=args.cache_hit,
            include_tests=not args.exclude_tests,
        )
    finally:
        engine.store.close()

    json_payload = {k: v for k, v in report.items() if k != "markdown_report"}

    if args.markdown_out:
        md_path = Path(args.markdown_out)
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.write_text(report["markdown_report"], encoding="utf-8")

    if args.json_out:
        js_path = Path(args.json_out)
        js_path.parent.mkdir(parents=True, exist_ok=True)
        js_path.write_text(json.dumps(json_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.write_step_summary and os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as fh:
            fh.write(report["markdown_report"] + "\n")

    gh_out = args.github_output or os.getenv("GITHUB_OUTPUT") or ""
    if gh_out:
        summary = report["summary"]
        with Path(gh_out).open("a", encoding="utf-8") as fh:
            fh.write(f"overall_risk={report['overall_risk']}\n")
            fh.write(f"critical_count={summary['critical_count']}\n")
            fh.write(f"prod_critical_count={summary['prod_critical_count']}\n")
            fh.write(f"max_monthly_savings_usd={summary['max_monthly_savings_usd']}\n")
            if args.markdown_out:
                fh.write(f"report_path={args.markdown_out}\n")

    if args.as_json:
        print(json.dumps(json_payload, ensure_ascii=False, indent=2))
    else:
        print(report["markdown_report"])

    if args.fail_on_critical and report["summary"]["prod_critical_count"] > 0:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
