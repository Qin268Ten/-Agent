# WORKFLOW.md - 核心流程状态机

## 正常流程
analyst → planner → booker → budgeter → validator → END

## 中断追问流程（interrupt）
analyst 检测 missing_info
  → interrupt_question 字段保留为空（问题文本通过 interrupt({"question": ..., "missing_info": ...}) 载荷返回）
  → 调用 interrupt() 暂停图
  → Flask 读取中断载荷，将问题返回给前端
  → 用户补充信息
  → Flask 携带同一 thread_id 调用 Command(resume=user_input)
  → analyst 节点重新执行（LangGraph 恢复机制：节点从头重跑，interrupt() 返回用户补充内容，合并进原始 Query 后重新提取）
  → 信息完整后继续 → planner → ...

## 校验重试流程（retry loop）
validator 输出 FAIL
  → retry_count += 1
  → 条件边判断：
     if retry_count < 3: 路由回 planner（重新规划）
     if retry_count >= 3: 强制 END，输出当前最优方案 + 警告信息

## 异常处理
- checkpoint 写入失败：记录日志，当前节点重试 1 次，仍失败则终止会话
- LLM 超时：单节点超时 30s；超时后当前节点重试 1 次，仍失败则终止会话并返回错误（retry_count 仅由 validator 写入）
- Tool 调用失败：返回空结果 + 错误标记，由下游 Agent 自行降级处理