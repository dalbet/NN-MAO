# TOOLS.md

## Robot Control Environment

This workspace uses a local robot-control skill named robot-control.

The robot is controlled through the bundled local bridge script:
./skills/robot-control/scripts/robot_mcp_openclaw_bridge.py

This bridge is the preferred and authoritative entry point for robot actions in this workspace.

Do not hand-write curl commands when the bridge script can handle the request.
Do not invent unsupported tasks.
Do not assume free-form robot actions are always available.

## Backend Connection

The bridge talks to a Jetson-hosted robot service.

Default connection:
- Host: 192.168.31.40
- Port: 8080

These may be overridden by environment variables:
- JETSON_HOST
- JETSON_PORT

Derived backend endpoints:
- /robot/tasks
- /robot/status
- /robot/execute
- /robot/reset
- /robot/scene_info

If the robot appears unavailable, check whether the Jetson host is reachable and whether the robot server is running.

## Primary Entry Points

Use the bridge script for all robot-related actions.

Natural-language robot command:
python3 ./skills/robot-control/scripts/robot_mcp_openclaw_bridge.py --text "<USER_REQUEST>"

Status check:
python3 ./skills/robot-control/scripts/robot_mcp_openclaw_bridge.py --status

Reset:
python3 ./skills/robot-control/scripts/robot_mcp_openclaw_bridge.py --reset

List supported tasks:
python3 ./skills/robot-control/scripts/robot_mcp_openclaw_bridge.py --tasks

Inspect scene:
python3 ./skills/robot-control/scripts/robot_mcp_openclaw_bridge.py --scene

Direct task-id execution:
python3 ./skills/robot-control/scripts/robot_mcp_openclaw_bridge.py --task-id "<TASK_ID>"

Optional execution parameters:
- --max-steps (default 240)
- --max-retries (default 1)
- --mid-verify (optional)

## Supported Fixed Tasks

The bridge currently contains these fixed task ids:

- open_middle_drawer
- put_bowl_on_stove
- put_wine_on_cabinet
- open_top_drawer_put_bowl_inside
- put_bowl_on_cabinet
- push_plate_to_front_of_stove
- put_cream_cheese_in_bowl
- turn_on_stove
- put_bowl_on_plate
- put_wine_on_rack

Prefer these exact task ids when a direct task-id call is needed.

## Natural-Language Routing Behavior

The bridge can map Chinese or English user requests into fixed robot intents.

It recognizes four non-execution intent families:
- scene
- status
- reset
- tasks

It also supports one built-in composite goal:
- 热奶酪
- 热一下奶酪
- 我想要热奶酪
- heat cheese
- heat the cream cheese

This composite goal expands into:
1. put_cream_cheese_in_bowl
2. put_bowl_on_stove
3. turn_on_stove

The bridge also uses keyword normalization and soft matching for words like:
- open / 打开
- put / 放
- push / 推
- turn on / 开启
- bowl / 碗
- plate / 盘子
- stove / 炉子 / 灶台
- cabinet / 柜子
- drawer / 抽屉
- wine / 红酒瓶
- cheese / 奶油奶酪
- rack / 架子

If the mapping confidence is low or ambiguous, the bridge will refuse to claim a supported action and will return a failure-style response with supported task ids.

## Verification and Success Rules

A command being accepted is not the same as task completion.

The bridge performs follow-up polling after reset and execute operations.
Polling behavior:
- up to 12 rounds
- about 1 second interval per round

During polling, the bridge may report:
- current busy status
- current task id
- retry count
- approximate executed steps

After polling, the bridge may summarize:
- visual verification success
- visual verification failure
- retrying state
- last backend result message
- fallback message indicating the robot returned to idle

Treat execution as truly successful only when there is evidence such as:
- last_verification.task_success = true
- a clear backend success message
- scene/status results consistent with the requested action

Do not claim success only because the script returned JSON.

## Recommended Usage Policy

For object-manipulation requests:
1. Check status first if the robot may already be busy
2. Check scene if object placement matters
3. Execute the action through the bridge
4. Summarize any followup.updates
5. Re-check status
6. Re-check scene if object state should have changed

For ambiguous requests:
- prefer --tasks or --scene first
- do not guess unsupported tasks

For repeated failures:
- inspect status
- inspect scene
- consider reset only if the robot is stuck or the user explicitly asks

## Reset Policy

Use reset in these cases:
- the user explicitly asks for reset
- the robot is stuck
- a prior execution clearly failed and reset is the safest recovery step

Do not reset automatically after every failure.

## Error Interpretation

Common failure classes in this environment may include:
- unsupported task phrasing
- ambiguous mapping
- network error to Jetson host
- backend HTTP error
- scene constraint / manipulation failure
- verification failure
- robot busy state
- execution retry in progress

When the bridge returns an error:
- report the real error
- do not convert it into a success-style summary
- say whether the problem looks like routing, network, backend, or execution failure

## Response Style for This Tool

When command output includes followup.updates, summarize them naturally in Chinese.

Examples:
- 正在执行操作……
- 视觉验证判定任务成功。
- 任务验证失败，正在自动重试。
- 命令已执行完成或已回到空闲状态。

When the bridge returns unsupported mapping:
- explain that the request could not be reliably matched to a fixed supported task
- show or reference supported task ids

## Local Maintenance Notes

Keep this file updated with environment-specific facts such as:
- actual Jetson IP if changed
- actual service port if changed
- known supported object names
- scene-specific constraints
- recurring backend error messages
- safe retry policy
- whether mid_verify works reliably in this environment

If a stable lesson is learned from robot failures, write it here rather than relying on memory alone.
