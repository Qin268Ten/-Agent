# CODE_STYLE.md - 函数命名与注释规范

## 1. 函数命名

| 类别 | 规则 | 示例 |
| :--- | :--- | :--- |
| LangGraph 节点 | `<agent>_node`，定义在 `core/agents/<agent>.py` | `analyst_node`, `planner_node`, `booker_node`, `budgeter_node`, `validator_node` |
| 条件边路由 | `route_after_<node>` | `route_after_validation` |
| Tool 公共函数 | 与 Agent.md / 文档中的 Tool 名完全一致，不加前缀、不改名 | `search_attractions`, `get_opening_hours`, `get_weather`, `mock_search_hotels`, `mock_search_transport`, `calculate_budget`, `validate_route` |
| 工厂/加载函数 | `get_<对象>` / `build_<对象>` / `load_<对象>` | `get_llm`, `get_checkpointer`, `build_graph`, `load_prompt` |
| 预清洗入口函数 | `preprocess_<范围>` 或 `clean_<动作>` | `clean_query`, `check_query_length`, `check_language`, `check_sensitive_words` |
| Flask 路由函数 | `api_<动作>`，路径用 `/api/<资源>` | `api_start_plan` (`POST /api/plan`), `api_resume_plan` (`POST /api/resume`), `api_get_state` (`GET /api/status/<thread_id>`), `health` (`GET /`) |
| 内部辅助函数 | 前缀 `_`，仅模块内使用 | `_rng`, `_build_attraction`, `_extract_elements` |
| 守卫函数 | `guard_<动作>` | `guard_update` |

- 统一 snake_case；布尔值用 `is_` / `has_` / `over_` / `can_` 前缀（如 `is_known`, `over_budget`）。
- 金额字段统一以 `_total` / `_price` / `_per_night` 体现口径，类型一律 `float`（单位：元）或 `int`（人数/天数），禁止用字符串存数字。
- 禁止无意义泛名（`data`, `temp`, `info`, `res`, `obj`）做跨函数参数；局部短变量允许。

## 2. 类与模型命名

| 类别 | 规则 | 示例 |
| :--- | :--- | :--- |
| 全局状态 | PascalCase，唯一 | `TripState`（TypedDict） |
| Agent 结构化输出模型 | PascalCase，后缀 `Output` 或领域名词 | `TripElements`, `PlannerOutput`, `BudgetAdvice`, `ValidationOutput` |
| 模型内嵌套结构 | PascalCase，单数 | `DayPlan`, `Activity` |
| 异常类 | PascalCase，后缀 `Error` | `ImmutableFieldError` |
| 常量 | UPPER_SNAKE_CASE，私有常量前缀 `_` | `OWNERS`, `IMMUTABLE_FIELDS`, `_ATTRACTION_TEMPLATES` |

- 状态字段名与 `STATE_SCHEMA.md` 完全一致，Pydantic 字段同名同义，禁止 alias 改名。
- 文件名小写下划线；Prompt 文件名与 Agent 名一致（`analyst.txt` … `validator.txt`）。

## 3. 类型注解

- 所有函数参数与返回值必须标注类型；`def` 无注解视为未完成。
- 结构化数据用 Pydantic 模型；State 用 `TripState`；原始 JSON/Mock 返回允许 `dict` / `list[dict]`，但需在注释中写清关键字段。
- 禁止裸 `Any`，除非确实无法静态描述（如 `with_structured_output` 的 schema 入参）。

## 4. 注释规范

**总原则**：注释解释“为什么、约束、不变量”，不解释“代码在做什么”；能靠命名说清的不写注释。

### 必须写注释的场景
1. **字段所有权与红线约束**：节点函数 docstring 必须标明「读取字段 → 写入字段」与所有权，如 `analyst_node: 读取 user_query/resume 补充 → 写入 analyst 字段（ownership: analyst）`。
2. **非显然业务常量**：魔法数字必须注明出处或含义，如 `DEFAULT_MEAL_PER_DAY = 120.0  # 人均每日餐饮，估算口径`、重试上限 3 指向 `WORKFLOW.md`。
3. **框架/环境 workaround**：如 `interrupt()` 前写入状态会丢失、SQLite checkpointer 需 `check_same_thread=False` + 线程锁、Flask 同步路由并发保护。
4. **冻结契约**：`tools/mock_api.py` 模块级 docstring 写明“返回数据结构为冻结契约，替换真实 API 只改内部实现”。
5. **兜底与降级逻辑**：`json_repair` 兜底原因、工具失败时的降级路径。

### 禁止的注释
- 逐行复述代码的流水账注释、`# 计算总价` 这类同义反复。
- 注释掉的死代码、过期注释。
- 无条件的 `TODO`；允许格式 `TODO(触发条件): 说明`。
- 多段长 docstring：公开函数最多“一句话职责 + 关键约束（1-2 行）”，私有函数可不写。

### 语言与风格
- 注释与 docstring 统一中文，标识符、工具名、字段名保留英文；注释在代码上方或行尾均可，行内注释原则每函数 0-2 行。
- 修改逻辑必须同步更新注释，注释与代码不一致视为 bug。

## 5. 参数配置（Config）规范
- 每个代码文件顶部设 `# ---- Config ----` 常量区，存放该文件内共享或带业务口径的参数；命名 `UPPER_SNAKE_CASE`，行尾注释固定格式：`NAME = value  # 含义（单位/口径/来源）`。
  - 示例：`MAX_RETRY = 3  # 校验失败最大重试次数，达到后强制 END，来源 WORKFLOW.md`
  - 示例：`DEFAULT_MEAL_PER_DAY = 120.0  # 人均每日餐饮估算（元/人/天）`
- 必须上提到 Config 区的：跨函数共享的参数、业务口径/阈值/上限/超时/TopK/默认值/魔法数字。
- 可留在函数内的：仅函数内一次性使用且含义自明的局部字面量（如 `range(3)` 中的 3），确有必要时行内注释说明。
- 同一参数全项目只定义一次（唯一来源），禁止在多个文件或函数体内重复写同一魔法数字。
- 环境变量不写成文件常量：统一放 `.env`（模板 `.env.example`），代码读取时给默认值并注释用途，如 `OLLAMA_BASE_URL`、`OLLAMA_MODEL`、`CHECKPOINTER_BACKEND`、`LLM_TIMEOUT`。
- 数据类常量（Mock 名称模板、敏感词黑名单等）属于数据而非 Config，放各自数据区，不混入 Config 区。
- LLM 调用规则：仅 `analyst`、`planner`、`budgeter`（仅生成文字建议）调用 LLM 并使用 `llm.with_structured_output(PydanticModel)`；`booker` 为纯工具确定性节点、`validator` 为纯规则确定性节点，均不调用 LLM。

## 6. Prompt 文件
- System Prompt 放 `prompts/<agent>.txt`，控制在 300 字以内，只给角色、任务、输出约束；不在代码里硬编码 Prompt。
