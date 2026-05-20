#!/usr/bin/env python
"""
Standalone Layer 2 runner — Playwright browser execution only.
No LLM / Azure OpenAI required.

Reads your V2 test cases (JSON), executes them against the live app,
saves screenshots + execution report JSON.

Usage:
  # Real browser against live V2 app:
  python run_layer2_only.py --v2-tests examples/v2_tests_sample.json --app-url https://your-v2-app.com

  # Mock mode (no browser, no app needed — just validate the tooling):
  python run_layer2_only.py --v2-tests examples/v2_tests_sample.json --app-url http://localhost --mock-mode

  # With credentials:
  python run_layer2_only.py --v2-tests v2_tests.json --app-url https://app.example.com --username qa@company.com --password secret

  # Show browser window (non-headless, good for debugging):
  python run_layer2_only.py --v2-tests v2_tests.json --app-url https://app.example.com --no-headless
"""

import asyncio
import json
import sys
import argparse
from pathlib import Path
from datetime import datetime, timezone


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Layer 2 only: Execute V2 test cases via Playwright",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--v2-tests",
        required=True,
        metavar="PATH",
        help="Path to V2 test cases JSON file",
    )
    parser.add_argument(
        "--app-url",
        required=True,
        metavar="URL",
        help="Base URL of the V2 app (e.g. https://staging.trakingnext.com)",
    )
    parser.add_argument(
        "--username",
        default="",
        metavar="USER",
        help="Login username for the app (or set QA_USERNAME in .env)",
    )
    parser.add_argument(
        "--password",
        default="",
        metavar="PASS",
        help="Login password for the app (or set QA_PASSWORD in .env)",
    )
    parser.add_argument(
        "--mock-mode",
        action="store_true",
        help="Simulate execution without opening a real browser",
    )
    parser.add_argument(
        "--no-headless",
        action="store_true",
        help="Show the browser window (useful for debugging selectors)",
    )
    parser.add_argument(
        "--output-dir",
        default="results",
        metavar="DIR",
        help="Directory to save execution report and screenshots (default: results/)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=15000,
        metavar="MS",
        help="Per-step timeout in milliseconds (default: 15000)",
    )
    return parser.parse_args()


def load_v2_tests(path: str) -> tuple[list[dict], dict]:
    """Load V2 test cases JSON. Returns (tests list, full json dict)."""
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    # Accept either a full V2_WrittenTests envelope or a bare list of tests
    if isinstance(data, list):
        return data, {"tests": data}
    if isinstance(data, dict) and "tests" in data:
        return data["tests"], data

    raise ValueError(
        f"Could not parse {path}. Expected a JSON object with 'tests' array, "
        "or a bare JSON array of test cases."
    )


async def run(args: argparse.Namespace) -> int:
    # Load .env for credential fallback
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass

    import os

    # Resolve credentials
    username = args.username or os.environ.get("QA_USERNAME", "")
    password = args.password or os.environ.get("QA_PASSWORD", "")
    auth_context = {"username": username, "password": password}

    output_dir = args.output_dir
    screenshots_dir = f"{output_dir}/screenshots"
    Path(screenshots_dir).mkdir(parents=True, exist_ok=True)

    # Load tests
    print(f"📂 Loading V2 tests from: {args.v2_tests}")
    try:
        tests, v2_envelope = load_v2_tests(args.v2_tests)
    except Exception as exc:
        print(f"❌ Could not load V2 tests: {exc}")
        return 1

    print(f"   Found {len(tests)} test cases")

    if not tests:
        print("❌ No test cases found in file.")
        return 1

    # Run
    mode_label = "MOCK (no browser)" if args.mock_mode else f"REAL ({'visible' if args.no_headless else 'headless'} browser)"
    print(f"\n🚀 Layer 2: Executing V2 tests")
    print(f"   App URL  : {args.app_url}")
    print(f"   Mode     : {mode_label}")
    print(f"   Tests    : {len(tests)}")
    print(f"   Auth     : {'✅ credentials set' if username else '⚠️  no credentials — unauthenticated'}\n")

    browser_config = {
        "headless": not args.no_headless,
        "browser": "chromium",
        "viewport": {"width": 1440, "height": 900},
        "timeout_ms": args.timeout,
    }

    if args.mock_mode:
        from utils.playwright_executor import MockPlaywrightExecutor
        executor = MockPlaywrightExecutor(screenshots_dir=screenshots_dir)
    else:
        from utils.playwright_executor import PlaywrightTestExecutor
        executor = PlaywrightTestExecutor(config=browser_config, screenshots_dir=screenshots_dir)

    start = datetime.now(timezone.utc)

    async with executor:
        results = await executor.run_all(
            tests=tests,
            base_url=args.app_url,
            auth_context=auth_context,
        )

    elapsed = (datetime.now(timezone.utc) - start).total_seconds()

    # Build summary
    summary: dict[str, int] = {}
    for r in results:
        s = r.get("status", "fail")
        summary[s] = summary.get(s, 0) + 1

    execution_id = f"EX_L2_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"
    report = {
        "execution_id": execution_id,
        "target_url": args.app_url,
        "executed_at": start.isoformat(),
        "total_executed": len(results),
        "elapsed_seconds": round(elapsed, 1),
        "mock_mode": args.mock_mode,
        "execution_summary": summary,
        "results": results,
    }

    # Save report
    report_path = Path(output_dir) / f"execution_report_{execution_id}.json"
    report_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")

    # Print results per test
    print("\n" + "─" * 60)
    status_icons = {"pass": "✅", "fail": "❌", "blocked": "🚫", "selector_issue": "⚠️ "}
    for r in results:
        icon = status_icons.get(r["status"], "•")
        test_id = r["test_id"]
        status = r["status"].upper()
        time_ms = r.get("execution_time_ms", 0)
        print(f"  {icon}  {test_id:30s}  {status:15s}  ({time_ms}ms)")
        if r.get("error_message"):
            print(f"       └─ {r['error_message'][:80]}")
        if r.get("diff_from_expected") and r["status"] != "pass":
            diff = r["diff_from_expected"][:80]
            print(f"       └─ {diff}")

    # Print summary
    print("─" * 60)
    print(f"\n  Results ({len(results)} tests, {elapsed:.1f}s):")
    for status, count in sorted(summary.items()):
        icon = status_icons.get(status, "•")
        pct = count / len(results) * 100 if results else 0
        print(f"    {icon}  {status:15s}  {count:3d}  ({pct:.0f}%)")

    print(f"\n  Screenshots: {screenshots_dir}/")
    print(f"  Report saved: {report_path}")

    if args.mock_mode:
        print("\n  ⚠️  MOCK MODE — results are simulated, not from the real app.")
        print("     Re-run without --mock-mode to test against the live V2 app.")

    # Exit non-zero if any tests blocked or failed
    failed = summary.get("fail", 0) + summary.get("blocked", 0)
    return 1 if failed > 0 else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run(parse_args())))
