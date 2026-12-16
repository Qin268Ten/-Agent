# STATE_SCHEMA.md - TripState 字段所有权

> `TripState` 以 `TypedDict` 定义（LangGraph 状态载体）；Pydantic 模型仅用于各 Agent 的结构化输出校验。

| 字段名 | 类型 | 写入者 | 读取者 | 更新时机 | 备注 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `destination` | str | analyst | 全部 | analyst 提取/兜底后 | 不可变；用户说“没想好/随便推荐”时，以出发地为中心随机抽取约 300km 上下的城市 |
| `days` | int | analyst | planner, booker, budgeter | analyst 提取后 | 不可变；未提及时默认 5 |
| `dates` | dict | analyst | planner, booker | analyst 首次提取后 | 不可变；`{"start": str\|None, "end": str\|None}`，可为空 |
| `budget_total` | float | analyst | budgeter, validator | analyst 首次提取后 | 不可变；`-1` 表示预算不限（充足/不考虑预算） |
| `travelers` | int | analyst | planner, booker, budgeter | analyst 提取后 | 不可变；未提及时默认 1 |
| `preferences` | list[str] | analyst | planner | analyst 提取后 | 不可变；非必填，未提及/无偏好时默认 `[]` |
| `origin` | str | analyst | booker | analyst 首次提取后 | 不可变；出发城市，**必填**，缺失时触发追问 |
| `must_visit` | list[str] | analyst | planner, validator, app.py | analyst 提取并校验后 | 不可变；用户明确指定必去景点（校验后存规范景点名，未找到会 interrupt 提示）；指定日期安排的景点也会并入 |
| `scheduled_visits` | list[dict] | analyst | planner, validator, app.py | analyst 提取并校验后 | 不可变；`[{"day": int, "name": str}]`，用户指定“第X天去某景点”（校验后存规范景点名；超出 1..days 的天数要求被丢弃并记警告，找不到会 interrupt 提示） |
| `missing_info` | list[str] | analyst | analyst | analyst 每次提取后 | 临时字段 |
| `daily_plan` | list[dict] | planner | booker, budgeter, validator | planner 每次执行 | 覆盖写 |
| `plan_revision` | int | planner | booker, budgeter, validator, supervisor | planner 每次执行 +1 | 方案修订版本，供 supervisor 判断各节点产出是否新鲜 |
| `planner_tool_notes` | list[dict] | planner | reflection, supervisor | planner 每次执行 | 本次 tool-calling 工具调用摘要（tool/ok/summary） |
| `hotel_options` | list[dict] | booker | budgeter | booker 每次执行 | 覆盖写 |
| `transport_options` | list[dict] | booker, 前端 | budgeter, validator | booker 每次执行 | 覆盖写；含 train/flight/ship 三种方式各 Top3 |
| `service_revision` | int | booker | supervisor | booker 每次执行 | booker 产出对应的 `plan_revision` |
| `cost_summary` | dict | budgeter | validator | budgeter 每次执行 | 覆盖写 |
| `budget_revision` | int | budgeter | supervisor | budgeter 每次执行 | budgeter 产出对应的 `plan_revision` |
| `validation_result` | str | validator | graph 路由, supervisor | validator 每次执行 | PASS/FAIL |
| `validation_reason` | str | validator, planner | planner, app.py | validator 每次执行 | FAIL 原因，planner 重试时读取修正 |
| `retry_count` | int | validator | graph 路由, planner, supervisor | validator FAIL 时 +1 | 只增不减 |
| `final_warning` | str | validator | app.py | retry_count 达到 3 时写入 | 妥协方案警告 |
| `validated_revision` | int | validator | supervisor | validator 每次执行 | 已裁决的 `plan_revision` |
| `supervisor_route` | str | supervisor | graph 条件边 | supervisor 每次决策 | 下一步节点或 finish |
| `supervisor_reason` | str | supervisor | 日志/前端 | supervisor 每次决策 | 决策理由 |
| `supervisor_steps` | int | supervisor | supervisor | supervisor 每次决策 +1 | 决策步数，硬上限 12 |
| `planner_hint` | str | supervisor | planner | supervisor 路由 planner 时写入 | 预算超支等自主重排提示 |
| `supervisor_self_fixes` | int | supervisor | supervisor | 预算超支打回 planner 时 +1 | 上限 1 次 |
| `reflection` | list[dict] | reflection | planner, supervisor, app.py | validator FAIL 后追加 | 失败原因、已尝试方案、工具摘要与修正建议（最多 10 条） |
| `interrupt_question` | str | analyst | app.py | 保留为空 | 问题文本通过 `interrupt()` 载荷返回，不写入状态 |

## 红线
- **禁止跨权写入**：任何 Agent 不得修改"写入者"不是自己的字段
- **并行字段隔离**：若后续引入并行 Agent，并行任务输出先写入 `temp_*` 临时字段，由汇总节点统一合并
- **不可变字段保护**：标记为"不可变"的字段，一旦写入后任何 Agent（含 analyst 自身）不得修改，违反则抛出 `ImmutableFieldError`
