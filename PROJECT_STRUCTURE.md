# Travel Planner 5-Agent 项目结构规范

## 1. 目录树总览

```text
D:\Trip_Agent\
├── app.py                    # 根目录唯一入口：Flask 路由、thread_id 管理、interrupt 恢复、预清洗前置校验、静态页面托管
├── core/                     # 核心代码包（合并后的全部 Python 模块、Agent、工具、Prompt）
│   ├── __init__.py
│   ├── graph.py              # LangGraph StateGraph 定义、条件边、checkpointer 工厂
│   ├── state.py              # TripState TypedDict 全局状态定义（Pydantic 用于各 Agent 结构化输出校验）
│   ├── preprocess.py         # Query 预清洗第1-4步（纯代码层：去噪/语言/长度/敏感词）
│   ├── logging_setup.py      # 业务日志配置：统一写入 data/app.log（Query 清洗、节点执行、重试与耗时）
│   ├── agents/               # 5 个 Agent 节点实现（每个文件对应一个 Agent）
│   │   ├── __init__.py
│   │   ├── llm.py            # LLM 工厂、结构化输出(json_schema + json_repair 兜底)、Prompt 加载
│   │   ├── analyst.py        # 需求分析员：要素提取 + 默认值/随机目的地 + interrupt 追问
│   │   ├── planner.py        # 行程规划师：路线生成 + 时间轴 + 必去景点/天气
│   │   ├── booker.py         # 预定比价员：酒店 Top3 + 火车/飞机/船可切换交通方案
│   │   ├── budgeter.py       # 预算核算员：调用 calculate_budget Tool，LLM 仅写文字建议
│   │   └── validator.py      # 方案校验员：PASS/FAIL 裁决 + 重试计数
│   ├── tools/                # 工具层（真实 API / 离线种子库 / 纯 Python 计算）
│   │   ├── __init__.py
│   │   ├── mock_api.py       # 景点（高德+种子库）/酒店/交通（火车/飞机/船）/天气搜索（替换真实 API 仅改此文件）
│   │   ├── budget_calc.py    # calculate_budget 纯 Python 封装（禁止 LLM 心算）
│   │   └── build_attraction_seed.py  # 从 data/china_places.parquet 的 taxonomy 筛选景点，生成离线种子库
│   └── prompts/              # System Prompt 模板（每个 Agent 一个 txt）
│       ├── analyst.txt
│       ├── planner.txt
│       ├── booker.txt
│       ├── budgeter.txt
│       └── validator.txt
├── Flask_Web/                # 前端页面（原生 HTML/CSS/JS）：index.html / style.css / app.js
├── data/                     # 运行时数据（gitignore）
│   ├── checkpoints.db        # SQLite Checkpoint 持久化文件
│   ├── app.log               # 业务日志
│   ├── attractions_seed.json # 离线景点种子库（build_attraction_seed.py 生成）
│   ├── china_places.parquet  # Overture 原始 place 数据（1.2GB）
│   └── Location/             # 地理数据相关脚本
├── 子Agents/                 # 各子 Agent 设定文档
├── README.md                 # 项目说明（功能、架构、快速开始、API、限制）
├── USAGE.md                  # 完整使用教程（安装、配置、种子库、前端/API 使用、FAQ）
├── TOOL_CALLING_SPEC.md      # LLM Tool-Calling 规格（可使用 Tool / 非使用 Tools，待实施）
├── .env                      # 环境变量（OLLAMA_*, AMAP_KEY, CHECKPOINTER_*, FLASK_*, LOG_* 等）
├── .env.example              # 环境变量模板（提交到 Git）
├── AGENTS.md / Agent.md / SOUL.md / STATE_SCHEMA.md / WORKFLOW.md / CODE_STYLE.md / FRONTEND_DESIGN.md / Query预清洗.md
├── PROJECT_STRUCTURE.md      # 本文件
├── requirements.txt          # 运行依赖
├── requirements-seed.txt     # 重建离线种子库所需依赖
└── .venv/                    # 项目虚拟环境
```

> 导入约定：`core` 作为包运行，模块内统一使用 `from core.xxx import ...`；根目录只保留入口 `app.py`，其它 Python 代码全部在 `core/` 内。
