"""
Real Playwright browser automation for Layer 2 test execution.

Executes each V2 test case step-by-step against the live Tracking Next app
and records the actual outcome. No LLM involved here — pure browser automation.

Step action mapping:
  navigate        → page.goto()
  click           → page.click() with selector fallback chain
  fill            → page.fill()
  select          → page.select_option()
  wait_for_element→ page.wait_for_selector()
  assert_text     → page.is_visible() / inner_text check
  assert_url      → page.url check
  screenshot      → page.screenshot()
  get_dom_inventory → collect all interactive elements
"""

import asyncio
import os
import re
import time
from pathlib import Path
from typing import Optional

from playwright.async_api import (
    Page,
    Browser,
    async_playwright,
    TimeoutError as PlaywrightTimeoutError,
)


# ─── main executor ─────────────────────────────────────────────────────────────

class PlaywrightTestExecutor:
    """
    Executes a list of test cases against a live web app using Playwright.

    Usage:
        executor = PlaywrightTestExecutor(config)
        async with executor:
            results = await executor.run_all(tests, auth_context)
    """

    DEFAULT_TIMEOUT = 10_000  # 10s per step

    def __init__(self, config: dict, screenshots_dir: str = "results/screenshots"):
        self.headless: bool = config.get("headless", True)
        self.viewport: dict = config.get("viewport", {"width": 1440, "height": 900})
        self.browser_type: str = config.get("browser", "chromium")
        self.timeout_ms: int = config.get("timeout_ms", self.DEFAULT_TIMEOUT)
        self.screenshots_dir = Path(screenshots_dir)
        self.screenshots_dir.mkdir(parents=True, exist_ok=True)

        self._pw = None
        self._browser: Optional[Browser] = None
        self._page: Optional[Page] = None

    async def __aenter__(self):
        self._pw = await async_playwright().start()
        launcher = getattr(self._pw, self.browser_type)
        self._browser = await launcher.launch(headless=self.headless)
        self._page = await self._browser.new_page(viewport=self.viewport)
        self._page.set_default_timeout(self.timeout_ms)
        return self

    async def __aexit__(self, *_):
        if self._browser:
            await self._browser.close()
        if self._pw:
            await self._pw.stop()

    # ─── public ───────────────────────────────────────────────────────────────

    async def authenticate(self, base_url: str, auth_context: dict) -> bool:
        """
        Attempt to log in using the provided credentials.
        Returns True if auth succeeded (URL changed from login page).
        """
        page = self._page
        username = auth_context.get("username", "")
        password = auth_context.get("password", "")

        if not username or not password:
            return False

        try:
            await page.goto(base_url, wait_until="networkidle")

            # Flexible login — try common selectors in order
            login_selectors = [
                ("#username", "#password", "[data-testid='login-btn']"),
                ("[name='username']", "[name='password']", "[type='submit']"),
                ("[name='email']", "[name='password']", "[type='submit']"),
                ("input[type='email']", "input[type='password']", "button[type='submit']"),
            ]
            logged_in = False
            for user_sel, pass_sel, btn_sel in login_selectors:
                try:
                    await page.fill(user_sel, username, timeout=3000)
                    await page.fill(pass_sel, password, timeout=3000)
                    await page.click(btn_sel, timeout=3000)
                    await page.wait_for_load_state("networkidle", timeout=10000)
                    logged_in = True
                    break
                except Exception:
                    continue

            # SSO fallback — look for SSO button
            if not logged_in:
                try:
                    await page.click("[data-testid='sso-login-btn']", timeout=5000)
                    await page.wait_for_load_state("networkidle", timeout=15000)
                    logged_in = True
                except Exception:
                    pass

            return logged_in
        except Exception:
            return False

    async def run_all(
        self,
        tests: list[dict],
        base_url: str,
        auth_context: dict,
    ) -> list[dict]:
        """
        Execute all test cases and return list of result dicts.
        Tests run in priority order: P1 → P2 → P3.
        """
        sorted_tests = sorted(tests, key=lambda t: t.get("priority", "P3"))

        # Authenticate once before running tests
        auth_ok = await self.authenticate(base_url, auth_context)

        results = []
        dom_cache: dict[str, list] = {}

        for test in sorted_tests:
            result = await self._run_single(
                test=test,
                base_url=base_url,
                auth_ok=auth_ok,
                dom_cache=dom_cache,
            )
            results.append(result)

        return results

    # ─── single test execution ────────────────────────────────────────────────

    async def _run_single(
        self,
        test: dict,
        base_url: str,
        auth_ok: bool,
        dom_cache: dict,
    ) -> dict:
        """Execute one test case and return its result dict."""
        test_id = test.get("test_id", "UNKNOWN")
        page = self._page
        start_time = time.time()
        execution_steps = []
        selector_issues = []
        errors = []

        # If auth is needed but failed, block this test
        if not auth_ok and _requires_auth(test):
            return _blocked_result(test_id, test, "Authentication failed — cannot execute test")

        try:
            # Navigate to precondition state
            precondition_url = _extract_precondition_url(test, base_url)
            if precondition_url:
                await page.goto(precondition_url, wait_until="domcontentloaded")

            # Execute each step
            selector_miss_count = 0
            for i, step in enumerate(test.get("steps", [])):
                step_result = await self._execute_step(
                    page=page,
                    step=step,
                    step_num=i + 1,
                    selector_hints=test.get("selector_hints", []),
                )
                execution_steps.append(step_result)
                if not step_result["element_found"] and step_result["action"] not in ("assert_text", "assert_url", "manual"):
                    selector_miss_count += 1
                if step_result.get("any_errors"):
                    errors.extend(step_result["any_errors"])

            # Determine status
            total_steps = len(execution_steps)
            miss_rate = selector_miss_count / total_steps if total_steps > 0 else 0

            # Take final screenshot
            screenshot_path = await self._screenshot(f"{test_id}_result")

            # Evaluate expected result
            expected = test.get("expected_result", "")
            actual, match = await self._evaluate_assertion(page, expected)

            if miss_rate > 0.4:
                status = "selector_issue"
            elif errors:
                status = "fail"
            elif match:
                status = "pass"
            else:
                status = "fail"

            # Collect DOM inventory for pages we haven't seen yet
            current_url = page.url
            if current_url not in dom_cache:
                dom_cache[current_url] = await self._get_dom_inventory(page)

            return {
                "test_id": test_id,
                "status": status,
                "actual_result": actual,
                "expected_result": expected,
                "diff_from_expected": "" if match else f"Expected: {expected} | Got: {actual}",
                "selector_issues": [s for s in execution_steps if not s["element_found"]],
                "execution_steps": execution_steps,
                "screenshot_ref": screenshot_path,
                "current_url": page.url,
                "page_title": await page.title(),
                "error_message": "; ".join(errors) if errors else None,
                "execution_time_ms": int((time.time() - start_time) * 1000),
                "notes": f"selector_miss_rate={miss_rate:.0%}",
            }

        except PlaywrightTimeoutError as exc:
            screenshot_path = await self._screenshot(f"{test_id}_timeout")
            return _error_result(test_id, test, f"Timeout: {exc}", screenshot_path)
        except Exception as exc:
            screenshot_path = await self._screenshot(f"{test_id}_error")
            return _error_result(test_id, test, str(exc), screenshot_path)

    # ─── step execution ────────────────────────────────────────────────────────

    async def _execute_step(
        self,
        page: Page,
        step: dict,
        step_num: int,
        selector_hints: list[str],
    ) -> dict:
        """Execute one step and return its execution record."""
        action = step.get("action", "manual")
        target = step.get("target", "")
        value = step.get("value")
        step_start = time.time()
        element_found = False
        selector_used = None
        step_errors = []

        try:
            if action == "navigate":
                url = value or target
                await page.goto(url, wait_until="domcontentloaded")
                element_found = True

            elif action == "click":
                selector_used, element_found = await self._smart_click(page, target, selector_hints)

            elif action == "fill":
                selector_used, element_found = await self._smart_fill(page, target, value or "", selector_hints)

            elif action == "select":
                selector_used, element_found = await self._smart_select(page, target, value or "", selector_hints)

            elif action == "wait_for_element":
                selector_used, element_found = await self._smart_wait(page, target, selector_hints)

            elif action in ("assert_text", "verify"):
                found = await self._assert_text_visible(page, target)
                element_found = found
                selector_used = f"text={target}"

            elif action == "assert_url":
                element_found = target in page.url or value in page.url if value else target in page.url
                selector_used = "url"

            elif action == "screenshot":
                await self._screenshot(target or f"step_{step_num}")
                element_found = True

            elif action == "manual":
                # Non-automated step — mark as skipped
                element_found = True

        except PlaywrightTimeoutError:
            step_errors.append(f"Timeout on step {step_num}: {action} '{target}'")
        except Exception as exc:
            step_errors.append(str(exc))

        return {
            "step_num": step_num,
            "action": action,
            "target": target,
            "element_found": element_found,
            "selector_used": selector_used,
            "time_ms": int((time.time() - step_start) * 1000),
            "any_errors": step_errors,
        }

    # ─── smart selector helpers ────────────────────────────────────────────────

    async def _smart_click(
        self,
        page: Page,
        target: str,
        hints: list[str],
    ) -> tuple[Optional[str], bool]:
        """Try multiple selector strategies until one works."""
        selectors = _build_selector_chain(target, hints)
        for sel in selectors:
            try:
                await page.click(sel, timeout=3000)
                return sel, True
            except Exception:
                continue
        return None, False

    async def _smart_fill(
        self,
        page: Page,
        target: str,
        value: str,
        hints: list[str],
    ) -> tuple[Optional[str], bool]:
        selectors = _build_selector_chain(target, hints, input_only=True)
        for sel in selectors:
            try:
                await page.fill(sel, value, timeout=3000)
                return sel, True
            except Exception:
                continue
        return None, False

    async def _smart_select(
        self,
        page: Page,
        target: str,
        value: str,
        hints: list[str],
    ) -> tuple[Optional[str], bool]:
        selectors = _build_selector_chain(target, hints, input_only=True)
        for sel in selectors:
            try:
                await page.select_option(sel, value=value, timeout=3000)
                return sel, True
            except Exception:
                try:
                    # Fallback: select by label text
                    await page.select_option(sel, label=value, timeout=3000)
                    return sel, True
                except Exception:
                    continue
        return None, False

    async def _smart_wait(
        self,
        page: Page,
        target: str,
        hints: list[str],
    ) -> tuple[Optional[str], bool]:
        selectors = _build_selector_chain(target, hints)
        for sel in selectors:
            try:
                await page.wait_for_selector(sel, state="visible", timeout=self.timeout_ms)
                return sel, True
            except Exception:
                continue
        return None, False

    async def _assert_text_visible(self, page: Page, text: str) -> bool:
        try:
            locator = page.get_by_text(text, exact=False)
            return await locator.is_visible(timeout=3000)
        except Exception:
            return False

    async def _evaluate_assertion(self, page: Page, expected: str) -> tuple[str, bool]:
        """Get page content summary and check if expected result is met."""
        try:
            title = await page.title()
            url = page.url
            # Simple heuristic: check if key phrases from expected are visible
            actual = f"Page: '{title}' | URL: {url}"

            if not expected:
                return actual, True

            # Extract key assertion phrases
            key_phrases = [p.strip() for p in re.split(r'[.;,]', expected) if len(p.strip()) > 5]
            matches = 0
            for phrase in key_phrases:
                if await self._assert_text_visible(page, phrase):
                    matches += 1

            match_rate = matches / len(key_phrases) if key_phrases else 1.0
            return actual, match_rate >= 0.5

        except Exception as exc:
            return f"Evaluation error: {exc}", False

    async def _screenshot(self, name: str) -> str:
        """Take a screenshot and return the relative path."""
        safe_name = re.sub(r'[^a-zA-Z0-9_-]', '_', name)
        path = self.screenshots_dir / f"{safe_name}.png"
        try:
            await self._page.screenshot(path=str(path), full_page=True)
            return str(path)
        except Exception:
            return ""

    async def _get_dom_inventory(self, page: Page) -> list[dict]:
        """Collect all interactive elements on the current page."""
        try:
            elements = await page.evaluate("""() => {
                const tags = ['button', 'input', 'select', 'textarea', 'a', '[role="button"]'];
                const results = [];
                tags.forEach(tag => {
                    document.querySelectorAll(tag).forEach(el => {
                        if (el.offsetParent !== null) {
                            results.push({
                                tag: el.tagName.toLowerCase(),
                                type: el.type || el.role || '',
                                text: (el.innerText || el.value || el.placeholder || '').slice(0, 60),
                                data_testid: el.getAttribute('data-testid') || '',
                                aria_label: el.getAttribute('aria-label') || '',
                                id: el.id || '',
                            });
                        }
                    });
                });
                return results;
            }""")
            return elements
        except Exception:
            return []


