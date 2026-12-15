"""Flask 入口：路由、thread_id 管理、interrupt 恢复接口、预清洗前置拦截。"""
import os
import threading
import time
import uuid

from flask import Flask, jsonify, request, send_from_directory
from langgraph.types import Command

from core.graph import get_graph
from core.logging_setup import get_logger
from core.preprocess import preprocess_query

logger = get_logger("app")

# ---- Config ----
DEFAULT_FLASK_HOST = "127.0.0.1"   # 默认监听地址，FLASK_HOST 可覆盖
DEFAULT_FLASK_PORT = 5000          # 默认监听端口（前端页面与 API 同端口），FLASK_PORT 可覆盖
PRIVATE_STATE_PREFIX = "_"         # 状态中下划线开头的内部键（如 __interrupt__）不返回给前端
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Flask_Web")  # 前端静态目录
HISTORY_LIMIT = 20                 # 历史对话接口最多返回条数
HISTORY_TITLE_MAX_LEN = 20         # 无目的地时历史标题截取的用户输入最大长度
HISTORY_QUERY_MAX_LEN = 80         # 历史记录中保留的用户原始需求最大长度

app = Flask(__name__, static_folder=STATIC_DIR, static_url_path="")
app.json.ensure_ascii = False      # 中文原样输出
# 并发策略：LLM 仍单链路串行；图调用按 thread_id 加锁，历史/状态/删除其他会话不再等待长耗时 invoke
_LOCK_REGISTRY = threading.Lock()                      # 保护下面两张表
_THREAD_LOCKS: dict[str, threading.Lock] = {}          # thread_id -> 会话锁（同一会话串行 invoke/resume）
_ACTIVE_THREADS: set[str] = set()                      # 正在执行 graph.invoke 的 thread_id


def _get_thread_lock(thread_id: str) -> threading.Lock:
    with _LOCK_REGISTRY:
        lock = _THREAD_LOCKS.get(thread_id)
        if lock is None:
            lock = threading.Lock()
            _THREAD_LOCKS[thread_id] = lock
        return lock


def _is_thread_active(thread_id: str) -> bool:
    with _LOCK_REGISTRY:
        return thread_id in _ACTIVE_THREADS


def _set_thread_active(thread_id: str, active: bool) -> None:
    with _LOCK_REGISTRY:
        if active:
            _ACTIVE_THREADS.add(thread_id)
        else:
            _ACTIVE_THREADS.discard(thread_id)


def _thread_config(thread_id: str) -> dict:
    # 红线：调用 graph 必须携带 config={"configurable": {"thread_id": xxx}}
    return {"configurable": {"thread_id": thread_id}}


def _pending_interrupt_payload(snapshot) -> dict | None:
    for task in snapshot.tasks or ():
        for intr in getattr(task, "interrupts", ()) or ():
            value = getattr(intr, "value", intr)
            return value if isinstance(value, dict) else {"question": str(value), "missing_info": []}
    return None


def _format_result(thread_id: str, result: dict):
    interrupts = result.get("__interrupt__")
    if interrupts:
        value = getattr(interrupts[0], "value", interrupts[0])
        payload = value if isinstance(value, dict) else {"question": str(value), "missing_info": []}
        return jsonify({
            "status": "interrupt",
            "thread_id": thread_id,
            "question": payload.get("question", ""),
            "missing_info": payload.get("missing_info", []),
            "missing_attractions": payload.get("missing_attractions", []),
        })
    public_state = {k: v for k, v in result.items() if not str(k).startswith(PRIVATE_STATE_PREFIX)}
    return jsonify({"status": "done", "thread_id": thread_id, "result": public_state})


@app.get("/")
def index():
    # 前端页面与后端 API 同端口（默认 5000），无需单独前端服务或跨域配置
    return send_from_directory(STATIC_DIR, "index.html")


@app.get("/api/health")
def health():
    return jsonify({"status": "ok", "service": "travel-planner-5agents"})


