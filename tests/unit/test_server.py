import base64
import json

from fastapi.testclient import TestClient

from expense_agent import server


def test_normalize_subscription_name() -> None:
    assert (
        server.normalize_subscription_name(
            "projects/my-project/subscriptions/expense-approval-sub"
        )
        == "expense-approval-sub"
    )
    assert server.normalize_subscription_name("local-sub/") == "local-sub"
    assert server.normalize_subscription_name(None) == "local"


def test_plain_local_event_input() -> None:
    payload = {
        "data": {
            "amount": 150.0,
            "submitter": "alice@company.com",
            "category": "software",
            "description": "IDE License",
            "date": "2026-06-06",
        }
    }

    assert server.workflow_event_from_request(payload) == payload


def test_pubsub_style_base64_input() -> None:
    expense = {
        "amount": 150.0,
        "submitter": "alice@company.com",
        "category": "software",
        "description": "IDE License",
        "date": "2026-06-06",
    }
    encoded = base64.b64encode(json.dumps(expense).encode()).decode()
    payload = {
        "message": {"data": encoded, "messageId": "12345", "attributes": {}},
        "subscription": "projects/my-project/subscriptions/expense-approval-sub",
    }

    assert server.workflow_event_from_request(payload) == {"data": encoded}
    assert server.extract_message_metadata(payload) == (
        "12345",
        "projects/my-project/subscriptions/expense-approval-sub",
    )


def test_pubsub_endpoint_returns_waiting_for_human(monkeypatch) -> None:
    captured: dict = {}

    def fake_run_workflow_event(workflow_event: dict, session_id: str) -> dict:
        captured["workflow_event"] = workflow_event
        captured["session_id"] = session_id
        return {
            "workflow_status": "waiting_for_human",
            "routes": ["clean", "review"],
            "event_count": 4,
        }

    monkeypatch.setattr(server, "run_workflow_event", fake_run_workflow_event)
    client = TestClient(server.app)
    response = client.post(
        "/apps/expense_agent/trigger/pubsub",
        json={
            "data": {
                "amount": 150.0,
                "submitter": "alice@company.com",
                "category": "software",
                "description": "IDE License",
                "date": "2026-06-06",
            }
        },
    )

    assert response.status_code == 200
    response_body = response.json()
    assert response_body["status"] == "accepted"
    assert response_body["subscription"] == "local"
    assert response_body["message_id"] == "local"
    assert response_body["session_id"].startswith("local-local-")
    assert response_body["workflow_status"] == "waiting_for_human"
    assert response_body["routes"] == ["clean", "review"]
    assert response_body["event_count"] == 4
    assert captured["workflow_event"]["data"]["amount"] == 150.0


def test_legacy_pubsub_endpoint_alias(monkeypatch) -> None:
    def fake_run_workflow_event(workflow_event: dict, session_id: str) -> dict:
        return {
            "workflow_status": "waiting_for_human",
            "routes": ["clean", "review"],
            "event_count": 4,
        }

    monkeypatch.setattr(server, "run_workflow_event", fake_run_workflow_event)
    client = TestClient(server.app)
    response = client.post(
        "/pubsub/expense",
        json={
            "data": {
                "amount": 150.0,
                "submitter": "alice@company.com",
                "category": "software",
                "description": "IDE License",
                "date": "2026-06-06",
            }
        },
    )

    assert response.status_code == 200
    assert response.json()["workflow_status"] == "waiting_for_human"


def test_summarize_workflow_events_detects_request_input() -> None:
    class FunctionCall:
        name = "adk_request_input"

    class Part:
        function_call = FunctionCall()

    class Content:
        def __init__(self) -> None:
            self.parts = [Part()]

    class Actions:
        route = "review"

    class Event:
        def __init__(self) -> None:
            self.content = Content()
            self.actions = Actions()
            self.error_message = None

    assert server.summarize_workflow_events([Event()]) == {
        "workflow_status": "waiting_for_human",
        "routes": ["review"],
        "event_count": 1,
    }
