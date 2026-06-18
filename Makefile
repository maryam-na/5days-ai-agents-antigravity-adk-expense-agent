.PHONY: install playground stop-playground service test send-test-expense send-test-pubsub generate-traces grade

PLAYGROUND_HOST ?= 127.0.0.1
PLAYGROUND_PORT ?= 8080
PLAYGROUND_URL := http://$(PLAYGROUND_HOST):$(PLAYGROUND_PORT)
SERVICE_HOST ?= 0.0.0.0
SERVICE_PORT ?= 8080
SERVICE_URL := http://127.0.0.1:$(SERVICE_PORT)
PLAYGROUND_LOG := .playground.log
PLAYGROUND_PID := .playground.pid
TEST_EXPENSE := tests/events/hitl_test_expense.json
TEST_PUBSUB := tests/events/pubsub_push_hitl_test.json
ADK := .venv/bin/adk
PYTHON := .venv/bin/python

install:
	uv sync --dev

playground:
	@if [ -f "$(PLAYGROUND_PID)" ] && kill -0 "$$(cat "$(PLAYGROUND_PID)")" 2>/dev/null; then \
		echo "Playground already running at $(PLAYGROUND_URL)"; \
		echo "PID: $$(cat "$(PLAYGROUND_PID)")"; \
		echo "Logs: $(PLAYGROUND_LOG)"; \
	else \
		rm -f "$(PLAYGROUND_PID)"; \
		nohup "$(ADK)" web --host "$(PLAYGROUND_HOST)" --port "$(PLAYGROUND_PORT)" --reload_agents --trigger_sources pubsub . >"$(PLAYGROUND_LOG)" 2>&1 & \
		echo $$! > "$(PLAYGROUND_PID)"; \
		echo "Playground starting at $(PLAYGROUND_URL)/dev-ui/?app=expense_agent&userId=test-sub"; \
		echo "Pub/Sub trigger: $(PLAYGROUND_URL)/apps/expense_agent/trigger/pubsub"; \
		echo "Logs: $(PLAYGROUND_LOG)"; \
		echo "PID file: $(PLAYGROUND_PID)"; \
	fi

stop-playground:
	@if [ -f "$(PLAYGROUND_PID)" ]; then \
		PID="$$(cat "$(PLAYGROUND_PID)")"; \
		if kill -0 "$$PID" 2>/dev/null; then \
			kill "$$PID"; \
			echo "Stopped playground process $$PID"; \
		else \
			echo "No running playground process for PID $$PID"; \
		fi; \
		rm -f "$(PLAYGROUND_PID)"; \
	else \
		echo "No $(PLAYGROUND_PID) file found"; \
	fi

service:
	"$(PYTHON)" -m uvicorn expense_agent.server:app --host "$(SERVICE_HOST)" --port "$(SERVICE_PORT)"

test:
	"$(PYTHON)" -m pytest

send-test-expense:
	@echo "Use this payload in the ADK playground UI at $(PLAYGROUND_URL):"
	@echo
	@cat "$(TEST_EXPENSE)"
	@echo
	@echo "Select/load the app agent, submit the JSON above, then approve or reject the RequestInput prompt."

send-test-pubsub:
	@echo "POST $(TEST_PUBSUB) to $(PLAYGROUND_URL)/apps/expense_agent/trigger/pubsub"
	@curl -sS -X POST "$(PLAYGROUND_URL)/apps/expense_agent/trigger/pubsub" \
		-H "Content-Type: application/json" \
		--data-binary @"$(TEST_PUBSUB)"
	@echo

generate-traces:
	"$(PYTHON)" tests/eval/generate_traces.py

grade: generate-traces
	agents-cli eval grade \
		--traces artifacts/traces/generated_traces.json \
		--config tests/eval/eval_config.yaml \
		--output artifacts/grade_results \
		--metrics routing_correctness,security_containment
