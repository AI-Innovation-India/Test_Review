"""
Tracking AI Test Review System

4-layer LangGraph pipeline for validating V2 test cases against V1 baseline.

Layer 1 — Multi-Source Ingestion    : LLM parses V1 (Azure DevOps) + V2 (team files) into structured JSON
Layer 2 — Browser Test Execution    : Real Playwright runs V2 tests against Tracking Next app
Layer 3 — Validation & Delta        : LLM compares V2 written vs. executed vs. V1 baseline
Layer 4 — Report Generation         : LLM synthesises findings into actionable Tech Lead report
"""

import json
import os
from typing import TypedDict, Optional
from datetime import datetime, timezone

from pydantic import BaseModel
from langgraph.graph import StateGraph, END
from langchain_openai import AzureChatOpenAI

from utils.json_parser import extract_first_json, extract_two_json_objects
from utils.prompts import (
    LAYER1_SYSTEM_PROMPT,
    LAYER3_SYSTEM_PROMPT,
    LAYER4_SYSTEM_PROMPT,
)


# ─── shared state ─────────────────────────────────────────────────────────────

class TrackingTestReviewState(TypedDict):
    # ── inputs ──────────────────────────────────────────────
    v1_test_cases_raw: str        # raw V1 test cases text / JSON from Azure DevOps
    v2_test_cases_raw: str        # raw V2 test cases text / JSON from team
    app_domain: str
    v1_version: str
    v2_version: str
    v2_app_url: str
    v2_modules_in_scope: list[str]
    v2_improvements: str
    risk_areas: str
    auth_context: dict
    browser_config: dict
    mock_mode: bool               # True → use MockPlaywrightExecutor (no real browser)
    screenshots_dir: str

    # ── layer outputs ────────────────────────────────────────
    v1_test_knowledge: dict       # Layer 1 output A
    v2_written_tests: dict        # Layer 1 output B
    v2_execution_report: dict     # Layer 2 output
    test_case_validation: dict    # Layer 3 output

    # ── final outputs ────────────────────────────────────────
    qa_report: str
    sign_off_status: str          # READY | NEEDS_FIXES | BLOCKED | REVIEW

    # ── metadata ─────────────────────────────────────────────
    execution_id: str
    executed_at: str
    error: Optional[str]


# ─── LLM factory ──────────────────────────────────────────────────────────────

def _make_llm() -> AzureChatOpenAI:
    """Create Azure OpenAI client from environment variables."""
    return AzureChatOpenAI(
        azure_deployment=os.environ.get("AZURE_OPENAI_DEPLOYMENT_NAME", "gpt-4"),
        azure_endpoint=os.environ.get("AZURE_OPENAI_ENDPOINT", ""),
        api_key=os.environ.get("AZURE_OPENAI_API_KEY", ""),
        api_version=os.environ.get("AZURE_OPENAI_API_VERSION", "2024-02-15-preview"),
        temperature=0.0,
        max_tokens=4096,
    )


def _llm_invoke(llm: AzureChatOpenAI, system: str, user: str) -> str:
    response = llm.invoke([
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ])
    return response.content


# ─── Layer 1: Multi-Source Test Ingestion ─────────────────────────────────────

async def layer1_ingest_test_cases(state: TrackingTestReviewState) -> TrackingTestReviewState:
    """
    Parse V1 tests from Azure DevOps export and V2 tests written by team.
    Produces V1_TestKnowledge JSON + V2_WrittenTests JSON.

    The LLM normalises, classifies, and adds quality flags to both sets.
    """
    print("\n[Layer 1] Ingesting V1 and V2 test cases...")

    if state.get("error"):
        return state

    try:
        llm = _make_llm()

        system = LAYER1_SYSTEM_PROMPT.format(
            app_domain=state["app_domain"],
            v1_version=state["v1_version"],
            v2_version=state["v2_version"],
            v2_modules_in_scope=", ".join(state["v2_modules_in_scope"]),
        )

        user = f"""Ingest test cases from TWO SOURCES:

SOURCE A — V1 Test Cases (Azure DevOps):
{state['v1_test_cases_raw']}

SOURCE B — V2 Test Cases (Team Written):
{state['v2_test_cases_raw']}

Extract and return EXACTLY TWO JSON objects:
1. V1_TestKnowledge JSON (all V1 tests, source_version="v1")
2. V2_WrittenTests JSON (tests for modules: {", ".join(state["v2_modules_in_scope"])}, source_version="v2")

Output format: two JSON objects separated by a blank line, no markdown, no preamble.
"""
        content = _llm_invoke(llm, system, user)

        v1_json, v2_json = extract_two_json_objects(content)

        if v1_json and isinstance(v1_json, dict):
            # Ensure required fields exist
            v1_json.setdefault("version", state["v1_version"])
            v1_json.setdefault("source", "Azure DevOps")
            v1_json.setdefault("generated_at", _now_iso())
            v1_json.setdefault("tests", [])
            state["v1_test_knowledge"] = v1_json
            print(f"    V1: {len(v1_json.get('tests', []))} tests parsed")
        else:
            state["error"] = "Layer 1: Could not parse V1_TestKnowledge JSON from LLM response"
            return state

        if v2_json and isinstance(v2_json, dict):
            v2_json.setdefault("version", state["v2_version"])
            v2_json.setdefault("source", "local")
            v2_json.setdefault("generated_at", _now_iso())
            v2_json.setdefault("tests", [])
            state["v2_written_tests"] = v2_json
            print(f"    V2: {len(v2_json.get('tests', []))} tests parsed")
        else:
            state["error"] = "Layer 1: Could not parse V2_WrittenTests JSON from LLM response"
            return state

    except Exception as exc:
        state["error"] = f"Layer 1 Error: {exc}"

    return state