@app.post("/api/plan")
def api_start_plan():
    started = time.time()
    data = request.get_json(silent=True) or {}
    pre = preprocess_query(data.get("query", ""))
    if not pre.ok:
        # 预清洗第1-4步不通过：直接拒绝，不创建 thread、不写 checkpoint
        logger.warning("api_plan | rejected | reason=%s", pre.reason)
        return jsonify({"status": "rejected", "reason": pre.reason}), 400
    thread_id = data.get("thread_id") or uuid.uuid4().hex
    config = _thread_config(thread_id)
    graph = get_graph()
    lock = _get_thread_lock(thread_id)
    if not lock.acquire(blocking=False):
        return jsonify({"status": "error", "reason": "该会话正在处理中，请稍候"}), 409
    try:
        _set_thread_active(thread_id, True)
        if graph.get_state(config).values:
            logger.warning("api_plan | conflict | thread_id=%s 已存在", thread_id)
            return jsonify({"status": "error", "reason": "thread_id 已存在，请换新会话或调用 /api/resume"}), 409
        result = graph.invoke({"user_query": pre.cleaned_query}, config)
    except Exception as exc:
        logger.exception("api_plan | error | thread_id=%s", thread_id)
        return jsonify({"status": "error", "reason": str(exc)}), 500
    finally:
        _set_thread_active(thread_id, False)
        lock.release()
    outcome = "interrupt" if result.get("__interrupt__") else "done"
    logger.info("api_plan | %s | thread_id=%s elapsed=%.1fs", outcome, thread_id, time.time() - started)
    return _format_result(thread_id, result)


@app.post("/api/resume")
def api_resume_plan():
    started = time.time()
    data = request.get_json(silent=True) or {}
    thread_id = data.get("thread_id")
    answer = data.get("answer")
    if not thread_id or not isinstance(answer, str) or not answer.strip():
        logger.warning("api_resume | bad_request | 缺少 thread_id 或 answer")
        return jsonify({"status": "error", "reason": "缺少 thread_id 或 answer"}), 400
    config = _thread_config(thread_id)
    graph = get_graph()
    lock = _get_thread_lock(thread_id)
    if not lock.acquire(blocking=False):
        return jsonify({"status": "error", "reason": "该会话正在处理中，请稍候"}), 409
    try:
        _set_thread_active(thread_id, True)
        snapshot = graph.get_state(config)
        if not snapshot.values:
            logger.warning("api_resume | not_found | thread_id=%s", thread_id)
            return jsonify({"status": "error", "reason": "thread_id 不存在"}), 404
        if _pending_interrupt_payload(snapshot) is None:
            logger.warning("api_resume | no_pending_interrupt | thread_id=%s", thread_id)
            return jsonify({"status": "error", "reason": "当前会话没有待补充的问题"}), 409
        result = graph.invoke(Command(resume=answer.strip()), config)
    except Exception as exc:
        logger.exception("api_resume | error | thread_id=%s", thread_id)
        return jsonify({"status": "error", "reason": str(exc)}), 500
    finally:
        _set_thread_active(thread_id, False)
        lock.release()
    outcome = "interrupt" if result.get("__interrupt__") else "done"
    logger.info("api_resume | %s | thread_id=%s elapsed=%.1fs", outcome, thread_id, time.time() - started)
    return _format_result(thread_id, result)


def _build_history_item(graph, thread_id: str, values: dict, updated_at: str) -> dict:
    """把某条 thread 的最新状态整理为侧边栏历史条目。"""
    query = str(values.get("user_query") or "")
    destination = values.get("destination")
    days = values.get("days")
    if destination and days:
        title = f"{destination} · {days}日行程"
    elif query:
        title = query[:HISTORY_TITLE_MAX_LEN] + ("…" if len(query) > HISTORY_TITLE_MAX_LEN else "")
    else:
        title = "未命名会话"

    snapshot = graph.get_state(_thread_config(thread_id))
    if _pending_interrupt_payload(snapshot) is not None:
        status = "interrupt"
    elif snapshot.next:
        status = "running"
    else:
        status = "done"

    return {
        "thread_id": thread_id,
        "title": title,
        "query": query[:HISTORY_QUERY_MAX_LEN],
        "destination": destination,
        "days": days,
        "status": status,
        "validation_result": values.get("validation_result"),
        "updated_at": updated_at,
    }