# ─── mock mode ────────────────────────────────────────────────────────────────

class MockPlaywrightExecutor:
    """
    Returns realistic-looking execution results without opening a browser.
    Used with --mock-mode for development and CI without a live app.
    """

    def __init__(self, screenshots_dir: str = "results/screenshots"):
        self.screenshots_dir = Path(screenshots_dir)
        self.screenshots_dir.mkdir(parents=True, exist_ok=True)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass

    async def run_all(
        self,
        tests: list[dict],
        base_url: str,
        auth_context: dict,
    ) -> list[dict]:
        results = []
        for test in tests:
            results.append(self._mock_result(test, base_url))
        return results

    def _mock_result(self, test: dict, base_url: str) -> dict:
        test_id = test.get("test_id", "UNKNOWN")
        steps = test.get("steps", [])
        # Simulate 80% pass rate, 10% selector issues, 5% fail, 5% blocked
        import random
        r = random.random()
        if r < 0.80:
            status = "pass"
        elif r < 0.90:
            status = "selector_issue"
        elif r < 0.95:
            status = "fail"
        else:
            status = "blocked"

        execution_steps = [
            {
                "step_num": i + 1,
                "action": s.get("action", "manual"),
                "target": s.get("target", ""),
                "element_found": status not in ("selector_issue", "blocked"),
                "selector_used": s.get("selector_hints", [None])[0] if test.get("selector_hints") else None,
                "time_ms": 150 + i * 50,
                "any_errors": [],
            }
            for i, s in enumerate(steps)
        ]

        return {
            "test_id": test_id,
            "status": status,
            "actual_result": f"[MOCK] {test.get('expected_result', '')}",
            "expected_result": test.get("expected_result", ""),
            "diff_from_expected": "" if status == "pass" else "[MOCK] Simulated deviation",
            "selector_issues": [],
            "execution_steps": execution_steps,
            "screenshot_ref": f"results/screenshots/{test_id}_result.png",
            "current_url": f"{base_url}/dashboard",
            "page_title": "Tracking Next — Dashboard [MOCK]",
            "error_message": None if status == "pass" else "[MOCK] Simulated error",
            "execution_time_ms": 3000 + len(steps) * 200,
            "notes": "MOCK EXECUTION — no real browser used",
        }


