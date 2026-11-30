"""Offline tests for context-window management (sliding window + config toggles)."""

import os
from types import SimpleNamespace

from pantry_to_plate import context
from pantry_to_plate.observability import METRICS


def _user(text):
    return SimpleNamespace(role="user", parts=[SimpleNamespace(text=text, function_response=None)])


def _model_call():
    return SimpleNamespace(role="model",
                           parts=[SimpleNamespace(text=None, function_call={"name": "x"})])


def _fn_response():
    return SimpleNamespace(role="user",
                           parts=[SimpleNamespace(text=None, function_response={"name": "x"})])


def _conversation():
    return [_user("t1"), _model_call(), _fn_response(), _model_call(),
            _user("t2"), _model_call(), _fn_response(), _model_call(), _user("t3")]


def test_short_history_is_untouched():
    contents = _conversation()
    assert context.trim_contents(contents, 50) is contents
    assert context.trim_contents(contents, 0) is contents


def test_window_starts_on_a_plain_user_turn():
    trimmed = context.trim_contents(_conversation(), 6)
    assert trimmed[0].parts[0].text == "t2"
    assert len(trimmed) == 5


def test_window_never_starts_with_orphaned_function_response():
    contents = _conversation()
    for limit in range(1, len(contents) + 1):
        trimmed = context.trim_contents(contents, limit)
        first = trimmed[0]
        assert first.role == "user" and first.parts[0].text, limit


def test_no_safe_cut_point_keeps_everything():
    contents = [_user("only"), _model_call(), _fn_response(), _model_call(), _fn_response()]
    assert context.trim_contents(contents, 2) == contents


def test_sliding_window_callback_rewrites_request_and_counts():
    METRICS.reset()
    request = SimpleNamespace(contents=_conversation())
    dropped = context.sliding_window(SimpleNamespace(agent_name="concierge", invocation_id="i"),
                                     request, max_contents=6)
    assert dropped == 4 and len(request.contents) == 5
    assert METRICS.snapshot()["counters"]["context.trimmed_contents"] == 4


def test_max_history_contents_env_override():
    old = os.environ.get("PANTRY_MAX_HISTORY_CONTENTS")
    os.environ["PANTRY_MAX_HISTORY_CONTENTS"] = "7"
    try:
        assert context.max_history_contents() == 7
    finally:
        if old is None:
            os.environ.pop("PANTRY_MAX_HISTORY_CONTENTS", None)
        else:
            os.environ["PANTRY_MAX_HISTORY_CONTENTS"] = old


def test_compaction_and_cache_can_be_disabled():
    saved = {k: os.environ.get(k) for k in ("PANTRY_COMPACTION", "PANTRY_CONTEXT_CACHE")}
    os.environ["PANTRY_COMPACTION"] = "false"
    os.environ["PANTRY_CONTEXT_CACHE"] = "false"
    try:
        assert context.build_events_compaction_config() is None
        assert context.build_context_cache_config() is None
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
