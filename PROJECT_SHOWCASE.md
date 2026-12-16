# Travel Planner · 5-Agent 旅游行程规划系统

> 本文档分两部分：**第一部分用于简历项目介绍（可直接摘取）**，**第二部分为项目完整流程与技术说明**。所有数字均来自本地实测（2026-12-16，Ollama qwen3.5:4b / RTX 4050 Laptop 6GB / Windows）。

---

# 第一部分：简历项目介绍

## 项目一句话

基于 LangGraph + 本地 Ollama 的多 Agent 旅游行程规划系统：五 Agent 协作完成需求提取、行程规划、酒店交通比价、纯 Python 预算核算与规则校验闭环，支持多轮追问、双源离线景点库、可灰度开启的 LLM Tool-Calling 与 Supervisor 自主路由，以及 Web 前端与数据可视化。

## 项目简介（简历段落版）

独立设计并实现 **Travel Planner 5-Agent 旅游行程规划系统**（LangGraph + Flask + 本地 Ollama Qwen 模型 + SQLite）。系统由需求分析员、行程规划师、预定比价员、预算核算员、方案校验员五个 Agent 组成，通过 `TripState` + 字段所有权守卫约束各节点读写边界；支持 `interrupt()/resume` 多轮追问、必去景点与"第 X 天去某景点"强约束、闭馆日与去重校验、纯 Python 预算核算及最多 3 次校验重试闭环。离线景点种子库融合 Overture Maps（第一数据源 69,515 条）与 OpenStreetMap 中国 extract（第二数据源 74,562 条）共 **144,077 条**，按"第一数据源搜不到回退第二数据源"检索。在此基础上以灰度开关实现 planner LLM 自主 Tool-Calling（5 个只读白名单工具，最多 3 轮/6 次调用，失败自动回退）、Supervisor 自主路由（LLM 输出 `{next, reason}` + 代码护栏，最大 12 步）与跨会话偏好记忆/反思机制，并提供同端口 Web 前端（历史会话恢复/删除/PDF 导出、深色模式）和独立数据可视化页（原生 SVG 环形图、柱状图、可配置桑基图与可编辑数据表）。

## 简历条目版（Bullet，可直接粘贴）

- **多 Agent 编排**：基于 LangGraph `StateGraph` 实现 5 个 Agent 节点（analyst / planner / booker / budgeter / validator），用 TypedDict 全局状态 + Pydantic 结构化输出 + 字段所有权守卫（越权写入/改不可变字段直接抛错）管理协作；支持 `interrupt()/resume` 多轮追问与 SQLite checkpoint 会话持久化。
- **强约束与可靠性闭环**：必去景点模糊匹配与"第 X 天去某景点"指定日程强制排入；规划结果经代码层 `_normalize_plan` 复核合法性、闭馆日、全行程去重与每天最少景点数；预算全部由 `calculate_budget` 纯 Python 计算（禁止 LLM 心算）；validator 纯规则裁决 PASS/FAIL，FAIL 结合反思记录打回 planner，最多重试 3 次后输出妥协方案与警告。
- **双源离线景点数据**：用 pyosmium 解析 1.82GB OSM 中国 extract（过滤 220 万实体）+ DataV 地级市边界归属，与 Overture Maps 游乐园/博物馆等 taxonomy 白名单合并去重，种子库从 1.09 万条中国内地景点扩充至 8.26 万条（全库 144,077 条，58.7% 来自 OSM）；运行时第一数据源优先、搜不到回退第二数据源，名称查找按"第一→第二→高德"逐级回退。
- **受约束的 Agent 能力（灰度）**：planner 支持 `bind_tools` 自主 Tool-Calling（search_attractions / get_opening_hours / get_weather / find_attraction_by_name / calculate_distance，≤3 轮、≤6 次调用，超限/报错自动回退确定性流程，Qwen 本地模型实测 5/5 成功）；Supervisor 由 LLM 输出 `{next, reason}` 自主路由，代码护栏限定合法转移、最大 12 步与 validator 最高裁决，预算超支可自主打回 planner 重排低价景点；非法选择会被拦截回退（预算极端场景修复后拒绝次数 6→0）。
- **记忆与可观测性**：新增 Reflection 节点记录失败原因、已尝试方案、工具摘要与修正建议，供 planner 重试避免重复试错；SQLite 跨会话偏好记忆（常用出发地/偏好/预算风格，方案 PASS 后写入，analyst 对未提及字段自动补全）；高德/种子库/工具多级降级日志；业务日志按天滚动、默认保留 30 天并定时清理。
- **Web 与数据可视化**：Flask 同端口托管原生 HTML/CSS/JS 前端（历史会话自动刷新/恢复/删除/导出 PDF、右侧方案面板、深色模式）；独立 `/data.html` 提供 14.4 万条景点全量可视化——原生 SVG 风格环形图、全部地点柱状图、按地点输入的桑基图（固定节点框、线宽按数量比例且封顶、悬停显示数字）与可编辑分页数据表（CRUD 落盘 JSON，支持数据源/风格/来源筛选与中文优先 A-Z 排序）。
- **实测效果**：5 场景 × 基线/Agent 双模式对比测试，4 个可完成场景两种模式均 4/4 PASS，超预算场景双方一致进入 3 次/2 次重试妥协，PASS 率不下降；Agent 模式常规场景耗时约 35s → 73~90s（约 2 倍），工具调用 3~6 次/2~3 轮，0 工具失败/0 回退；种子库加载 1.1~1.4s、可视化页首屏 1.56s。

