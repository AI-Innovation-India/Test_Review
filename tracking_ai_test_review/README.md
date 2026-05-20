# Tracking AI Test Review System

**4-layer LangGraph pipeline for validating V2 test cases against V1 baseline**

Autonomous AI test review system that learns from Tracking v1 test cases (from Azure DevOps), executes V2 written test cases against Tracking Next (v2) app, validates coverage gaps, and identifies missing test steps.

---

## 📋 Quick Overview

**Your Problem:**
- V1 (Tracking) has authoritative test cases in Azure DevOps
- Team wrote V2 (Tracking Next) test cases based on V1
- You can't manually review all V2 tests to ensure they're complete and accurate
- Need to validate: which test steps did the team miss? Are there coverage gaps? Do tests actually match the app behavior?

**Our Solution:**
- **Layer 1:** Ingest V1 tests from Azure + V2 written tests from team → extract structured test knowledge
- **Layer 2:** Execute V2 test cases against Tracking Next app using Playwright MCP → capture actual behavior
- **Layer 3:** Compare V2 written tests vs. actual execution vs. V1 baseline → identify misalignments and gaps
- **Layer 4:** Generate actionable report for you → list exactly what team missed and what to fix

**Output:** A Markdown report you can share with your QA team with:
- Urgent fixes (P1, blocking) with exact actions and effort estimates
- Coverage gaps compared to V1
- Missing test steps for each scenario
- Sign-off status: `READY` | `NEEDS_FIXES` | `BLOCKED` | `REVIEW`

---

## 🛠️ Setup

### Prerequisites

- Python 3.10+
- Azure OpenAI API access (GPT-4 deployment)
- GitHub Copilot (optional, for development assistance)
- Playwright installed for browser automation

### 1. Clone / Download Project

```bash
cd d:\Test Review
# (project already created in tracking_ai_test_review/)
```

### 2. Install Dependencies

```bash
pip install -r requirements.txt
```

### 3. Configure Azure OpenAI

**Copy and fill `.env` file:**
```bash
cp .env.example .env
```

Edit `.env` with your Azure OpenAI details:
```env
AZURE_OPENAI_API_KEY=your-key-here
AZURE_OPENAI_ENDPOINT=https://your-resource.openai.azure.com/
AZURE_OPENAI_DEPLOYMENT_NAME=gpt-4
```

### 4. Configure Pipeline Context

**Copy and fill `config.yaml`:**
```bash
cp config.yaml.example config.yaml
```

Edit `config.yaml` with your application details:
```yaml
v1_version: "Tracking (v1)"
v2_version: "Tracking Next (v2)"
v2_app_url: "https://staging.trakingnext.example.com"
risk_areas: "authentication flow, report generation, bulk operations"
```

### 5. Prepare Test Cases

**V1 Tests:** Export from Azure DevOps as JSON or CSV → save as `v1_tests.json`

**V2 Tests:** Gather team-written test cases → save as `v2_tests.json`

Format should include:
- test_id
- feature_area
- scenario_name
- preconditions
- steps (with action, target, value)
- expected_result
- priority (P1, P2, P3)
- tags

---

## 🚀 Running the Pipeline

```bash
python run.py \
  --v1-tests ./v1_tests.json \
  --v2-tests ./v2_tests.json \
  --config ./config.yaml \
  --output-dir ./results
```

**Output files:**
- `report_EX_TRACKING_*.md` — Main report for Tech Lead
- `state_EX_TRACKING_*.json` — Full execution state (debugging)

---

## 📊 Architecture

### Layer 1: Multi-Source Test Ingestion
- **Input:** V1 tests (Azure DevOps) + V2 written tests (team files)
- **Output:** Structured JSON with test metadata, coverage areas, quality flags
- **Agent:** Parses both sources, normalizes format, extracts test intent

### Layer 2: Browser Test Execution (MCP)
- **Input:** V2 written tests + Tracking Next staging URL
- **Output:** Execution report with pass/fail/blocked/selector_issue status
- **Agent:** Runs each V2 test via Playwright, captures screenshots, records actual behavior

### Layer 3: Test Case Validation & Delta Analysis
- **Input:** V1 baseline + V2 written tests + V2 execution results
- **Output:** Validation report classifying each test (well_aligned | partially_aligned | misaligned | incomplete)
- **Agent:** Compares expected vs. actual, identifies missed steps, finds coverage gaps

