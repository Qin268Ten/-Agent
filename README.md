# Travel Planner · 5-Agent 旅游行程规划系统

基于 **LangGraph + Flask + 本地 Ollama（qwen3.5:4b）** 的五 Agent 旅游行程规划系统：支持多轮追问（interrupt/resume）、高德地图与离线种子库的真实景点检索、火车/飞机/船多交通方式比价、纯 Python 预算核算与校验重试闭环，并提供同端口 Web 前端和 SQLite 会话历史管理。

> 详细上手步骤见 [USAGE.md](USAGE.md)。

---

## ✨ 功能特性

- **五 Agent 协作**：需求分析员 → 行程规划师 → 预定比价员 → 预算核算员 → 方案校验员，职责边界与字段所有权由 `State` 守卫强制约束。
- **多轮追问自然恢复**：信息缺失（如未提供出发地、预算）时通过 LangGraph `interrupt()` 暂停图执行，前端收集补充信息后携带同一 `thread_id` 恢复，断点持久化在 SQLite。
- **真实景点数据**：高德 Web 服务（地理编码 + 多边形搜索 + 天气预报）与离线种子库合并去重，支持按偏好/置信度/评分排序。
- **双源离线种子库**：Overture Maps 为第一数据源、OpenStreetMap 为第二数据源（同一 JSON 内按 `source` 区分）；检索时第一数据源有记录就用第一数据源，搜不到自动回退第二数据源；按名称查找景点同样按“第一数据源 → 第二数据源 → 高德”逐级回退。
- **必去景点强约束**：用户明确指定“一定要去上海迪士尼”时，自动模糊匹配规范景点名并强制排进行程；找不到则发起追问提示用户核对/更换/忽略。
- **指定日期日程**：支持“第三天去迪士尼”这类说法，提取为 `scheduled_visits`（第几天 + 景点名），代码层强制排入指定天并校验；找不到景点同样追问。
- **智能默认值**：目的地“没想好/随便推荐”时以出发地为中心随机抽取约 300km 的城市；未提天数默认 5 天、未提人数默认 1 人、无偏好默认空、预算充足按“预算不限”处理。
- **多交通方式可切换**：同城对返回火车 / 飞机 / 船各 Top3 方案，前端 Tab 切换查看，耗时与票价按公开公式/口径计算。
- **禁止 LLM 心算**：费用全部由 `calculate_budget` 纯 Python 计算，LLM 仅基于工具结果生成文字建议；结构化输出使用 `with_structured_output(PydanticModel)`，失败时 `json_repair` 兜底。
- **校验重试闭环**：校验员确定性检查天数完整、景点合法/非闭馆日、不重复、必去景点覆盖、指定日程落在对应天、交通酒店齐全、费用复算一致、不超预算；FAIL 打回 planner 重试，最多 3 次后输出妥协方案与警告。
- **Web 前端**：原生 HTML/CSS/JS + Tailwind CDN，与后端同端口；侧边历史会话支持恢复、删除、导出 PDF；深色模式切换；右侧子框点击框内等效放大查看小字说明。
- **景点数据可视化页**：独立访问 `http://127.0.0.1:5000/data.html`（主页面无入口）。数据源为种子库两数据源全量合并（第一数据源 Overture 69,515 + 第二数据源 OSM 74,562 = 144,077 条），格式“地点名字-景点名-风格-来源”，页面顶部可按数据源筛选；数据按“中文优先→城市 A-Z→景点 A-Z”排序；原生 SVG 绘制风格分布环形图、全部地点横向柱状图（容器内滚动）、桑基图（输入并添加地点后才显示该地点→各风格的流向，可多个地点；左右节点固定 150×36，连线按数量线性比例绘制并封顶 36px，鼠标悬停显示具体数字，支持风格筛选与排序，改数据即联动）；表格分页（50 条/页）支持搜索、风格筛选与增删改，通过 `/api/viz/attractions` 保存到 `data/viz_attractions.json`。
- **Planner LLM Tool-Calling（灰度）**：`PLANNER_TOOL_CALLING=true` 时 planner 用 `bind_tools` 自主调用白名单只读工具（`search_attractions` / `get_opening_hours` / `get_weather` / `find_attraction_by_name` / `calculate_distance`），最多 `PLANNER_MAX_TOOL_ROUNDS=3` 轮、6 次调用；失败/超限自动回退确定性流程，最终仍经 `_normalize_plan`、必去/指定日程兜底与 validator 把关。默认关闭（qwen3.5:4b 实测 5/5 成功，详见 TOOL_CALLING_SPEC.md）。
- **Supervisor 自主路由（阶段 2，灰度）**：`SUPERVISOR_AUTONOMY=true` 时由 supervisor 节点用 LLM 结构化输出 `{next, reason}` 决定下一步（analyst / planner / booker / budgeter / validator / finish），替代固定边；代码护栏限定合法转移、最大 12 步（`SUPERVISOR_MAX_STEPS`）、validator 最高裁决与 3 次重试上限；预算超支时可自主打回 planner 重排低价景点（最多 1 次）。默认关闭。
- **记忆与反思（阶段 3）**：`reflector` 节点在每次校验 FAIL 后记录失败原因、已尝试方案、工具调用摘要与修正建议，planner 重试时读取避免重复试错；跨会话偏好记忆（SQLite `data/memory.db`，`USER_MEMORY_ENABLED` 默认开启）在方案 PASS 后记录常用出发地/偏好/预算风格，analyst 对本次未提及的这些字段自动补全；工具失败自动降级（高德失败换种子库、搜索无结果放宽偏好或简化关键词）并记录 `tool_degrade` 日志。
- **可观测性**：Query 清洗、节点执行、LLM 耗时、校验重试、接口结果统一写入 `data/app.log`；tool-calling 额外记录 `llm_tool_round` 与 `tool_call`（工具名/参数/耗时/成功失败），阶段 2/3 另记录 `supervisor`、`reflection`、`memory*`、`tool_degrade`。

