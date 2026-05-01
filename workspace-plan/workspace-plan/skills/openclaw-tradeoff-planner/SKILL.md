---
name: openclaw-tradeoff-planner
description: build and use a strict network-aware end-edge-cloud inference planner for openclaw. use when chatgpt needs to discover live model ids from cloud, edge, and device endpoints, collect explicit telemetry such as /v1/models reachability, ttft, end-to-end latency, and tokens per second, infer a task-specific stage graph for an unseen task from generic task signals rather than fixed scenarios, and recommend where each inference stage should run while balancing latency, privacy, cost, and capability fit. ordinary planning requests must call make_plan.py once and should not manually chain separate discovery and probe commands. respond in chinese.
---

# OpenClaw Tradeoff Planner

Read these files first when using or updating this skill:
- `AGENTS.md`
- `TOOLS.md`
- `requirements.py`
- `stage_parser.py`

## Strict workflow

1. Read `/Users/dychen/.openclaw/workspace-plan/skills/openclaw-tradeoff-planner/registry/site_profiles.json` for cloud, edge, and device endpoints.
2. Read `/Users/dychen/.openclaw/workspace-plan/skills/openclaw-tradeoff-planner/registry/model_registry.json` for qwen model metadata and priors.
3. For an ordinary planning request, run `/Users/dychen/.openclaw/workspace-plan/skills/openclaw-tradeoff-planner/runtime/make_plan.py` exactly once.
4. Let `make_plan.py` perform one discovery, then candidate probing, then aggregation, then stage-level planning.
5. Return a Chinese explanation grounded only in this invocation’s outputs.

## Additional rules

- Do not manually chain multiple exec calls unless the user explicitly asks for component-level debugging.
- Do not describe a non-live model alias as if it were returned by `/v1/models`.
- If a requested or inherited alias cannot be resolved to a current live model, treat it as a skipped probe rather than a fatal planning failure.
