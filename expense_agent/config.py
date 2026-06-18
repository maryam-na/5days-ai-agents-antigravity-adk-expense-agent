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

# ---------------------------------------------------------------------------
# Routing threshold
# Expenses *strictly below* this amount are auto-approved with no LLM call.
# Expenses at or above this amount go through LLM risk review + human approval.
# ---------------------------------------------------------------------------
APPROVAL_THRESHOLD: float = 100.0

# ---------------------------------------------------------------------------
# Model used for the LLM risk-review node only.
# Change here to switch models without touching any other file.
# ---------------------------------------------------------------------------
MODEL_NAME: str = "gemini-3.1-flash-lite"