## 技术栈

| 类别 | 技术 |
| :--- | :--- |
| 编排 | LangGraph 1.3.3（StateGraph / interrupt / resume / checkpointer） |
| LLM | 本地 Ollama Qwen 系列模型（本次实测 qwen3.5:4b，langchain-ollama，关闭思考模式；json_schema 结构化输出 + json_repair 兜底；`bind_tools` 工具调用） |
| 数据校验 | TypedDict 状态 + Pydantic 模型 + 字段所有权守卫 |
| 后端 | Flask 3.1（同端口 API + 静态托管）、SQLite（checkpoint / 偏好记忆） |
| 数据 | 高德 Web 服务（地理编码/多边形搜索/天气）、Overture Maps GeoParquet、OpenStreetMap PBF（pyosmium）、DataV 行政区边界 |
| 数据构建 | Python、pyarrow、numpy、pyosmium、requests |
| 前端 | 原生 HTML/CSS/JS、Tailwind CDN（主页面）、原生 SVG（可视化页） |

## 可量化成果（面试数据支撑，按需摘取，不必全上简历）

| 指标 | 数值 |
| :--- | :--- |
| Agent 数量 | 5 个业务 Agent + 可选 supervisor / reflection / memory_writer 节点 |
| 离线种子库 | 144,077 条（Overture 69,515 + OSM 74,562）；中国内地 82,557 条；覆盖 1,838 个地点；种子库 56.7MB，加载 1.1~1.4s |
| 规划端到端耗时（基线） | 完整/必去/追问/默认值场景 34~52s；7 天/超预算场景约 76s |
| Agent 模式（Tool-Calling + Supervisor） | 5 场景 PASS 率与基线持平（4/4 可完成场景通过）；耗时 73~90s；工具调用 3~6 次、2~3 轮、0 失败 0 回退；supervisor 6 步决策 0 拒绝 |
| qwen3.5:4b Tool-Calling 成功率 | planner 独立实测 5/5 产出合法 `PlannerOutput`（30.3~38.1s） |
| 最大约束 | 工具轮次 ≤3、工具调用 ≤6、工具结果 ≤1200 字/条；supervisor 步数 ≤12、预算自主重排 ≤1 次；validator 重试 ≤3 次 |
| 可视化页 | 144,077 条数据首屏 1.56s；1,838 个地点；桑基图线宽 2~36px 封顶；接口首次 1.73s / 缓存 0.35s |

---

# 第二部分：项目流程

## 1. 总体架构

```mermaid
flowchart LR
    U[浏览器 Flask_Web] --> P[app.py Flask API]
    P --> Q[preprocess 预清洗 1-4]
    Q -->|不通过 400| U
    Q -->|通过| A[analyst 需求分析]
    A <-->|interrupt / resume| U
    A --> PL[planner 行程规划]
    PL --> B[booker 预定比价]
    B --> BU[budgeter 预算核算]
    BU --> V[validator 方案校验]
    V --> RF[reflector 反思记录]
    RF -->|FAIL 且 retry<3| PL
    RF -->|PASS 或 retry=3| MW[memory_writer 记忆写入]
    MW --> E((END))
    PL -. 高德/双源种子库/天气 .-> T[(tools)]
    B -. 酒店/交通/距离 .-> T
    BU -. calculate_budget .-> T
```