@app.get("/api/history")
def api_get_history():
    """从 checkpointer 枚举所有会话（每个 thread 取最新 checkpoint），按更新时间倒序返回。"""
    graph = get_graph()
    try:
        latest = {}
        for tup in graph.checkpointer.list(None):
            configurable = (tup.config or {}).get("configurable", {})
            thread_id = configurable.get("thread_id")
            if not thread_id or thread_id in latest:
                continue
            latest[thread_id] = tup
        sessions = []
        for thread_id, tup in latest.items():
            values = tup.checkpoint.get("channel_values", {}) or {}
            updated_at = str(tup.checkpoint.get("ts") or "")
            sessions.append(_build_history_item(graph, thread_id, values, updated_at))
    except Exception as exc:
        logger.exception("api_history | error")
        return jsonify({"status": "error", "reason": str(exc)}), 500
    sessions.sort(key=lambda item: item["updated_at"], reverse=True)
    sessions = sessions[:HISTORY_LIMIT]
    logger.info("api_history | count=%d", len(sessions))
    return jsonify({"sessions": sessions})


@app.delete("/api/history/<thread_id>")
def api_delete_history(thread_id: str):
    """删除指定会话的所有 checkpoint；正在生成/处理的会话禁止删除。"""
    if _is_thread_active(thread_id):
        logger.warning("api_delete_history | active_conflict | thread_id=%s", thread_id)
        return jsonify({"status": "error", "reason": "该会话正在生成中，暂不能删除"}), 409
    lock = _get_thread_lock(thread_id)
    if not lock.acquire(blocking=False):
        logger.warning("api_delete_history | busy_conflict | thread_id=%s", thread_id)
        return jsonify({"status": "error", "reason": "该会话正在处理中，暂不能删除"}), 409
    graph = get_graph()
    try:
        snapshot = graph.get_state(_thread_config(thread_id))
        if not snapshot.values:
            return jsonify({"status": "error", "reason": "thread_id 不存在"}), 404
        if _is_thread_active(thread_id):
            return jsonify({"status": "error", "reason": "该会话正在生成中，暂不能删除"}), 409
        graph.checkpointer.delete_thread(thread_id)
    except Exception as exc:
        logger.exception("api_delete_history | error | thread_id=%s", thread_id)
        return jsonify({"status": "error", "reason": str(exc)}), 500
    finally:
        lock.release()
    logger.info("api_delete_history | deleted | thread_id=%s", thread_id)
    return jsonify({"status": "ok", "thread_id": thread_id})


@app.get("/api/status/<thread_id>")
def api_get_state(thread_id: str):
    config = _thread_config(thread_id)
    graph = get_graph()
    try:
        snapshot = graph.get_state(config)
    except Exception as exc:
        return jsonify({"status": "error", "reason": str(exc)}), 500
    if not snapshot.values:
        return jsonify({"status": "error", "reason": "thread_id 不存在"}), 404
    payload = _pending_interrupt_payload(snapshot)
    if payload is not None:
        return jsonify({
            "status": "interrupt",
            "thread_id": thread_id,
            "question": payload.get("question", ""),
            "missing_info": payload.get("missing_info", []),
            "missing_attractions": payload.get("missing_attractions", []),
            "values": snapshot.values,
        })
    status = "done" if not snapshot.next else "running"
    return jsonify({
        "status": status,
        "thread_id": thread_id,
        "next": list(snapshot.next),
        "values": snapshot.values,
    })


if __name__ == "__main__":
    app.run(
        host=os.getenv("FLASK_HOST", DEFAULT_FLASK_HOST),
        port=int(os.getenv("FLASK_PORT", str(DEFAULT_FLASK_PORT))),
        debug=False,
    )
