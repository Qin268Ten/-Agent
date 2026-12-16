"""Flask 入口：路由、thread_id 管理、interrupt 恢复接口、预清洗前置拦截、静态页面托管。"""
import json
import os
import threading
import time
import uuid
from pathlib import Path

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
BASE_DIR = Path(__file__).resolve().parent                    # 项目根目录
SEED_DATA_FILE = BASE_DIR / "data" / "attractions_seed.json"  # 种子库（第一 Overture + 第二 OSM）
VIZ_DATA_FILE = BASE_DIR / "data" / "viz_attractions.json"    # 景点可视化可编辑清单（地点名字-景点名-风格-来源）
VIZ_FIELD_MAX_LEN = 120            # 可视化清单单字段最大长度（字符，种子库最长景点名 111）
VIZ_SOURCE_MANUAL = "manual"       # 页面手动新增记录的来源标记
# 种子库缺失时的兜底示例数据：(地点名字, 景点名, 风格)
VIZ_DEFAULT_ITEMS = (
    ("北京", "故宫博物院", "人文"), ("北京", "颐和园", "自然"), ("北京", "中国国家博物馆", "艺术"),
    ("北京", "北京环球度假区", "亲子"), ("北京", "天安门广场", "城市地标"),
    ("上海", "外滩", "城市地标"), ("上海", "上海迪士尼乐园", "亲子"), ("上海", "上海博物馆", "艺术"),
    ("上海", "豫园", "人文"), ("上海", "上海科技馆", "亲子"),
    ("杭州", "西湖", "自然"), ("杭州", "灵隐寺", "人文"), ("杭州", "浙江省博物馆", "艺术"), ("杭州", "宋城", "亲子"),
    ("成都", "成都大熊猫繁育研究基地", "亲子"), ("成都", "武侯祠", "人文"), ("成都", "都江堰", "自然"), ("成都", "宽窄巷子", "城市地标"),
    ("西安", "秦始皇兵马俑博物馆", "人文"), ("西安", "大雁塔", "人文"), ("西安", "大唐芙蓉园", "城市地标"), ("西安", "西安城墙", "城市地标"),
    ("苏州", "拙政园", "自然"), ("苏州", "苏州博物馆", "艺术"), ("苏州", "平江路历史街区", "城市地标"),
    ("大理", "洱海", "自然"), ("大理", "崇圣寺三塔", "人文"),
)
_VIZ_LOCK = threading.Lock()       # 可视化清单文件读写锁
_VIZ_CACHE: dict = {"key": None, "items": []}  # 按文件 mtime+size 缓存，避免每次请求重新解析 14 万条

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


# ---- 景点可视化可编辑清单（data.html 专用，不接入主页面） ----
def _viz_default_items() -> list[dict]:
    return [{"id": f"v{i:02d}", "location": loc, "name": name, "style": style, "source": VIZ_SOURCE_MANUAL}
            for i, (loc, name, style) in enumerate(VIZ_DEFAULT_ITEMS, 1)]


def _viz_items_from_seed() -> list[dict]:
    """把种子库（第一数据源 Overture + 第二数据源 OSM）全量转成可视化精简清单；种子库缺失时回退示例数据。"""
    if not SEED_DATA_FILE.exists():
        logger.warning("viz_seed_missing | fallback=default_samples")
        return _viz_default_items()
    try:
        raw = json.loads(SEED_DATA_FILE.read_text(encoding="utf-8"))
    except Exception:
        logger.exception("viz_seed_read | error")
        return _viz_default_items()
    items = []
    for idx, rec in enumerate(raw.get("attractions", [])):
        location = " ".join(str(rec.get("destination") or "").split())
        name = " ".join(str(rec.get("name") or "").split())
        style = " ".join(str(rec.get("category") or "").split())
        if not location or not name or not style:
            continue
        source = str(rec.get("source") or "overture_places")
        item_id = str(rec.get("id") or f"seed-{idx}")
        items.append({"id": item_id, "location": location, "name": name, "style": style, "source": source})
    return items


def _viz_write(items: list[dict]) -> None:
    VIZ_DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    VIZ_DATA_FILE.write_text(json.dumps({"items": items}, ensure_ascii=False, separators=(",", ":")),
                             encoding="utf-8")
    stat = VIZ_DATA_FILE.stat()
    _VIZ_CACHE["items"] = items
    _VIZ_CACHE["key"] = (stat.st_mtime_ns, stat.st_size)