# ─── Layer 2: Real Browser Test Execution ────────────────────────────────────

async def layer2_execute_v2_tests(state: TrackingTestReviewState) -> TrackingTestReviewState:
    """
    Execute V2 written test cases against the live Tracking Next application.

    Uses REAL Playwright browser automation (not LLM simulation).
    Each test step is translated into an actual browser action:
      navigate → page.goto()
      click    → page.click() with multi-strategy fallback
      fill     → page.fill()
      etc.

    Returns V2_ExecutionReport with actual pass/fail/blocked/selector_issue statuses.
    """
    print("\n[Layer 2] Executing V2 tests against Tracking Next app...")

    if state.get("error"):
        return state

    tests = state.get("v2_written_tests", {}).get("tests", [])
    if not tests:
        state["error"] = "Layer 2: No V2 tests to execute (V2_WrittenTests is empty)"
        return state

    base_url = state["v2_app_url"]
    auth_context = state.get("auth_context", {})
    browser_config = state.get("browser_config", {})
    screenshots_dir = state.get("screenshots_dir", "results/screenshots")
    mock_mode = state.get("mock_mode", False)

    try:
        if mock_mode:
            from utils.playwright_executor import MockPlaywrightExecutor
            ExecutorClass = MockPlaywrightExecutor
            print("    [MOCK MODE] Using simulated browser — no real app needed")
            executor = ExecutorClass(screenshots_dir=screenshots_dir)
        else:
            from utils.playwright_executor import PlaywrightTestExecutor
            executor = PlaywrightTestExecutor(
                config=browser_config,
                screenshots_dir=screenshots_dir,
            )

        async with executor:
            results = await executor.run_all(
                tests=tests,
                base_url=base_url,
                auth_context=auth_context,
            )

        # Build summary
        summary = {"pass": 0, "fail": 0, "blocked": 0, "selector_issue": 0}
        for r in results:
            status = r.get("status", "fail")
            summary[status] = summary.get(status, 0) + 1

        state["v2_execution_report"] = {
            "execution_id": state["execution_id"],
            "target_url": base_url,
            "target_version": state["v2_version"],
            "executed_at": _now_iso(),
            "total_executed": len(results),
            "mock_mode": mock_mode,
            "results": results,
            "execution_summary": summary,
        }

        print(f"    Executed {len(results)} tests: {summary}")

    except Exception as exc:
        state["error"] = f"Layer 2 Error: {exc}"

    return state


# ─── Layer 3: Test Case Validation & Delta Analysis ──────────────────────────

