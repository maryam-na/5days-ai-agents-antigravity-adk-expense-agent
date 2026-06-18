# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Wires the expense-approval graph and exports root_agent + app.

Graph topology
--------------

    START
      │
      ▼
  parse_expense          ← decode envelope, validate fields
      │
      ▼
  security_checkpoint    ← redact PII, detect prompt injection
      │
      ├─── route="security_review" ─► security_event_human_review ──┐
      │                                                              │
      ▼                                                              │
  route_expense          ← pure-Python threshold check (no LLM)
      │
      ├─── route="auto"  ──────► auto_approve     ──────────────┐
      │                                                          │
      └─── route="review" ─────► llm_risk_review               │
                                      │ (LlmAgent,              │
                                      │  output_schema=         │
                                      │  RiskAssessment)        │
                                      ▼                          │
                                 raise_alert                     │
                                      │                          │
                                      ▼                          │
                                 human_approval                  │
                                 (HITL via RequestInput)         │
                                      │                          │
                                      └──────────────────────────┘
                                                   │
                                                   ▼
                                            record_outcome    ← terminal node
"""

from google.adk.agents import LlmAgent
from google.adk.apps import App
from google.adk.workflow import Workflow

from .config import MODEL_NAME
from .nodes import (
    auto_approve,
    human_approval,
    parse_expense,
    raise_alert,
    record_outcome,
    route_expense,
    security_checkpoint,
    security_event_human_review,
)
from .schemas import RiskAssessment

# ---------------------------------------------------------------------------
# LLM risk-review node
# ---------------------------------------------------------------------------
# This is the ONLY node that calls the model. It receives only the sanitized
# expense dict from security_checkpoint via route_expense on the clean "review"
# branch.
#
# output_schema  — forces structured JSON output; node_input delivered to
#                  human_approval will be a validated RiskAssessment dict.
# output_key     — also writes the result into ctx.state["risk_assessment"]
#                  so human_approval can read it when it resumes.
# ---------------------------------------------------------------------------
llm_risk_review = LlmAgent(
    name="llm_risk_review",
    model=MODEL_NAME,
    instruction="""You are a corporate expense-policy compliance analyst.

You will receive an expense report in JSON format.  Analyse it for financial
risk factors such as:
  - Amount that seems unusually high for the stated category
  - Vague, ambiguous, or incomplete description
  - Suspicious date (weekend, public holiday, far future/past)
  - Category that does not match the description
  - Potential policy violation (e.g. alcohol under "meals", personal item)

Return ONLY a structured JSON object matching the RiskAssessment schema:
  risk_level   : "low" | "medium" | "high"
  risk_factors : list of specific issues found (empty list if none)
  summary      : 1-2 sentence plain-English summary for the human approver
""",
    output_schema=RiskAssessment,
    # Stores the RiskAssessment dict in ctx.state["risk_assessment"]
    # so human_approval can still access it after it resumes
    output_key="risk_assessment",
)

# ---------------------------------------------------------------------------
# Workflow graph
# ---------------------------------------------------------------------------
root_agent = Workflow(
    name="expense_approval",
    description=(
        "Ambient expense-approval workflow.  Expenses below the configured "
        "threshold are auto-approved instantly (no LLM). Larger clean expenses "
        "go through LLM risk review, then pause for human approval. Prompt "
        "injection events bypass the LLM and go straight to human review."
    ),
    edges=[
        # ── Entry point ────────────────────────────────────────────────────
        # Chain tuple: START → parse_expense (unconditional)
        ("START", parse_expense),
        # ── Security checkpoint (pure Python) ─────────────────────────────
        # Redacts PII and routes prompt-injection attempts away from the LLM.
        (parse_expense, security_checkpoint),
        (
            security_checkpoint,
            {"clean": route_expense, "security_review": security_event_human_review},
        ),
        # ── Conditional fan-out via RoutingMap ─────────────────────────────
        # The RoutingMap dict as the second element of a chain tuple creates
        # one routed Edge per key.  This produces:
        #   route_expense → auto_approve     (route="auto")
        #   route_expense → llm_risk_review  (route="review")
        (route_expense, {"auto": auto_approve, "review": llm_risk_review}),
        # ── Branch A tail: auto_approve → record_outcome (unconditional) ───
        (auto_approve, record_outcome),
        # ── Branch B tail: LLM review → alert → HITL → record_outcome ─────
        # The LLM only judges risk. Alerting and final routing stay in Python.
        (llm_risk_review, raise_alert),
        (raise_alert, human_approval),
        (human_approval, record_outcome),
        (security_event_human_review, record_outcome),
    ],
)

# ---------------------------------------------------------------------------
# App wrapper (required by agents-cli and ADK runner)
# ---------------------------------------------------------------------------
app = App(
    root_agent=root_agent,
    name="expense_agent",
)
