# TOOL_CALLING_SPEC.md — LLM Tool-Calling 规格（可使用 Tool / 非使用 Tools）

> 状态：规格已定，待实施（明日开始）。实施前保持现有确定性链路不变，通过开关灰度切换。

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

- [ ] 开关关闭：全部既有回归场景行为不变（完整需求、缺信息追问、随机目的地、预算不限、必去景点、7 天去重、超预算重试）。
- [ ] 开关开启：planner 日志可看到至少一次真实 `tool_call`（如查开放时间/天气/搜景点），且最终 `PlannerOutput` 合法。
- [ ] 工具调用轮次 ≤3、次数 ≤6；单次 tool 超时/报错不会导致节点崩溃（返回 error 并降级）。
- [ ] 工具返回之外编造的景点名被 `_normalize_plan` 剔除，validator 最终 PASS。
- [ ] 必去景点、闭馆日、全行程去重规则在 tool-calling 模式下仍成立。
- [ ] qwen3.5:4b tool-calling 成功率实测记录；若不稳定则默认保持开关关闭并在文档说明。
