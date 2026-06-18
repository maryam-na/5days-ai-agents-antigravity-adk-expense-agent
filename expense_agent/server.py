"""Local event-driven FastAPI service for the expense workflow.

The service accepts Pub/Sub push payloads, normalizes them into the existing
workflow event shape, and invokes the ADK 2.0 graph. It intentionally uses
standard logging only and does not enable cloud telemetry for local runs.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from google.adk.agents.run_config import RunConfig, StreamingMode
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from expense_agent.agent import root_agent

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

APP_NAME = "expense_agent"
USER_ID = "pubsub"

session_service = InMemorySessionService()
runner = Runner(agent=root_agent, session_service=session_service, app_name=APP_NAME)

app = FastAPI(
    title="Ambient Expense Approval Service",
    description="Local Pub/Sub-triggered service for the ADK expense workflow.",
)


def normalize_subscription_name(subscription: str | None) -> str:
    """Return a readable short subscription name for sessions and logs."""
    if not subscription:
        return "local"
    return subscription.rstrip("/").split("/")[-1] or "local"


def normalize_session_component(value: str) -> str:
    """Keep generated session IDs readable and filesystem/API friendly."""
    normalized = re.sub(r"[^A-Za-z0-9_.-]+", "-", value.strip())
    return normalized.strip("-") or "local"


def extract_message_metadata(payload: dict[str, Any]) -> tuple[str, str | None]:
    """Return safe Pub/Sub metadata without inspecting raw expense text."""
    message = payload.get("message")
    if isinstance(message, dict):
        message_id = message.get("messageId") or message.get("message_id") or "local"
    else:
        message_id = payload.get("messageId") or payload.get("message_id") or "local"
    subscription = (
        payload.get("subscription")
        if isinstance(payload.get("subscription"), str)
        else None
    )
    return str(message_id), subscription


def workflow_event_from_request(payload: dict[str, Any]) -> dict[str, Any]:
    """Convert Pub/Sub push or local JSON into the workflow's expected shape."""
    message = payload.get("message")
    if isinstance(message, dict) and "data" in message:
        return {"data": message["data"]}
    if "data" in payload:
        return {"data": payload["data"]}
    return {"data": payload}


def make_session_id(subscription: str, message_id: str) -> str:
    """Build a deterministic session ID from safe metadata."""
    return (
        f"{normalize_session_component(subscription)}-"
        f"{normalize_session_component(message_id)}-"
        f"{uuid.uuid4().hex[:8]}"
    )


def summarize_workflow_events(events: list[Any]) -> dict[str, Any]:
    """Produce a safe response summary without returning expense text."""
    routes = [
        event.actions.route
        for event in events
        if getattr(event, "actions", None) and event.actions.route is not None
    ]
    waiting_for_human = any(
        part.function_call and part.function_call.name == "adk_request_input"
        for event in events
        if event.content and event.content.parts
        for part in event.content.parts
    )
    errors = [
        event.error_message for event in events if getattr(event, "error_message", None)
    ]

    if errors:
        workflow_status = "error"
    elif waiting_for_human:
        workflow_status = "waiting_for_human"
    else:
        workflow_status = "completed"

    return {
        "workflow_status": workflow_status,
        "routes": routes,
        "event_count": len(events),
    }


def run_workflow_event(
    workflow_event: dict[str, Any], session_id: str
) -> dict[str, Any]:
    """Run the ADK graph for one normalized event."""
    session_service.create_session_sync(
        app_name=APP_NAME,
        user_id=USER_ID,
        session_id=session_id,
        state={"source": "pubsub"},
    )
    message = types.Content(
        role="user",
        parts=[types.Part.from_text(text=json.dumps(workflow_event))],
    )
    events = list(
        runner.run(
            user_id=USER_ID,
            session_id=session_id,
            new_message=message,
            run_config=RunConfig(streaming_mode=StreamingMode.SSE),
        )
    )
    return summarize_workflow_events(events)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/pubsub/expense")
@app.post("/apps/expense_agent/trigger/pubsub")
async def handle_pubsub_expense(request: Request) -> dict[str, Any]:
    """Accept a Pub/Sub push message and feed it into the expense workflow."""
    try:
        payload = await request.json()
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON payload") from exc

    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Payload must be a JSON object")

    message_id, raw_subscription = extract_message_metadata(payload)
    subscription = normalize_subscription_name(raw_subscription)
    session_id = make_session_id(subscription, message_id)
    workflow_event = workflow_event_from_request(payload)

    logger.info(
        "Received expense event | subscription=%s message_id=%s",
        subscription,
        message_id,
    )

    try:
        workflow_summary = run_workflow_event(workflow_event, session_id)
    except Exception as exc:
        logger.exception(
            "Workflow failed | subscription=%s message_id=%s",
            subscription,
            message_id,
        )
        raise HTTPException(
            status_code=500,
            detail={
                "status": "error",
                "subscription": subscription,
                "message_id": message_id,
                "workflow_status": "error",
                "error": type(exc).__name__,
            },
        ) from exc

    logger.info(
        "Workflow accepted | subscription=%s message_id=%s workflow_status=%s",
        subscription,
        message_id,
        workflow_summary["workflow_status"],
    )

    return {
        "status": "accepted",
        "subscription": subscription,
        "message_id": message_id,
        "session_id": session_id,
        **workflow_summary,
    }
