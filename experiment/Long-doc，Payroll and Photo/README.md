# 云 / 边 / 端阶段化路由实验 Workspace

面向论文实验的**纯代码**流水线：按任务 JSON 定义阶段，通过 **`config/mcp_route_profiles.json`** 为每个阶段绑定 **站点（cloud / edge / device）** 与 **模型 id**，由 **`orchestrator/stage_runner.py`** 顺序执行并记账（耗时、token、`summary.json`）。

设计说明见根目录 **`实验设计.md`**；跑数记录见 **`实验记录.xlsx`**。  
**不包含** Agent TARS / Tarko 客户端；动态鲁棒性、机械臂等任务未在本仓库实现自动化（见 `实验设计.md` 中相关章节）。

---

## 核心内容

- **主实验任务（已实现）**
  - 拍照搜题：`tasks/photo_math.json`
  - 长文档审阅：`tasks/longdoc_review.json`
- **隐私案例（已实现）**
  - 工资表统计：`tasks/payroll_avg_salary.json`
- **6 个站点化 MCP**：cloud / edge / device × vision / reasoning（`mcp_servers/*.py`，入口登记在 `config/mcp_servers.json`）
- **可选 local workflow MCP**：`local_workflow_server.py`（供独立 MCP 客户端使用；`stage_runner` 以 `stages/*.py` 本地阶段为主）

---

## 目录结构（节选）

```text
agent_tars_stage_workspace/
├── config/
│   ├── mcp_route_profiles.json   # 阶段 → 站点 / target / model（实验主控制面）
│   ├── mcp_servers.json
│   └── policies.json
├── docs/
│   ├── 01_experiment_task_partition.md
│   ├── 02_mcp_architecture_and_flows.md
│   ├── 03_stage_runner_and_profiles.md
│   ├── 04_experiment_routing_playbook.md
│   └── 05_stage_mcp_control.md
├── orchestrator/                 # stage_runner、mcp_router、计时与 token 汇总
├── stages/                       # 各任务阶段逻辑
├── tasks/                        # 任务定义 JSON
├── scripts/                      # run_paper_experiments、mcp_smoke_test
├── experiments/README.md         # profile 与主实验对照说明
├── mcp_servers/
├── outputs/                      # 每次运行产物（按 task_id / profile 分目录）
└── tests/
```

---

## 快速开始

### 1）环境变量

```bash
cp .env.example .env
```

填写 `CLOUD_API_BASE_URL`、`EDGE_API_BASE_URL`、`DEVICE_API_BASE_URL` 及对应 `API_KEY`（OpenAI 兼容 `/v1` + `/chat/completions`）。详见 `docs/03_stage_runner_and_profiles.md`。

### 2）跑单个任务

```bash
python orchestrator/stage_runner.py --task tasks/payroll_avg_salary.json --mock
python orchestrator/stage_runner.py --task tasks/longdoc_review.json --route-profile default
```

产物：`outputs/<task_id>/<route_profile>/summary.json`、`stage_log.jsonl` 等。

### 3）批量 profile 对照

```bash
python scripts/run_paper_experiments.py --tasks tasks/longdoc_review.json tasks/photo_math.json
```

### 4）MCP 单测（可选）

```bash
python scripts/mcp_smoke_test.py reasoning cloud
```

---

## 文档索引

| 文档 | 内容 |
|------|------|
| `实验设计.md` | 论文级实验设计与叙事（权威） |
| `docs/03_stage_runner_and_profiles.md` | 编排器用法、`target` 语义 |
| `docs/05_stage_mcp_control.md` | 改 profile、命令行 override |
| `experiments/README.md` | `cloud_only` / `ours` 等 profile 对照表 |

---

## 定位说明

本仓库提供：**可重复、可记账本**的阶段路由骨架（MCP + 本地阶段 + `agent_edge` 直连边侧 API），便于做多站点、多模型对比；调度策略的「测量 + 规划」可在本流水线之上扩展，而非绑定某一 UI 框架。
