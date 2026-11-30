"""FastAPI server for Cloud Run: ADK API + dev web UI, plus /healthz and /metrics.

    uvicorn main:app --port 8080
"""

import os

from dotenv import load_dotenv

load_dotenv()

from google.adk.cli.fast_api import get_fast_api_app  # noqa: E402

from pantry_to_plate.observability import METRICS, configure_logging, setup_tracing  # noqa: E402

AGENTS_DIR = os.path.dirname(os.path.abspath(__file__))
TRACE_TO_CLOUD = os.getenv("ENABLE_CLOUD_TRACE", "false").lower() == "true"

configure_logging()
if not TRACE_TO_CLOUD:
    setup_tracing()  # console exporter if OTEL_CONSOLE_EXPORT=true; ADK handles Cloud Trace.

app = get_fast_api_app(
    agents_dir=AGENTS_DIR,
    session_service_uri=os.getenv("SESSION_DB_URL") or None,
    allow_origins=os.getenv("ALLOW_ORIGINS", "").split(",") if os.getenv("ALLOW_ORIGINS") else None,
    web=os.getenv("SERVE_WEB_UI", "true").lower() == "true",
    trace_to_cloud=TRACE_TO_CLOUD,
)


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@app.get("/metrics")
def metrics() -> dict:
    return METRICS.snapshot()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8080")))
