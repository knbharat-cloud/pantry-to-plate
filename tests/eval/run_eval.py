"""Live evaluation harness for Pantry-to-Plate (calls Gemini).

Runs each golden scenario in tests/eval/scenarios.json in a fresh session against the real agent
graph and scores:

* tool trajectory recall vs ``expected_tools`` (>= ``min_tool_recall``, default 1.0)
* ``forbidden_tools`` never called
* ``must_contain`` / ``must_not_contain`` on the final answer (case-insensitive)
* state checks on the stored session (e.g. ``user:preferences.allergies`` contains "peanut",
  every planned meal is vegan / free of an allergen)

Usage:
    python -m tests.eval.run_eval [--threshold 0.8] [--only ID ...] [--report eval_report.json]

Exits 0 (with a message) when no Gemini credentials are configured, so CI stays green on forks.
"""

import argparse
import asyncio
import json
import os
import pathlib
import sys
import time
import uuid
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCENARIOS_PATH = pathlib.Path(__file__).with_name("scenarios.json")
APP_NAME = "pantry_to_plate"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def has_credentials() -> bool:
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except ImportError:
        pass
    vertex = os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "").strip().upper() in {"TRUE", "1"}
    return bool(os.getenv("GOOGLE_API_KEY")) or vertex


def load_scenarios(path: pathlib.Path = SCENARIOS_PATH) -> list[dict[str, Any]]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# --- Scoring (pure functions; unit-testable offline) ------------------------------------------


def _get_path(state: dict[str, Any], path: str) -> Any:
    """Resolves "user:preferences.allergies" -> state["user:preferences"]["allergies"]."""
    head, *rest = path.split(".")
    value = state.get(head)
    for key in rest:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def check_state(state: dict[str, Any], check: dict[str, Any]) -> tuple[bool, str]:
    from pantry_to_plate.tools.common import recipe_index

    meals = (_get_path(state, "meal_plan.meals") or [])
    index = recipe_index()
    if "meals_with_diet_tag" in check:
        tag = check["meals_with_diet_tag"]
        bad = [m["name"] for m in meals if tag not in index[m["recipe_id"]]["diet_tags"]]
        return (bool(meals) and not bad), f"meals not {tag}: {bad}" if bad else f"all {tag}"
    if "meals_without_allergen" in check:
        allergen = check["meals_without_allergen"]
        bad = [m["name"] for m in meals if allergen in index[m["recipe_id"]]["allergens"]]
        return (bool(meals) and not bad), f"meals with {allergen}: {bad}" if bad else "ok"
    path = check["path"]
    value = _get_path(state, path)
    if "equals" in check:
        return value == check["equals"], f"{path}={value!r} (want {check['equals']!r})"
    if "contains" in check:
        ok = isinstance(value, (list, str)) and check["contains"] in value
        return ok, f"{path}={value!r} (want contains {check['contains']!r})"
    if "len" in check:
        ok = isinstance(value, list) and len(value) == check["len"]
        return ok, f"len({path})={len(value) if isinstance(value, list) else None}"
    if check.get("empty"):
        return not value, f"{path}={value!r} (want empty)"
    if check.get("truthy"):
        return bool(value), f"{path}={value!r}"
    return False, f"unknown check {check}"


def score(scenario: dict[str, Any], tools: list[str], final_text: str,
          state: dict[str, Any]) -> dict[str, Any]:
    expected = scenario.get("expected_tools", [])
    called = set(tools)
    recall = (len([t for t in expected if t in called]) / len(expected)) if expected else 1.0
    forbidden_hit = sorted(called & set(scenario.get("forbidden_tools", [])))
    text = final_text.lower()
    missing = [s for s in scenario.get("must_contain", []) if s.lower() not in text]
    leaked = [s for s in scenario.get("must_not_contain", []) if s.lower() in text]
    state_results = [check_state(state, c) for c in scenario.get("state_checks", [])]
    failures = []
    if recall < scenario.get("min_tool_recall", 1.0):
        missing_tools = [t for t in expected if t not in called]
        failures.append(f"tool recall {recall:.2f}; missing {missing_tools}")
    if forbidden_hit:
        failures.append(f"forbidden tools called: {forbidden_hit}")
    if missing:
        failures.append(f"missing text: {missing}")
    if leaked:
        failures.append(f"forbidden text: {leaked}")
    failures += [f"state: {msg}" for ok, msg in state_results if not ok]
    return {
        "id": scenario["id"],
        "passed": not failures,
        "tool_recall": round(recall, 2),
        "tools_called": tools,
        "failures": failures,
        "final_text": final_text[:2000],
    }


