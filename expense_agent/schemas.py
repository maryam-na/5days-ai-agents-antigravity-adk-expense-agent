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

from typing import Literal

from pydantic import BaseModel, Field


class ExpenseReport(BaseModel):
    """Canonical representation of a single expense item."""

    amount: float = Field(..., description="Expense amount in USD.")
    submitter: str = Field(
        ..., description="Name of the person who submitted the expense."
    )
    category: str = Field(
        ..., description="Expense category, e.g. 'travel', 'meals', 'software'."
    )
    description: str = Field(
        ..., description="Free-text description of what the expense was for."
    )
    date: str = Field(..., description="ISO-8601 date string, e.g. '2026-06-18'.")


class RiskAssessment(BaseModel):
    """Output schema for the LLM risk-review node."""

    risk_level: Literal["low", "medium", "high"] = Field(
        ..., description="Overall risk classification."
    )
    risk_factors: list[str] = Field(
        default_factory=list,
        description="Specific risk factors identified; empty list if none.",
    )
    summary: str = Field(
        ...,
        description="One or two sentence plain-English summary for the human approver.",
    )


class SecurityInfo(BaseModel):
    """Deterministic security-checkpoint metadata for the expense."""

    prompt_injection_detected: bool = Field(
        ..., description="True when the description tried to override workflow rules."
    )
    redactions: list[Literal["ssn", "credit_card"]] = Field(
        default_factory=list,
        description="Sensitive-data categories redacted from the description.",
    )
    security_event: bool = Field(
        ..., description="True when the expense must bypass the LLM for human review."
    )
    security_reason: Literal["prompt_injection_detected"] | None = Field(
        default=None, description="Reason this expense became a security event."
    )


class ApprovalOutcome(BaseModel):
    """Final decision record emitted as the workflow's output."""

    expense: ExpenseReport
    decision: Literal["approved", "rejected"]
    reason: str = Field(..., description="Human-readable explanation of the decision.")
    reviewed_by: Literal["auto", "human"] = Field(
        ...,
        description="'auto' for threshold-based approval, 'human' for HITL decisions.",
    )
    risk_assessment: RiskAssessment | None = Field(
        default=None,
        description="Populated only for expenses that went through LLM review.",
    )
    security: SecurityInfo | None = Field(
        default=None,
        description="Security-checkpoint metadata for the sanitized expense.",
    )
