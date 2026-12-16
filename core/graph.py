"""LangGraph StateGraph 定义、条件边与 checkpointer 工厂。"""
import os
import sqlite3
from functools import lru_cache
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from core.agents.analyst import analyst_node
from core.agents.booker import booker_node
from core.agents.budgeter import budgeter_node
from core.agents.memory_writer import memory_writer_node
from core.agents.planner import planner_node
from core.agents.reflector import reflector_node
from core.agents.supervisor import is_supervisor_enabled, route_from_supervisor, supervisor_node
from core.agents.validator import MAX_RETRY, validator_node
from core.logging_setup import get_logger
from core.state import TripState

logger = get_logger("graph")

# ---- Config ----
BASE_DIR = Path(__file__).resolve().parent.parent                # 项目根目录
ENV_FILE = BASE_DIR / ".env"                                     # 环境变量文件
DEFAULT_CHECKPOINTER_BACKEND = "sqlite"                          # sqlite | memory，CHECKPOINTER_BACKEND 可覆盖
DEFAULT_CHECKPOINT_DB_PATH = BASE_DIR / "data" / "checkpoints.db"  # CHECKPOINT_DB_PATH 可覆盖


def _load_env_file() -> None:
    """极简 .env 加载（无第三方依赖）：已存在的环境变量优先，不覆盖。"""
    if not ENV_FILE.exists():
        return
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file()


def get_checkpointer():
    """按 CHECKPOINTER_BACKEND 返回 sqlite（默认）或 memory checkpointer。"""
    backend = os.getenv("CHECKPOINTER_BACKEND", DEFAULT_CHECKPOINTER_BACKEND).lower()
    if backend == "memory":
        return InMemorySaver()
    db_path = Path(os.getenv("CHECKPOINT_DB_PATH", str(DEFAULT_CHECKPOINT_DB_PATH)))
    if not db_path.is_absolute():
        db_path = BASE_DIR / db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    # Flask 同步路由多线程共用同一连接：check_same_thread=False + app.py 全局锁串行访问
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    checkpointer = SqliteSaver(conn)
    checkpointer.setup()
    return checkpointer


def route_after_validation(state: TripState) -> str:
    """PASS 或 retry_count 达到上限 → end；否则打回 planner 重新规划。"""
    if state.get("validation_result") == "PASS" or int(state.get("retry_count", 0)) >= MAX_RETRY:
        decision = "end"
    else:
        decision = "planner"
    logger.info("route | validation_result=%s retry_count=%s -> %s",
                state.get("validation_result"), state.get("retry_count", 0), decision)
    return decision


def build_graph(checkpointer=None):
    """构建并编译 5-Agent + 反思/记忆状态图；SUPERVISOR_AUTONOMY=true 时改用 supervisor 自主路由。"""
    builder = StateGraph(TripState)
    builder.add_node("analyst", analyst_node)
    builder.add_node("planner", planner_node)
    builder.add_node("booker", booker_node)
    builder.add_node("budgeter", budgeter_node)
    builder.add_node("validator", validator_node)
    builder.add_node("reflector", reflector_node)
    builder.add_node("memory_writer", memory_writer_node)
    if is_supervisor_enabled():
        # 阶段 2：supervisor 自主路由替代固定边；validator 仍是最高裁决与重试计数
        builder.add_node("supervisor", supervisor_node)
        builder.add_edge(START, "supervisor")
        builder.add_edge("analyst", "supervisor")
        builder.add_edge("planner", "supervisor")
        builder.add_edge("booker", "supervisor")
        builder.add_edge("budgeter", "supervisor")
        builder.add_edge("validator", "reflector")
        builder.add_edge("reflector", "supervisor")
        builder.add_conditional_edges(
            "supervisor",
            route_from_supervisor,
            {
                "analyst": "analyst",
                "planner": "planner",
                "booker": "booker",
                "budgeter": "budgeter",
                "validator": "validator",
                "finish": "memory_writer",
            },
        )
        builder.add_edge("memory_writer", END)
    else:
        builder.add_edge(START, "analyst")
        builder.add_edge("analyst", "planner")
        builder.add_edge("planner", "booker")
        builder.add_edge("booker", "budgeter")
        builder.add_edge("budgeter", "validator")
        builder.add_edge("validator", "reflector")
        builder.add_conditional_edges(
            "reflector",
            route_after_validation,
            {"planner": "planner", "end": "memory_writer"},
        )
        builder.add_edge("memory_writer", END)
    return builder.compile(checkpointer=checkpointer or get_checkpointer())


@lru_cache(maxsize=1)
def get_graph():
    """Flask 复用的单例图（绑定同一个 checkpointer 连接）。"""
    return build_graph()
