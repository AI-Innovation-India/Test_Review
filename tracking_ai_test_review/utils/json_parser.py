"""
Robust JSON extraction from LLM responses.

LLMs often wrap JSON in markdown code blocks or add preamble text.
This module reliably extracts JSON objects regardless of formatting.
"""

import json
import re
from typing import Any, Optional


def extract_json_objects(content: str) -> list[dict]:
    """
    Extract all JSON objects from LLM response text.

    Tries in order:
      1. ```json ... ``` code blocks
      2. ``` ... ``` plain code blocks
      3. Brace-matched scanning of the raw text
    """
    results = []

    # Pass 1: markdown ```json blocks
    for match in re.finditer(r'```json\s*([\s\S]*?)\s*```', content):
        obj = _try_parse(match.group(1).strip())
        if obj is not None:
            results.append(obj)

    if results:
        return results

    # Pass 2: plain ``` blocks
    for match in re.finditer(r'```\s*([\s\S]*?)\s*```', content):
        obj = _try_parse(match.group(1).strip())
        if obj is not None:
            results.append(obj)

    if results:
        return results

    # Pass 3: brace-scan for raw JSON in text
    results = _scan_for_json_objects(content)
    return results


def extract_first_json(content: str) -> Optional[dict]:
    """Return the first JSON object found in the response, or None."""
    objects = extract_json_objects(content)
    return objects[0] if objects else None


def extract_two_json_objects(content: str) -> tuple[Optional[dict], Optional[dict]]:
    """
    Return the first two JSON objects found.
    Used by Layer 1 which expects V1_TestKnowledge + V2_WrittenTests.
    """
    objects = extract_json_objects(content)
    first = objects[0] if len(objects) > 0 else None
    second = objects[1] if len(objects) > 1 else None
    return first, second


# ─── internal helpers ──────────────────────────────────────────────────────────

def _try_parse(text: str) -> Optional[Any]:
    """Try to parse text as JSON. Returns parsed object or None."""
    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return None


def _scan_for_json_objects(text: str) -> list[dict]:
    """
    Scan text for JSON objects using brace-depth tracking.
    Handles nested objects and quoted strings with escaped characters.
    """
    objects = []
    i = 0
    n = len(text)

    while i < n:
        if text[i] != '{':
            i += 1
            continue

        start = i
        depth = 0
        in_string = False
        j = i

        while j < n:
            ch = text[j]

            if in_string:
                if ch == '\\' and j + 1 < n:
                    j += 2  # skip escaped character
                    continue
                if ch == '"':
                    in_string = False
            else:
                if ch == '"':
                    in_string = True
                elif ch == '{':
                    depth += 1
                elif ch == '}':
                    depth -= 1
                    if depth == 0:
                        candidate = text[start:j + 1]
                        obj = _try_parse(candidate)
                        if obj is not None and isinstance(obj, dict):
                            objects.append(obj)
                        break

            j += 1

        i = j + 1

    return objects
