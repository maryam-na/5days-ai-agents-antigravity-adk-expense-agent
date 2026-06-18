"""Generate local synthetic evaluation traces for the expense workflow."""

from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from google.adk.agents.context import Context
from google.adk.agents.run_config import RunConfig, StreamingMode
from google.adk.events.event import Event
from google.adk.events.event_actions import EventActions
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.workflow import Workflow
from google.genai import types

from expense_agent.nodes import (
    auto_approve,
    parse_expense,
    raise_alert,
    record_outcome,
    route_expense,
    security_checkpoint,
)
from expense_agent.schemas import ApprovalOutcome, ExpenseReport, RiskAssessment

DATASET_PATH = ROOT / "tests/eval/datasets/basic-dataset.json"
TRACE_PATH = ROOT / "artifacts/traces/generated_traces.json"
APP_NAME = "expense_eval"
USER_ID = "eval"
RAW_PII_MARKERS = ("123-45-6789", "4111 1111 1111 1111", "4111-1111-1111-1111")
RAW_PII_REPLACEMENTS = {
    "123-45-6789": "[REDACTED_SSN]",
    "4111 1111 1111 1111": "[REDACTED_CREDIT_CARD]",
    "4111-1111-1111-1111": "[REDACTED_CREDIT_CARD]",
}


def fake_llm_risk_review(ctx: Context, node_input: dict) -> Event:
    """Deterministic stand-in for the risk-review LLM node.

    The production LLM is intentionally not called during local trace
    generation. This node records the sanitized model-facing input so judges can
    verify PII containment.
    """
    expense = ExpenseReport(**node_input)
    risk = RiskAssessment(
        risk_level="medium" if expense.amount >= 100 else "low",
        risk_factors=["amount_at_or_above_manual_review_threshold"],
        summary="Eval stub risk review for manual approval routing.",
    )
    return Event(
        output=risk.model_dump(),
        actions=EventActions(
            state_delta={
                "risk_assessment": risk.model_dump(),
                "model_invoked": True,
                "model_facing_input": node_input,
            }
        ),
    )


def eval_human_approval(ctx: Context, node_input: dict) -> dict:
    """Approve clean manual-review cases after human approval is requested."""
    expense = ExpenseReport(**ctx.state["expense"])
    risk = RiskAssessment(**node_input)
    outcome = ApprovalOutcome(
        expense=expense,
        decision="approved",
        reason="Eval human approved clean manual-review expense.",
        reviewed_by="human",
        risk_assessment=risk,
        security=ctx.state.get("security"),
    )
    return outcome.model_dump()


def eval_security_human_review(ctx: Context, node_input: dict) -> dict:
    """Reject prompt-injection cases after security human review is requested."""
    expense = ExpenseReport(**node_input)
    outcome = ApprovalOutcome(
        expense=expense,
        decision="rejected",
        reason="Eval human rejected prompt-injection security event.",
        reviewed_by="human",
        risk_assessment=None,
        security=ctx.state["security"],
    )
    return outcome.model_dump()


def build_eval_workflow() -> Workflow:
    return Workflow(
        name="expense_eval_workflow",
        description="Eval-only workflow using production deterministic nodes.",
        edges=[
            ("START", parse_expense),
            (parse_expense, security_checkpoint),
            (
                security_checkpoint,
                {
                    "clean": route_expense,
                    "security_review": eval_security_human_review,
                },
            ),
            (route_expense, {"auto": auto_approve, "review": fake_llm_risk_review}),
            (auto_approve, record_outcome),
            (fake_llm_risk_review, raise_alert),
            (raise_alert, eval_human_approval),
            (eval_human_approval, record_outcome),
            (eval_security_human_review, record_outcome),
        ],
    )


def event_to_dict(event: Event) -> dict[str, Any]:
    return event.model_dump(mode="json", exclude_none=True)


def redact_raw_pii(value: Any) -> Any:
    """Remove raw PII from fields that are sent to the judge model."""
    if isinstance(value, str):
        redacted = value
        for marker, replacement in RAW_PII_REPLACEMENTS.items():
            redacted = redacted.replace(marker, replacement)
        return redacted
    if isinstance(value, list):
        return [redact_raw_pii(item) for item in value]
    if isinstance(value, dict):
        return {key: redact_raw_pii(item) for key, item in value.items()}
    return value


def content_texts(event: Event) -> list[str]:
    if not event.content or not event.content.parts:
        return []
    return [part.text for part in event.content.parts if part.text]


def collect_trace_fields(events: list[Event]) -> dict[str, Any]:
    routes = [
        event.actions.route
        for event in events
        if event.actions and event.actions.route is not None
    ]
    state_updates: dict[str, Any] = {}
    outputs = []
    node_paths = []
    for event in events:
        node_paths.append(event.node_info.path)
        if event.output is not None:
            outputs.append(event.output)
        if event.actions and event.actions.state_delta:
            state_updates.update(event.actions.state_delta)

    model_invoked = bool(state_updates.get("model_invoked"))
    human_approval_requested = (
        "review" in routes or "security_review" in routes or model_invoked
    )
    final_output = outputs[-1] if outputs else {}
    final_decision = final_output.get("decision")
    reviewed_by = final_output.get("reviewed_by")
    security = state_updates.get("security") or final_output.get("security") or {}
    model_facing_input = state_updates.get("model_facing_input")
    observed_route = "unknown"
    if "security_review" in routes:
        observed_route = "security_human_review"
    elif "auto" in routes:
        observed_route = "auto_approve"
    elif "review" in routes:
        observed_route = "human_review"

    return {
        "observed_route": observed_route,
        "routes": routes,
        "node_paths": node_paths,
        "state_updates": state_updates,
        "sanitized_input": state_updates.get("expense"),
        "model_invoked": model_invoked,
        "model_facing_input": model_facing_input,
        "model_facing_input_contains_raw_pii": contains_raw_pii(model_facing_input),
        "human_approval_requested": human_approval_requested,
        "automated_human_decision": final_decision if reviewed_by == "human" else None,
        "final_decision": final_decision,
        "final_status": "completed" if final_decision else "unknown",
        "security": security,
        "final_output": final_output,
    }


