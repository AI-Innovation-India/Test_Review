#!/usr/bin/env python
"""
CLI entry point for Tracking AI Test Review System.

Usage:
  # Standard run (V1 from file, V2 from file, real browser):
  python run.py --v1-tests ./v1_tests.json --v2-tests ./v2_tests.json --config ./config.yaml

  # Mock mode (no real browser, useful for development):
  python run.py --v1-tests ./examples/v1_tests_sample.json --v2-tests ./examples/v2_tests_sample.json --config ./config.yaml.example --mock-mode

  # Fetch V1 directly from Azure DevOps:
  python run.py --fetch-from-azure --test-plan-id 123 --v2-tests ./v2_tests.json --config ./config.yaml

  # Run only specific layers (useful for re-running after fixing test cases):
  python run.py --v1-tests v1.json --v2-tests v2.json --config config.yaml --start-from-layer 3 --state-file results/state_EX_TRACKING_xxx.json
"""

import asyncio
import json
import sys
import argparse
from pathlib import Path
from datetime import datetime

from dotenv import load_dotenv

load_dotenv()  # Load .env before importing main

from main import run_tracking_test_review
from utils.config import get_config


# ─── argument parsing ─────────────────────────────────────────────────────────

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Tracking AI Test Review System — V1 → V2 test validation pipeline",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )

    # Test case sources
    source = parser.add_mutually_exclusive_group(required=False)
    source.add_argument(
        "--v1-tests",
        metavar="PATH",
        help="Path to V1 test cases file (JSON or plain text export from Azure DevOps)",
    )
    source.add_argument(
        "--fetch-from-azure",
        action="store_true",
        help="Fetch V1 test cases live from Azure DevOps (uses AZURE_DEVOPS_* env vars)",
    )

    parser.add_argument(
        "--test-plan-id",
        metavar="ID",
        help="Azure DevOps test plan ID (required when --fetch-from-azure is set)",
    )

    parser.add_argument(
        "--v2-tests",
        required=True,
        metavar="PATH",
        help="Path to V2 test cases file (JSON) written by the team",
    )

    parser.add_argument(
        "--config",
        required=True,
        metavar="PATH",
        help="Path to pipeline configuration YAML file",
    )

    parser.add_argument(
        "--output-dir",
        default="results",
        metavar="DIR",
        help="Directory to save results (default: results/)",
    )

    parser.add_argument(
        "--mock-mode",
        action="store_true",
        help="Use simulated browser (no real Playwright). Good for dev/CI without a live app.",
    )

    parser.add_argument(
        "--start-from-layer",
        type=int,
        choices=[2, 3, 4],
        metavar="N",
        help="Resume pipeline from Layer N using a previous state file (requires --state-file)",
    )

    parser.add_argument(
        "--state-file",
        metavar="PATH",
        help="Path to a previous state JSON file (used with --start-from-layer)",
    )

    return parser.parse_args()


# ─── loaders ─────────────────────────────────────────────────────────────────