def _viz_read_unlocked() -> list[dict]:
    if not VIZ_DATA_FILE.exists():
        items = _viz_items_from_seed()
        _viz_write(items)
        return [dict(it) for it in items]
    stat = VIZ_DATA_FILE.stat()
    key = (stat.st_mtime_ns, stat.st_size)
    if _VIZ_CACHE["key"] == key:
        return [dict(it) for it in _VIZ_CACHE["items"]]
    try:
        raw = json.loads(VIZ_DATA_FILE.read_text(encoding="utf-8"))
    except Exception:
        logger.exception("viz_read | error | file=%s", VIZ_DATA_FILE.name)
        return []
    raw_items = raw.get("items", []) if isinstance(raw, dict) else []
    items = []
    for it in raw_items:
        if not isinstance(it, dict):
            continue
        item = {
            "id": str(it.get("id") or uuid.uuid4().hex[:10]),
            "location": " ".join(str(it.get("location") or "").split()),
            "name": " ".join(str(it.get("name") or "").split()),
            "style": " ".join(str(it.get("style") or "").split()),
            "source": str(it.get("source") or VIZ_SOURCE_MANUAL),
        }
        if item["location"] and item["name"] and item["style"]:
            items.append(item)
    _VIZ_CACHE["items"] = items
    _VIZ_CACHE["key"] = key
    return [dict(it) for it in items]


def _viz_validate(payload: dict) -> tuple[dict | None, str]:
    cleaned = {}
    for field, title in (("location", "地点名字"), ("name", "景点名"), ("style", "风格")):
        value = " ".join(str((payload or {}).get(field) or "").split())
        if not value:
            return None, f"缺少字段：{title}"
        if len(value) > VIZ_FIELD_MAX_LEN:
            return None, f"{title}不能超过 {VIZ_FIELD_MAX_LEN} 个字符"
        cleaned[field] = value
    return cleaned, ""


@app.get("/api/viz/attractions")
def api_viz_list():
    with _VIZ_LOCK:
        items = _viz_read_unlocked()
    logger.info("api_viz_list | count=%d", len(items))
    return jsonify({"items": items})


@app.post("/api/viz/attractions")
def api_viz_create():
    cleaned, err = _viz_validate(request.get_json(silent=True) or {})
    if err:
        return jsonify({"status": "error", "reason": err}), 400
    item = {"id": uuid.uuid4().hex[:10], **cleaned, "source": VIZ_SOURCE_MANUAL}
    with _VIZ_LOCK:
        items = _viz_read_unlocked()
        items.append(item)
        _viz_write(items)
    logger.info("api_viz_create | id=%s location=%s name=%s style=%s",
                item["id"], item["location"], item["name"], item["style"])
    return jsonify({"status": "ok", "item": item}), 201


@app.put("/api/viz/attractions/<item_id>")
def api_viz_update(item_id: str):
    cleaned, err = _viz_validate(request.get_json(silent=True) or {})
    if err:
        return jsonify({"status": "error", "reason": err}), 400
    with _VIZ_LOCK:
        items = _viz_read_unlocked()
        target = next((it for it in items if it["id"] == item_id), None)
        if target is None:
            return jsonify({"status": "error", "reason": "记录不存在"}), 404
        target.update(cleaned)
        _viz_write(items)
        updated = dict(target)
    logger.info("api_viz_update | id=%s location=%s name=%s style=%s",
                updated["id"], updated["location"], updated["name"], updated["style"])
    return jsonify({"status": "ok", "item": updated})


@app.delete("/api/viz/attractions/<item_id>")
def api_viz_delete(item_id: str):
    with _VIZ_LOCK:
        items = _viz_read_unlocked()
        remaining = [it for it in items if it["id"] != item_id]
        if len(remaining) == len(items):
            return jsonify({"status": "error", "reason": "记录不存在"}), 404
        _viz_write(remaining)
    logger.info("api_viz_delete | id=%s", item_id)
    return jsonify({"status": "ok", "id": item_id})


if __name__ == "__main__":
    app.run(
        host=os.getenv("FLASK_HOST", DEFAULT_FLASK_HOST),
        port=int(os.getenv("FLASK_PORT", str(DEFAULT_FLASK_PORT))),
        debug=False,
    )