---

## 🏗️ 系统架构

```mermaid
flowchart LR
    U[浏览器 Flask_Web] --> P[app.py Flask API]
    P --> Q[preprocess 预清洗 1-4 步]
    Q -->|不通过 400| U
    Q -->|通过| A[analyst 需求分析]
    A <-->|interrupt / resume| U
    A --> PL[planner 行程规划]
    PL --> B[booker 预定比价]
    B --> BU[budgeter 预算核算]
    BU --> V[validator 方案校验]
    V -->|PASS 或达 3 次| E((END))
    V -->|FAIL 且 retry<3| PL
    PL -. 高德/种子库/天气 .-> T[(tools)]
    B -. 酒店/交通/距离 .-> T
    BU -. calculate_budget .-> T
```

| Agent | 核心职责 | 实现方式 | 工具 / 约束 |
| :--- | :--- | :--- | :--- |
| **1. 需求分析员** | 提取目的地、出发地、天数、预算、人数、偏好、必去景点、指定日期日程；缺失追问；默认值与随机目的地兜底 | LLM 结构化输出 `TripElements` + `interrupt()` | 只提取不推荐；`must_visit` / `scheduled_visits` 未找到提示用户 |
| **2. 行程规划师** | 按天生成路线时间轴，避开闭馆日、全行程不重复、每天≥2 个不同景点、必去景点必排、指定日程必排 | LLM 结构化输出 `PlannerOutput`（可选 LLM 自主 tool-calling，开关 `PLANNER_TOOL_CALLING`）+ 代码复核补齐 | 确定性模式用 `search_attractions`, `get_opening_hours`, `get_weather`；tool-calling 模式额外可用 `find_attraction_by_name`, `calculate_distance` |
| **3. 预定比价员** | 酒店 Top3；火车/飞机/船各 Top3 可切换方案 | 纯工具确定性节点（不调用 LLM） | `mock_search_hotels`, `mock_search_transport` |
| **4. 预算核算员** | 汇总费用、判断超支、生成文字建议 | `calculate_budget` 纯 Python + LLM 仅写建议 | 禁止 LLM 心算 |
| **5. 方案校验员** | 输出 PASS/FAIL 裁决及原因，触发重试计数 | 纯规则确定性校验（不调用 LLM） | `validate_route` 最高裁决权 |

### 核心计算口径

- **交通距离**：出发地/目的地经高德地理编码后计算球面直线距离（haversine）。
- **火车票价**：`基准票价率 × 里程 × (1 ± 浮动比例)`，G/D/C 基准率取 0.47 / 0.34 / 0.40 元/km（区间中值），浮动暂为 0。
- **飞机票价**：`LOG(150, 距离×0.6) × 距离 × 1.1`，四舍五入到 10 元，加燃油附加费（≤800km 50 元，>800km 100 元）。
- **船票**：暂无公式，暂按 1 元/km。
- **耗时**：每 100km 船 24h、火车 0.6h、飞机 0.3h。
- **预算**：交通/酒店取最低档，餐饮 120 元/人/天，市内交通 50 元/人/天，门票按行程景点票价 × 人数；预算不限时跳过超支判断。

