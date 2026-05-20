"""
Azure DevOps REST API client for fetching V1 test cases.

Pulls test plans, suites, and test cases from Azure DevOps using PAT auth.
Converts ADO test case XML steps into the standard TestKnowledge JSON format.
"""

import base64
import re
import xml.etree.ElementTree as ET
from typing import Optional

import requests


class AzureDevOpsClient:
    """
    REST client for Azure DevOps test plan APIs.

    Authentication: Personal Access Token (PAT) — passed as Basic auth
    with an empty username and the PAT as the password.

    API version: 7.0 (Azure DevOps Services)
    """

    API_VERSION = "7.0"

    def __init__(self, org_url: str, project: str, pat_token: str):
        """
        Args:
            org_url:   e.g. "https://dev.azure.com/YourOrg"
            project:   project name or GUID
            pat_token: Personal Access Token with Test Plans (read) scope
        """
        self.org_url = org_url.rstrip("/")
        self.project = project
        self._session = requests.Session()
        token_b64 = base64.b64encode(f":{pat_token}".encode()).decode()
        self._session.headers.update({
            "Authorization": f"Basic {token_b64}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        })

    # ─── public API ───────────────────────────────────────────────────────────

    def fetch_test_cases_for_plan(self, test_plan_id: str) -> list[dict]:
        """
        Fetch all test cases in a test plan and return them in
        the standard TestKnowledge JSON format.

        Returns list of normalised test-case dicts ready for Layer 1 ingestion.
        """
        test_cases = []
        suites = self._get_test_suites(test_plan_id)

        for suite in suites:
            suite_id = str(suite["id"])
            suite_name = suite.get("name", "")
            cases = self._get_test_cases_in_suite(test_plan_id, suite_id)
            for tc in cases:
                normalized = self._normalize_test_case(tc, suite_name)
                if normalized:
                    test_cases.append(normalized)

        return test_cases

    def fetch_test_plan_as_json(self, test_plan_id: str) -> dict:
        """
        Fetch all tests for a plan and wrap in the V1_TestKnowledge envelope.
        This is the format Layer 1 expects as raw input.
        """
        tests = self.fetch_test_cases_for_plan(test_plan_id)

        coverage_summary: dict[str, int] = {}
        feature_areas: set[str] = set()
        for t in tests:
            area = t.get("coverage_area", "unknown")
            coverage_summary[area] = coverage_summary.get(area, 0) + 1
            fa = t.get("feature_area", "")
            if fa:
                feature_areas.add(fa)

        return {
            "version": "Tracking (v1)",
            "source": "Azure DevOps",
            "generated_at": _now_iso(),
            "total_tests": len(tests),
            "feature_areas": sorted(feature_areas),
            "tests": tests,
            "v1_coverage_summary": coverage_summary,
        }

    # ─── private REST helpers ─────────────────────────────────────────────────

    def _get(self, path: str, params: Optional[dict] = None) -> dict:
        url = f"{self.org_url}/{self.project}/_apis/{path}"
        if params is None:
            params = {}
        params["api-version"] = self.API_VERSION
        resp = self._session.get(url, params=params, timeout=30)
        resp.raise_for_status()
        return resp.json()

    def _get_test_suites(self, plan_id: str) -> list[dict]:
        data = self._get(f"testplan/plans/{plan_id}/suites", {"$expand": "children"})
        return data.get("value", [])

    def _get_test_cases_in_suite(self, plan_id: str, suite_id: str) -> list[dict]:
        data = self._get(
            f"testplan/plans/{plan_id}/suites/{suite_id}/testcase",
            {"$expand": "workItem"},
        )
        return data.get("value", [])

    # ─── normalisation ────────────────────────────────────────────────────────

    def _normalize_test_case(self, raw: dict, suite_name: str) -> Optional[dict]:
        """Convert an ADO test case work item into the standard schema."""
        try:
            work_item = raw.get("workItem", {})
            fields = work_item.get("workItemFields", {})
            # Handle both flat and nested field key formats
            def field(key: str, default="") -> str:
                return (
                    fields.get(key)
                    or fields.get(key.split(".")[-1])
                    or default
                )

            tc_id = str(work_item.get("id", ""))
            title = field("System.Title") or field("Title") or f"TC_{tc_id}"
            priority_raw = field("Microsoft.VSTS.Common.Priority") or field("Priority") or "2"
            steps_xml = field("Microsoft.VSTS.TCM.Steps") or field("Steps") or ""
            area_path = field("System.AreaPath") or field("AreaPath") or suite_name

            steps, selector_hints = _parse_steps_xml(steps_xml)
            feature_area = _infer_feature_area(area_path, suite_name, title)
            coverage_area = _infer_coverage_area(title, steps)
            priority = _map_priority(priority_raw)

            return {
                "test_id": f"TC_V1_{tc_id}",
                "feature_area": feature_area,
                "scenario_name": title,
                "preconditions": _extract_preconditions(steps),
                "steps": steps,
                "expected_result": _extract_expected_result(steps),
                "priority": priority,
                "coverage_area": coverage_area,
                "intent": f"Validate: {title}",
                "selector_hints": selector_hints,
                "tags": ["regression", feature_area],
                "confidence": "high" if steps else "low",
                "flags": [] if steps else ["no_steps_defined"],
                "source_version": "v1",
            }
        except Exception as exc:
            return {
                "test_id": f"TC_V1_ERR_{raw.get('workItem', {}).get('id', 'unknown')}",
                "feature_area": "unknown",
                "scenario_name": "Parse error",
                "preconditions": [],
                "steps": [],
                "expected_result": "",
                "priority": "P3",
                "coverage_area": "unknown",
                "intent": "",
                "selector_hints": [],
                "tags": [],
                "confidence": "low",
                "flags": [f"parse_error: {exc}"],
                "source_version": "v1",
            }


# ─── parsing helpers ───────────────────────────────────────────────────────────

def _parse_steps_xml(xml_str: str) -> tuple[list[dict], list[str]]:
    """
    Parse ADO steps XML into a list of step dicts.

    ADO step XML structure:
        <steps>
          <step id="1" type="ActionStep">
            <parameterizedString>action text</parameterizedString>
            <parameterizedString>expected result text</parameterizedString>
          </step>
        </steps>
    Returns (steps, selector_hints).
    """
    steps: list[dict] = []
    selector_hints: list[str] = []

    if not xml_str or not xml_str.strip():
        return steps, selector_hints

    try:
        # ADO sometimes embeds HTML entities; wrap in a root to be safe
        wrapped = f"<root>{xml_str}</root>"
        root = ET.fromstring(wrapped)
    except ET.ParseError:
        # Strip HTML tags and treat plain text as a single action step
        plain = re.sub(r"<[^>]+>", " ", xml_str).strip()
        if plain:
            steps.append({"action": "manual", "target": plain, "value": None})
        return steps, selector_hints

    step_elements = root.findall(".//step")
    for elem in step_elements:
        strings = elem.findall("parameterizedString")
        action_text = _clean_xml_text(strings[0].text if len(strings) > 0 else "")
        expected_text = _clean_xml_text(strings[1].text if len(strings) > 1 else "")

        if not action_text:
            continue

        action, target, value = _classify_step(action_text)
        hints = _extract_selectors(action_text + " " + expected_text)
        selector_hints.extend(hints)

        step = {"action": action, "target": target, "value": value}
        if expected_text and elem.get("type") == "ValidateStep":
            step["expected"] = expected_text
        steps.append(step)

    return steps, list(dict.fromkeys(selector_hints))  # deduplicate


def _clean_xml_text(text: Optional[str]) -> str:
    if not text:
        return ""
    # Remove inner HTML tags (ADO uses <DIV>, <B>, etc.)
    clean = re.sub(r"<[^>]+>", " ", text)
    return " ".join(clean.split())


def _classify_step(text: str) -> tuple[str, str, Optional[str]]:
    """Classify a plain-text step into (action, target, value)."""
    lower = text.lower()

    patterns = [
        (r"^navigate to\s+(.+)", "navigate", 1, None),
        (r"^go to\s+(.+)", "navigate", 1, None),
        (r"^open\s+(.+)", "navigate", 1, None),
        (r"^click\s+(?:on\s+)?(.+)", "click", 1, None),
        (r"^enter\s+(.+?)\s+in(?:to)?\s+(.+)", "fill", 2, 1),
        (r"^type\s+(.+?)\s+in(?:to)?\s+(.+)", "fill", 2, 1),
        (r"^fill\s+(.+?)\s+with\s+(.+)", "fill", 1, 2),
        (r"^select\s+(.+?)\s+from\s+(.+)", "select", 2, 1),
        (r"^wait for\s+(.+)", "wait_for_element", 1, None),
        (r"^verify\s+(.+)", "assert_text", 1, None),
        (r"^check\s+(.+)", "assert_text", 1, None),
        (r"^assert\s+(.+)", "assert_text", 1, None),
    ]

    for pattern, action, target_group, value_group in patterns:
        m = re.match(pattern, lower)
        if m:
            target = text[m.start(target_group):m.end(target_group)].strip()
            value = None
            if value_group:
                value = text[m.start(value_group):m.end(value_group)].strip()
            return action, target, value

    return "manual", text, None


def _extract_selectors(text: str) -> list[str]:
    """Extract CSS selectors, data-testid, or aria-label hints from text."""
    hints = []
    patterns = [
        r'\[data-testid=["\']([^"\']+)["\']\]',
        r'#[\w-]+',
        r'\.[\w-]+(?:\.[\w-]+)*',
        r'\[aria-label=["\']([^"\']+)["\']\]',
        r'\[name=["\']([^"\']+)["\']\]',
    ]
    for p in patterns:
        for m in re.finditer(p, text):
            hints.append(m.group(0))
    return hints


def _extract_preconditions(steps: list[dict]) -> list[str]:
    """Heuristically extract setup steps as preconditions (first navigate/setup steps)."""
    pre = []
    for step in steps[:3]:
        if step.get("action") in ("navigate", "manual") and "login" in step.get("target", "").lower():
            pre.append("User is logged in")
        if step.get("action") == "navigate":
            pre.append(f"User is on: {step.get('target', '')}")
    return list(dict.fromkeys(pre)) or ["App is accessible"]


def _extract_expected_result(steps: list[dict]) -> str:
    """Extract the last assertion step as the expected result."""
    for step in reversed(steps):
        if step.get("action") in ("assert_text", "assert_url") and step.get("target"):
            return step["target"]
        if step.get("expected"):
            return step["expected"]
    return "Test completes without errors"


def _infer_feature_area(area_path: str, suite_name: str, title: str) -> str:
    """Map ADO area path / suite name to a module name."""
    text = f"{area_path} {suite_name} {title}".lower()
    mapping = {
        "auth": "authentication",
        "login": "authentication",
        "sso": "authentication",
        "fleet": "fleet-management",
        "vehicle": "fleet-management",
        "trip": "trip-tracking",
        "journey": "trip-tracking",
        "report": "reporting",
        "dashboard": "reporting",
    }
    for keyword, module in mapping.items():
        if keyword in text:
            return module
    return suite_name.lower().replace(" ", "-") or "general"


def _infer_coverage_area(title: str, steps: list[dict]) -> str:
    text = title.lower() + " ".join(s.get("target", "") for s in steps).lower()
    if any(k in text for k in ("login", "auth", "sso", "logout")):
        return "auth"
    if any(k in text for k in ("navigate", "menu", "breadcrumb", "back")):
        return "navigation"
    if any(k in text for k in ("fill", "enter", "type", "input", "form")):
        return "data_entry"
    if any(k in text for k in ("verify", "assert", "check", "validation", "error")):
        return "validation"
    if any(k in text for k in ("workflow", "process", "step", "wizard")):
        return "workflow"
    if any(k in text for k in ("api", "integration", "webhook", "external")):
        return "integration"
    if any(k in text for k in ("edge", "boundary", "limit", "empty", "null")):
        return "edge_case"
    return "workflow"


def _map_priority(raw: str) -> str:
    mapping = {"1": "P1", "2": "P2", "3": "P3", "4": "P3"}
    return mapping.get(str(raw).strip(), "P2")


def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()
