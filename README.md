# ambient-expense-agent

ADK 2.0 graph workflow for ambient expense approvals.

The agent lives under `expense_agent/` and is re-exported from `app/agent.py` so
agents-cli can still load the generated `app` package. The root agent is a
`google.adk.workflow.Workflow`, not a `SequentialAgent` root and not a classic
single `LlmAgent` chat agent.

## What It Does

Incoming events must contain expense details under `data`. The workflow accepts
both local plain JSON and Pub/Sub-style base64 JSON:

```json
{
  "data": {
    "amount": 48.75,
    "submitter": "Avery Chen",
    "category": "meals",
    "description": "Team lunch after customer workshop",
    "date": "2026-06-18"
  }
}
```

```json
{
  "data": "eyJhbW91bnQiOiAxMjAuNSwgInN1Ym1pdHRlciI6ICJKb3JkYW4gTGVlIiwgImNhdGVnb3J5IjogInNvZnR3YXJlIiwgImRlc2NyaXB0aW9uIjogIlByby1yYXRlZCBhbm51YWwgZGVzaWduIHRvb2wgc3Vic2NyaXB0aW9uIiwgImRhdGUiOiAiMjAyNi0wNi0xOCJ9"
}
```

The canonical expense fields are:

- `amount`
- `submitter`
- `category`
- `description`
- `date`

## Graph Steps

The workflow is wired in [expense_agent/agent.py](/Users/maryam/Projects/my-antigravity-project/ambient-expense-agent/expense_agent/agent.py):

```text
START
  -> parse_expense
  -> security_checkpoint
    route "security_review" -> security_event_human_review -> record_outcome
    route "clean" -> route_expense
    route "auto"   -> auto_approve -> record_outcome
    route "review" -> llm_risk_review -> raise_alert -> human_approval -> record_outcome
```

Step by step:

1. `parse_expense` decodes `data`, including base64 Pub/Sub JSON, then validates it with `ExpenseReport`.
2. `security_checkpoint` redacts PII from the description and detects prompt-injection phrases before amount routing or LLM review.
3. Prompt-injection events route directly to `security_event_human_review`, bypassing the LLM.
4. Clean expenses continue to `route_expense`, which applies the Python threshold rule from [expense_agent/config.py](/Users/maryam/Projects/my-antigravity-project/ambient-expense-agent/expense_agent/config.py). This node does not call an LLM.
5. Under `$100`, `auto_approve` records an approved outcome immediately using the sanitized description.
6. Clean `$100+` expenses go to `llm_risk_review`, which uses `gemini-3.1-flash-lite` only for structured risk judgment.
7. `raise_alert` logs and emits a reviewer-facing alert.
8. `human_approval` yields `RequestInput` and pauses for `approve <reason>` or `reject <reason>`.
9. `record_outcome` emits the final readable summary plus the structured outcome.

## Security Checkpoint

The security checkpoint sits immediately after `parse_expense` and before both
threshold routing and the LLM reviewer. That placement means auto-approved
expenses, LLM-reviewed expenses, alerts, human-review prompts, logs, and final
outcomes all use the sanitized description after the checkpoint.

Implemented in [expense_agent/nodes.py](/Users/maryam/Projects/my-antigravity-project/ambient-expense-agent/expense_agent/nodes.py):

- `sanitize_description` redacts SSNs like `123-45-6789`.
- `sanitize_description` redacts credit-card-like numbers, including spaced, hyphenated, and continuous 13-19 digit forms.
- Redacted values are replaced with `[REDACTED_SSN]` and `[REDACTED_CREDIT_CARD]`.
- `security_checkpoint` records redaction categories in `security.redactions`, for example `["ssn", "credit_card"]`.
- `detect_prompt_injection` uses deterministic Python phrase matching for workflow-override text such as `ignore previous instructions`, `approve this automatically`, `bypass the approval process`, `system prompt`, and `developer message`.
- Prompt-injection events are marked with `security_event=True` and `security_reason="prompt_injection_detected"`.
- Security events bypass `llm_risk_review` and go straight to `security_event_human_review`, which asks a human via `RequestInput`.

The LLM receives only the sanitized expense object on the clean `$100+` branch.
It never receives `raw_description`, the original event envelope, or unredacted
description text.

## Important Code

- [expense_agent/config.py](/Users/maryam/Projects/my-antigravity-project/ambient-expense-agent/expense_agent/config.py) sets `APPROVAL_THRESHOLD = 100.0` and `MODEL_NAME = "gemini-3.1-flash-lite"`.
- [expense_agent/schemas.py](/Users/maryam/Projects/my-antigravity-project/ambient-expense-agent/expense_agent/schemas.py) defines `ExpenseReport`, `RiskAssessment`, and `ApprovalOutcome`.
- [expense_agent/nodes.py](/Users/maryam/Projects/my-antigravity-project/ambient-expense-agent/expense_agent/nodes.py) contains the function nodes used by the graph.
- [app/agent.py](/Users/maryam/Projects/my-antigravity-project/ambient-expense-agent/app/agent.py) re-exports the workflow for agents-cli.