### Layer 4: Missed Steps & Coverage Report
- **Input:** All previous layer outputs
- **Output:** Actionable Markdown report with recommendations
- **Agent:** Synthesizes findings, prioritizes fixes, estimates effort, recommends actions

---

## 📝 Example Report Output

```markdown
# Tracking v1 → Tracking Next (v2) Test Case Validation Report

## Executive Summary
- V1 Baseline: 48 tests
- V2 Written: 42 tests
- V2 Execution: 38 pass, 2 fail, 1 blocked, 1 selector_issue
- Coverage vs V1: 88%
- **Status:** NEEDS_FIXES (2 days estimated)

## URGENT FIXES (1-2 days)

| Test ID | Issue | Action | Effort |
|---------|-------|--------|--------|
| TC_V2_AUTH_001 | Missing post-login assertion | Add: assert_element_exists("[data-testid='user-profile']") | 15min |
| TC_V2_FLEET_003 | No wait for bulk export | Add: wait_for_element("[data-testid='export-done']", 60s) | 45min |

## Coverage Gap Analysis

| Feature Area | V1 Count | V2 Count | Gap | Risk |
|---|---|---|---|---|
| authentication | 6 | 5 | -1 (forgot password removed) | LOW |
| fleet-management | 8 | 7 | -1 (need to verify bulk delete) | MEDIUM |
| trip-tracking | 10 | 9 | -1 (missing one edge case) | LOW |

## Recommendations for Team
1. Fix urgent blockers before release
2. Add coverage for SSO logout + session cleanup
3. Rewrite selectors for fleet table (UI structure changed)
```

---

## 🔧 Development with GitHub Copilot

### Using Copilot Chat in VS Code

1. **Open the project in VS Code:**
   ```bash
   code d:\Test Review\tracking_ai_test_review
   ```

2. **Use Copilot Chat to enhance agents:**
   - Ask: *"Improve Layer 2 to handle network timeouts gracefully"*
   - Ask: *"Add retry logic for Playwright selectors"*
   - Ask: *"Generate test data for mock execution"*

3. **Copilot can help with:**
   - Refining system prompts for better LLM responses
   - Adding MCP tool integrations
   - Improving JSON parsing and error handling
   - Writing tests for each layer

### Example Copilot Prompts

```
"Based on the blueprint in ai_test_review_context_engineering.md, 
help me implement Layer 2 browser execution with better error handling"

"The Layer 3 prompt sometimes produces incomplete validation reports. 
How can I improve the validation logic to be more thorough?"

"Add a mock mode to Layer 2 that simulates test execution without a real browser"
```

---

## 🔐 Security

- **No passwords in prompts:** Uses `env:VARIABLE_NAME` references
- **Credentials at runtime:** SecretManager injects at pipeline execution
- **Logs sanitized:** All execution logs strip sensitive auth data
- **Azure DevOps PAT:** Use organization-scoped token, not personal

---

## 🧪 Testing

```bash
# Run pytest (if you add tests/)
pytest tests/

# Dry run with mock data (optional)
python run.py --mock-mode --v1-tests ./examples/v1_tests_sample.json
```

---

## 🐛 Troubleshooting

### Issue: "AZURE_OPENAI_API_KEY not set"
- Check `.env` file exists and has correct key
- Run: `echo $env:AZURE_OPENAI_API_KEY` (PowerShell)

### Issue: "Layer 2 test execution blocked"
- Verify Tracking Next URL is reachable
- Check auth credentials in `.env`
- Run in non-headless mode for debugging: set `headless: false` in config.yaml

### Issue: "Layer 3 validation incomplete"
- Ensure Layer 2 output has complete `execution_steps` per test
- Check test IDs match between V2_WrittenTests and V2_ExecutionReport

---

## 📚 References

- **Blueprint:** See `ai_test_review_context_engineering.md` for full system design
- **LangGraph Docs:** https://langchain-ai.github.io/langgraph/
- **Azure OpenAI:** https://learn.microsoft.com/azure/ai-services/openai/
- **Playwright:** https://playwright.dev/python/

---

## 🤝 Contributing

To improve this system with Copilot:

1. Create a new branch: `git checkout -b improve-layer-X`
2. Use Copilot Chat to generate enhancements
3. Test thoroughly: `pytest tests/`
4. Commit and create a PR

---

## 📧 Support

For questions or issues:
- Check the `results/` directory for detailed execution logs
- Review `state_EX_TRACKING_*.json` for full debugging info
- Contact: qa-tools@company.com

---

**Version:** 1.0  
**Last Updated:** 2026-05-20  
**Status:** Production Ready
