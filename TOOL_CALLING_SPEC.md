# TOOL_CALLING_SPEC.md — LLM Tool-Calling 规格（可使用 Tool / 非使用 Tools）

> 状态：**已实施（2026-12-16）**。planner 新增 tool-calling 分支（默认 `PLANNER_TOOL_CALLING=false` 关闭，开启后失败自动回退确定性链路）；可选 `sort_route` 未启用。

## 1. 目标

在本地 `qwen3.5:4b` + 现有免费/离线数据源的前提下，为部分 Agent 增加 **LLM 自主 tool-calling** 能力，使系统从“固定流程节点”向“真正的工具调用 Agent”演进，同时不引入拿不到的实时票价/余票数据源，也不破坏现有校验闭环。

## 2. Agent 规格总表：可使用 Tool / 非使用 Tools

| Agent | 规格 | 说明 | 允许的 Tools | 最终产出 |
| :--- | :--- | :--- | :--- | :--- |
| **analyst** | **非使用 Tools** | LLM 只做要素提取 `with_structured_output(TripElements)`；`suggest_destination` / `find_attractions` 由节点代码在提取后确定调用，不交给 LLM 选择 | 无（内部确定性调用：`suggest_destination`, `find_attractions`） | `TripElements` + analyst 状态字段 |
| **planner** | **可使用 Tools**（LLM 自主 tool-calling） | LLM 通过 `bind_tools` 自主决定调用哪些只读工具、调用几次，再输出结构化行程 `PlannerOutput` | `search_attractions`、`get_opening_hours`、`get_weather`、`calculate_distance`、`find_attraction_by_name`（可选 `sort_route`） | `PlannerOutput` → 代码复核补齐 → `daily_plan` |
| **booker** | **非使用 Tools（不调用 LLM）** | 纯确定性节点：固定调用酒店/交通/距离工具，返回 Top3 与三方式方案 | 无 LLM；内部：`mock_search_hotels`, `mock_search_transport` | `hotel_options`, `transport_options` |
| **budgeter** | **非使用 Tools（LLM 仅写建议）** | `calculate_budget` 由代码固定调用，保证“禁止 LLM 心算”红线；LLM 只读取费用汇总生成 `BudgetAdvice` | 无 LLM 工具；内部：`calculate_budget` | `cost_summary` |
| **validator** | **非使用 Tools（纯规则，不调用 LLM）** | 确定性校验规则 + 重试计数，最高裁决权 | 无；内部：`validate_route`, `calculate_budget`, `get_opening_hours` | `validation_result`, `validation_reason`, `retry_count`, `final_warning` |

> 结论：仅 **planner** 允许 LLM tool-calling；其余 Agent 保持确定性职责。未来若要扩展，可将 analyst 的 `geocode_city/suggest_destination`、budgeter 的 `calculate_budget` 改为 tool-calling，但需另行评审。

## 3. 可获取 Tools 清单（按来源）

### 3.1 已有可复用（高德 / 离线种子库 / 纯 Python）

| Tool 名（建议） | 来源 | 输入 | 输出（精简 JSON） | 备注 |
| :--- | :--- | :--- | :--- | :--- |
| `search_attractions` | 高德多边形 POI + 种子库合并 | `destination: str`, `preferences: list[str] = []`, `top_k: int = 8` | 景点列表：name/category/ticket_price/open_time/close_time/closed_weekdays/duration/lat/lng/source/rating | 已有，结果做 TopK 截断 |
| `get_opening_hours` | 高德缓存 + 种子库 + 模板回退 | `attraction_name: str`, `destination: str` | `{is_known, open_time, close_time, closed_weekdays, ticket_price}` | 已有 |
| `get_weather` | 高德天气预报（4 天） | `destination: str` | 日期/白天夜间天气/温度/风力 | 已有；无预报返回空 |
| `find_attraction_by_name` | 种子库 + 高德模糊匹配 | `destination: str`, `name: str` | 规范景点名 / `null` | 已有内部函数，需包装为 tool 并导出 |
| `calculate_distance` | 纯 Python（高德地理编码 + haversine） | `origin: str`, `destination: str` | `{distance_km, train_hours, flight_hours, ship_hours}` | **待新增**（复用 `_amap_geocode`/`_haversine_km`） |
| `suggest_destination` | 种子库城市中心 + 随机 | `origin: str` | 城市名 | 已有，analyst 内部使用，可选暴露 |
| `sort_route` | 纯 Python 最近邻 + 2-opt | `attractions: list[{name,lat,lng}]`, `days: int` | 按天排序后的景点分组 | **待新增（可选）** |

