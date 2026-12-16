# AGENT_AUTONOMY_STANDARD.md — 合格 Agent 标准与完全自主路线（阶段 1/2/3 已实施）

> 状态：设计文档 + 实施记录。阶段 1（planner tool-calling，`PLANNER_TOOL_CALLING`）、阶段 2（Supervisor 自主路由，`SUPERVISOR_AUTONOMY`）、阶段 3（偏好记忆/反思/工具降级，`USER_MEMORY_ENABLED`）均已实施；阶段 1/2 默认关闭灰度，阶段 3 记忆默认开启。配合 [TOOL_CALLING_SPEC.md](TOOL_CALLING_SPEC.md)。

## 1. 在本项目里，一个合格的 Agent 应做到什么

1. **目标清楚且有停止条件**：明确自己负责的子目标（提取需求 / 生成行程 / 比价 / 核算 / 裁决）与交付物，满足条件即结束，不无限循环。
2. **自主决策并闭环**：能根据已有状态选择动作——还需要什么信息、调哪个工具、结果够不够、是否继续查询、无法完成时是否追问或降级；形成“决策 → 调用工具 → 观察结果 → 修正”的循环。
3. **工具使用有纪律**：只用白名单只读工具；先查证再下结论，不编造工具外数据；工具报错能拿到错误标记并降级，不崩溃；调用次数/轮次有上限。
4. **状态读写守边界**：只写自己拥有的字段，不修改不可变字段；失败原因、工具结果、上一步产出能从状态里读回来复用。
5. **产出可校验**：核心结果走 Pydantic 结构化输出，能被下游和 validator 用确定性规则检查，不依赖 Prompt 口头承诺格式。
6. **遵守红线与约束**：预算员禁止 LLM 心算；规划师遵守闭馆日、全行程不重复、必去景点必排；校验员只给 PASS/FAIL 不改业务字段；自主决策不能绕过校验员与重试上限。
7. **可解释、可观测**：日志能还原调了什么工具、参数、为什么重试/打回、耗时多少。
8. **可度量**：有 PASS 率、工具调用次数、无效循环率、回退率、端到端时延等指标证明优于固定流程，而不是“看起来像 Agent”。

### 当前各 Agent 对照

| Agent | 当前状态 | 判定 |
| :--- | :--- | :--- |
| analyst | 满足 1/4/5/6，提取后固定代码调用 suggest/find | 合格的结构化节点，无工具自主性 |
| planner | 已补 tool-calling（阶段 1 完成，默认开关关闭）；保持目标/边界/可校验 | 合格；自主工具循环可按开关启用 |
| booker | 纯确定性工具节点 | 按规则合格，不算 LLM Agent |
| budgeter | 数字全部来自 `calculate_budget`，LLM 仅写建议 | 合规，自主性最低 |
| validator | 纯规则裁决 | 按规则合格，不算 LLM Agent |

> 结论：最需要补的是 **planner 的自主工具循环** 与 **supervisor 的自主路由**；其余节点的“确定性 + 边界”本身就是合格设计。

## 2. 做到“完全自主 Agent”的路线：受约束的自主（Autonomy inside rails）

保留确定性校验员作为硬护栏（4B 模型 + 4K 上下文不适合无上限自由循环）。

### 阶段 1：planner 真正自主使用工具（按 TOOL_CALLING_SPEC 实施）
- `bind_tools` 注册：`search_attractions`、`get_opening_hours`、`find_attraction_by_name`、`get_weather`、`calculate_distance`。
- ReAct 循环：LLM 自主决定调什么、看结果后继续或停止，上限 3 轮；失败/超限回退现有确定性流程；最终仍输出 `PlannerOutput` 并经代码复核补齐。

### 阶段 2：Supervisor 自主路由，替代固定边
- 新增 supervisor 节点（LLM 结构化输出 `{next, reason}`），根据 state 决定下一步：analyst / planner / booker / budgeter / validator / finish；条件边替代固定顺序。
- planner 可读取失败原因自我修正；预算超支可自行请求重新搜低价景点，不必等 validator 打回整条链。
- 硬约束：最大总步数 10~12、工具白名单、字段所有权、validator 仍拥有最高裁决与重试上限、每步写 checkpoint 与日志。

### 阶段 3：记忆与反思
- 新增 reflection 字段/节点：记录失败原因、已尝试方案、工具结果摘要，避免重复试错。
- 跨会话偏好记忆（SQLite 表）：记住常用出发地/偏好/预算风格，供 analyst 读取。
- 工具失败自动降级：高德失败换种子库、搜索无结果换关键词，均记录日志。

## 3. 边界与验收

- 自主的是“决策与工具调用”，不是绕过护栏：不改不可变字段、不让 LLM 算钱、不跳过 validator、不执行真实预订/支付。
- 验收指标：任务 PASS 率不降、平均工具调用/步数、无效循环占比、超限回退率、端到端时延。
- 灰度开关：`PLANNER_TOOL_CALLING`、`SUPERVISOR_AUTONOMY`；先对比再默认开启，4B 不稳定则保持默认关闭。

## 4. 实施记录（2026-12-16）

