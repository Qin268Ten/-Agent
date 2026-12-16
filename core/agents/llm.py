"""LLM 工厂、强制结构化输出调用、工具循环封装与 Prompt 加载。"""
import json
import os
import time
from pathlib import Path

import json_repair
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_ollama import ChatOllama
from pydantic import BaseModel

from core.logging_setup import get_logger

logger = get_logger("llm")

# ---- Config ----
PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"  # Prompt 模板目录
DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434"                # 本地 Ollama 地址，OLLAMA_BASE_URL 可覆盖
DEFAULT_OLLAMA_MODEL = "qwen3.5:4b"                               # 本地模型名，OLLAMA_MODEL 可覆盖
DEFAULT_OLLAMA_NUM_CTX = 4096                                     # 运行时上下文窗口上限，OLLAMA_NUM_CTX 可覆盖
DEFAULT_LLM_TIMEOUT = 30.0                                        # 单次 LLM 调用超时（秒），LLM_TIMEOUT 可覆盖
LLM_MAX_ATTEMPTS = 2                                              # 单节点调用最多尝试次数（超时/失败重试 1 次）
LLM_REASONING = False                                             # 关闭 qwen3.5 思考模式：实测开启时4b单次需数十秒且结构化输出易失败
DEFAULT_MAX_TOOL_ROUNDS = 3                                       # 工具调用循环最大轮次（planner 可传入 PLANNER_MAX_TOOL_ROUNDS）
DEFAULT_MAX_TOOL_CALLS = 6                                        # 单次规划最多执行工具调用总数
TOOL_RESULT_MAX_CHARS = 1200                                      # 回填给模型的单条工具结果最大字符数（超出截断）


def get_llm(temperature: float = 0.0) -> ChatOllama:
    return ChatOllama(
        model=os.getenv("OLLAMA_MODEL", DEFAULT_OLLAMA_MODEL),
        base_url=os.getenv("OLLAMA_BASE_URL", DEFAULT_OLLAMA_BASE_URL),
        temperature=temperature,
        num_ctx=int(os.getenv("OLLAMA_NUM_CTX", str(DEFAULT_OLLAMA_NUM_CTX))),
        reasoning=LLM_REASONING,
        client_kwargs={"timeout": float(os.getenv("LLM_TIMEOUT", str(DEFAULT_LLM_TIMEOUT)))},
    )


def _try_json_repair(llm: ChatOllama, schema: type[BaseModel], messages: list) -> BaseModel | None:
    """[预清洗第6步兜底] 结构化输出失败时取原始文本，用 json_repair 修复后交 Pydantic 校验。"""
    try:
        resp = llm.invoke(messages)
        content = resp.content if isinstance(resp.content, str) else json.dumps(resp.content, ensure_ascii=False)
        data = json_repair.loads(content)
        if not isinstance(data, dict):
            return None
        return schema.model_validate(data)
    except Exception:
        return None


def invoke_structured(schema: type[BaseModel], system_prompt: str, user_prompt: str,
                      temperature: float = 0.0) -> BaseModel:
    """强制结构化输出（json_schema 约束），失败时尝试 json_repair 兜底并重试，最终失败抛 RuntimeError。"""
    llm = get_llm(temperature)
    messages = [("system", system_prompt), ("human", user_prompt)]
    last_error: Exception | None = None
    for attempt in range(1, LLM_MAX_ATTEMPTS + 1):
        started = time.time()
        try:
            result = llm.with_structured_output(schema, method="json_schema").invoke(messages)
            logger.info("llm_structured | ok | schema=%s attempt=%d elapsed=%.1fs",
                        schema.__name__, attempt, time.time() - started)
            return result
        except Exception as exc:
            last_error = exc
            logger.warning("llm_structured | fail | schema=%s attempt=%d elapsed=%.1fs error=%s",
                           schema.__name__, attempt, time.time() - started, exc)
            repaired = _try_json_repair(llm, schema, messages)
            if repaired is not None:
                logger.info("llm_structured | repaired_by_json_repair | schema=%s attempt=%d",
                            schema.__name__, attempt)
                return repaired
    logger.error("llm_structured | give_up | schema=%s attempts=%d error=%s",
                 schema.__name__, LLM_MAX_ATTEMPTS, last_error)
    raise RuntimeError(f"LLM 结构化输出失败（schema={schema.__name__}）: {last_error}")


