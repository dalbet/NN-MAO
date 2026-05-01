---
name: robot-control
description: control a jetson-hosted simulated robot arm through a bundled local python bridge. use when the user asks to move the robot, inspect the scene, check status, list supported robot tasks, reset the robot, or give a natural-language robot goal. for natural-language robot requests, run the bundled bridge script directly and pass the user's original wording through with --text. the bridge forwards the raw goal to jetson, and jetson may plan it into supported atomic subtasks and execute them step by step. use the bridge for status, scene inspection, reset, and task lookup instead of hand-writing curl requests or using other robot tools.
---

Use the bundled local bridge script for all robot actions.

Commands:

- For a natural-language robot instruction or goal, run:
  `python3 /Users/dychen/.openclaw/workspace/robot-control/scripts/robot_mcp_openclaw_bridge.py --text "<USER_REQUEST>"`

- To check robot status, run:
  `python3 /Users/dychen/.openclaw/workspace/robot-control/scripts/robot_mcp_openclaw_bridge.py --status`

- To reset the robot, run:
  `python3 /Users/dychen/.openclaw/workspace/robot-control/scripts/robot_mcp_openclaw_bridge.py --reset`

- To list supported atomic tasks or capabilities, run:
  `python3 /Users/dychen/.openclaw/workspace/robot-control/scripts/robot_mcp_openclaw_bridge.py --tasks`

- To inspect the current scene or ask what is on the table, run:
  `python3 /Users/dychen/.openclaw/workspace/robot-control/scripts/robot_mcp_openclaw_bridge.py --scene`

Rules:

- Pass the user's original robot request through to the bridge for natural-language commands. Do not manually rewrite it into curl or pre-plan the task outside the bridge unless the bridge output itself requires a follow-up command.
- Treat the jetson side as the planner / executor. The mac side should forward the goal and then report status updates naturally.
- Do not invent unsupported low-level robot actions. If the bridge or jetson rejects the request, report the real error.
- Do not hand-write curl commands when the bundled bridge script can do the action.
- When command output contains `followup.updates`, summarize them naturally in Chinese, for example `正在执行操作……` or `命令已执行完成或已回到空闲状态。`
- When the user asks about the current scene, prefer the bridge's scene output and summarize it in Chinese.
- When the user asks what tasks are supported, present the supported atomic tasks returned by the bridge, and make it clear that complex goals may be decomposed into these subtasks on the jetson side.