**Supervisor 自主路由模式（`SUPERVISOR_AUTONOMY=true`）**：固定边替换为 `START → supervisor`，`analyst / planner / booker / budgeter / validator → supervisor`，`validator → reflector → supervisor`；supervisor 读取状态摘要与合法下一步集合，由 LLM 输出 `{next, reason}` 决策，`finish → memory_writer → END`。

## 2. 端到端业务流程图

```text
用户输入 query
  │
  ├─ 1. Query 预清洗（纯代码 1-4 步：去噪 / 语言 / 长度 / 敏感词）──不通过→ 400 拒绝
  │
  ├─ 2. 需求分析员 analyst
  │     ├─ LLM 结构化提取 TripElements（目的地、出发地、天数、预算、人数、偏好、必去景点、指定日程、日期）
  │     ├─ 跨会话偏好记忆补全（仅补全本次未提及的出发地 / 偏好 / 预算风格）
  │     ├─ 必填缺失（目的地 / 出发地 / 预算）→ interrupt() 追问，前端补充后同一 thread_id 恢复
  │     ├─ 默认值：未提天数=5，人数=1；"随便推荐"→以出发地为中心随机 300±80km 城市；预算充足→预算不限(-1)
  │     ├─ 必去景点 must_visit / 指定日程 scheduled_visits：模糊匹配规范景点名，找不到则 interrupt 提示核对/更换/继续忽略
  │     └─ 写回 analyst 字段（字段所有权 guard_update 校验）
  │
  ├─ 3. 行程规划师 planner
  │     ├─ 固定准备：候选池 = search_attractions（第一数据源 Overture 有记录优先；无记录回退第二数据源 OSM；高德与其他源交替合并；均无则模板）
  │     │        + 必去景点强制入池；超预算重试时按票价升序
  │     ├─ [开关 PLANNER_TOOL_CALLING=true] LLM bind_tools 自主 Tool-Calling：
  │     │        白名单 search_attractions / get_opening_hours / get_weather /
  │     │        find_attraction_by_name / calculate_distance；≤3 轮、≤6 次调用；
  │     │        结果截断 ≤1200 字回填并摘要入 state.planner_tool_notes；失败/超限自动回退确定性流程
  │     ├─ 生成 PlannerOutput（每日时间段 + 景点 + 活动 + 时长）
  │     └─ 代码后处理：_normalize_plan（只留候选内且非闭馆日、全行程去重、每天补足 ≥2 个）
  │              + _ensure_required_items（必去兜底）+ _ensure_scheduled_items（"第 X 天去某景点"落位）
  │              + 读取 reflection / planner_hint / validation_reason 修正重试
  │
  ├─ 4. 预定比价员 booker（纯确定性，不调用 LLM）
  │     ├─ mock_search_hotels：按目的地+酒店名确定性生成 Top3（固定 mock 价格）
  │     └─ mock_search_transport：火车 / 飞机 / 船各 Top3；距离=高德地理编码+haversine；
  │              火车票价=基准率×里程、飞机=LOG 公式×距离×1.1 取整 10 + 燃油附加费、船=1 元/km；
  │              耗时=每 100km 船 24h / 火车 0.6h / 飞机 0.3h
  │
  ├─ 5. 预算核算员 budgeter
  │     ├─ calculate_budget 纯 Python：交通最低档 + 酒店最低档 + 门票（行程景点票价×人数）
  │     │        + 餐饮 120 元/人/天 + 市内交通 50 元/人/天；预算不限时跳过超支判断
  │     └─ LLM 仅基于工具结果写文字建议（禁止 LLM 心算）
  │
  ├─ 6. 方案校验员 validator（纯规则，最高裁决权）
  │     ├─ 检查：每天有安排 / 景点合法且非闭馆日 / 全行程不重复 / 必去景点全覆盖 /
  │     │        指定日程落在对应天 / 酒店交通齐全 / 费用复算一致 / 不超预算
  │     ├─ PASS → 结束；FAIL → retry_count+1 → reflector 记录反思 → 打回 planner
  │     └─ retry_count 达到 3 → 强制结束，输出妥协方案 + final_warning
  │
  ├─ 7. 反思节点 reflector（阶段 3）
  │     └─ 仅 FAIL 时追加 reflection 条目：失败原因、已尝试景点方案、工具调用摘要、确定性修正建议（最多 10 条，重复不记）
  │
  ├─ 8. 记忆写入 memory_writer（阶段 3）
  │     └─ 仅最终 PASS 时写入跨会话偏好记忆 SQLite（data/memory.db）：常用出发地、偏好 Top3、预算风格
  │
  └─ 9. 响应返回
        ├─ interrupt：{status, thread_id, question, missing_info/missing_attractions}
        ├─ done：{status, thread_id, result: TripState 公开字段}
        └─ rejected / error
```

