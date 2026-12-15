# QUERY_PREPROCESSING.md - 常规 Query 预清洗规范

## 1. 架构定位
本模块是整个 5-Agent 系统的**第一道防线**，仅处理**常规旅游规划请求**。
- **前置路由**：Raw Query 在进入本模块前，必须先经过独立的「盲盒检测模块」。若命中盲盒意图，直接路由至盲盒专属流程；若未命中，则进入本常规预清洗流程。
- **核心目标**：在代码层完成基础清洗，通过 LLM 强制输出结构化 JSON，为 `TripState` 提供标准化的初始值，杜绝下游 Agent 因格式错误或信息缺失导致的无效重试。

## 2. 预清洗 Pipeline（纯代码层，非 LLM）

```text
Raw Query (来自盲盒检测模块的放行请求)
  ↓
[1. 去噪] 移除无意义 emoji、特殊符号、多余空白字符
  ↓
[2. 语言检测] 非中文/英文则直接返回错误提示，终止流程
  ↓
[3. 长度校验] <10 字符（太短无法提取）或 >2000 字符（防 Prompt 注入/超长文本）则拒绝
  ↓
[4. 敏感词过滤] 命中本地黑名单（如涉政、涉黄词汇）则终止
  ↓
[5. LLM 结构化提取] 传入 qwen3.5-4b，强制输出 Pydantic JSON
  ↓
[6. 兜底解析] 若 LLM 输出非法 JSON，使用 json_repair 库尝试修复；修复失败则触发 interrupt

## 3. 落地位置（已确认：方案一）
- **第 1-4 步**：独立模块 `core/preprocess.py`（纯代码层，不依赖 LLM），由根目录 `app.py` 在调用 graph 之前执行；不合格直接返回 400 拒绝响应，不创建 thread、不写 checkpoint、不消耗 LLM。
- **第 5-6 步**：放在 `core/agents/analyst.py` 节点内部（analyst 是唯一的结构化提取者）；`with_structured_output` 失败时用 `json_repair` 修复并交由 Pydantic 校验，仍失败则触发 `interrupt()`。
- **盲盒检测模块**：属于上游独立模块，不在本项目范围内。