# ─── helpers ──────────────────────────────────────────────────────────────────

def _build_selector_chain(
    target: str,
    hints: list[str],
    input_only: bool = False,
) -> list[str]:
    """
    Build ordered list of selectors to try for a given target description.
    Priority: data-testid hints → ARIA → visible text → placeholder → tag.
    """
    selectors = []

    # 1. Use provided selector hints if they match the target keyword
    target_lower = target.lower()
    for hint in hints:
        if any(kw in hint.lower() for kw in target_lower.split()):
            selectors.append(hint)

    # 2. All hints as fallback
    selectors.extend(hints)

    # 3. Natural language → ARIA / text selectors
    selectors.append(f"[aria-label*='{target}' i]")
    selectors.append(f"[placeholder*='{target}' i]")
    selectors.append(f"text={target}")
    selectors.append(f"button:has-text('{target}')")

    if input_only:
        selectors.append(f"input[name*='{target_lower}' i]")
        selectors.append(f"input[id*='{target_lower}' i]")
        selectors.append(f"select[name*='{target_lower}' i]")

    # Deduplicate preserving order
    seen = set()
    unique = []
    for s in selectors:
        if s not in seen:
            seen.add(s)
            unique.append(s)
    return unique


def _requires_auth(test: dict) -> bool:
    """Check if a test requires authentication."""
    pre = " ".join(test.get("preconditions", [])).lower()
    return "logged in" in pre or "authenticated" in pre