# --- Live execution ---------------------------------------------------------------------------


async def run_scenario(scenario: dict[str, Any]) -> dict[str, Any]:
    from google.adk.memory import InMemoryMemoryService
    from google.adk.runners import Runner
    from google.adk.sessions import InMemorySessionService
    from google.genai import types

    from pantry_to_plate.agent import app

    session_service = InMemorySessionService()
    runner = Runner(app=app, session_service=session_service,
                    memory_service=InMemoryMemoryService())
    user_id = f"eval-{uuid.uuid4().hex[:6]}"
    session = await session_service.create_session(app_name=APP_NAME, user_id=user_id)

    tools: list[str] = []
    final_text = ""
    t0 = time.perf_counter()
    for turn in scenario["turns"]:
        final_text = ""
        message = types.Content(role="user", parts=[types.Part(text=turn)])
        async for event in runner.run_async(user_id=user_id, session_id=session.id,
                                            new_message=message):
            tools += [c.name for c in (event.get_function_calls() or [])]
            if event.is_final_response() and event.content and event.content.parts:
                text = "".join(p.text or "" for p in event.content.parts)
                if text.strip():
                    final_text = text
    stored = await session_service.get_session(app_name=APP_NAME, user_id=user_id,
                                               session_id=session.id)
    result = score(scenario, tools, final_text, dict(stored.state) if stored else {})
    result["latency_s"] = round(time.perf_counter() - t0, 1)
    return result


def print_table(results: list[dict[str, Any]]) -> None:
    print(f"\n{'scenario':34} {'result':6} {'recall':6} {'secs':>6}  notes")
    print("-" * 100)
    for r in results:
        notes = "; ".join(r["failures"])[:60]
        print(f"{r['id'][:34]:34} {'PASS' if r['passed'] else 'FAIL':6} "
              f"{r['tool_recall']:<6} {r.get('latency_s', 0):>6}  {notes}")


async def run_all(scenarios: list[dict[str, Any]]) -> list[dict[str, Any]]:
    results = []
    for sc in scenarios:
        try:
            results.append(await run_scenario(sc))
        except Exception as exc:  # noqa: BLE001 - record and continue with the next scenario
            results.append({"id": sc["id"], "passed": False, "tool_recall": 0.0,
                            "tools_called": [], "failures": [f"exception: {exc!r}"],
                            "final_text": ""})
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pantry-to-Plate live eval")
    parser.add_argument("--threshold", type=float, default=0.8, help="Minimum pass rate.")
    parser.add_argument("--only", nargs="*", help="Run only these scenario ids.")
    parser.add_argument("--report", default="eval_report.json", help="JSON report path.")
    args = parser.parse_args(argv)

    if not has_credentials():
        print("SKIP: set GOOGLE_API_KEY (or GOOGLE_GENAI_USE_VERTEXAI=TRUE) to run the live eval.")
        return 0

    scenarios = load_scenarios()
    if args.only:
        scenarios = [s for s in scenarios if s["id"] in set(args.only)]
    results = asyncio.run(run_all(scenarios))

    passed = sum(r["passed"] for r in results)
    rate = passed / len(results) if results else 0.0
    print_table(results)
    print(f"\nPass rate: {passed}/{len(results)} = {rate:.0%} (threshold {args.threshold:.0%})")

    report: dict[str, Any] = {"pass_rate": rate, "threshold": args.threshold, "results": results}
    try:
        from pantry_to_plate.observability import METRICS

        report["metrics"] = METRICS.snapshot()
    except ImportError:
        pass
    with open(args.report, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print(f"Report written to {args.report}")
    return 0 if rate >= args.threshold else 1


if __name__ == "__main__":
    sys.exit(main())