## 3. Supervisor 自主路由流程（阶段 2，灰度）

```text
supervisor_node(state)
  ├─ 步数检查：supervisor_steps >= SUPERVISOR_MAX_STEPS(12) → 强制 finish（记录警告）
  ├─ 代码护栏 _allowed_next(state)：按修订版本推导合法下一步
  │     ├─ analyst 未完成 → [analyst]
  │     ├─ 无方案 / 方案有新版未比价 → [planner] / [booker]
  │     ├─ 方案已比价未核算 → [budgeter]
  │     ├─ 已核算未校验：预算超支且自主重排未用完且 retry<3 → [validator, planner]（planner 附预算超支 hint）
  │     │                    否则 → [validator]
  │     ├─ 已校验：PASS → [finish]；FAIL 且 retry<3 → [planner]；retry>=3 → [finish]
  ├─ LLM 结构化输出 SupervisorDecision {next, reason}（Prompt 明确：唯一合法项必须原样选）
  ├─ 合法校验：choice 不在 allowed → 回退 allowed[0]，日志 supervisor | rejected
  ├─ 写回 supervisor_route / reason / steps / planner_hint / self_fixes（guard_update）
  └─ 条件边 route_from_supervisor 路由到对应节点，finish → memory_writer → END
```

**硬约束**：最大 12 步；validator 仍是唯一 PASS/FAIL 裁决者并保留 3 次重试上限；所有状态写入经字段所有权守卫；预算超支自主重排最多 1 次（`supervisor_self_fixes`），之后交 validator 裁决。

## 4. 数据层流程

### 4.1 离线种子库构建（Overture + OSM 双数据源）

```text
第一数据源 Overture（data/china_places.parquet，1.2GB）
  └─ taxonomy 白名单（61 类）→ 5 类风格（人文/自然/艺术/亲子/城市地标）
     置信度≥0.5、同城同名去重、名称噪声过滤（酒店/公寓/停车场等）→ 69,515 条

第二数据源 OSM（data/china-latest.osm.pbf，1.82GB，openstreetmap.fr 日更）
  └─ pyosmium 流式解析（with_locations 取 way 质心），KeyFilter 过滤约 220 万实体
     ├─ 标签白名单：tourism(museum/gallery/artwork/viewpoint/zoo/aquarium/theme_park/water_park/attraction/yes)
     │              historic(*) / leisure(park/garden/nature_reserve) / natural(waterfall/cave/beach/hot_spring…)
     │              amenity(place_of_worship/theatre/arts_centre/planetarium)
     ├─ 泛 tourism=attraction 按名称关键词归类；中文名优先（name:zh → name）
     ├─ DataV 地级市边界（缓存 data/city_boundaries.json）点面归属城市；边界外仅接受已收录城市 addr:city
     ├─ 与第一数据源同城同名跳过（保留第一数据源）
     └─ 中文名置信度 0.8 / 非中文 0.65 → 74,562 条

合并写出 data/attractions_seed.json（144,077 条，56.7MB，记录带 source 字段）
```

### 4.2 运行时检索优先级

| 场景 | 规则 |
| :--- | :--- |
| 候选景点 `search_attractions` | 第一数据源（Overture）有该城市记录 → 只用第一数据源 + 高德交替合并；第一数据源无记录 → 回退第二数据源（OSM），日志 `seed_source_fallback`；两源与高德均无 → 模板景点 |
| 按名称查找 `find_attraction_by_name`（必去/指定日程/开放时间） | 第一数据源城市池 → 第二数据源城市池 → 高德实时池 → 未找到提示用户 |
| 开放时间 `get_opening_hours` | 高德缓存 → 种子库第一/第二数据源 → 模板；未知返回 `is_known=False` |
| 失败降级 | 高德失败/空 → 种子库或模板；种子空 → 高德；工具搜索无结果 → 放宽偏好/去括号关键词重试；日志 `tool_degrade` |

## 5. 数据存储与日志