---

## 🧰 技术栈

- **编排**：LangGraph 1.3.3（StateGraph / interrupt / checkpointer）
- **LLM**：本地 Ollama `qwen3.5:4b`（`langchain-ollama`，关闭思考模式以加速结构化输出）
- **状态校验**：TypedDict 状态 + Pydantic 结构化输出 + `json_repair` 兜底
- **Web**：Flask 3.1（前后端同端口 5000）、原生 HTML/CSS/JS、Tailwind CDN
- **持久化**：SQLite（`langgraph-checkpoint-sqlite`）
- **真实数据**：高德 Web 服务（地理编码 / 多边形搜索 / 天气预报）
- **离线数据**：Overture Maps places（第一数据源）+ OpenStreetMap 中国 extract（第二数据源）→ 合并为离线景点种子库 JSON
- **Python**：3.11

---

## 📁 目录结构

```text
Trip_Agent/
├── app.py                  # 根目录唯一入口：Flask 路由、thread 锁、静态托管
├── core/                   # 核心代码包
│   ├── graph.py            # StateGraph、条件边、checkpointer
│   ├── state.py            # TripState 与字段所有权守卫
│   ├── preprocess.py       # Query 预清洗 1-4 步
│   ├── logging_setup.py    # 业务日志
│   ├── agents/             # analyst / planner / booker / budgeter / validator / llm
│   ├── tools/              # mock_api（高德+种子库+酒店交通天气）、budget_calc、build_attraction_seed
│   └── prompts/            # 各 Agent System Prompt
├── Flask_Web/              # 前端页面：index.html（主页面）、data.html（可视化）、CSS/、JS/
├── data/                   # 运行时数据（gitignore）：checkpoints.db、app.log、种子库与 parquet
├── 子Agents/               # 子 Agent 设定文档
├── *.md                    # 设计文档（PROJECT_STRUCTURE / STATE_SCHEMA / WORKFLOW / CODE_STYLE 等）
├── .env.example            # 环境变量模板
└── requirements.txt        # 运行依赖
```

---

## 🚀 快速开始

```bash
# 1. 获取代码并安装依赖（Python 3.11）
python -m venv .venv
.venv\Scripts\activate            # Windows PowerShell / CMD；Git Bash: source .venv/Scripts/activate
pip install -r requirements.txt

# 2. 准备本地模型（需先安装并启动 Ollama）
ollama pull qwen3.5:4b

# 3. 配置环境变量
copy .env.example .env             # Linux/macOS: cp .env.example .env
# 编辑 .env，填入 AMAP_KEY（可选，不填会回退离线/模板数据）

# 4. （可选）重建离线景点种子库，见 USAGE.md 第 6 节

# 5. 启动服务
python app.py
```

打开 <http://127.0.0.1:5000/> 即可使用；健康检查 `GET /api/health`。

### 示例输入

| 场景 | 输入示例 |
| :--- | :--- |
| 完整需求 | `从武汉出发去杭州玩3天，2个人，预算5000元，喜欢人文和自然` |
| 缺信息追问 | `我想去杭州旅游，帮我做个行程规划`（会追问出发地/预算） |
| 随便推荐目的地 | `从武汉出发，随便推荐个地方玩，预算充足，无偏好` |
| 指定必去景点 | `从武汉出发去上海玩3天，2个人，预算5000元，喜欢亲子，一定要去上海迪士尼` |
| 指定某天去景点 | `从武汉出发去上海玩3天，2个人，预算5000元，喜欢亲子，第三天去迪士尼` |

---

## 🔌 API 一览

| 方法 | 路径 | 说明 |
| :--- | :--- | :--- |
| GET | `/` | 前端页面（Flask 托管 `Flask_Web`） |
| GET | `/api/health` | 健康检查 |
| POST | `/api/plan` | 开始新规划，Body：`{"query": "...", "thread_id": 可选}` |
| POST | `/api/resume` | 恢复中断，Body：`{"thread_id": "...", "answer": "..."}` |
| GET | `/api/status/<thread_id>` | 查询会话快照/中断问题/结果 |
| GET | `/api/history` | 历史会话列表 |
| DELETE | `/api/history/<thread_id>` | 删除历史会话（生成中的会话禁止删除） |
| GET | `/api/viz/attractions` | 景点可视化清单列表（`data.html` 用） |
| POST | `/api/viz/attractions` | 新增可视化景点，Body：`{"location": "...", "name": "...", "style": "..."}` |
| PUT | `/api/viz/attractions/<id>` | 修改可视化景点 |
| DELETE | `/api/viz/attractions/<id>` | 删除可视化景点 |