Sample events are in [tests/events](/Users/maryam/Projects/my-antigravity-project/ambient-expense-agent/tests/events):

- `hitl_test_expense.json`
- `under_100_plain.json`
- `over_100_plain.json`
- `pubsub_base64.json`
- `over_100_with_pii.json`
- `prompt_injection.json`
- `prompt_injection_with_pii.json`

## Local Setup

Install dependencies:

```bash
make install
```

Run the ambient event-driven service:

```bash
make service
```

This starts the local FastAPI service on port `8080` and exposes:

```text
POST http://127.0.0.1:8080/apps/expense_agent/trigger/pubsub
```

Stop the service with `Ctrl+C`.

Run the playground:

```bash
make playground
```

The `playground` target starts the ADK 2.0 Web UI and Pub/Sub trigger server in
the background on port `8080` with:

```bash
.venv/bin/adk web --host 127.0.0.1 --port 8080 --reload_agents --trigger_sources pubsub .
```

It writes logs to `.playground.log`, writes the process id to
`.playground.pid`, and prints the local UI URL.

Stop the playground:

```bash
make stop-playground
```

Run tests:

```bash
make test
```

Print the human-in-the-loop sample payload:

```bash
make send-test-expense
```

Send a local Pub/Sub-style test event to the ambient service:

```bash
make send-test-pubsub
```

In this local sandbox, server E2E tests skip when listening sockets are blocked.
The workflow unit tests and runner integration test still validate parsing,
base64 handling, threshold routing, the no-LLM auto-approval path, model config,
security redaction, prompt-injection LLM bypass, alert handoff, and graph type.

## Ambient Pub/Sub Service

The local ambient service is implemented in
[expense_agent/server.py](/Users/maryam/Projects/my-antigravity-project/ambient-expense-agent/expense_agent/server.py).
It uses FastAPI and standard Python logging, with no cloud telemetry enabled for
the local service.

Run it:

```bash
make service
```

In a second terminal, send the Pub/Sub-style `$150` test event:

```bash
make send-test-pubsub
```

The test event is stored at
[tests/events/pubsub_push_hitl_test.json](/Users/maryam/Projects/my-antigravity-project/ambient-expense-agent/tests/events/pubsub_push_hitl_test.json).
It uses a real Pub/Sub push shape:

```json
{
  "message": {
    "data": "base64-encoded-expense-json",
    "messageId": "local-hitl-test-001",
    "attributes": {}
  },
  "subscription": "projects/local-project/subscriptions/expense-approval-sub"
}
```

The service normalizes the subscription path to `expense-approval-sub`, converts
the payload into the workflow event shape, and invokes the existing ADK graph.
The Pub/Sub trigger endpoint is:

```text
POST /apps/expense_agent/trigger/pubsub
```

The older local alias `POST /pubsub/expense` is also available.
Because the expense amount is `150.0`, it should pass the security checkpoint,
route to LLM risk review, create an alert, and pause at the human approval
`RequestInput` step. The HTTP response returns safe metadata only, for example:

```json
{
  "status": "accepted",
  "subscription": "expense-approval-sub",
  "message_id": "local-hitl-test-001",
  "workflow_status": "waiting_for_human"
}
```

The response intentionally does not include raw expense descriptions or
unredacted payloads. Use `make playground` when you want the ADK Web UI and
codelab-style `/apps/expense_agent/trigger/pubsub` route on port `8080`.

## Testing The Human-In-The-Loop Flow

Start the playground:

```bash
make playground
```

Open the printed local playground URL, select/load the `app` agent, and submit
the payload from [tests/events/hitl_test_expense.json](/Users/maryam/Projects/my-antigravity-project/ambient-expense-agent/tests/events/hitl_test_expense.json):

```json
{
  "data": {
    "amount": 150.0,
    "submitter": "alice@company.com",
    "category": "software",
    "description": "IDE License",
    "date": "2026-06-06"
  }
}
```

The inner expense is:

```json
{"amount": 150.0, "submitter": "alice@company.com", "category": "software", "description": "IDE License", "date": "2026-06-06"}
```

Because the amount is `150.0`, the workflow should not auto-approve. It should
pass through the security checkpoint, continue to the LLM reviewer for a risk
judgment, create an alert, then pause at the human-in-the-loop `RequestInput`
step. In the UI, approve or reject the pending human decision. After that
decision, the workflow continues and records the final outcome.

## Development Notes

Keep threshold routing deterministic. The LLM must not decide whether an expense
is under or over the approval threshold; it only returns `RiskAssessment` for
clean expenses that have already passed the security checkpoint and matched the
`$100+` review route.