### 阶段 2：Supervisor 自主路由（`SUPERVISOR_AUTONOMY`，默认 false）
- `core/agents/supervisor.py` + `core/prompts/supervisor.txt`：supervisor 节点用 `invoke_structured(SupervisorDecision)` 从合法下一步中选 `{next, reason}`；`_allowed_next` 由 `plan_revision / service_revision / budget_revision / validated_revision` 推导合法集合；LLM 选择不在合法集合时回退默认并记警告。
- 护栏：最大步数 `SUPERVISOR_MAX_STEPS=12`；validator 仍拥有 PASS/FAIL 最高裁决与 `MAX_RETRY=3`；预算超支时合法集合为 `[validator, planner]`，可自主打回 planner（`planner_hint` 提示低价重排，最多 1 次 `supervisor_self_fixes`）；字段所有权全部走 `guard_update`。
- 图结构：`START→supervisor`，各节点返回 supervisor，`validator→reflector→supervisor`；固定边模式仍保留，仅新增 `reflector`、`memory_writer` 节点。
- 实测：Supervisor 模式杭州 3 日 68.5s PASS（6 步决策：analyst→planner→booker→budgeter→validator→finish，平均每步 +约 2s）；固定边回归杭州 2 日 21.6s PASS；单测覆盖合法集合、拒绝回退、预算超支自主重排、最大步数。

### 阶段 3：记忆与反思（`USER_MEMORY_ENABLED` 默认 true）
- **反思**：`core/agents/reflector.py` + `reflection` 状态字段；validator FAIL 后记录失败原因、已尝试方案、工具摘要（`planner_tool_notes`）、确定性修正建议（最多 10 条，同失败同方案不重复）；planner 重试 Prompt 携带最近 3 条反思。实测预算 300 元超支场景：3 次重试各生成 1 条反思、planner 依据失败原因与反思换了不同低价组合，达到重试上限后输出妥协方案与警告。
- **跨会话偏好记忆**：`core/memory.py`（SQLite `data/memory.db`）+ `core/agents/memory_writer.py`；方案最终 PASS 才写入；记录常用出发地（众数）、偏好标签（按次数 Top3）、预算风格（预算不限次数多于有限样本时记不限，否则取预算均值并取整到百元）；analyst 仅补全本次未提及的出发地/偏好/预算并记录 `memory_hit`。实测首次 PASS 后数据库写入 `{origin: 武汉, preferences: [人文, 自然], budget_total: 5000}`，第二次行程后预算均值更新为 4500。
- **工具失败自动降级**：`tool_degrade` 日志——高德无结果/失败回退种子库或模板、种子空回退高德、`search_attractions` 工具无结果放宽偏好重试、`find_attraction_by_name` 工具未命中时去括号关键词重试；异常统一返回 `{"error": ...}` 不崩溃。
- 单元/端到端测试：偏好记忆读写与预算风格推导、analyst 记忆补全、supervisor 护栏、reflection 去重、memory_writer 仅 PASS 写入、固定边与 Supervisor 模式各一次完整流程均通过。

### 对比测试（2026-12-16，qwen3.5:4b，隔离 `LOG_FILE` 与每次新建 `MEMORY_DB_PATH`）

| 场景 | 基线（固定边/无工具） | Agent 模式（Tool-Calling + Supervisor） |
| :--- | :--- | :--- |
| S1 完整需求（杭州 3 日） | PASS，35.2s | PASS，72.8s；工具 6 次（请求 10）、2 轮、supervisor 6 步 |
| S2 必去+指定日程（上海 3 日） | PASS，34.1s；第 3 天迪士尼 | PASS，73.3s；第 3 天迪士尼；工具 3 次、2 轮、supervisor 6 步 |
| S3 缺信息追问→补充 | 追问后 PASS，51.6s | 同样追问后 PASS，90.3s；工具 6 次、3 轮、supervisor 6 步 |
| S4 随机目的地+预算不限 | PASS，37.1s | PASS，79.5s；工具 6 次（请求 16）、2 轮、supervisor 6 步 |
| S5 超预算重试（预算 300 元） | FAIL 妥协，75.9s，retry=3，反思 3 条 | FAIL 妥协，148.7s，retry=2，反思 2 条，supervisor 12 步触达上限 |

- PASS 率：4 个可完成场景两种模式均 4/4 PASS；S5 在两种模式下都按预期超预算失败进入妥协，PASS 率不下降。
- 时延：Agent 模式常规场景比基线多约 38~40s（约 2.1 倍），主要来自 planner tool-calling 与每步 supervisor LLM 决策。
- 工具纪律：工具执行 3~6 次（上限 6 生效，S1/S4 模型分别请求 10/16 次被截断）、工具轮次 2~3（上限 3），工具失败 0、回退 0、降级 0。
- Supervisor：常规场景 6 步决策 0 拒绝、0 失败；S5 首次实测 12 步中 6 次在“仅一个合法下一步”时误选 planner，被代码护栏拦回。已在 supervisor Prompt 与状态摘要中明确“只有一个合法下一步时必须原样选择”，重跑 S5 拒绝次数 6→0，耗时 148.6s，结果一致（retry=2，12 步触达上限后输出 FAIL 妥协方案，`final_warning` 为空）。
- 结论：Agent 模式结果质量与基线持平、护栏与迭代上限有效；代价是约 2 倍时延，两个灰度开关继续保持默认关闭；记忆开关默认开启。