返回状态：`rejected`（预清洗拒绝 400）、`interrupt`（追问）、`done`（完成）、`error`。详细请求示例见 [USAGE.md](USAGE.md)。

---

## 📝 日志与数据

- 业务日志：`data/app.log`（UTF-8 滚动，5MB×3），可通过 `.env` 的 `LOG_FILE` / `LOG_LEVEL` 调整；历史日志默认保留 30 天（`LOG_RETENTION_DAYS`），后台线程启动时及每 24 小时清理过期滚动日志文件。
- Checkpoint：`data/checkpoints.db`（`.env` 的 `CHECKPOINTER_BACKEND=memory` 可切内存模式）。
- 离线种子库：`data/attractions_seed.json`（由 `core/tools/build_attraction_seed.py` 合并 Overture 与 OSM 生成，记录带 `source` 标记，未提交仓库）。

---

## ⚠️ 已知限制

- 酒店为固定 mock 价格（按目的地+酒店名确定性生成），非实时库存。
- 火车/飞机/船为确定性生成的演示班次，票价按公式计算，不对接 12306/OTA 实时票务；船票暂无公式暂按 1 元/km。
- **无法获取实时票价/余票 API，且爬虫方案实测不可行**：12306、携程、飞猪、去哪儿等未提供公开可用的实时票价/库存 API；2026-12-16 单次爬虫探测结果——12306 `leftTicket/queryZ` 被重定向到 `error.html`（“网络可能存在问题”）、携程机票返回 HTTP 432 `whaleguard` 风控拦截、去哪儿被重定向到首页壳页（约 2.8KB，无航班数据）、携程酒店页虽返回 200 但未直接包含可解析价格；同时存在反爬与 ToS 合规风险，故不采用“每日一次定时爬取”。后续如获得官方 API Key，仅需替换 `core/tools/mock_api.py` 中的酒店/交通数据源。
- 高德多边形搜索仅覆盖城市中心约 ±0.12° 范围，周边景点依赖离线种子库补齐；营业时间为文本启发式解析，部分为类别估算值。
- 离线种子库第一数据源（Overture）在大陆覆盖不均，第二数据源 OSM 仅在对应城市第一数据源无记录时用于候选检索，名称查找则逐级回退；OSM 仅解析 node/way（不含 relation），票价与营业时间为类别估算值；小众景点仍可能未找到。
- 导出 PDF 使用浏览器打印（另存为 PDF），非服务端生成。
- 校验重试上限 3 次，超限输出妥协方案与 `final_warning`。
- 偏好“美食”暂无对应的景点类别（种子库仅人文/自然/艺术/亲子/城市地标），列入后续规划暂未处理。

---

## 🔭 后续规划

- **偏好“美食”类别**：为种子库/高德分类补充美食街区类目，使“喜欢美食”偏好可命中景点（暂缓）。
- **LLM Tool-Calling**：planner 自主工具调用已实施（默认关闭，`PLANNER_TOOL_CALLING=true` 开启），见 [TOOL_CALLING_SPEC.md](TOOL_CALLING_SPEC.md)。
- **完全自主路线**：Supervisor 自主路由与记忆反思，见 [AGENT_AUTONOMY_STANDARD.md](AGENT_AUTONOMY_STANDARD.md)。

---

## 📚 文档索引

- [USAGE.md](USAGE.md) — 完整使用教程（安装、配置、种子库、前端/API 操作、日志、FAQ）
- [PROJECT_SHOWCASE.md](PROJECT_SHOWCASE.md) — 简历项目介绍 + 项目完整流程与测试结果
- [TOOL_CALLING_SPEC.md](TOOL_CALLING_SPEC.md) — LLM Tool-Calling 规格（可使用 Tool / 非使用 Tools）
- [PROJECT_STRUCTURE.md](PROJECT_STRUCTURE.md) — 目录结构与模块职责
- [WORKFLOW.md](WORKFLOW.md) — 核心流程状态机（interrupt / retry）
- [STATE_SCHEMA.md](STATE_SCHEMA.md) — TripState 字段所有权规范
- [Agent.md](Agent.md) / [SOUL.md](SOUL.md) — Agent 职责与红线
- [CODE_STYLE.md](CODE_STYLE.md) — 函数命名、注释与 Config 规范
- [FRONTEND_DESIGN.md](FRONTEND_DESIGN.md) — 前端交互设计
- [Query预清洗.md](Query预清洗.md) — Query 预清洗流程