def load_yaml_config(config_path: str) -> dict:
    import yaml
    with open(config_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_file(path: str) -> str:
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def fetch_v1_from_azure(config: dict, test_plan_id: str) -> str:
    """Fetch V1 test cases from Azure DevOps and return as JSON string."""
    from utils.azure_devops import AzureDevOpsClient
    import os

    org_url = config.get("azure_devops", {}).get("org_url") or os.environ.get("AZURE_DEVOPS_ORG_URL", "")
    project = config.get("azure_devops", {}).get("project") or os.environ.get("AZURE_DEVOPS_PROJECT", "")
    pat = os.environ.get("AZURE_DEVOPS_PAT", "")

    if not org_url or not project or not pat:
        print("❌ Azure DevOps credentials missing. Set:")
        print("   AZURE_DEVOPS_ORG_URL, AZURE_DEVOPS_PROJECT, AZURE_DEVOPS_PAT")
        sys.exit(1)

    print(f"  Connecting to Azure DevOps: {org_url}/{project}")
    print(f"  Fetching test plan: {test_plan_id}")

    client = AzureDevOpsClient(org_url=org_url, project=project, pat_token=pat)
    data = client.fetch_test_plan_as_json(test_plan_id)

    print(f"  Fetched {data.get('total_tests', 0)} V1 test cases from Azure DevOps")
    return json.dumps(data, indent=2)


# ─── result saving ────────────────────────────────────────────────────────────

def save_results(state: dict, output_dir: str) -> dict:
    """Save all pipeline outputs to the output directory."""
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    Path(f"{output_dir}/screenshots").mkdir(parents=True, exist_ok=True)

    execution_id = state.get("execution_id", f"EX_{datetime.now().strftime('%Y%m%d_%H%M%S')}")
    paths = {}

    # Layer 1 outputs
    if state.get("v1_test_knowledge"):
        p = Path(output_dir) / "v1_test_knowledge.json"
        p.write_text(json.dumps(state["v1_test_knowledge"], indent=2, ensure_ascii=False))
        paths["v1_knowledge"] = str(p)

    if state.get("v2_written_tests"):
        p = Path(output_dir) / "v2_written_tests.json"
        p.write_text(json.dumps(state["v2_written_tests"], indent=2, ensure_ascii=False))
        paths["v2_tests"] = str(p)

    # Layer 2 output
    if state.get("v2_execution_report"):
        p = Path(output_dir) / "v2_execution_report.json"
        p.write_text(json.dumps(state["v2_execution_report"], indent=2, ensure_ascii=False))
        paths["execution_report"] = str(p)

    # Layer 3 output
    if state.get("test_case_validation"):
        p = Path(output_dir) / "test_case_validation.json"
        p.write_text(json.dumps(state["test_case_validation"], indent=2, ensure_ascii=False))
        paths["validation"] = str(p)

    # Layer 4 output — main report
    report_path = Path(output_dir) / f"report_{execution_id}.md"
    report_path.write_text(state.get("qa_report", "No report generated"), encoding="utf-8")
    paths["report"] = str(report_path)

    # Full state (for debugging / resuming)
    state_path = Path(output_dir) / f"state_{execution_id}.json"
    state_path.write_text(
        json.dumps(state, indent=2, default=str, ensure_ascii=False),
        encoding="utf-8",
    )
    paths["state"] = str(state_path)

    return paths


def print_summary(state: dict, paths: dict) -> None:
    print("\n" + "=" * 65)
    print("EXECUTION SUMMARY")
    print("=" * 65)
    print(f"  Execution ID : {state.get('execution_id', 'unknown')}")
    print(f"  Executed at  : {state.get('executed_at', 'unknown')}")
    print(f"  Sign-off     : {state.get('sign_off_status', 'UNKNOWN')}")
    print(f"  Mock mode    : {'YES' if state.get('mock_mode') else 'NO'}")

    exec_report = state.get("v2_execution_report", {})
    if exec_report:
        summary = exec_report.get("execution_summary", {})
        total = exec_report.get("total_executed", 0)
        print(f"\n  Execution Results ({total} tests):")
        for status, count in summary.items():
            icon = {"pass": "✅", "fail": "❌", "blocked": "🚫", "selector_issue": "⚠️"}.get(status, "•")
            print(f"    {icon} {status}: {count}")

    if state.get("error"):
        print(f"\n  ❌ Error: {state['error']}")
    else:
        print("\n  ✅ Pipeline completed")

    print("\n  Output files:")
    for label, path in paths.items():
        print(f"    {label:20s}: {path}")

    print("=" * 65)
    print(f"\n  Main report: {paths.get('report', 'not generated')}")
    print()


# ─── main ─────────────────────────────────────────────────────────────────────

async def main() -> int:
    args = parse_args()

    # Validate Azure OpenAI config
    config_obj = get_config()
    is_valid, err = config_obj.validate()
    if not is_valid:
        print(f"❌ Azure OpenAI configuration error: {err}")
        print("   Set these environment variables (or add to .env):")
        print("   AZURE_OPENAI_API_KEY, AZURE_OPENAI_ENDPOINT, AZURE_OPENAI_DEPLOYMENT_NAME")
        return 1

    # Load YAML config
    print(f"📂 Loading config from: {args.config}")
    try:
        pipeline_config = load_yaml_config(args.config)
    except Exception as exc:
        print(f"❌ Could not load config file: {exc}")
        return 1

    # Load / fetch V1 test cases
    if args.fetch_from_azure:
        plan_id = args.test_plan_id or pipeline_config.get("azure_devops", {}).get("test_plan")
        if not plan_id:
            print("❌ --test-plan-id is required when using --fetch-from-azure")
            return 1
        print("🔗 Fetching V1 tests from Azure DevOps...")
        try:
            v1_tests = fetch_v1_from_azure(pipeline_config, str(plan_id))
        except Exception as exc:
            print(f"❌ Azure DevOps fetch failed: {exc}")
            return 1
    elif args.v1_tests:
        print(f"📂 Loading V1 tests from: {args.v1_tests}")
        try:
            v1_tests = load_file(args.v1_tests)
        except Exception as exc:
            print(f"❌ Could not load V1 tests: {exc}")
            return 1
    else:
        print("❌ Provide either --v1-tests <path> or --fetch-from-azure")
        return 1

    # Load V2 test cases
    print(f"📂 Loading V2 tests from: {args.v2_tests}")
    try:
        v2_tests = load_file(args.v2_tests)
    except Exception as exc:
        print(f"❌ Could not load V2 tests: {exc}")
        return 1

    # Print run config
    v2_url = pipeline_config.get("v2_app_url", "not set")
    print(f"\n🚀 Starting Tracking Test Review Pipeline")
    print(f"   V1 : {pipeline_config.get('v1_version', '?')}")
    print(f"   V2 : {pipeline_config.get('v2_version', '?')} → {v2_url}")
    print(f"   Mode: {'MOCK (simulated browser)' if args.mock_mode else 'REAL (Playwright browser)'}\n")

    # Run pipeline
    output_dir = args.output_dir
    pipeline_config["screenshots_dir"] = f"{output_dir}/screenshots"

    try:
        state = await run_tracking_test_review(
            v1_test_cases=v1_tests,
            v2_test_cases=v2_tests,
            config=pipeline_config,
            mock_mode=args.mock_mode,
        )
    except Exception as exc:
        import traceback
        print(f"❌ Fatal pipeline error: {exc}")
        traceback.print_exc()
        return 2

    # Save and print results
    paths = save_results(state, output_dir)
    print_summary(state, paths)

    # Exit code
    if state.get("sign_off_status") == "BLOCKED":
        return 1
    if state.get("error"):
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