def invoke_with_tools(schema: type[BaseModel], system_prompt: str, user_prompt: str, tools: list,
                      max_rounds: int = DEFAULT_MAX_TOOL_ROUNDS,
                      max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS,
                      temperature: float = 0.0, on_tool_result=None) -> BaseModel:
    """LLM 自主 tool-calling：多轮调用白名单工具（轮次/次数上限）后强制结构化输出；失败抛 RuntimeError。"""
    started = time.time()
    llm = get_llm(temperature)
    llm_with_tools = llm.bind_tools(tools)
    tool_map = {t.name: t for t in tools}
    messages = [SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]
    rounds_used = 0
    calls_used = 0
    for round_idx in range(1, max(0, int(max_rounds)) + 1):
        if calls_used >= max_tool_calls:
            break
        round_started = time.time()
        try:
            response = llm_with_tools.invoke(messages)
        except Exception as exc:
            logger.warning("llm_tool_round | fail | schema=%s round=%d elapsed=%.1fs error=%s",
                           schema.__name__, round_idx, time.time() - round_started, exc)
            break
        tool_calls = list(getattr(response, "tool_calls", None) or [])
        logger.info("llm_tool_round | ok | schema=%s round=%d tool_calls=%d elapsed=%.1fs",
                    schema.__name__, round_idx, len(tool_calls), time.time() - round_started)
        if not tool_calls:
            break
        rounds_used += 1
        messages.append(response)
        for tc in tool_calls:
            name = str(tc.get("name") or "")
            call_id = str(tc.get("id") or "")
            args = tc.get("args") or {}
            if name not in tool_map:
                content = json.dumps({"error": f"工具不在白名单：{name}"}, ensure_ascii=False)
            elif calls_used >= max_tool_calls:
                content = json.dumps({"error": "工具调用总数已达上限"}, ensure_ascii=False)
            else:
                calls_used += 1
                try:
                    result = tool_map[name].invoke(args if isinstance(args, dict) else {})
                except Exception as exc:
                    result = {"error": str(exc)}
                    logger.warning("llm_tool_exec | fail | tool=%s error=%s", name, exc)
                if on_tool_result is not None:
                    try:
                        on_tool_result(name, args, result)
                    except Exception as exc:
                        logger.warning("llm_tool_callback | fail | tool=%s error=%s", name, exc)
                content = json.dumps(result, ensure_ascii=False, default=str)
            if len(content) > TOOL_RESULT_MAX_CHARS:
                content = content[:TOOL_RESULT_MAX_CHARS] + "…(已截断)"
            messages.append(ToolMessage(content=content, tool_call_id=call_id, name=name))

    last_error: Exception | None = None
    for attempt in range(1, LLM_MAX_ATTEMPTS + 1):
        attempt_started = time.time()
        try:
            result = llm.with_structured_output(schema, method="json_schema").invoke(messages)
            logger.info("llm_structured | ok | schema=%s mode=tools rounds=%d calls=%d elapsed=%.1fs",
                        schema.__name__, rounds_used, calls_used, time.time() - started)
            return result
        except Exception as exc:
            last_error = exc
            logger.warning("llm_structured | fail | schema=%s mode=tools attempt=%d elapsed=%.1fs error=%s",
                           schema.__name__, attempt, time.time() - attempt_started, exc)
            repaired = _try_json_repair(llm, schema, messages)
            if repaired is not None:
                logger.info("llm_structured | repaired_by_json_repair | schema=%s mode=tools rounds=%d calls=%d",
                            schema.__name__, rounds_used, calls_used)
                return repaired
    logger.error("llm_structured | give_up | schema=%s mode=tools rounds=%d calls=%d error=%s",
                 schema.__name__, rounds_used, calls_used, last_error)
    raise RuntimeError(f"LLM 工具调用结构化输出失败（schema={schema.__name__}）: {last_error}")


def load_prompt(name: str) -> str:
    """读取 prompts/<name>.txt 作为 System Prompt。"""
    return (PROMPTS_DIR / f"{name}.txt").read_text(encoding="utf-8").strip()
