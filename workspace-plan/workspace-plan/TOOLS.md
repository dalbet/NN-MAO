# TOOLS.md

## 目的

这个 agent 负责“测量 + 规划”，不负责实际执行用户任务。

## 默认入口

普通规划请求只使用这一条命令：
```bash
python /Users/dychen/.openclaw/workspace-plan/skills/openclaw-tradeoff-planner/runtime/make_plan.py --task "在这里写任务"
```

## 仅在用户显式要求时才使用的辅助入口

发现在线模型：
```bash
python /Users/dychen/.openclaw/workspace-plan/skills/openclaw-tradeoff-planner/runtime/discover_models.py
python /Users/dychen/.openclaw/workspace-plan/skills/openclaw-tradeoff-planner/runtime/discover_models.py --site edge
```

探测单个已发现模型：
```bash
python /Users/dychen/.openclaw/workspace-plan/skills/openclaw-tradeoff-planner/runtime/probe_text.py --site edge --model <LIVE_MODEL_ID> --timeout 10
```

## 严格规则

- `make_plan.py` 是普通规划请求的唯一默认入口。
- 除非用户明确要求单独 discovery 或单独 probe，否则不要在同一次规划会话里额外调用 `discover_models.py`、`probe_text.py` 或 `planner_main.py`。
- `discover_models.py` 是当前在线模型 id 的唯一事实来源。
- `probe_text.py` 只能探测 live `/v1/models` 真返回过的模型 id；如果收到旧别名或快照名，只能尝试解析为 live 模型或跳过，不能把它当作本轮 live 结果。
- `probe_text.py` 默认只使用固定健康探测 prompt，不使用用户原始任务文本做 probe。
- 先做站点级轻量发现，再按阶段做候选筛选与文本探测。
- 阶段先应用硬约束过滤，再进入软打分。
- 不要把固定场景名当作规划逻辑的核心；真正的核心是任务信号、阶段、模型画像与约束。