### 3.2 不用额外 key、可自行补充

- `calculate_distance` / 路线排序（最近邻 + 2-opt）
- 开放/闭馆日校验、班次时段冲突校验
- 节假日/工作日查询（本地节假日表或 `chinese-calendar`）
- 预算拆分类纯计算工具

### 3.3 免费外部 API（可选补充，不阻塞本期）

- Open-Meteo（免 key 天气）
- Nominatim / Overpass（OSM 地理编码/POI，注意限频）
- Wikidata / Wikipedia（景点简介）
- Nager.Date（节假日）、免费汇率 API（国际游换算）

### 3.4 明确不接入（拿不到 / 不合规 / 不稳定）

- 12306 / 携程 / 飞猪 / 去哪儿等实时火车票、酒店库存与价格
- 实时景区票价 / 预约余票、实时客流
- 付费聚合 API（除用户另行提供 key）

## 4. Tool 封装统一规范

- 每个 tool 用 LangChain `@tool` 装饰，入参使用 Pydantic ArgsSchema，带简短中文 description（≤60 字）。
- 返回必须是 JSON 可序列化 dict/list，控制体积（列表截断 TopN，字符串截断 ≤500 字）。
- 只读、无副作用；不写 State；不触发 interrupt；不调用 LLM。
- 异常不外抛：捕获后返回 `{"error": "..."}` 让 LLM 自行降级，日志记录 `tool_call | fail`。
- 所有 tool 调用记录日志：`tool_call | name=... | args=... | elapsed=... | ok=...`（敏感/超长参数截断）。
- 工具内部路径与现有 `core/tools/mock_api.py` 保持一致，不重复实现数据源。

## 5. Planner Tool-Calling 流程设计

```text
planner_node
  ├─ 固定准备（代码）：读 state → 候选池 search_attractions + must_visit 候选 + 天气
  ├─ 开关 PLANNER_TOOL_CALLING=true 时：
  │    llm_with_tools = get_llm().bind_tools(PLANNER_TOOLS)
  │    messages = [system(prompt), human(任务+候选摘要)]
  │    for round in range(MAX_TOOL_ROUNDS=3):
  │        resp = llm_with_tools.invoke(messages)
  │        if resp.tool_calls:
  │            逐个执行白名单 tool → 结果以 tool 消息回填（截断）
  │        else: break
  │    最后用 with_structured_output(PlannerOutput) 基于 messages 生成结构化行程
  └─ 任何失败/超轮次 → 回退现有确定性 planner 流程（不中断整条图）
  └─ 统一后处理：_normalize_plan（候选合法/闭馆日/全行程去重/补齐）
                 + _ensure_required_items（must_visit 必排）
```

约束：
- `MAX_TOOL_ROUNDS = 3`，总工具调用次数上限 `MAX_TOOL_CALLS = 6`；超限停止调用并按已有信息生成。
- tool 入参必须由代码校验（城市名/景点名规范化），禁止路径/命令类参数。
- LLM 仍只能从“候选景点 ∪ must_visit 解析结果 ∪ tool 返回结果”中选景点；`_normalize_plan` 过滤非法项。
- 结构化输出失败沿用 `json_repair` 兜底 + 现有重试逻辑。
- 开关：`PLANNER_TOOL_CALLING=false`（默认先关闭；验证可靠后再开）；`.env.example` 同步补充。

## 6. 非 Tool Agent 约束（保持不变）

- analyst：只做要素提取 + 追问 + 默认值；不引入 LLM 工具选择。
- booker：确定性函数；不调用 LLM。
- budgeter：`calculate_budget` 必须由代码调用一次；LLM 仅引用其中数字写建议。
- validator：纯规则；拥有 PASS/FAIL 最高裁决权；FAIL 打回 planner 最多 3 次。

## 7. 待新增/改动清单（明日实施）

