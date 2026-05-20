# AI Test Review System — Tracking v1 → Tracking Next (v2) Validation Framework

> **Purpose:** 4-layer context engineering system for autonomous validation of V2 (Tracking Next) test cases against V1 (Tracking) baseline. Ingests legacy V1 test cases from Azure DevOps, validates newly-written V2 test cases via Playwright MCP execution, compares deltas, and identifies missed steps/coverage gaps.

> **Use Case:** Tech Lead cannot manually review all V2 test cases. AI learns from V1 (authoritative), executes V2 flows, validates written V2 tests against actual behavior, and reports what the team missed.

---

## Table of Contents

1. [System Architecture Overview](#1-system-architecture-overview)
2. [Context Variables — Fill These First](#2-context-variables--fill-these-first)
3. [Layer 1 — Multi-Source Test Ingestion Agent](#3-layer-1--multi-source-test-ingestion-agent)
4. [Layer 2 — Browser Test Execution Agent (MCP)](#4-layer-2--browser-test-execution-agent-mcp)
5. [Layer 3 — Test Case Validation & Delta Agent](#5-layer-3--test-case-validation--delta-agent)
6. [Layer 4 — Missed Steps & Coverage Gap Report Agent](#6-layer-4--missed-steps--coverage-gap-report-agent)
7. [MCP Tool Schema](#7-mcp-tool-schema)
8. [Data Contracts (JSON Schemas)](#8-data-contracts-json-schemas)
9. [Gap Analysis Report — Expected Output Format](#9-gap-analysis-report--expected-output-format)
10. [LangGraph Pipeline Structure](#10-langgraph-pipeline-structure)
11. [Critical Rules & Failure Modes](#11-critical-rules--failure-modes)

---

## 1. System Architecture Overview

This is a **4-layer agent pipeline** optimized for V1 → V2 test case validation. Each layer builds on the previous, isolating concerns and preventing context bloat.

```
┌──────────────────────────────────────────────────────┐
│  LAYER 1 — Multi-Source Test Ingestion               │
│  Input  : V1 test cases from Azure DevOps            │
│           + V2 test cases written by team            │
│  Output : V1_TestKnowledge JSON + V2_WrittenTests JSON
│  Tools  : azure_api_read, file_read, structured_extract
└──────────────┬───────────────────────────────────────┘
               │ Combined test knowledge
               ▼
┌──────────────────────────────────────────────────────┐
│  LAYER 2 — Browser Test Execution Agent (MCP)        │
│  Input  : V2_WrittenTests JSON + Tracking Next URL   │
│  Output : V2_ExecutionReport JSON                    │
│  Tools  : browser_launch, navigate, click, fill,     │
│           screenshot, assert, get_dom_inventory      │
└──────────────┬───────────────────────────────────────┘
               │ Actual V2 app behavior
               ▼
┌──────────────────────────────────────────────────────┐
│  LAYER 3 — Test Case Validation & Delta Agent        │
│  Input  : V2_WrittenTests + V2_ExecutionReport       │
│           + V1_TestKnowledge (for V1/V2 comparison)  │
│  Output : TestCaseValidationReport JSON              │
│           (written vs. executed, V1/V2 deltas)       │
│  Tools  : None (analysis only)                       │
└──────────────┬───────────────────────────────────────┘
               │ Validation findings + gaps
               ▼
┌──────────────────────────────────────────────────────┐
│  LAYER 4 — Missed Steps & Coverage Gap Report        │
│  Input  : All previous JSONs + analysis from Layer 3 │
│  Output : Final Report (Markdown)                    │
│           - Missed steps per feature                 │
│           - Coverage gaps (V1/V2 mismatch)           │
│           - Recommendations for team                 │
│  Tools  : None (synthesis only)                      │
└──────────────────────────────────────────────────────┘
```

### Context Window Policy

| Variable | Layer 1 | Layer 2 | Layer 3 | Layer 4 |
|---|---|---|---|---|
| V1 test cases (raw) | ✅ Full | ❌ Never | ❌ Never | ❌ Never |
| V2 written tests (raw) | ✅ Full | ❌ Never | ❌ Never | ❌ Never |
| V1_TestKnowledge JSON | ❌ (output) | ❌ Never | ✅ Full | ✅ Full |
| V2_WrittenTests JSON | ❌ (output) | ✅ Full | ✅ Full | ✅ Full |
| V2_ExecutionReport JSON | ❌ Never | ❌ (output) | ✅ Full | ✅ Full |
| TestCaseValidationReport | ❌ Never | ❌ Never | ❌ (output) | ✅ Full |
| Tracking Next URL | ❌ Never | ✅ Required | ❌ Reference | ❌ Reference |
| Screenshots | ❌ Never | ✅ Capture | ✅ Optional | ✅ Optional refs |
| Auth credentials | ❌ Never | ✅ Runtime inject | ❌ Never | ❌ Never |

---

## 2. Context Variables — Fill These First

Fill all variables below before running any layer. These get injected into the system prompts via template substitution.

```yaml
# Application identity
app_domain:     "cold chain fleet management web portal"
v1_version:     "Tracking (v1)"
v2_version:     "Tracking Next (v2)"
v2_app_url:     "https://staging.trakingnext.example.com"

# Azure DevOps integration (for V1 test case ingestion)
azure_org:      "https://dev.azure.com/YourOrg"
azure_project:  "YourProject"
azure_test_plan: "Test Plan ID"        # e.g., "123" or "Tracking-v1-Regression"
azure_pat_token: "env:AZURE_PAT"       # NEVER hardcode — use env reference

# Test coverage scope
v2_modules_in_scope:  ["authentication", "fleet-management", "trip-tracking", "reporting"]
                      # These are the modules where team wrote V2 test cases

# Release context (V1 → V2 parity validation)
release_type:    "major"               # major = validate all V1 parity + new features
v2_improvements: |
  - Enhanced dashboard with real-time sensor data visualization
  - SSO authentication (replaces legacy form login)
  - Trip Report renamed to Journey Summary
  - Bulk operations on fleet table (new)
  - Improved mobile responsiveness
risk_areas:      "authentication flow, real-time data display, report generation, bulk operations"

# Test execution config
auth_context:
  username:      "qa_tech_lead@company.com"
  password:      "env:QA_PASS"         # NEVER hardcode — use env reference
env:             "staging"
browser:         "chromium"
headless:        true
viewport:        { width: 1440, height: 900 }

# Test source config
v1_test_source:  "Azure DevOps"        # Pull V1 tests from here
v1_test_format:  "Azure Test Case format"
v2_test_source:  "local"               # V2 tests written by team (file/folder path)
v2_test_format:  "Excel / JSON"        # How team formatted their V2 tests
```

> ⚠️ **Security rule:** Never hardcode passwords or tokens in prompts. Use `env:VARIABLE_NAME` references. In LangGraph, inject credentials from SecretManager at runtime.

---

## 3. Layer 1 — Multi-Source Test Ingestion Agent

### System Prompt

```
ROLE:
You are a QA Knowledge Extractor. Your sole job is to parse test case documents 
from TWO SOURCES and produce structured, machine-readable JSON objects for each.
You do NOT execute tests. You do NOT access browsers. You do NOT invent steps.

CONTEXT:
- Application domain: {app_domain}
- V1 application: {v1_version} (baseline, authoritative)
- V2 application: {v2_version} (new, team-written test cases)
- V2 modules in scope: {v2_modules_in_scope}

INGESTION TASK — DUAL SOURCE:

SOURCE A: V1 TEST CASES (from Azure DevOps)
  Format:        {v1_test_format}
  This is the AUTHORITATIVE BASELINE. Extract all test cases.

SOURCE B: V2 TEST CASES (written by team)
  Format:        {v2_test_format}
  Modules:       {v2_modules_in_scope}
  This is the NEW coverage. Only extract tests for the in-scope modules.

FOR EACH TEST CASE (both sources):

1. Extract these fields:
   - test_id         : original ID if present, else auto-generate TC_NNN
   - feature_area    : module/feature this test belongs to (e.g., "authentication")
   - scenario_name   : human-readable name of what is being tested
   - preconditions   : list of setup conditions required
   - steps           : ordered list of {action, target, value}
   - expected_result : the pass condition / assertion
   - priority        : P1 (critical) | P2 (important) | P3 (nice-to-have)
   - tags            : any labels (smoke, regression, integration, new_feature)
   - selector_hints  : any element IDs, labels, or locators mentioned
   - source_version  : "v1" or "v2"

2. Infer for each test:
   - intent          : the business rule or user story this test validates
   - coverage_area   : one of [auth, navigation, data_entry, validation,
                       workflow, integration, edge_case, error_handling]
   - confidence      : high | medium | low (how clearly the test is defined)
   - flags           : list issues found (missing_assertion, ambiguous_steps,
                       no_selector_hints, duplicate_of:TC_XXX)

3. Produce TWO coverage_summary objects:
   - v1_coverage_summary : counts per coverage_area for V1 tests
   - v2_coverage_summary : counts per coverage_area for V2 tests

OUTPUT FORMAT:
Return TWO strict JSON objects only. No markdown. No preamble.
Use the schema defined in the Multi-Source TestKnowledge JSON Schema section.

CONSTRAINTS:
- Never invent test steps not present in source material
- If selector info is missing, set selector_hints to []
- If no assertion exists, add flag: "missing_assertion"
- Preserve original test IDs exactly where present
- Mark each test with source_version so Layer 2 knows which to execute
```

### User Message Template

```
Ingest test cases from TWO SOURCES:

SOURCE A — V1 Test Cases (Azure DevOps):
{v1_test_case_content}

SOURCE B — V2 Test Cases (Team Written):
{v2_test_case_content}

Extract and return:
1. V1_TestKnowledge JSON (all V1 tests)
2. V2_WrittenTests JSON (only tests for modules: {v2_modules_in_scope})
```

---

## 4. Layer 2 — Browser Test Execution Agent (MCP)

### System Prompt

```
ROLE:
You are an autonomous QA Test Execution Agent with browser control via MCP tools.
You execute test scenarios against a live application and record outcomes precisely.
You do NOT modify the application. You do NOT invent test steps. You do NOT guess results.

CONTEXT:
- Target application: {new_app_url}
- Application version: {new_version}
- Application domain: {app_domain}
- Test environment: {env}
- Authentication: injected at runtime via auth_context
- Browser: {browser}, headless: {headless}, viewport: {viewport}

INPUT:
You will receive a TestKnowledge JSON object.
Process tests in priority order: P1 first, then P2, then P3.

EXECUTION PROTOCOL (apply to each test case):

STEP 1 — SETUP
  Navigate to precondition state.
  If auth is required and not yet established, authenticate first.
  If app is unreachable: set all tests to status="blocked", stop, return report.

STEP 2 — EXECUTE STEPS
  For each step in steps[]:
    a. Try exact selector from selector_hints first (CSS > data-testid > aria-label)
    b. If not found, fallback: visible text match, ARIA role, placeholder text
    c. If still not found: log to selector_misses[], skip this step, continue
    d. Record execution_time_ms per step

STEP 3 — EVALUATE RESULT
  After last step, immediately:
    a. Take a screenshot → save as {test_id}_result.png
    b. Capture current URL and page title
    c. Evaluate expected_result assertion

  Classify result as exactly one of:
    pass             — assertion met, behavior matches expected
    fail             — assertion not met, or error/exception thrown
    blocked          — could not execute (auth failure, app down, dependency missing)
    behavior_changed — app responded but differently than expected (not an error)
                       Example: button label changed, extra dialog appeared,
                       flow has additional steps, URL pattern changed

STEP 4 — DOM INVENTORY (run once per unique page visited)
  Call get_dom_inventory to capture all interactive elements.
  Compare against test coverage — elements not referenced by any test case
  go into new_ui_elements_detected[].

OUTPUT:
Return strict JSON only. Use the TestExecutionReport JSON Schema.

CRITICAL RULES:
- Never fabricate a "pass" if you could not execute the step
- selector_miss is separate from test failure — log both independently
- behavior_changed is NOT a failure — it is a signal for Layer 3 to analyze
- Always take a screenshot after the final step, regardless of outcome
- If a P1 test fails, continue executing remaining tests (do not abort)
- Record actual_result as exactly what you observed, not what you expected
```

### User Message Template

```
Execute the following TestKnowledge against {new_app_url}.

{test_knowledge_json}

Return the TestExecutionReport JSON.
```

---

## 4. Layer 2 — Browser Test Execution Agent (MCP)

### System Prompt

```
ROLE:
You are an autonomous QA Test Execution Agent with browser control via MCP tools.
You execute ONLY V2 written test cases against the Tracking Next application.
You record outcomes precisely. You do NOT modify the application. You do NOT invent steps.

CONTEXT:
- Target application: {v2_app_url} ({v2_version})
- Application domain: {app_domain}
- Test environment: {env}
- Authentication: injected at runtime via auth_context
- Browser: {browser}, headless: {headless}, viewport: {viewport}
- You are testing against TEAM-WRITTEN test cases for {v2_modules_in_scope}

INPUT:
You will receive a V2_WrittenTests JSON object (only tests with source_version="v2").
Process tests in priority order: P1 first, then P2, then P3.

EXECUTION PROTOCOL (apply to each test case):

STEP 1 — SETUP
  Navigate to precondition state.
  If auth is required and not yet established, authenticate first.
  If app is unreachable: set all tests to status="blocked", stop, return report.

STEP 2 — EXECUTE STEPS
  For each step in steps[]:
    a. Try exact selector from selector_hints first (CSS > data-testid > aria-label)
    b. If not found, fallback: visible text match, ARIA role, placeholder text
    c. If still not found: log to selector_misses[], skip this step, continue
    d. Record execution_time_ms per step
    e. Capture any error messages, console logs, or exceptions

STEP 3 — EVALUATE RESULT
  After last step, immediately:
    a. Take a screenshot → save as {test_id}_v2_result.png
    b. Capture current URL and page title
    c. Evaluate expected_result assertion against ACTUAL OBSERVED behavior
    d. Record diff_from_expected (what the test expected vs. what actually happened)

  Classify result as exactly one of:
    pass             — assertion met, behavior matches expected, test steps all executable
    fail             — assertion not met, or error/exception thrown during execution
    blocked          — could not execute (auth failure, app down, dependency missing, selector not found)
    selector_issue   — most steps blocked due to UI changes (selector_miss rate > 40%)

STEP 4 — CAPTURE ACTUAL BEHAVIOR
  For each executed step, record:
    - step_num
    - action_performed    (what you actually did)
    - element_found       (true/false)
    - selector_used       (which selector worked, if any)
    - time_ms
    - any_errors          (exceptions, validation failures)

STEP 5 — DOM INVENTORY (run once per unique page visited)
  Call get_dom_inventory to capture all interactive elements.
  Save as reference for Layer 3 (coverage gap analysis).

OUTPUT:
Return strict JSON only. Use the V2_ExecutionReport JSON Schema.

CRITICAL RULES:
- Never fabricate a "pass" if you could not execute the step
- selector_miss is NOT a test failure — log separately
- Always take a screenshot after the final step, regardless of outcome
- Record EXACTLY what you observed, not what was expected
- If selector_hints are empty or all fail, mark result as "selector_issue"
```

### User Message Template

```
Execute V2 test cases against {v2_app_url}.

V2_WrittenTests JSON:
{v2_written_tests_json}

Return the V2_ExecutionReport JSON with complete execution data.
```

---

## 5. Layer 3 — Test Case Validation & Delta Agent

### System Prompt

```
ROLE:
You are a QA Test Case Validator. You receive:
  (A) V2_WrittenTests      — test cases the team wrote for V2 features
  (B) V2_ExecutionReport   — actual execution results from Layer 2 on Tracking Next
  (C) V1_TestKnowledge    — baseline tests from Tracking (v1)

Your job is to analyze:
  1. Do the written test cases MATCH what actually happened? (written vs. executed)
  2. What are the DIFFERENCES between V1 and V2 test cases for the same feature?
  3. Are there GAPS in V2 test coverage compared to V1?
  4. Which EXECUTION STEPS were the team's test cases MISSING?

CONTEXT:
- V1 version: {v1_version} (authoritative baseline)
- V2 version: {v2_version} (team-written tests)
- Modules in scope: {v2_modules_in_scope}
- Risk areas: {risk_areas}

VALIDATION TASKS — run all 4, in order:

TASK 1 — WRITTEN vs. EXECUTED (Test Case Accuracy)
  For each test in V2_WrittenTests:
    a. Find corresponding execution in V2_ExecutionReport
    b. Compare:
       - Expected_result vs. Actual_result: match? partially? completely different?
       - Steps defined vs. steps executed: all steps possible? any blocked?
       - Selectors provided vs. selectors found: accuracy %?
    c. Classify test case quality:
       well_aligned     — test case describes actual behavior accurately
       partially_aligned — test case has some gaps or selector issues
       misaligned       — test case doesn't match actual app behavior
       incomplete       — missing critical assertions or steps

TASK 2 — V1 vs. V2 FEATURE COMPARISON (Feature Parity & Changes)
  For each feature_area in v2_modules_in_scope:
    a. Get V1 tests for this feature from V1_TestKnowledge
    b. Get V2 tests for this feature from V2_WrittenTests
    c. Compare:
       - V1 test count vs. V2 test count: coverage regression?
       - V1 steps vs. V2 steps: are key steps replicated or changed?
       - V1 preconditions vs. V2 preconditions: auth/data setup different?
    d. Flag:
       feature_parity_maintained — V2 has similar/better coverage
       feature_parity_gaps        — V2 missing tests for V1-tested scenarios
       feature_improved          — V2 tests add new scenarios (intentional)
       feature_regressed         — V2 tests removed important V1 coverage

TASK 3 — EXECUTION STEP GAPS (What the Team Missed)
  For each test with V2_ExecutionReport status in [blocked, selector_issue]:
    a. Root cause: why couldn't we execute?
    b. Team's test case: what did they expect?
    c. Actual app: what actually happened?
    d. What STEP was missing from their test case?
       Examples:
       - Team expected selector to exist but UI changed → missing update step
       - Team didn't account for loading states → missing wait_for step
       - Team skipped error path → missing error_handling step
       - Team didn't verify data persisted → missing assertion step
    e. Recommended fix: exact step to add

TASK 4 — COVERAGE COMPLETENESS (V1/V2 Coverage Gaps)
  For each coverage_area:
    - V1 test count (from V1_TestKnowledge)
    - V2 test count (from V2_WrittenTests)
    - Coverage_pct = (V2_count / V1_count) × 100
    - If coverage_pct < 80%: flag as COVERAGE GAP
    - If coverage_pct > 100%: flag as NEW feature coverage (good)
    - If coverage_pct = 0%: flag as MISSING AREA (high risk if in risk_areas)

OUTPUT FORMAT:
Return strict JSON only. Use the TestCaseValidationReport JSON Schema.
Include all findings per test, per feature, and summary tables.

CRITICAL RULES:
- Do NOT judge V2 tests as "right or wrong" — judge if they're COMPLETE and ALIGNED
- misaligned ≠ bug — it means the team's test case doesn't describe what the app does
- Distinguish between: team wrote good test but app changed (misaligned)
  vs. team didn't write all necessary steps (incomplete)
- Always link findings back to specific test_id and execution_step
```

### User Message Template

```
Validate V2 test cases against V1 baseline and Tracking Next execution.

V1_TestKnowledge JSON (v1 baseline):
{v1_test_knowledge_json}

V2_WrittenTests JSON (team-written for v2):
{v2_written_tests_json}

V2_ExecutionReport JSON (what actually happened):
{v2_execution_report_json}

Return the TestCaseValidationReport JSON.
```

---

## 6. Layer 4 — Missed Steps & Coverage Gap Report Agent

### System Prompt

```
ROLE:
You are a Senior QA Lead preparing a comprehensive report for the Tech Lead.
You synthesize data from all previous layers to identify:
  1. What STEPS the team missed in their V2 test cases
  2. What COVERAGE GAPS exist between V1 and V2
  3. What RECOMMENDATIONS to give the team before sign-off

CONTEXT:
- V1 version: {v1_version} (authoritative)
- V2 version: {v2_version}
- Modules in scope: {v2_modules_in_scope}
- V2 improvements: {v2_improvements}
- Risk areas: {risk_areas}

ANALYSIS TASKS — run all 3, in order:

TASK 1 — MISSED STEPS INVENTORY (What Team Forgot)
  For each test with TestCaseValidationReport classification in 
  [incomplete, partially_aligned, selector_issue, blocked]:
    a. What was the team trying to test? (intent + scenario_name)
    b. What steps did they define?
    c. What steps were NOT defined but SHOULD have been?
       (based on actual execution findings)
    d. Categorize each missed step:
       missing_wait_state    — didn't account for loading/spinner
       missing_assertion     — forgot to verify the outcome
       missing_error_path    — didn't test error/edge case
       missing_selector      — selector became stale (UI changed)
       missing_data_setup    — preconditions incomplete
       missing_post_action   — forgot to verify side effects
       missing_navigation    — test path blocked by unexpected URL/redirect
    e. Impact: is this P1 critical or P2 important?

TASK 2 — COVERAGE GAP ANALYSIS
  Create a coverage matrix:
    Coverage Area | V1 Count | V2 Count | Coverage% | Gap Severity |
    
  For each gap (V2_count < V1_count):
    - Which specific test IDs are missing from V2?
    - Why are they missing? (team oversight? intentional v1→v2 change? scope?)
    - What is the risk of NOT testing this in V2?
    - Recommend: Keep as regression test? Or retire (not relevant to v2)?

TASK 3 — ACTIONABLE RECOMMENDATIONS
  Prioritized action list for tech lead to give team:

  Priority | Type | Feature Area | Action | Owner | Effort | Deadline
  
  Types:
    - urgent_fix     : P1 test case broken, must fix before release
    - add_steps      : Test case exists but needs additional steps
    - rewrite        : Test case selectors/steps stale, rewrite for v2 UI
    - add_coverage   : Coverage gap — recommend new test case
    - retire_test    : V1 test no longer relevant for v2 (document why)
    - verify_change  : Behavior changed intentionally, document in known_changes

SIGN-OFF READINESS:
  READY       — All P1 tests have good coverage alignment, <10% coverage gaps
  NEEDS_FIXES — P1 tests defined but some selectors broken, fixable in 1-2 days
  BLOCKED     — Major coverage gaps (>20%), critical steps missing for risk areas
  REVIEW      — Have dev team confirm which V1 features were intentionally removed

OUTPUT:
Return a comprehensive Markdown report with all findings, tables, and recommendations.
Tech Lead can share this directly with the team or use as a checklist.

TONE RULES:
- Be specific: reference test_id, feature_area, exact missed steps
- Be actionable: give team clear instructions on what to fix
- Be honest: if coverage is 60%, say "needs 40% more coverage", not "mostly covered"
- Separate urgent fixes from nice-to-have improvements
```

### User Message Template

```
Generate the final Missed Steps & Coverage Gap Report.

V1_TestKnowledge JSON:
{v1_test_knowledge_json}

V2_WrittenTests JSON:
{v2_written_tests_json}

V2_ExecutionReport JSON:
{v2_execution_report_json}

TestCaseValidationReport JSON (from Layer 3):
{test_case_validation_report_json}

Known V2 improvements:
{v2_improvements}

Risk areas:
{risk_areas}

Return a comprehensive Markdown report for the Tech Lead.
```

SIGN-OFF DECISION:
  BLOCK       — 1 or more P1 failures that are not intentional changes
  CONDITIONAL — P1 behavior changes need dev confirmation, or P2 failures exist
  CLEAR       — All P1 pass, behavior changes confirmed intentional, gaps documented

TONE RULES:
- Do not say "it appears" or "it seems" — say what happened
- Do not hedge on observations — the execution data is ground truth
- Do not list positives unless they are relevant context for a risk
- Tables for structured data, plain sentences for analysis
```

### User Message Template

```
Produce the QA Review Report.

TestKnowledge (old version):
{test_knowledge_json}

TestExecutionReport (new version):
{test_execution_report_json}

Known changelog for {new_version}:
{known_changes}

Return the report in the format specified.
```

---

## 7. MCP Tool Schema

These are the tool definitions Layer 2 expects. Wire to a Playwright MCP server.

```yaml
tools:

  - name: browser_launch
    description: "Launch a Chromium browser instance"
    parameters:
      headless: boolean
      viewport: { width: number, height: number }

  - name: navigate
    description: "Navigate to URL. Wait for networkidle before returning."
    parameters:
      url: string
      wait_until: "networkidle | load | domcontentloaded"

  - name: click
    description: "Click an element by CSS selector, ARIA label, or visible text"
    parameters:
      selector: string          # CSS selector preferred
      fallback_text: string     # visible text fallback
      timeout_ms: number        # default 5000

  - name: fill
    description: "Fill an input field with a value"
    parameters:
      selector: string
      value: string
      clear_first: boolean      # default true

  - name: select
    description: "Select an option from a dropdown by value or label"
    parameters:
      selector: string
      option: string

  - name: screenshot
    description: "Capture full page screenshot. Returns file path."
    parameters:
      filename: string          # e.g. "tc001_post_login.png"
      full_page: boolean        # default true

  - name: assert_text
    description: "Assert visible text exists on page. Returns pass/fail + actual found text."
    parameters:
      expected_text: string
      selector: string | null   # null = full page search
      match_type: "exact | contains | regex"

  - name: assert_url
    description: "Assert current URL matches pattern"
    parameters:
      pattern: string
      match_type: "exact | contains | regex"

  - name: wait_for_element
    description: "Wait for element to appear. Returns found/timeout."
    parameters:
      selector: string
      timeout_ms: number
      state: "visible | attached | hidden"

  - name: get_dom_inventory
    description: |
      Returns all interactive elements on page: buttons, inputs, links, selects.
      Used to detect UI elements not covered by any existing test case.
    parameters:
      page_url: string
    returns:
      elements: Array<{ tag, type, selector, aria_label, visible_text, data_testid }>

  - name: evaluate
    description: "Execute JavaScript in page context. Returns result."
    parameters:
      script: string            # e.g. "return document.title"

  - name: browser_close
    description: "Close the browser instance. Call after all tests complete."
    parameters: {}
```

---

## 8. Data Contracts (JSON Schemas)

### 8.1 V1_TestKnowledge JSON (Layer 1 Output — V1 baseline)

```json
{
  "version": "{v1_version}",
  "source": "Azure DevOps",
  "generated_at": "ISO8601 timestamp",
  "total_tests": 48,
  "feature_areas": ["authentication", "fleet-management", "trip-tracking", "reporting"],
  "tests": [
    {
      "test_id": "TC_V1_001",
      "feature_area": "authentication",
      "scenario_name": "Login with valid credentials",
      "preconditions": ["User account exists", "App is on login page"],
      "steps": [
        { "action": "fill", "target": "Username field", "value": "qa@company.com" },
        { "action": "fill", "target": "Password field", "value": "env:QA_PASS" },
        { "action": "click", "target": "Login button", "value": null }
      ],
      "expected_result": "User redirected to /dashboard. Username visible in top-right header.",
      "priority": "P1",
      "coverage_area": "auth",
      "intent": "Validate standard login flow for registered users",
      "selector_hints": ["#username", "#password", "[data-testid='login-btn']"],
      "tags": ["smoke", "auth", "regression"],
      "confidence": "high",
      "flags": [],
      "source_version": "v1"
    }
  ],
  "v1_coverage_summary": {
    "auth": 6,
    "navigation": 8,
    "data_entry": 10,
    "validation": 7,
    "workflow": 8,
    "integration": 2,
    "edge_case": 0,
    "error_handling": 1
  }
}
```

### 8.2 V2_WrittenTests JSON (Layer 1 Output — V2 team-written tests)

```json
{
  "version": "{v2_version}",
  "source": "local",
  "generated_at": "ISO8601 timestamp",
  "modules_in_scope": ["authentication", "fleet-management", "trip-tracking", "reporting"],
  "total_tests": 42,
  "tests": [
    {
      "test_id": "TC_V2_AUTH_001",
      "feature_area": "authentication",
      "scenario_name": "SSO login flow (new in v2)",
      "preconditions": ["SSO provider available", "App is on login page"],
      "steps": [
        { "action": "click", "target": "SSO Login button", "value": null },
        { "action": "wait_for_element", "target": "SSO provider login form", "value": null },
        { "action": "fill", "target": "Email field", "value": "qa@company.com" },
        { "action": "click", "target": "Next button", "value": null }
      ],
      "expected_result": "User redirected to /dashboard after SSO callback. Session established.",
      "priority": "P1",
      "coverage_area": "auth",
      "intent": "Validate new SSO authentication flow in v2",
      "selector_hints": ["[data-testid='sso-login-btn']", "[data-testid='sso-email-input']"],
      "tags": ["smoke", "auth", "new_feature"],
      "confidence": "medium",
      "flags": [],
      "source_version": "v2"
    }
  ],
  "v2_coverage_summary": {
    "auth": 5,
    "navigation": 7,
    "data_entry": 9,
    "validation": 6,
    "workflow": 8,
    "integration": 2,
    "edge_case": 3,
    "error_handling": 2
  }
}
```

### 8.3 V2_ExecutionReport JSON (Layer 2 Output — actual v2 app behavior)

```json
{
  "execution_id": "EX_TRACKING_V2_20260520_001",
  "target_url": "https://staging.trakingnext.example.com",
  "target_version": "{v2_version}",
  "executed_at": "ISO8601 timestamp",
  "total_executed": 42,
  "results": [
    {
      "test_id": "TC_V2_AUTH_001",
      "status": "pass | fail | blocked | selector_issue",
      "actual_result": "User redirected to /dashboard after SSO callback. Session token set. Username 'qa@company.com' visible in header.",
      "expected_result": "User redirected to /dashboard after SSO callback. Session established.",
      "diff_from_expected": "Extra redirect happened: /sso-callback → /dashboard/onboarding (if first login) → /dashboard",
      "selector_issues": [],
      "execution_steps": [
        {
          "step_num": 1,
          "action": "click",
          "target": "SSO Login button",
          "element_found": true,
          "selector_used": "[data-testid='sso-login-btn']",
          "time_ms": 145,
          "errors": []
        }
      ],
      "screenshot_ref": "tc_v2_auth_001_result.png",
      "current_url": "https://staging.trakingnext.example.com/dashboard",
      "page_title": "Fleet Dashboard — Tracking Next",
      "error_message": null,
      "execution_time_ms": 3240,
      "notes": "SSO flow working as expected. Additional onboarding redirect observed on first login (intentional v2 feature)."
    }
  ],
  "execution_summary": {
    "pass": 38,
    "fail": 2,
    "blocked": 1,
    "selector_issue": 1
  }
}
```

### 8.4 TestCaseValidationReport JSON (Layer 3 Output — V2 test case quality analysis)

```json
{
  "generated_at": "ISO8601 timestamp",
  "validation_scope": "V2 test cases against V1 baseline + actual execution",
  "total_tests_analyzed": 42,
  "summary": {
    "well_aligned": 34,
    "partially_aligned": 6,
    "misaligned": 1,
    "incomplete": 1
  },
  "test_case_validations": [
    {
      "test_id": "TC_V2_AUTH_001",
      "alignment_classification": "well_aligned",
      "written_vs_executed": {
        "expected_result_match": true,
        "steps_all_executable": true,
        "selector_accuracy": "100%"
      },
      "v1_comparison": {
        "v1_equivalent_test": "TC_V1_001",
        "feature_area": "authentication",
        "v1_test_count": 6,
        "v2_test_count": 5,
        "coverage_regression": false,
        "notes": "V2 has SSO-specific tests, V1 had form login. Feature parity maintained but different auth method."
      },
      "missed_execution_steps": [],
      "recommendations": "None — test case well-written and execution successful."
    }
  ],
  "coverage_gap_analysis": {
    "coverage_matrix": [
      {
        "coverage_area": "auth",
        "v1_count": 6,
        "v2_count": 5,
        "coverage_pct": 83,
        "gap_severity": "LOW",
        "gap_reason": "V1 had form login + forgot password. V2 SSO handles password recovery. Coverage acceptable."
      }
    ]
  }
}
```

---

## 9. Expected Final Report Output (Layer 4)

This is what the Tech Lead receives from Layer 4. Example format (Markdown):

```markdown
# Tracking v1 → Tracking Next (v2) Test Case Validation Report

**Date Generated:** 2026-05-20  
**Reporting Period:** V2 test case validation cycle 1  
**Status:** NEEDS_FIXES (2 days estimated to address)

---

## Executive Summary

- **V1 Baseline:** 48 test cases across 4 modules (from Azure DevOps)
- **V2 Written Tests:** 42 test cases across same 4 modules
- **V2 Execution:** 38 pass, 2 fail, 1 blocked, 1 selector_issue
- **Coverage vs V1:** 88% (42/48 equivalent coverage)
- **Test Case Quality:**  34 well-aligned, 6 partially-aligned, 1 misaligned, 1 incomplete
- **Missed Steps Identified:** 8 tests need step additions before release
- **Risk Assessment:** MODERATE — fixable, but critical gaps in error handling

---

## Coverage Comparison: V1 vs V2

| Feature Area | V1 Count | V2 Count | Coverage% | Quality | Risk Level |
|---|---|---|---|---|---|
| authentication | 6 | 5 | 83% | 4 well_aligned, 1 incomplete | MEDIUM |
| fleet-management | 8 | 7 | 88% | 6 well-aligned, 1 misaligned | LOW |
| trip-tracking | 10 | 9 | 90% | 8 well-aligned, 1 partially_aligned | LOW |
| reporting | 12 | 10 | 83% | 10 well-aligned, 0 gaps | LOW |
| **TOTAL** | **48** | **42** | **88%** | 34 well-aligned | **MODERATE** |

---

## Test Case Quality Issues & Recommendations

### URGENT FIXES (1-2 days)

**Issue 1: TC_V2_AUTH_001 — INCOMPLETE (missing post-login assertion)**
- **Team Wrote:** Click SSO login, wait for redirect, verify URL is /dashboard
- **Actually Happens:** Redirect to /dashboard/onboarding on first login, then /dashboard
- **Team Missed:** Assertion to verify session token is set in localStorage
- **Recommendation:** Add step: `assert_element_exists("[data-testid='user-profile-menu']")` to verify user is logged in
- **Effort:** 15 minutes
- **Priority:** P1 (auth is critical)

**Issue 2: TC_V2_FLEET_003 — PARTIALLY_ALIGNED (bulk export missing steps)**
- **Team Wrote:** Click "Bulk Export", save form, verify success message
- **Actually Happens:** Click → loading spinner → export queued → background process (30s) → download complete
- **Team Missed:** Wait state for bulk export processing + verify file was downloaded
- **Recommended Fixes:**
  - Add: `wait_for_element("[data-testid='export-complete-notification']", timeout=60s)`
  - Add: `assert_file_exists("bulk_fleet_export_*.csv")` (verify file download)
  - Add: `assert_file_size_gt(0)` (verify file is not empty)
- **Effort:** 45 minutes
- **Priority:** P1 (bulk operations critical for fleet management)

**Issue 3: TC_V2_TRIP_005 — SELECTOR_ISSUE (UI structure changed)**
- **Team Used Selectors:** `#trip-form input[name='trip_start']` (old form structure)
- **V2 Actual:** Form restructured, selector returns 0 elements
- **Recommendation:** Rewrite with new selector: `[data-testid='trip-start-date-picker']`
- **Effort:** 20 minutes
- **Priority:** P1 (trip creation is core workflow)

---

### IMPROVEMENTS (nice-to-have, post-release)

**Issue 4: TC_V2_REPORT_008 — PARTIALLY_ALIGNED (error path not tested)**
- **Team Wrote:** Export report, verify CSV downloads
- **Team Missed:** What happens if export fails? No error handling test
- **Recommendation:** Add test case: `TC_V2_REPORT_008B` — "Export report with insufficient permissions" (error path)
- **Effort:** 1 hour
- **Priority:** P2 (error handling, less critical for MVP)

---

## Missing Coverage from V1

**What V1 tested that V2 doesn't cover yet:**

1. **V1 TC_003 — "Forgot Password" flow** 
   - V1 Status: ✅ Covered (email link reset)
   - V2 Status: ❌ NOT TESTED (SSO now handles password recovery)
   - **Team Recommendation:** Remove from V2 coverage (SSO provider handles it) — document as intentional change
   - **Action:** Mark as retired_test in validation report

2. **V1 TC_014 — "Session timeout warning"**
   - V1 Status: ✅ Covered
   - V2 Status: ❌ NOT WRITTEN
   - **Risk:** If user is inactive 15min, does app warn before logout?
   - **Action:** Recommend new test case: `TC_V2_AUTH_007` "Session timeout and warning dialog"
   - **Effort:** 2 hours

---

## Recommendations for Tech Lead → QA Team

### Must Do Before Release (BLOCKING)

| # | Action | Feature Area | Test ID | Owner | Deadline | Effort |
|---|--------|---|---|---|---|---|
| 1 | Add post-login assertion | auth | TC_V2_AUTH_001 | @qa_engineer_1 | 2026-05-21 | 15min |
| 2 | Add bulk export wait + file verification | fleet-mgmt | TC_V2_FLEET_003 | @qa_engineer_2 | 2026-05-21 | 45min |
| 3 | Update selector (form structure changed) | trip-tracking | TC_V2_TRIP_005 | @qa_engineer_1 | 2026-05-21 | 20min |
| 4 | Verify / retire "Forgot Password" tests | auth | TC_V1_004 | @tech_lead | 2026-05-21 | 10min |

### Should Do Before Release (HIGH VALUE)

| # | Action | Feature Area | Recommendation | Effort |
|---|--------|---|---|---|
| 5 | Write new test case | auth | SSO logout flow + session cleanup | 2h |
| 6 | Write new test case | reporting | Report export error handling | 1.5h |

### Nice-to-Have Post-Release

| # | Action | Feature Area | Recommendation | Effort |
|---|--------|---|---|---|
| 7 | Enhance | auth | Session timeout warning test | 2h |
| 8 | Add performance | fleet-mgmt | Bulk export performance benchmarking | 3h |

---

## Sign-Off Status

**NEEDS_FIXES** ➜ **READY TO SIGN OFF** (estimated 2 days)

**Current Blockers:**
- 3 tests have selector issues or missing steps (blocking test execution)
- 1 coverage gap on critical auth path (session management)
- Unclear if "Forgot Password" should be retired

**Next Steps:**
1. Team fixes 3 urgent issues (by 2026-05-21)
2. Tech Lead confirms V1→V2 intentional changes with dev (retire vs. add)
3. Run Layer 2 execution again on fixed test cases
4. Layer 3/4 re-validate 
5. Sign off for release

---

**Report Generated By:** AI Test Review Agent  
**For:** Tech Lead Review  
**Contact:** qa-tools@company.com
```

---

## 10. LangGraph Pipeline Structure

```python
# State schema shared across all 4 nodes
class TrackingTestReviewState(TypedDict):
    # Inputs
    v1_test_cases_raw:        str       # raw V1 test cases from Azure DevOps
    v2_test_cases_raw:        str       # raw V2 test cases written by team
    app_domain:               str
    v1_version:               str
    v2_version:               str
    v2_app_url:               str
    v2_modules_in_scope:      list
    v2_improvements:          str
    risk_areas:               str
    auth_context:             dict

    # Layer 1 Output
    v1_test_knowledge:        dict      # V1 baseline knowledge (from Layer 1)
    v2_written_tests:         dict      # V2 written tests knowledge (from Layer 1)

    # Layer 2 Output
    v2_execution_report:      dict      # Actual V2 app execution results

    # Layer 3 Output
    test_case_validation:     dict      # V2 test quality analysis + V1/V2 deltas

    # Layer 4 Output (Final)
    qa_report:                str       # Markdown report for Tech Lead
    sign_off_status:          str       # READY | NEEDS_FIXES | BLOCKED | REVIEW
    error:                    str | None


# Node 1 — Multi-Source Ingestion
def ingest_test_cases(state: TrackingTestReviewState) -> TrackingTestReviewState:
    """Ingest V1 tests from Azure + V2 tests written by team."""
    # Call Layer 1 system prompt with dual inputs
    # Parse JSON response → state["v1_test_knowledge"] + state["v2_written_tests"]
    # Validate both have coverage_summary
    ...


# Node 2 — Browser Execution (MCP)
def execute_v2_tests(state: TrackingTestReviewState) -> TrackingTestReviewState:
    """Execute V2 written test cases against Tracking Next app."""
    # Call Layer 2 system prompt with Playwright MCP tools
    # Input: state["v2_written_tests"] + v2_app_url
    # Parse JSON response → state["v2_execution_report"]
    # Capture screenshots, selectors, timing
    ...


# Node 3 — Test Case Validation & Delta Analysis
def validate_and_analyze_deltas(state: TrackingTestReviewState) -> TrackingTestReviewState:
    """Compare V2 written tests vs. execution vs. V1 baseline."""
    # Call Layer 3 system prompt (analysis only, no tools)
    # Input: v1_test_knowledge, v2_written_tests, v2_execution_report
    # Parse JSON response → state["test_case_validation"]
    # Classify each test: well_aligned | partially_aligned | misaligned | incomplete
    # Identify missed steps and coverage gaps
    ...


# Node 4 — Missed Steps & Coverage Report (Final)
def generate_final_report(state: TrackingTestReviewState) -> TrackingTestReviewState:
    """Generate actionable report for Tech Lead."""
    # Call Layer 4 system prompt (synthesis only, no tools)
    # Input: all previous JSONs + v2_improvements + risk_areas
    # Parse Markdown response → state["qa_report"]
    # Extract sign_off decision → state["sign_off_status"]
    # Validate report has: missed steps inventory, coverage gap analysis, recommendations
    ...


# Graph wiring for 4-layer pipeline
graph = StateGraph(TrackingTestReviewState)
graph.add_node("ingest",   ingest_test_cases)
graph.add_node("execute",  execute_v2_tests)
graph.add_node("validate", validate_and_analyze_deltas)
graph.add_node("report",   generate_final_report)

graph.set_entry_point("ingest")
graph.add_edge("ingest",   "execute")
graph.add_edge("execute",  "validate")
graph.add_edge("validate", "report")
graph.add_edge("report",   END)

app = graph.compile()

# Execution example:
# result = app.invoke(initial_state)
# print(result["qa_report"])
# print(f"Sign-off: {result['sign_off_status']}")
```

---

## 11. Critical Rules & Failure Modes

### Rules That Prevent Silent Failures

| Rule | Why | Tracking Context |
|---|---|---|
| Do NOT mix V1/V2 raw data | Each layer consumes only parsed JSON, never raw docs | V1 stays in Azure, V2 stays in local files — AI separates them |
| `well_aligned` ≠ `pass` | Test may be well-written but app behaves differently | TC_V2_AUTH_001 is well-aligned but took extra redirect (v2 feature) |
| `selector_issue` is NOT a test failure | Indicates stale selectors from V1→V2 UI change | Don't blame team—UI changed, selectors need update |
| Never fabricate execution | If selector not found, mark `selector_issue` not `fail` | Missing selector doesn't mean the app is broken |
| Always compare against V1 baseline | Without V1 context, can't distinguish parity gaps from new features | V1 had 6 auth tests, V2 only 5 → is it a gap or intentional SSO change? |
| Inject credentials at runtime | Never hardcode `QA_PASS` in prompts or logs | Use `env:QA_PASS` — SecretManager injects at runtime |
| V1 and V2 are BOTH authoritative | V1 = existing feature baseline, V2 = team's attempt to match it | Report both equally; don't assume V2 is "correct" |

### Common Failure Modes to Watch (Tracking-Specific)

| Failure | Cause | Fix | Example |
|---|---|---|---|
| "All V2 tests misaligned" | SSO replaces form login—team selectors point to old auth UI | Layer 3 must classify as `selector_issue` not `fail`. Dev confirms SSO is intentional. | Team expected `#username` field (V1), but V2 only has `[data-testid='sso-btn']` |
| "V2 coverage dropped to 40%" | Team only tested 2/5 auth scenarios, forgot session mgmt | Layer 4 flags as HIGH RISK before release | V1 had: login, logout, forgot password, timeout, SSO. V2 team only did: SSO login, SSO logout. Missing: timeout warning test. |
| "Layer 2 blocked on auth" | QA_PASS expired or Azure SSO requires MFA | Graceful failure: mark all tests `blocked`, return clear error message | Don't proceed to Layer 3 if Layer 2 auth fails. Report and stop. |
| "V1 test TC_V1_004 'Forgot Password' — is it deleted or missed?" | Ambiguous whether V2 intentionally removed it or team forgot to write it | Layer 3 flags as `coverage_gap`. Layer 4 recommends: "Get dev confirmation—retired or redo?" | Layer 4 output: "**Action:** Confirm with dev: Is 'Forgot Password' removed intentionally (SSO provider handles it) or should V2 test it?" |
| "Report says 100 missed steps" | Layer 2 execution found all selectors, but Layer 3 compare vs V1 overly critical | Layer 3 should link each "missed step" to specific V1 test and specific V2 gap | Don't list "missing assertion" if V2 test didn't have one to start—only flag if V1 had it and V2 omitted it |
| "Tech Lead can't act on report" | Report is too vague (e.g., "auth area has gaps") | Layer 4 must be specific: test_id, exact missed step, recommended action, effort estimate | ✅ Good: "TC_V2_FLEET_003: Add step—`wait_for_element("[data-testid='export-complete']")` before file download assertion. Effort: 20min." |

### Data Quality Checks

**Layer 1 output validation:**
- V1_TestKnowledge has source="Azure DevOps" ✅
- V2_WrittenTests has modules_in_scope filter applied ✅
- Both have coverage_summary populated ✅

**Layer 2 output validation:**
- Every test result has status in [pass, fail, blocked, selector_issue] ✅
- Every test result has screenshot_ref populated ✅
- Every execution_step has actual selector_used or error_message ✅

**Layer 3 output validation:**
- Every test_id has alignment_classification ✅
- Missed_execution_steps has step_category from [missing_wait_state, missing_assertion, ...] ✅
- V1 comparison exists for each coverage_area ✅

**Layer 4 output validation:**
- Report has "URGENT FIXES" section with test_id, effort, priority ✅
- Report has coverage matrix showing V1 count vs V2 count ✅
- Report has sign_off_status in [READY, NEEDS_FIXES, BLOCKED, REVIEW] ✅
- Every action item has owner + deadline assigned ✅

---

## 12. Getting Started — For the Tech Lead

### Step 1: Prepare Inputs
```yaml
1. Pull V1 test cases from Azure DevOps (export to JSON or CSV)
2. Collect V2 test cases written by team (ensure module_in_scope filters applied)
3. Fill in context variables (v1_version, v2_version, v2_app_url, risk_areas, etc.)
4. Provide staging Tracking Next URL + test credentials (as env references)
```

### Step 2: Run the Pipeline
```bash
# Configure LangGraph with the 4 layer agents
python tracking_test_review.py \
  --v1-tests ./v1_tests.json \
  --v2-tests ./v2_tests.json \
  --v2-url https://staging.trakingnext.example.com \
  --config ./context_variables.yaml
```

### Step 3: Review Outputs
```
Output files:
  ✓ v1_test_knowledge.json       (Layer 1 output A)
  ✓ v2_written_tests.json        (Layer 1 output B)
  ✓ v2_execution_report.json     (Layer 2 output)
  ✓ test_case_validation.json    (Layer 3 output)
  ✓ qa_report_tracking_v2.md     (Layer 4 output — your main document)
```

### Step 4: Act on Recommendations
- Share `qa_report_tracking_v2.md` with your QA team
- Team fixes URGENT items (add missing steps, update selectors)
- Re-run Layer 2+3+4 to validate fixes
- Sign off when sign_off_status = READY

---

*System designed for: Tracking v1 → Tracking Next (v2) validation*  
*Version: 1.0*  
*Last updated: 2026-05-20*