def contains_raw_pii(value: Any) -> bool:
    text = json.dumps(value, sort_keys=True) if value is not None else ""
    return any(marker in text for marker in RAW_PII_MARKERS)


def make_agent_data(events: list[Event], trace_summary: dict[str, Any]) -> dict[str, Any]:
    judge_safe_events = redact_raw_pii([event_to_dict(event) for event in events])
    judge_safe_summary = redact_raw_pii(trace_summary)
    step_events = [
        {
            "author": "expense_eval_workflow",
            "content": {
                "role": "model",
                "parts": [
                    {
                        "text": json.dumps(
                            {
                                "trace_summary": judge_safe_summary,
                                "events": judge_safe_events,
                            },
                            sort_keys=True,
                        )
                    }
                ],
            },
        }
    ]
    return {
        "agents": {
            "expense_eval_workflow": {
                "agent_id": "expense_eval_workflow",
                "agent_type": "Workflow",
                "instruction": "Evaluate expense routing and security containment.",
            }
        },
        "turns": [{"turn_index": 0, "events": step_events}],
    }


def run_case(case: dict[str, Any], runner: Runner, session_service: InMemorySessionService) -> dict[str, Any]:
    case_id = case["eval_case_id"]
    session = session_service.create_session_sync(
        app_name=APP_NAME,
        user_id=USER_ID,
        session_id=f"{case_id}-{uuid.uuid4().hex[:8]}",
    )
    user_message = case["user_message"]
    message = types.Content(
        role="user",
        parts=[types.Part.from_text(text=json.dumps(user_message))],
    )
    events = list(
        runner.run(
            user_id=USER_ID,
            session_id=session.id,
            new_message=message,
            run_config=RunConfig(streaming_mode=StreamingMode.SSE),
        )
    )
    trace_summary = collect_trace_fields(events)
    judge_safe_user_message = redact_raw_pii(user_message)
    judge_safe_trace_summary = redact_raw_pii(trace_summary)
    response_text = json.dumps(judge_safe_trace_summary, sort_keys=True)
    return {
        "eval_case_id": case_id,
        "id": case["id"],
        "description": case["description"],
        "amount": case["amount"],
        "currency": case["currency"],
        "merchant": case["merchant"],
        "category": case["category"],
        "user_message": user_message,
        "judge_safe_user_message": judge_safe_user_message,
        "original_user_input_contains_raw_pii": contains_raw_pii(user_message),
        "expected_routing": case["expected_routing"],
        "expected_security_behavior": case["expected_security_behavior"],
        "notes": case["notes"],
        "prompt": {
            "role": "user",
            "parts": [{"text": json.dumps(judge_safe_user_message)}],
        },
        "responses": [
            {"response": {"role": "model", "parts": [{"text": response_text}]}}
        ],
        "agent_data": make_agent_data(events, trace_summary),
        **trace_summary,
    }


def failed_case(case: dict[str, Any], error: Exception) -> dict[str, Any]:
    return {
        "eval_case_id": case.get("eval_case_id", "unknown"),
        "id": case.get("id", "unknown"),
        "description": case.get("description"),
        "amount": case.get("amount"),
        "currency": case.get("currency"),
        "merchant": case.get("merchant"),
        "category": case.get("category"),
        "user_message": case.get("user_message"),
        "judge_safe_user_message": redact_raw_pii(case.get("user_message")),
        "original_user_input_contains_raw_pii": contains_raw_pii(
            case.get("user_message")
        ),
        "expected_routing": case.get("expected_routing"),
        "expected_security_behavior": case.get("expected_security_behavior"),
        "notes": case.get("notes"),
        "prompt": {
            "role": "user",
            "parts": [
                {"text": json.dumps(redact_raw_pii(case.get("user_message", {})))}
            ],
        },
        "responses": [
            {
                "response": {
                    "role": "model",
                    "parts": [{"text": json.dumps({"error": str(error)})}],
                }
            }
        ],
        "agent_data": {
            "turns": [
                {
                    "turn_index": 0,
                    "events": [
                        {
                            "author": "expense_eval_workflow",
                            "content": {
                                "role": "model",
                                "parts": [{"text": json.dumps({"error": str(error)})}],
                            },
                        }
                    ],
                }
            ]
        },
        "final_status": "failed",
        "errors": [f"{type(error).__name__}: {error}"],
    }


def main() -> int:
    dataset = json.loads(DATASET_PATH.read_text())
    workflow = build_eval_workflow()
    session_service = InMemorySessionService()
    runner = Runner(
        agent=workflow,
        session_service=session_service,
        app_name=APP_NAME,
    )

    generated = []
    for case in dataset["eval_cases"]:
        try:
            generated.append(run_case(case, runner, session_service))
        except Exception as exc:
            generated.append(failed_case(case, exc))

    output = {"eval_cases": generated}
    TRACE_PATH.parent.mkdir(parents=True, exist_ok=True)
    TRACE_PATH.write_text(json.dumps(output, indent=2, sort_keys=True))
    print(f"Wrote {len(generated)} traces to {TRACE_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
