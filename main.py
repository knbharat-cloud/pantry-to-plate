"""FastAPI server for Cloud Run: ADK API + dev web UI, plus /healthz and /metrics.

    uvicorn main:app --port 8080

Tracing is configured by ``setup_tracing()`` (Cloud Trace when ENABLE_CLOUD_TRACE=true, console
when OTEL_CONSOLE_EXPORT=true) so every exported span goes through the PII-redacting exporter;
ADK's own ``trace_to_cloud`` is therefore left off.
"""

import os

from dotenv import load_dotenv

load_dotenv()

from google.adk.cli.fast_api import get_fast_api_app  # noqa: E402

from pantry_to_plate.observability import METRICS, configure_logging, setup_tracing  # noqa: E402

AGENTS_DIR = os.path.dirname(os.path.abspath(__file__))

configure_logging()
TRACING_MODE = setup_tracing()

app = get_fast_api_app(
    agents_dir=AGENTS_DIR,
    session_service_uri=os.getenv("SESSION_DB_URL") or None,
    memory_service_uri=os.getenv("MEMORY_SERVICE_URI") or None,
    allow_origins=os.getenv("ALLOW_ORIGINS", "").split(",") if os.getenv("ALLOW_ORIGINS") else None,
    web=os.getenv("SERVE_WEB_UI", "true").lower() == "true",
    trace_to_cloud=False,
)


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "tracing": TRACING_MODE}


@app.get("/metrics")
def metrics() -> dict:
    return METRICS.snapshot()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8080")))