async def layer3_validate_and_analyze(state: TrackingTestReviewState) -> TrackingTestReviewState:
    """
    Compare V2 written tests vs. actual execution vs. V1 baseline.

    For each V2 test: classifies as well_aligned | partially_aligned | misaligned | incomplete.
    Identifies missed steps, coverage gaps, and V1→V2 feature deltas.
    """
    print("\n[Layer 3] Validating V2 tests against V1 baseline and execution results...")

    if state.get("error"):
        return state

    try:
        llm = _make_llm()

        system = LAYER3_SYSTEM_PROMPT.format(
            v1_version=state["v1_version"],
            v2_version=state["v2_version"],
            v2_modules_in_scope=", ".join(state["v2_modules_in_scope"]),
            risk_areas=state.get("risk_areas", ""),
        )

        # Pass compact JSON to avoid token bloat — LLM only needs structure not full data
        v1_compact = json.dumps(state["v1_test_knowledge"], separators=(",", ":"))
        v2_compact = json.dumps(state["v2_written_tests"], separators=(",", ":"))
        exec_compact = json.dumps(state["v2_execution_report"], separators=(",", ":"))

        user = f"""Validate V2 test cases against V1 baseline and actual execution.

V1_TestKnowledge JSON (v1 baseline):
{v1_compact}

V2_WrittenTests JSON (team-written for v2):
{v2_compact}

V2_ExecutionReport JSON (actual Tracking Next behavior):
{exec_compact}

Return the TestCaseValidationReport JSON only. No markdown, no preamble.
"""
        content = _llm_invoke(llm, system, user)
        validation = extract_first_json(content)

        if validation and isinstance(validation, dict):
            state["test_case_validation"] = validation
            summary = validation.get("summary", {})
            print(f"    Validation: {summary}")
        else:
            # Partial failure — continue with empty validation so Layer 4 can still report
            print("    Warning: Layer 3 could not parse validation JSON. Continuing with partial data.")
            state["test_case_validation"] = {
                "generated_at": _now_iso(),
                "validation_scope": "V2 test cases",
                "total_tests_analyzed": 0,
                "summary": {},
                "test_case_validations": [],
                "coverage_gap_analysis": {"coverage_matrix": []},
                "parse_error": "Layer 3 LLM response could not be parsed as JSON",
            }

    except Exception as exc:
        state["error"] = f"Layer 3 Error: {exc}"

    return state


# ─── Layer 4: Missed Steps & Coverage Gap Report ──────────────────────────────

async def layer4_generate_report(state: TrackingTestReviewState) -> TrackingTestReviewState:
    """
    Synthesise all layer outputs into an actionable Markdown report.

    Output:
      - Missed steps inventory with exact step recommendations
      - Coverage gap matrix (V1 vs V2 counts per coverage area)
      - Prioritised action list for the tech lead → team
      - Sign-off status: READY | NEEDS_FIXES | BLOCKED | REVIEW
    """
    print("\n[Layer 4] Generating Tech Lead report...")

    if state.get("error"):
        # Still generate a partial error report
        pass

    try:
        llm = _make_llm()

        from utils.prompts import LAYER4_SYSTEM_PROMPT
        system = LAYER4_SYSTEM_PROMPT.format(
            v1_version=state["v1_version"],
            v2_version=state["v2_version"],
            v2_modules_in_scope=", ".join(state["v2_modules_in_scope"]),
            v2_improvements=state.get("v2_improvements", ""),
            risk_areas=state.get("risk_areas", ""),
        )

        # Build user message — include execution summary and validation findings
        exec_summary = state.get("v2_execution_report", {}).get("execution_summary", {})
        validation_summary = state.get("test_case_validation", {}).get("summary", {})
        coverage_matrix = (
            state.get("test_case_validation", {})
            .get("coverage_gap_analysis", {})
            .get("coverage_matrix", [])
        )

        user = f"""Generate the Tracking V1 → V2 Test Case Validation Report.

EXECUTION SUMMARY (Layer 2 — actual app behavior):
{json.dumps(exec_summary, indent=2)}

VALIDATION SUMMARY (Layer 3 — test quality analysis):
{json.dumps(validation_summary, indent=2)}

COVERAGE GAP MATRIX:
{json.dumps(coverage_matrix, indent=2)}

FULL VALIDATION REPORT (Layer 3 output):
{json.dumps(state.get('test_case_validation', {}), separators=(',', ':'))}

V1 BASELINE COVERAGE:
{json.dumps(state.get('v1_test_knowledge', {}).get('v1_coverage_summary', {}), indent=2)}

V2 WRITTEN TEST COVERAGE:
{json.dumps(state.get('v2_written_tests', {}).get('v2_coverage_summary', {}), indent=2)}

Known V2 improvements:
{state.get('v2_improvements', 'Not specified')}

Risk areas requiring thorough validation:
{state.get('risk_areas', 'Not specified')}

Mock mode was: {"ON (no real browser used — treat execution data as simulated)" if state.get("mock_mode") else "OFF (real browser execution)"}

Return a comprehensive Markdown report for the Tech Lead.
End the report with a line: Sign-off Status: [READY|NEEDS_FIXES|BLOCKED|REVIEW]
"""

        report = _llm_invoke(llm, system, user)
        state["qa_report"] = report

        # Extract sign-off status from report
        state["sign_off_status"] = _extract_sign_off_status(report)
        print(f"    Sign-off status: {state['sign_off_status']}")

    except Exception as exc:
        state["error"] = f"Layer 4 Error: {exc}"
        state["qa_report"] = f"# Report Generation Failed\n\nError: {exc}\n"
        state["sign_off_status"] = "BLOCKED"

    return state