| 存储 | 路径 | 说明 |
| :--- | :--- | :--- |
| 会话 Checkpoint | `data/checkpoints.db` | SQLite（langgraph-checkpoint-sqlite），支持 interrupt/resume、历史会话枚举/恢复/删除 |
| 偏好记忆 | `data/memory.db` | SQLite 表 `profile_stats`：常用出发地计数、偏好计数、预算样本/预算不限次数 |
| 业务日志 | `data/app.log` | UTF-8 滚动 5MB×3；启动时及每 24 小时清理超过 `LOG_RETENTION_DAYS=30` 天的滚动日志 |
| 可视化清单 | `data/viz_attractions.json` | 由种子库生成的全量精简清单（地点/景点/风格/来源，约 18MB），data.html 增删改落盘 |

## 6. Web 与可视化

### 6.1 主页面（`/`）

- `Flask_Web/index.html` + `Flask_Web/CSS/style.css` + `Flask_Web/JS/app.js`（纯静态，Flask `static_folder` 托管，无需 `templates/`）
- 左侧历史会话：预分配 `thread_id` 即时显示"进行中"，生成中每 3s、空闲约 15s 自动刷新，切回页面/聚焦立即刷新；支持恢复、删除（生成中禁止删当前会话返回 409）、`⋯` 菜单转 PDF（浏览器打印）
- 右侧方案面板：标题 `xx地 · x日 · x人游`、行程总览、每日时间轴、酒店 Top3、交通 Tab（火车/飞机/船各 Top3）、费用网格、校验信息、妥协警告横幅、导出 PDF

### 6.2 景点数据可视化页（`/data.html`，主页面无入口）

- `Flask_Web/data.html` + `Flask_Web/CSS/data.css` + `Flask_Web/JS/data.js`；接口 `/api/viz/attractions`（GET/POST/PUT/DELETE）
- 数据源：种子库两数据源全量合并 144,077 条，支持按数据源筛选（全部 / Overture / OSM / 手动新增）
- 排序：中文记录优先、英文在后；城市 A-Z（中文按拼音），同城景点 A-Z（中文在前）
- 图表（原生 SVG）：风格分布环形图；全部 1,838 个地点横向柱状图（容器内滚动）；桑基图——输入并添加地点（可多个）后显示该地点→各风格流向，左右节点固定 150×36 框，连线宽度按数量线性比例且封顶 36px（最小 2px），鼠标悬停线条/节点显示具体数字，支持风格筛选与按数量/名称排序，数据修改即时联动
- 可编辑表格：每页 50 条分页、搜索、风格筛选、行内编辑（保存/取消）、二次点击确认删除、新增（来源记为手动新增），改动通过 API 持久化

## 7. 灰度开关与配置

| 开关 | 默认 | 作用 |
| :--- | :--- | :--- |
| `PLANNER_TOOL_CALLING` | `false` | planner LLM 自主 Tool-Calling（3 轮 / 6 次上限，失败回退） |
| `PLANNER_MAX_TOOL_ROUNDS` | `3` | 工具调用最大轮次 |
| `SUPERVISOR_AUTONOMY` | `false` | Supervisor 自主路由替代固定边 |
| `SUPERVISOR_MAX_STEPS` | `12` | Supervisor 最大决策步数硬上限 |
| `USER_MEMORY_ENABLED` | `true` | 跨会话偏好记忆（空库无影响） |
| `MEMORY_DB_PATH` | `data/memory.db` | 偏好记忆 SQLite 路径 |
| `LOG_RETENTION_DAYS` | `30` | 历史日志保留天数（定时清理） |

## 8. 测试结果

### 8.1 Agent 模式对比测试（qwen3.5:4b，每场景独立记忆库，日志隔离）

| 场景 | 基线（固定边 / 无工具） | Agent 模式（Tool-Calling + Supervisor） |
| :--- | :--- | :--- |
| S1 完整需求（武汉→杭州 3 日 2 人 5000 元） | PASS，35.2s | PASS，72.8s；工具 6 次（请求 10）、2 轮、supervisor 6 步、0 拒绝 |
| S2 必去 + 指定日程（上海 3 日，第三天去迪士尼） | PASS，34.1s（第 3 天迪士尼） | PASS，73.3s（第 3 天迪士尼）；工具 3 次、2 轮、supervisor 6 步 |
| S3 缺信息追问 → 补充后继续 | 追问后 PASS，51.6s | 同样追问后 PASS，90.3s；工具 6 次、3 轮、supervisor 6 步 |
| S4 随机目的地 + 预算不限 | PASS，37.1s | PASS，79.5s；工具 6 次（请求 16 截断）、2 轮、supervisor 6 步 |
| S5 预算 300 元超预算重试 | FAIL 妥协 75.9s，retry=3，反思 3 条 | FAIL 妥协 148.7s，retry=2，反思 2 条，supervisor 12 步触达上限 |