def _extract_precondition_url(test: dict, base_url: str) -> Optional[str]:
    """Try to extract a navigation URL from test preconditions or first step."""
    steps = test.get("steps", [])
    if steps and steps[0].get("action") == "navigate":
        target = steps[0].get("target", "")
        if target.startswith("http"):
            return target
        if target.startswith("/"):
            return base_url.rstrip("/") + target
    return None


def _blocked_result(test_id: str, test: dict, reason: str) -> dict:
    return {
        "test_id": test_id,
        "status": "blocked",
        "actual_result": reason,
        "expected_result": test.get("expected_result", ""),
        "diff_from_expected": reason,
        "selector_issues": [],
        "execution_steps": [],
        "screenshot_ref": "",
        "current_url": "",
        "page_title": "",
        "error_message": reason,
        "execution_time_ms": 0,
        "notes": "Blocked before execution",
    }


def _error_result(test_id: str, test: dict, error: str, screenshot: str = "") -> dict:
    return {
        "test_id": test_id,
        "status": "fail",
        "actual_result": f"Error: {error}",
        "expected_result": test.get("expected_result", ""),
        "diff_from_expected": f"Error during execution: {error}",
        "selector_issues": [],
        "execution_steps": [],
        "screenshot_ref": screenshot,
        "current_url": "",
        "page_title": "",
        "error_message": error,
        "execution_time_ms": 0,
        "notes": "Execution failed with exception",
    }
