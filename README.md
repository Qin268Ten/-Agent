# Travel Planner · 5-Agent 旅游行程规划系统

基于 **LangGraph + Flask + 本地 Ollama（qwen3.5:4b）** 的五 Agent 旅游行程规划系统：支持多轮追问（interrupt/resume）、高德地图与离线种子库的真实景点检索、火车/飞机/船多交通方式比价、纯 Python 预算核算与校验重试闭环，并提供同端口 Web 前端和 SQLite 会话历史管理。

> 详细上手步骤见 [USAGE.md](USAGE.md)。

---

## ✨ 功能特性

- **五 Agent 协作**：需求分析员 → 行程规划师 → 预定比价员 → 预算核算员 → 方案校验员，职责边界与字段所有权由 `State` 守卫强制约束。
- **多轮追问自然恢复**：信息缺失（如未提供出发地、预算）时通过 LangGraph `interrupt()` 暂停图执行，前端收集补充信息后携带同一 `thread_id` 恢复，断点持久化在 SQLite。
- **真实景点数据**：高德 Web 服务（地理编码 + 多边形搜索 + 天气预报）与 Overture Maps 离线种子库合并去重，支持按偏好/置信度/评分排序。
- **必去景点强约束**：用户明确指定“一定要去上海迪士尼”时，自动模糊匹配规范景点名并强制排进行程；找不到则发起追问提示用户核对/更换/忽略。
- **智能默认值**：目的地“没想好/随便推荐”时以出发地为中心随机抽取约 300km 的城市；未提天数默认 5 天、未提人数默认 1 人、无偏好默认空、预算充足按“预算不限”处理。
- **多交通方式可切换**：同城对返回火车 / 飞机 / 船各 Top3 方案，前端 Tab 切换查看，耗时与票价按公开公式/口径计算。
- **禁止 LLM 心算**：费用全部由 `calculate_budget` 纯 Python 计算，LLM 仅基于工具结果生成文字建议；结构化输出使用 `with_structured_output(PydanticModel)`，失败时 `json_repair` 兜底。
- **校验重试闭环**：校验员确定性检查天数完整、景点合法/非闭馆日、不重复、必去景点覆盖、交通酒店齐全、费用复算一致、不超预算；FAIL 打回 planner 重试，最多 3 次后输出妥协方案与警告。
- **Web 前端**：原生 HTML/CSS/JS + Tailwind CDN，与后端同端口；侧边历史会话支持恢复、删除、导出 PDF；深色模式切换；右侧子框点击框内等效放大查看小字说明。
- **可观测性**：Query 清洗、节点执行、LLM 耗时、校验重试、接口结果统一写入 `data/app.log`。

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
| **1. 需求分析员** | 提取目的地、出发地、天数、预算、人数、偏好、必去景点；缺失追问；默认值与随机目的地兜底 | LLM 结构化输出 `TripElements` + `interrupt()` | 只提取不推荐；`must_visit` 未找到提示用户 |
| **2. 行程规划师** | 按天生成路线时间轴，避开闭馆日、全行程不重复、每天≥2 个不同景点、必去景点必排 | LLM 结构化输出 `PlannerOutput` + 代码复核补齐 | `search_attractions`, `get_opening_hours`, `get_weather` |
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
- **离线数据**：Overture Maps places（GeoParquet → 离线景点种子库 JSON）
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
├── Flask_Web/              # 前端页面 index.html / style.css / app.js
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

返回状态：`rejected`（预清洗拒绝 400）、`interrupt`（追问）、`done`（完成）、`error`。详细请求示例见 [USAGE.md](USAGE.md)。

---

## 📝 日志与数据

- 业务日志：`data/app.log`（UTF-8 滚动，5MB×3），可通过 `.env` 的 `LOG_FILE` / `LOG_LEVEL` 调整。
- Checkpoint：`data/checkpoints.db`（`.env` 的 `CHECKPOINTER_BACKEND=memory` 可切内存模式）。
- 离线种子库：`data/attractions_seed.json`（由 `core/tools/build_attraction_seed.py` 生成，未提交仓库）。

---

## ⚠️ 已知限制

- 酒店为固定 mock 价格（按目的地+酒店名确定性生成），非实时库存。
- 火车/飞机/船为确定性生成的演示班次，票价按公式计算，不对接 12306/OTA 实时票务；船票暂无公式暂按 1 元/km。
- 高德多边形搜索仅覆盖城市中心约 ±0.12° 范围，周边景点依赖离线种子库补齐；营业时间为文本启发式解析，部分为类别估算值。
- 离线种子库在大陆覆盖不均（上海/北京/杭州等较全，部分城市较稀疏），部分 POI 存在噪声；小众景点可能未找到。
- 导出 PDF 使用浏览器打印（另存为 PDF），非服务端生成。
- 校验重试上限 3 次，超限输出妥协方案与 `final_warning`。

---

## 📚 文档索引

- [USAGE.md](USAGE.md) — 完整使用教程（安装、配置、种子库、前端/API 操作、日志、FAQ）
- [TOOL_CALLING_SPEC.md](TOOL_CALLING_SPEC.md) — LLM Tool-Calling 规格（可使用 Tool / 非使用 Tools）
- [PROJECT_STRUCTURE.md](PROJECT_STRUCTURE.md) — 目录结构与模块职责
- [WORKFLOW.md](WORKFLOW.md) — 核心流程状态机（interrupt / retry）
- [STATE_SCHEMA.md](STATE_SCHEMA.md) — TripState 字段所有权规范
- [Agent.md](Agent.md) / [SOUL.md](SOUL.md) — Agent 职责与红线
- [CODE_STYLE.md](CODE_STYLE.md) — 函数命名、注释与 Config 规范
- [FRONTEND_DESIGN.md](FRONTEND_DESIGN.md) — 前端交互设计
- [Query预清洗.md](Query预清洗.md) — Query 预清洗流程