# ─── LangGraph pipeline ────────────────────────────────────────────────────────

def build_pipeline() -> StateGraph:
    """Build the 4-layer LangGraph pipeline."""
    graph = StateGraph(TrackingTestReviewState)

    graph.add_node("ingest", layer1_ingest_test_cases)
    graph.add_node("execute", layer2_execute_v2_tests)
    graph.add_node("validate", layer3_validate_and_analyze)
    graph.add_node("report", layer4_generate_report)

    graph.set_entry_point("ingest")
    graph.add_edge("ingest", "execute")
    graph.add_edge("execute", "validate")
    graph.add_edge("validate", "report")
    graph.add_edge("report", END)

    return graph.compile()


# ─── main entry point ─────────────────────────────────────────────────────────

async def run_tracking_test_review(
    v1_test_cases: str,
    v2_test_cases: str,
    config: dict,
    mock_mode: bool = False,
) -> dict:
    """
    Run the full 4-layer test review pipeline.

    Args:
        v1_test_cases: Raw V1 test case content (JSON string or plain text)
        v2_test_cases: Raw V2 test case content (JSON string or plain text)
        config:        YAML config dict (from config.yaml)
        mock_mode:     If True, skip real browser — use MockPlaywrightExecutor

    Returns:
        Final state dict with qa_report and sign_off_status.
    """
    # Resolve env references in auth_context (e.g., "env:QA_PASSWORD")
    auth_ctx = config.get("auth_context", {})
    resolved_auth = {
        k: _resolve_env(v) for k, v in auth_ctx.items()
    }

    # Build browser config from top-level or nested config keys
    browser_config = config.get("browser_config", {
        "headless": config.get("headless", True),
        "browser": config.get("browser", "chromium"),
        "viewport": config.get("viewport", {"width": 1440, "height": 900}),
        "timeout_ms": config.get("timeout_ms", 30000),
    })

    initial_state: TrackingTestReviewState = {
        # inputs
        "v1_test_cases_raw": v1_test_cases,
        "v2_test_cases_raw": v2_test_cases,
        "app_domain": config.get("app_domain", "Tracking"),
        "v1_version": config.get("v1_version", "Tracking v1"),
        "v2_version": config.get("v2_version", "Tracking Next v2"),
        "v2_app_url": config.get("v2_app_url", ""),
        "v2_modules_in_scope": config.get("v2_modules_in_scope", []),
        "v2_improvements": config.get("v2_improvements", ""),
        "risk_areas": config.get("risk_areas", ""),
        "auth_context": resolved_auth,
        "browser_config": browser_config,
        "mock_mode": mock_mode,
        "screenshots_dir": config.get("screenshots_dir", "results/screenshots"),

        # layer outputs (initialised empty)
        "v1_test_knowledge": {},
        "v2_written_tests": {},
        "v2_execution_report": {},
        "test_case_validation": {},

        # final outputs
        "qa_report": "",
        "sign_off_status": "PENDING",

        # metadata
        "execution_id": f"EX_TRACKING_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}",
        "executed_at": _now_iso(),
        "error": None,
    }

    pipeline = build_pipeline()
    result = await pipeline.ainvoke(initial_state)
    return result


# ─── helpers ──────────────────────────────────────────────────────────────────

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _resolve_env(value: str) -> str:
    """Resolve 'env:VAR_NAME' references to actual environment variable values."""
    if isinstance(value, str) and value.startswith("env:"):
        var_name = value[4:]
        return os.environ.get(var_name, "")
    return value


def _extract_sign_off_status(report: str) -> str:
    """Extract sign-off status from Layer 4 report text."""
    import re
    # Look for explicit status line first
    for pattern in [
        r'Sign-off Status:\s*(READY|NEEDS_FIXES|BLOCKED|REVIEW)',
        r'\*\*Sign-off.*?:\*\*\s*(READY|NEEDS_FIXES|BLOCKED|REVIEW)',
        r'Status:\s*(READY|NEEDS_FIXES|BLOCKED|REVIEW)',
    ]:
        m = re.search(pattern, report, re.IGNORECASE)
        if m:
            return m.group(1).upper()

    # Fallback: keyword scan
    lower = report.lower()
    if "blocked" in lower and "sign-off" in lower:
        return "BLOCKED"
    if "needs_fixes" in lower or "needs fixes" in lower:
        return "NEEDS_FIXES"
    if "ready" in lower:
        return "READY"
    return "REVIEW"


if __name__ == "__main__":
    print("Tracking AI Test Review System")
    print("Run with: python run.py --v1-tests v1.json --v2-tests v2.json --config config.yaml")
