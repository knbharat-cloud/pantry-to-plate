"""Live end-to-end eval (calls Gemini). Run with: pytest -m live"""

import pytest

from tests.eval import run_eval


@pytest.mark.live
def test_live_eval_meets_threshold(tmp_path):
    if not run_eval.has_credentials():
        pytest.skip("GOOGLE_API_KEY / Vertex AI credentials not configured")
    pytest.importorskip("google.adk")
    report = tmp_path / "eval_report.json"
    assert run_eval.main(["--threshold", "0.8", "--report", str(report)]) == 0
    assert report.exists()