1. `core/agents/llm.py`：新增 tool-calling 调用封装（`bind_tools` + 工具循环 + 结果截断 + 日志）。
2. `core/tools/mock_api.py`：导出 `find_attraction_by_name` tool、新增 `calculate_distance`；可选 `sort_route`。
3. `core/agents/planner.py`：tool-calling 分支 + 开关 + 回退旧逻辑；保持 `_normalize_plan` / `_ensure_required_items` 最终把关。
4. `.env` / `.env.example`：新增 `PLANNER_TOOL_CALLING=false`、可选 `PLANNER_MAX_TOOL_ROUNDS=3`。
5. `data/app.log`：记录 tool 名、参数摘要、耗时、成功/失败。
6. 文档：更新 README / USAGE / PROJECT_STRUCTURE 中的工具调用说明。

## 8. 验收标准（实施完成后逐条验证）

- [x] 开关关闭：既有回归行为不变（实测杭州 3 日完整需求 32.0s PASS，未出现 `tool_calling`/`tool_call` 日志）。
- [x] 开关开启：planner 日志出现真实 `tool_call`（`get_opening_hours` / `get_weather` / `search_attractions` 等），最终 `PlannerOutput` 合法；端到端上海 3 日（含必去+第三天去迪士尼）39.9s PASS，第 3 天为上海迪士尼乐园。
- [x] 工具调用轮次 ≤3、次数 ≤6：北京 5 日实测第 3 轮模型请求 15 个工具调用，仅执行到总数上限 6，其余回填“已达上限”错误，最终仍成功输出；单次工具异常返回 `{"error": ...}` 日志 `ok=False`，节点不崩溃；tool 分支任何异常回退确定性流程（单测覆盖）。
- [x] 编造景点名被 `_normalize_plan` 剔除（单测：`编造火星乐园` 被丢弃；`search_attractions` 工具返回的景点并入候选后 `豫园` 可保留）；validator 最终 PASS。
- [x] 必去景点、指定日程、闭馆日、全行程去重规则在 tool-calling 模式下仍成立（统一走后处理 `_normalize_plan` + `_ensure_required_items` + `_ensure_scheduled_items`）。
- [x] qwen3.5:4b tool-calling 实测：5/5 次 planner 调用成功产出合法 `PlannerOutput`（上海 3 日带日程 39.9s、北京 5 日 38.1s、成都 2 日 23.6s、西安 4 日 27.6s、另 1 次上海实测 30.3s）；每轮 1~3 轮、实际执行 3~6 次工具调用。**仍保持默认关闭**（4B 稳定性需更多样本验证，配置 `PLANNER_TOOL_CALLING=true` 可开启）。

### 实施记录（2026-12-16）
- `core/tools/mock_api.py`：新增 `calculate_distance`（高德地理编码 + haversine，输出距离与火车/飞机/船预计耗时），导出 `find_attraction_by_name`。
- `core/tools/agent_tools.py`：新增 5 个只读 `@tool`（`search_attractions`、`get_opening_hours`、`get_weather`、`find_attraction_by_name`、`calculate_distance`），统一截断（字符串 ≤500 字、列表 ≤12 条）、异常降级 `{"error": ...}`、日志 `tool_call | name=... | args=... | elapsed=... | ok=...`；`sort_route` 可选未启用。
- `core/agents/llm.py`：新增 `invoke_with_tools`（`bind_tools` 多轮循环、`MAX_TOOL_ROUNDS`/`MAX_TOOL_CALLS=6` 上限、白名单校验、ToolMessage 回填截断 ≤1200 字、日志 `llm_tool_round`/`llm_structured mode=tools`、失败抛错）。
- `core/agents/planner.py`：新增开关 `PLANNER_TOOL_CALLING`（默认 false）与 `PLANNER_MAX_TOOL_ROUNDS`（默认 3）；tool 分支异常回退确定性 `invoke_structured`；工具返回的景点并入候选池；统一后处理 `_normalize_plan` / `_ensure_required_items` / `_ensure_scheduled_items`。
- `.env` / `.env.example`：新增 `PLANNER_TOOL_CALLING=false`、`PLANNER_MAX_TOOL_ROUNDS=3`。
