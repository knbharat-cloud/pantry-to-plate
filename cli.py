"""Interactive terminal runner for Pantry-to-Plate.

Demonstrates the ADK Runner with a session service (short-term memory), a memory service
(long-term memory across sessions) and streaming of events from the multi-agent graph.

    python cli.py                         # interactive chat
    python cli.py --prompt "Plan 3 vegan dinners for 2 under $40"
    python cli.py --new-session           # start a new session; preferences are kept (user: state)
"""

import argparse
import asyncio
import json
import os
import uuid

from dotenv import load_dotenv

load_dotenv()

from google.adk.memory import InMemoryMemoryService  # noqa: E402
from google.adk.runners import Runner  # noqa: E402
from google.adk.sessions import DatabaseSessionService, InMemorySessionService  # noqa: E402
from google.genai import types  # noqa: E402

from pantry_to_plate.agent import root_agent  # noqa: E402
from pantry_to_plate.observability import METRICS, setup_tracing  # noqa: E402

APP_NAME = "pantry_to_plate"
DIM, BOLD, RESET = "\033[2m", "\033[1m", "\033[0m"


def make_session_service():
    url = os.getenv("SESSION_DB_URL")
    return DatabaseSessionService(db_url=url) if url else InMemorySessionService()


async def ask(runner: Runner, user_id: str, session_id: str, text: str) -> str:
    message = types.Content(role="user", parts=[types.Part(text=text)])
    final = ""
    last_author = None
    async for event in runner.run_async(user_id=user_id, session_id=session_id,
                                        new_message=message):
        if event.author != last_author and event.author != "user":
            print(f"{DIM}  -> {event.author}{RESET}")
            last_author = event.author
        for call in event.get_function_calls() or []:
            print(f"{DIM}     tool: {call.name}({json.dumps(call.args or {})[:120]}){RESET}")
        if event.is_final_response() and event.content and event.content.parts:
            text_out = "".join(p.text or "" for p in event.content.parts)
            if text_out.strip():
                final = text_out
    return final


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prompt", help="Run a single prompt and exit.")
    parser.add_argument("--user", default="demo-user")
    parser.add_argument("--session", default=None, help="Resume a session id.")
    parser.add_argument("--new-session", action="store_true")
    args = parser.parse_args()

    setup_tracing()
    session_service = make_session_service()
    memory_service = InMemoryMemoryService()
    runner = Runner(app_name=APP_NAME, agent=root_agent, session_service=session_service,
                    memory_service=memory_service)

    session_id = args.session or f"s-{uuid.uuid4().hex[:8]}"
    session = await session_service.get_session(app_name=APP_NAME, user_id=args.user,
                                                session_id=session_id)
    if session is None:
        session = await session_service.create_session(app_name=APP_NAME, user_id=args.user,
                                                       session_id=session_id)
    print(f"{BOLD}Pantry-to-Plate{RESET} (user={args.user}, session={session.id})")

    if args.prompt:
        print(await ask(runner, args.user, session.id, args.prompt))
        return

    print("Type a request, '/new' for a new session, '/metrics', or '/quit'.\n")
    while True:
        try:
            text = input(f"{BOLD}you>{RESET} ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not text:
            continue
        if text in {"/quit", "/exit"}:
            break
        if text == "/metrics":
            print(json.dumps(METRICS.snapshot(), indent=2))
            continue
        if text == "/new":
            session = await session_service.create_session(app_name=APP_NAME, user_id=args.user)
            print(f"{DIM}New session {session.id} (preferences and memory carry over){RESET}")
            continue
        reply = await ask(runner, args.user, session.id, text)
        print(f"\n{BOLD}pantry-to-plate>{RESET} {reply}\n")


if __name__ == "__main__":
    asyncio.run(main())