- PASS 率：4 个可完成场景两种模式均 4/4 PASS；S5 两种模式均按预期妥协，PASS 率不下降。
- 时延：Agent 模式常规场景比基线多约 38~40s（约 2.1 倍），来源为 planner 工具循环与每步 supervisor LLM 决策。
- 工具纪律：执行 3~6 次/次规划（上限 6 生效）、轮次 2~3（上限 3）；工具失败 0、回退 0、降级 0。
- 护栏有效性：S5 首轮 12 步中 6 次在唯一合法下一步时误选 planner，被代码护栏拦回；Prompt 与状态摘要明确"唯一合法项必须原样选择"后重跑，拒绝次数 6→0，耗时 148.6s，结果一致。
- 遗留观察：S5 Agent 模式 12 步触达上限时 retry=2（未到 3 次），输出 FAIL 妥协方案但 `final_warning` 为空（无警告横幅）；后续可调整步数预算或上限逻辑。

### 8.2 其他实测

| 项目 | 结果 |
| :--- | :--- |
| planner Tool-Calling 独立实测 | 5/5 产出合法 `PlannerOutput`（上海 30.3s、北京 38.1s、成都 23.6s、西安 27.6s、上海端到端 39.9s）；北京轮模型请求 15 个工具调用被上限 6 截断 |
| 必去 + 指定日程（真实模型） | 上海 3 日 PASS，第 3 天为上海迪士尼乐园；不存在景点触发追问，回复"继续"后忽略、回复"迪士尼"后保留第 3 天 |
| 种子库重建 | 144,077 条（Overture 69,515 + OSM 74,562）；OSM 覆盖 365 城，其中 252 城仅 OSM；中国内地 1.09 万 → 8.26 万条；种子加载 1.1~1.4s |
| Supervisor 单次端到端 | 杭州 3 日 68.5s PASS，6 步决策：analyst→planner→booker→budgeter→validator→finish |
| 反思重试端到端 | 预算 300 元场景 75.6s，3 次重试各生成 1 条反思，planner 每次换不同低价组合，达上限输出妥协方案与警告 |
| 偏好记忆 | 首次 PASS 写入 `{origin: 武汉, preferences: [人文, 自然], budget_total: 5000}`；第二次后预算均值更新为 4500；analyst 未提及字段自动补全并记录 `memory_hit` |
| 可视化页 | 144,077 条首屏 1.56s；1,838 个地点；接口首次 1.73s / 缓存 0.35s；新增/编辑/删除与图表联动正常 |
| 历史与日志 | 侧边栏生成中 3s 刷新、完成后自动更新"已完成"；日志超 30 天清理单测通过 |

## 9. 已知限制与后续方向

- 酒店/交通为确定性 mock 数据与公式估算；**实时票价/余票 API 无法获取，爬虫方案实测不可行**（2026-12-16 单次探测：12306 `leftTicket/queryZ` 跳转 `error.html` 网络错误页、携程机票 HTTP 432 `whaleguard` 风控拦截、去哪儿被重定向到首页壳页且无航班数据、携程酒店页未直接包含可解析价格，且存在反爬/ToS 合规风险，故不做每日爬取）；如获得官方 API Key 仅需替换 `mock_api.py`；船票暂按 1 元/km。
- 种子库票价/营业时间为类别估算值；OSM 仅解析 node/way（不含 relation）；小众景点仍可能无记录。
- planner 偏好"美食"暂无对应景点类别（列入后续规划）。
- Tool-Calling 与 Supervisor 在 4B 上实测可用，但时延约 2 倍、样本量仍有限，灰度开关默认关闭；`sort_route` 可选工具未启用。
- Supervisor 触达最大步数时若 `retry_count < 3` 且 `FAIL`，当前无 `final_warning` 横幅（仅显示 FAIL 与原因）。
- 可选后续：多城市/多日跨城交通联程、实时票价接口（用户另行提供 key 时替换 `mock_api`）、偏好美食类目、Agent 模式更多场景评测与默认开启评估。
