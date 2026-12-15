# Travel Planner with 5Agents
## 1.技术栈
- **框架**：LangGraph LangChain
- **Web服务**:Flask(同步路由，线程/异步任务管理)
- **模型支持**:本地 Ollama 运行 `qwen3.5:4b`（`OLLAMA_BASE_URL` 默认 `http://localhost:11434`）
- **数据校验与状态**：Pydantic(Schema约束，langgraph-cheakpoint-sqlite(中断持久化)

## 2.五个Agent职责与工具边界
| Agent | 核心职责 | 绑定 Tools / 约束 |
| :--- | :--- | :--- |
| **1. 需求分析员** | 提炼核心要素（目的地、出发地必填、天数、预算、人数、偏好）；信息不全时触发中断追问 | `interrupt()` (LangGraph 内置) |
| **2. 行程规划师** | 按天生成路线+时间轴；避开闭馆/冲突 | `search_attractions`, `get_opening_hours`, `get_weather` |
| **3. 预定比价员** | 搜索酒店/交通；返回酒店 Top3 + 火车/飞机/船各 Top3 可切换方案 | `mock_search_hotels`, `mock_search_transport`（纯工具确定性节点，不调用 LLM） |
| **4. 预算核算员** | 汇总费用；检查超支；给出优化建议 | `calculate_budget` (纯 Python 封装，**禁止 LLM 心算**；LLM 仅生成文字建议) |
| **5. 方案校验员** | 校验合理性+一致性；输出 PASS/FAIL 裁决 | `validate_route` (纯 Python 规则，确定性校验，不调用 LLM，拥有最高裁决权) |

## 3. 核心流程与中断机制
1. **主流程**: `analyst` -> `planner` -> `booker` -> `budgeter` -> `validator`
2. **追问中断**: `analyst` 发现 `missing_info` 时，调用 `interrupt({"question": "..."})` 暂停图执行。
3. **恢复执行**: Flask 接收用户补充信息后，携带相同 `thread_id` 调用 `graph.invoke(Command(resume=user_input), config)` 恢复。
4. **校验循环**: `validator` 输出 FAIL 时，通过条件边打回 `planner` 重新规划，`retry_count` +1。达到 3 次强制 END 并输出妥协方案。

## 4. 针对 qwen3.5-4b 的强制约束
- **禁止心算**：`budgeter` 必须调用 `calculate_budget` Tool 获取精确数字，LLM 仅负责生成文本建议。
- **强制结构化输出**：调用 LLM 的 `analyst`、`planner`、`budgeter` 核心产出必须使用 `llm.with_structured_output(PydanticModel)` 并做 Pydantic 校验，禁止依赖 Prompt 提示输出 JSON；`booker`、`validator` 为确定性节点，不调用 LLM。
- **Prompt**：System Prompt 控制在 300 字以内，只给角色、任务、输出 Schema 示例。
- **状态字段所有权**：每个 Agent 只能更新 State 中属于自己的字段，禁止覆盖他人产出。

## 5. 红线（Never）
- 在 `budgeter` 中让 LLM 直接计算总价。
- 在 `analyst` 中缺失信息时继续往下走（必须触发 interrupt）。
- 修改 Mock Tool 的返回数据结构（后续替换真实 API 时只改 Tool 内部实现）。
- 在 Flask 路由中调用 `graph.invoke()` 时不传 `config={"configurable": {"thread_id": xxx}}`。
