"""景点/酒店/航班查询。景点优先高德 Web 服务（地理编码+多边形搜索），再合并离线种子库，最后回退模板。
后续替换真实 API 只改本文件内部实现，保持返回结构不变。"""
import hashlib
import json
import math
import os
import random
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

import requests

from core.logging_setup import get_logger

logger = get_logger("mock_api")
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent  # 项目根目录（core/tools → core → root）

# ---- Config ----
DEFAULT_ATTRACTION_TOP_K = 8   # 默认返回候选景点数量
DEFAULT_OPTION_TOP_K = 3       # 酒店默认返回 TopN（按价格升序）
MIN_HOTEL_PRICE = 180.0        # Mock 酒店每晚最低价（元）
MAX_HOTEL_PRICE = 680.0        # Mock 酒店每晚最高价（元）
# 交通耗时：每 100km 耗时（小时）
SHIP_HOURS_PER_100KM = 24.0    # 船：每 100km 耗时 1 天（24 小时）
TRAIN_HOURS_PER_100KM = 0.6    # 火车：每 100km 耗时 0.6 小时
FLIGHT_HOURS_PER_100KM = 0.3   # 飞机：每 100km 耗时 0.3 小时
SHIP_PRICE_PER_KM = 1.0        # 船票：暂按每公里 1 元（暂无公式，暂不动）
# 铁路票价（来源 data/铁路与民航票价计算公式及基座价格.md）：票价 = 基准票价率 × 里程 ×（1 ± 浮动比例）
TRAIN_BASE_RATES = {"G": 0.47, "D": 0.34, "C": 0.40}  # G/D/C 基准票价率（元/人·公里，区间取中值）
TRAIN_PRICE_FLOAT_RATIO = 0.0  # 票价浮动比例（0 = 按基准价，可调）
# 民航票价（来源同上）：普通航线基准票价 = LOG(150, 距离×0.6) × 距离 × 1.1，取整到 10 元
FLIGHT_PRICE_FACTOR = 1.1      # 普通航线系数（高原/高高原 1.3 暂不用）
FLIGHT_MIN_FARE_UNIT = 10      # 最小计价单位（元），不足 10 元四舍五入
FLIGHT_FUEL_SURCHARGE_SHORT = 50.0   # 燃油附加费：≤800km 每航段（元）
FLIGHT_FUEL_SURCHARGE_LONG = 100.0   # 燃油附加费：>800km 每航段（元）
FLIGHT_FUEL_SHORT_KM = 800.0   # 燃油附加费分界距离（km）
TRANSPORT_TOP_K_PER_MODE = 3   # 每种交通方式返回 TopN
FALLBACK_DISTANCE_KM = 500.0   # 出发地/目的地地理编码失败时的兜底距离（km）
# 目的地未指定时的随机推荐：以出发地为中心，挑选直线距离约 300km 上下的城市
SUGGEST_DESTINATION_RADIUS_KM = 300.0     # 目标半径（km）
SUGGEST_DESTINATION_TOLERANCE_KM = 80.0   # 半径容差（300±80km）
SUGGEST_DESTINATION_MIN_SEED_COUNT = 3    # 城市在种子库至少有多少条景点才可作为候选
FALLBACK_SUGGEST_DESTINATION = "北京"     # 无法地理编码时最终兜底目的地
TRANSPORT_MODE_SPECS = (
    ("train", "火车", TRAIN_HOURS_PER_100KM, ("07:30", "09:15", "13:45"), "二等座"),
    ("flight", "飞机", FLIGHT_HOURS_PER_100KM, ("08:20", "12:10", "18:05"), "经济舱"),
    ("ship", "船", SHIP_HOURS_PER_100KM, ("09:00", "15:00", "21:00"), "三等舱"),
)
SEED_FILE = PROJECT_ROOT / "data" / "attractions_seed.json"  # 离线景点种子库
PRIMARY_SEED_SOURCE = "overture_places"   # 第一数据源标记（其余非 OSM 记录也归入第一数据源）
SECONDARY_SEED_SOURCE = "osm"             # 第二数据源标记：第一数据源搜不到时回退使用
SEED_PREF_MATCH_SCORE = 2.0    # 偏好命中的排序加分
SEED_CONFIDENCE_WEIGHT = 0.8   # 置信度在排序分中的权重
AMAP_BASE_URL = "https://restapi.amap.com/v3"  # 高德 Web 服务地址
AMAP_TIMEOUT_SECONDS = 8.0     # 单次高德请求超时（秒）
AMAP_POI_TYPES = "110000"      # 高德 POI 类型：风景名胜（含公园/纪念馆/寺庙等）
AMAP_POI_OFFSET = 25           # 高德多边形搜索每页条数（接口上限 25）
AMAP_MAX_PAGES = 4             # 高德多边形搜索最多翻页数（叠加种子库后取前 100 条足够）
AMAP_POLYGON_HALF_DEG = 0.12   # 以城市中心为原点的矩形半边长（度，约 12km）
AMAP_CACHE_TTL_SECONDS = 6 * 3600  # 高德结果内存缓存有效期（秒）
AMAP_NOISE_NAME_KEYWORDS = ("酒店", "宾馆", "公寓", "旅馆", "招待所", "民宿", "hostel", "apartment")
AMAP_LIVE_BONUS = 0.4          # 高德实时数据排序基础加分（与高置信种子库景点形成混合排序）
AMAP_RATING_WEIGHT = 0.03      # 高德评分转排序分系数（rating 4.7 → 约 0.14）
AMAP_DEFAULT_TICKET = {"人文": 0.0, "艺术": 0.0, "自然": 30.0, "亲子": 80.0, "城市地标": 0.0}  # 高德无票价时的估算
AMAP_DEFAULT_DURATION = {"人文": 2.0, "艺术": 2.0, "自然": 2.5, "亲子": 3.0, "城市地标": 1.0}
AMAP_DEFAULT_HOURS = {"人文": ("08:30", "17:30", []), "艺术": ("09:00", "17:00", [0]),
                      "自然": ("08:00", "17:30", []), "亲子": ("09:00", "18:00", []),
                      "城市地标": ("00:00", "23:59", [])}
AMAP_CATEGORY_RULES = (
    ("亲子", ("动物园", "水族馆", "海底", "游乐园", "乐园", "儿童", "主题公园", "亲子", "海洋馆", "马戏")),
    ("艺术", ("博物馆", "美术馆", "艺术馆", "科技馆", "展览馆", "大剧院", "剧院", "音乐厅", "天文馆")),
    ("人文", ("寺", "庙", "观", "教堂", "清真", "纪念馆", "故居", "遗址", "陵", "祠", "书院", "殿", "堂", "文化", "历史", "宫")),
    ("自然", ("公园", "湿地", "森林", "山", "湖", "瀑", "海滩", "海岛", "沙滩", "自然", "溶洞", "峡谷", "草原")),
    ("城市地标", ("广场", "步行街", "老街", "古街", "商业街", "街区", "码头", "桥", "塔", "灯光", "地标", "阳台")),
    ("自然", ("风景区", "风景名胜", "景区", "旅游景点")),
)
AMAP_WEEKDAY_MAP = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
AMAP_TIME_PATTERN = re.compile(r"(\d{1,2}):(\d{2})")
AMAP_CLOSED_PATTERN = re.compile(r"周([一二三四五六日天])\s*(?:全天)?\s*(?:闭馆|关闭|不营业|休息)")
AMAP_EXCLUDED_PRIMARY_TYPES = ("餐饮服务", "购物服务")  # 主类型为餐饮/购物的 POI 剔除

# ---- 数据区（非 Config）：数据模板字段结构为冻结契约 ----
# 景点模板：(名称模板, 类别, 基础票价, 开馆时间, 闭馆时间, 建议时长h, 闭馆星期几[0=周一])
_ATTRACTION_TEMPLATES = [
    ("{d}博物馆", "人文", 0.0, "09:00", "17:00", 2.5, [0]),
    ("{d}古城老街", "人文", 0.0, "08:00", "22:00", 2.0, []),
    ("{d}中心公园", "自然", 0.0, "06:00", "21:00", 1.5, []),
    ("{d}山水景区", "自然", 80.0, "08:00", "17:30", 3.5, []),
    ("{d}美食街", "美食", 0.0, "10:00", "23:00", 1.5, []),
    ("{d}艺术馆", "艺术", 40.0, "09:30", "17:00", 2.0, [0]),
    ("{d}主题乐园", "亲子", 220.0, "09:00", "18:00", 5.0, []),
    ("{d}观景塔", "城市地标", 60.0, "09:00", "21:00", 1.5, []),
    ("{d}湖滨景区", "自然", 30.0, "07:00", "18:30", 2.5, []),
    ("{d}科技馆", "亲子", 30.0, "09:00", "16:30", 2.5, [0]),
    ("{d}古镇", "人文", 50.0, "08:30", "17:30", 3.0, []),
    ("{d}滨江步道", "城市地标", 0.0, "00:00", "23:59", 1.0, []),
]

_HOTEL_TEMPLATES = [
    "{d}中心大酒店", "{d}轻居酒店", "全季酒店({d}店)", "{d}国际青年旅舍",
    "{d}国际饭店", "{d}民宿小院", "{d}江景酒店", "{d}商务宾馆",
]

_AIRLINE_CODES = {
    "东方航空": "MU", "南方航空": "CZ", "国际航空": "CA",
    "海南航空": "HU", "春秋航空": "9C", "吉祥航空": "HO",
}

_UNKNOWN_DESTINATION = "未知"
_SEED_INDEX: dict | None = None  # 种子库惰性加载缓存：{by_destination, by_name}
_AMAP_GEO_CACHE: dict[str, tuple[float, dict | None]] = {}  # 城市地理编码缓存
_AMAP_POI_CACHE: dict[str, tuple[float, list[dict]]] = {}   # 城市高德景点缓存（已转候选结构）
_AMAP_WEATHER_CACHE: dict[str, tuple[float, list[dict]]] = {}  # 城市天气预报缓存
_CITY_CENTROIDS: dict[str, tuple[float, float]] | None = None  # 种子库城市中心坐标缓存


def _normalize_destination(destination: str) -> str:
    """目的地规范化：去空白与末尾“市”，兼容“杭州市”/“杭州”。"""
    dest = " ".join(str(destination or "").split())
    if dest.endswith("市") and len(dest) > 2:
        dest = dest[:-1]
    return dest


# ---- 高德 Web 服务（地理编码 / 多边形搜索 / 天气预报）----
_ENV_FILE = PROJECT_ROOT / ".env"  # 兜底加载 .env（tools 被独立导入时）
_ENV_LOADED = False


def _ensure_env_loaded() -> None:
    """兜底读取 .env（setdefault 不覆盖已有环境变量），保证高德 key 可用。"""
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    if _ENV_FILE.exists():
        for line in _ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    _ENV_LOADED = True


def _amap_key() -> str:
    """读取高德 key（惰性读取，保证 .env 已加载）。"""
    _ensure_env_loaded()
    return os.getenv("AMAP_KEY", "").strip()


def _amap_get(path: str, params: dict) -> dict | None:
    key = _amap_key()
    if not key:
        return None
    try:
        resp = requests.get(f"{AMAP_BASE_URL}/{path}", params={**params, "key": key},
                            timeout=AMAP_TIMEOUT_SECONDS)
        resp.raise_for_status()
        data = resp.json()
        if str(data.get("status")) != "1":
            logger.warning("amap_fail | path=%s info=%s infocode=%s",
                           path, data.get("info"), data.get("infocode"))
            return None
        return data
    except Exception as exc:
        logger.warning("amap_error | path=%s error=%s", path, exc)
        return None


def _amap_geocode(destination: str) -> dict | None:
    """地理编码：城市名 → 中心坐标/城市名/adcode（带缓存）。"""
    dest = _normalize_destination(destination)
    cached = _AMAP_GEO_CACHE.get(dest)
    if cached and time.time() - cached[0] < AMAP_CACHE_TTL_SECONDS:
        return cached[1]
    data = _amap_get("geocode/geo", {"address": dest})
    geo = None
    if data and data.get("geocodes"):
        g = data["geocodes"][0]
        try:
            lng, lat = [float(x) for x in str(g.get("location", "")).split(",")]
            geo = {"lng": lng, "lat": lat, "adcode": g.get("adcode"), "city": g.get("city") or dest}
        except (ValueError, TypeError):
            geo = None
    _AMAP_GEO_CACHE[dest] = (time.time(), geo)
    return geo


def _classify_amap_category(type_text: str, name: str) -> str:
    """按高德 type 文本与名称关键词归类到项目 5 大类别。"""
    text = f"{type_text} {name}"
    for category, keywords in AMAP_CATEGORY_RULES:
        if any(k in text for k in keywords):
            return category
    return "人文"


def _parse_amap_hours(biz_ext: dict, category: str) -> tuple[str, str, list[int]]:
    """解析高德营业时间文本（open_time 优先，其次 opentime2）；失败用类别默认值。"""
    default_open, default_close, default_closed = AMAP_DEFAULT_HOURS[category]
    text = ""
    for field in ("open_time", "opentime2"):
        value = (biz_ext or {}).get(field)
        if isinstance(value, str) and value.strip():
            text = value.strip()
            break
    if not text:
        return default_open, default_close, list(default_closed)
    closed = sorted({AMAP_WEEKDAY_MAP[ch] for ch in AMAP_CLOSED_PATTERN.findall(text)})
    if "24小时" in text:
        return "00:00", "23:59", closed
    times = [f"{int(h):02d}:{m}" for h, m in AMAP_TIME_PATTERN.findall(text)]
    if len(times) >= 2:
        return min(times), max(times), closed
    return default_open, default_close, closed


def _amap_poi_to_attraction(poi: dict, destination: str) -> dict | None:
    """高德 POI → 候选景点结构；不符合景点口径的返回 None。"""
    name = " ".join(str(poi.get("name") or "").split())
    if not name:
        return None
    lowered = name.lower()
    if any(k in lowered for k in AMAP_NOISE_NAME_KEYWORDS):
        return None
    type_text = str(poi.get("type") or "")
    typecode_text = str(poi.get("typecode") or "")
    if "110" not in typecode_text.replace("|", " "):
        return None
    primary_type = type_text.split("|")[0].split(";")[0]
    if primary_type in AMAP_EXCLUDED_PRIMARY_TYPES:
        return None
    category = _classify_amap_category(type_text, name)
    biz = poi.get("biz_ext") or {}
    open_time, close_time, closed_weekdays = _parse_amap_hours(biz, category)

    cost = biz.get("cost")
    ticket = AMAP_DEFAULT_TICKET.get(category, 0.0)
    try:
        if cost not in ([], None, "", "[]"):
            ticket = float(cost)
    except (TypeError, ValueError):
        pass
    rating = None
    try:
        if biz.get("rating") not in ([], None, ""):
            rating = float(biz.get("rating"))
    except (TypeError, ValueError):
        rating = None
    try:
        lng, lat = [float(x) for x in str(poi.get("location", "")).split(",")]
    except (ValueError, TypeError):
        return None
    city = _normalize_destination(poi.get("cityname") or destination) or _normalize_destination(destination)
    return {
        "id": f"amap:{poi.get('id') or hashlib.md5((city + name).encode('utf-8')).hexdigest()[:10]}",
        "name": name,
        "destination": city,
        "category": category,
        "tags": [category],
        "taxonomy": poi.get("typecode"),
        "ticket_price": float(ticket),
        "open_time": open_time,
        "close_time": close_time,
        "closed_weekdays": closed_weekdays,
        "recommended_duration_hours": AMAP_DEFAULT_DURATION.get(category, 2.0),
        "lat": round(lat, 6),
        "lng": round(lng, 6),
        "rating": rating,
        "address": poi.get("address") if isinstance(poi.get("address"), str) else "",
        "confidence": round(rating / 5.0, 3) if rating else 0.6,
        "source": "amap",
    }


def _fetch_amap_attractions(destination: str) -> list[dict]:
    """高德 地理编码 + 多边形搜索 拉取城市景点（内存缓存）；失败返回空列表。"""
    dest = _normalize_destination(destination)
    cached = _AMAP_POI_CACHE.get(dest)
    if cached and time.time() - cached[0] < AMAP_CACHE_TTL_SECONDS:
        return cached[1]
    geo = _amap_geocode(dest)
    if not geo:
        _AMAP_POI_CACHE[dest] = (time.time(), [])
        return []
    d = AMAP_POLYGON_HALF_DEG
    polygon = f"{geo['lng'] - d},{geo['lat'] + d}|{geo['lng'] + d},{geo['lat'] - d}"
    records: list[dict] = []
    seen_ids: set[str] = set()
    pages_ok = 0
    for page in range(1, AMAP_MAX_PAGES + 1):
        data = _amap_get("place/polygon", {
            "polygon": polygon, "types": AMAP_POI_TYPES, "offset": AMAP_POI_OFFSET,
            "page": page, "extensions": "all",
        })
        if not data:
            break
        pois = data.get("pois") or []
        if not pois:
            break
        pages_ok += 1
        for poi in pois:
            rec = _amap_poi_to_attraction(poi, dest)
            if rec and rec["id"] not in seen_ids:
                seen_ids.add(rec["id"])
                records.append(rec)
    logger.info("amap_pois | destination=%s pages=%d fetched=%d", dest, pages_ok, len(records))
    _AMAP_POI_CACHE[dest] = (time.time(), records)
    return records


def _cached_amap_attractions(destination: str) -> list[dict]:
    """只读缓存中的高德景点（不触发网络请求），供开放时间查询复用。"""
    cached = _AMAP_POI_CACHE.get(_normalize_destination(destination))
    if cached and time.time() - cached[0] < AMAP_CACHE_TTL_SECONDS:
        return cached[1]
    return []


def get_weather(destination: str) -> list[dict]:
    """高德天气预报：返回未来数日预报列表（无 key/失败返回空列表），带内存缓存。"""
    dest = _normalize_destination(destination)
    cached = _AMAP_WEATHER_CACHE.get(dest)
    if cached and time.time() - cached[0] < AMAP_CACHE_TTL_SECONDS:
        return cached[1]
    weather: list[dict] = []
    geo = _amap_geocode(dest)
    if geo and geo.get("adcode"):
        data = _amap_get("weather/weatherInfo", {"city": geo["adcode"], "extensions": "all"})
        if data and data.get("forecasts"):
            casts = (data["forecasts"][0] or {}).get("casts") or []
            for c in casts:
                weather.append({
                    "date": c.get("date"),
                    "day_weather": c.get("dayweather"),
                    "night_weather": c.get("nightweather"),
                    "day_temp": c.get("daytemp"),
                    "night_temp": c.get("nighttemp"),
                    "day_wind": c.get("daywind"),
                    "day_power": c.get("daypower"),
                })
    _AMAP_WEATHER_CACHE[dest] = (time.time(), weather)
    logger.info("amap_weather | destination=%s days=%d", dest, len(weather))
    return weather


def _load_seed() -> dict:
    """惰性加载离线景点种子库并建立 第一/第二数据源 城市索引与名称索引。"""
    global _SEED_INDEX
    if _SEED_INDEX is None:
        index = {"primary": {}, "secondary": {}, "by_name": {}}
        if SEED_FILE.exists():
            data = json.loads(SEED_FILE.read_text(encoding="utf-8"))
            for rec in data.get("attractions", []):
                dest = _normalize_destination(rec.get("destination", ""))
                rec["_dest_key"] = dest
                bucket = "secondary" if rec.get("source") == SECONDARY_SEED_SOURCE else "primary"
                index[bucket].setdefault(dest, []).append(rec)
                name = rec.get("name", "")
                old = index["by_name"].get(name)
                if old is None or (old.get("source") == SECONDARY_SEED_SOURCE and bucket == "primary"):
                    index["by_name"][name] = rec
        _SEED_INDEX = index
    return _SEED_INDEX


def _seed_destination_records(dest_key: str) -> tuple[list[dict], str]:
    """按数据源优先级取目的地种子记录：第一数据源有则用，搜不到再回退第二数据源（OSM）。"""
    seed = _load_seed()
    primary = seed["primary"].get(dest_key) or []
    if primary:
        return primary, "primary"
    secondary = seed["secondary"].get(dest_key) or []
    if secondary:
        return secondary, "secondary"
    return [], "none"


def _seed_candidate(rec: dict, preferences: list[str]) -> dict:
    """把种子/高德记录转成与模板景点一致的返回结构（含 lat/lng/confidence/source 等扩展字段）。"""
    category = rec.get("category", "人文")
    hit = any(p and (p in category or category in p) for p in preferences)
    confidence = rec.get("confidence") or 0.0
    return {
        "id": rec["id"],
        "name": rec["name"],
        "destination": rec["destination"],
        "category": category,
        "tags": rec.get("tags") or [category],
        "taxonomy": rec.get("taxonomy"),
        "ticket_price": float(rec.get("ticket_price", 0.0)),
        "open_time": rec.get("open_time", "09:00"),
        "close_time": rec.get("close_time", "17:30"),
        "closed_weekdays": list(rec.get("closed_weekdays") or []),
        "recommended_duration_hours": float(rec.get("recommended_duration_hours", 2.0)),
        "lat": rec.get("lat"),
        "lng": rec.get("lng"),
        "confidence": confidence,
        "source": rec.get("source", "seed"),
        "rating": rec.get("rating"),
        "address": rec.get("address", ""),
        "match_score": (SEED_PREF_MATCH_SCORE if hit else 0.0) + SEED_CONFIDENCE_WEIGHT * confidence,
    }


def _merge_ranked(seed_items: list[dict], amap_items: list[dict], top_k: int) -> list[dict]:
    """种子库与高德各自排序后交替取数（同景点去重，高德同名覆盖种子库），保证候选混合两类来源。"""
    seed_items.sort(key=lambda x: (x["match_score"], x.get("confidence") or 0.0), reverse=True)
    amap_items.sort(key=lambda x: (x["match_score"], x.get("rating") or 0.0), reverse=True)
    # 同名去重：高德记录优先
    amap_names = {item["name"].lower() for item in amap_items}
    seed_items = [item for item in seed_items if item["name"].lower() not in amap_names]
    merged = []
    seen: set[str] = set()
    si = ai = 0
    while len(merged) < top_k and (si < len(seed_items) or ai < len(amap_items)):
        if si < len(seed_items):
            item = seed_items[si]
            si += 1
            if item["name"].lower() not in seen:
                seen.add(item["name"].lower())
                merged.append(item)
        if len(merged) < top_k and ai < len(amap_items):
            item = amap_items[ai]
            ai += 1
            if item["name"].lower() not in seen:
                seen.add(item["name"].lower())
                merged.append(item)
    return merged[:top_k]


def _candidate_from_record(rec: dict, preferences: list[str]) -> dict:
    """高德候选：在通用结构上补齐偏好命中标识（排序分由调用方按实时权重计算）。"""
    item = _seed_candidate(rec, preferences)
    item["match_score"] = SEED_PREF_MATCH_SCORE if item["match_score"] > 0 else 0.0
    return item


def _rng(*parts) -> random.Random:
    digest = hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()
    return random.Random(int(digest[:16], 16))


def _attr_id(destination: str, name: str) -> str:
    return "A" + hashlib.md5(f"{destination}:{name}".encode("utf-8")).hexdigest()[:6].upper()


def _build_attraction(destination: str, tpl) -> dict:
    name_tpl, category, base_price, open_t, close_t, duration, closed = tpl
    rng = _rng(destination, name_tpl)
    name = name_tpl.format(d=destination)
    price = round(base_price * rng.uniform(0.9, 1.1), 0)
    return {
        "id": _attr_id(destination, name),
        "name": name,
        "destination": destination,
        "category": category,
        "tags": [category],
        "ticket_price": price,
        "open_time": open_t,
        "close_time": close_t,
        "closed_weekdays": list(closed),
        "recommended_duration_hours": duration,
        "lat": None,
        "lng": None,
        "source": "template",
    }


def _seed_pool(destination: str, bucket: str = "primary") -> list[dict]:
    """指定数据源桶（primary/secondary）下目的地全部候选（不截断），供用户指定景点匹配使用。"""
    seed = _load_seed()
    return [_seed_candidate(rec, []) for rec in seed[bucket].get(_normalize_destination(destination), [])]


def _match_attraction_in_pool(pool: list[dict], query: str) -> dict | None:
    """在候选池中按用户口语名称匹配：精确匹配优先，其次双向包含匹配（取名称最短的）。"""
    q_lower = query.lower()
    for item in pool:
        if item["name"].lower() == q_lower:
            return item
    contained = []
    for item in pool:
        name_lower = item["name"].lower()
        if q_lower in name_lower:
            contained.append((len(name_lower), item))
        elif len(name_lower) >= 2 and name_lower in q_lower:
            contained.append((len(name_lower), item))
    if not contained:
        return None
    contained.sort(key=lambda pair: (pair[0], -(pair[1].get("confidence") or 0.0)))
    return contained[0][1]


def find_attraction_by_name(destination: str, name: str) -> dict | None:
    """按名称查找真实景点：第一数据源种子库 → 第二数据源种子库 → 高德缓存/拉取结果。"""
    query = " ".join(str(name or "").split())
    if not query:
        return None
    for bucket in ("primary", "secondary"):
        hit = _match_attraction_in_pool(_seed_pool(destination, bucket), query)
        if hit is not None:
            return hit
    amap_pool = [_seed_candidate(rec, []) for rec in _fetch_amap_attractions(destination)]
    hit = _match_attraction_in_pool(amap_pool, query)
    if hit is None:
        logger.info("tool_degrade | tool=find_attraction_by_name | reason=not_found | destination=%s name=%s",
                    destination, query)
    return hit


def find_attractions(destination: str, names: list[str]) -> tuple[list[str], list[str]]:
    """批量解析用户指定景点名称：返回 (命中的规范名称列表, 未找到的原名称列表)。"""
    resolved: list[str] = []
    missing: list[str] = []
    for raw in names or []:
        name = " ".join(str(raw or "").split())
        if not name:
            continue
        hit = find_attraction_by_name(destination, name)
        if hit is not None:
            if hit["name"] not in resolved:
                resolved.append(hit["name"])
        elif name not in missing:
            missing.append(name)
    return resolved, missing


def get_attractions_by_names(destination: str, names: list[str]) -> list[dict]:
    """返回指定规范名称对应的景点候选结构（供 planner 强制纳入候选池）。"""
    items: list[dict] = []
    for name in names or []:
        hit = find_attraction_by_name(destination, name)
        if hit is not None:
            hit = dict(hit)
            hit["match_score"] = SEED_PREF_MATCH_SCORE
            items.append(hit)
    return items


def search_attractions(destination: str, preferences: list[str] | None = None,
                       top_k: int = DEFAULT_ATTRACTION_TOP_K) -> list[dict]:
    """按目的地 + 偏好返回候选景点：第一数据源种子库（搜不到回退第二数据源 OSM）与高德实时 POI 合并去重，均无命中回退模板。"""
    prefs = preferences or []
    dest_key = _normalize_destination(destination)

    records, bucket = _seed_destination_records(dest_key)
    if bucket == "secondary":
        logger.info("seed_source_fallback | destination=%s primary_empty -> secondary(osm) count=%d",
                    dest_key, len(records))
    seed_items = [_seed_candidate(rec, prefs) for rec in records]
    amap_items = []
    for rec in _fetch_amap_attractions(destination):
        item = _candidate_from_record(rec, prefs)
        rating_bonus = (item["rating"] or 0.0) * AMAP_RATING_WEIGHT if item.get("rating") else 0.0
        item["match_score"] = (SEED_PREF_MATCH_SCORE if item["match_score"] else 0.0) \
            + AMAP_LIVE_BONUS + rating_bonus
        amap_items.append(item)
    if not amap_items and seed_items:
        logger.info("tool_degrade | tool=search_attractions | reason=amap_empty | fallback=seed_store | destination=%s",
                    dest_key)
    elif not seed_items and amap_items:
        logger.info("tool_degrade | tool=search_attractions | reason=seed_empty | fallback=amap_live | destination=%s",
                    dest_key)
    if seed_items or amap_items:
        return _merge_ranked(seed_items, amap_items, top_k)
    logger.info("tool_degrade | tool=search_attractions | reason=no_results | fallback=template | destination=%s",
                dest_key)

    items = []
    for tpl in _ATTRACTION_TEMPLATES:
        item = _build_attraction(destination, tpl)
        hit = any(p and (p in item["category"] or item["category"] in p) for p in prefs)
        item["match_score"] = (2 if hit else 0) + _rng(destination, item["name"], "rank").random()
        items.append(item)
    items.sort(key=lambda x: x["match_score"], reverse=True)
    return items[:top_k]


def _infer_spec(name: str, destination: str | None = None) -> dict | None:
    for tpl in _ATTRACTION_TEMPLATES:
        prefix, suffix = tpl[0].split("{d}")
        if name.startswith(prefix) and name.endswith(suffix) and len(name) >= len(prefix) + len(suffix) + 1:
            dest = destination or (name[len(prefix): len(name) - len(suffix)] or _UNKNOWN_DESTINATION)
            return _build_attraction(dest, tpl)
    return None


def _seed_hours(attraction_name: str, destination: str | None) -> dict | None:
    """查种子库开放时间：按第一数据源 → 第二数据源（同城）查找，缺失城市时按名称全局查找。"""
    seed = _load_seed()
    if destination:
        dest_key = _normalize_destination(destination)
        for bucket in ("primary", "secondary"):
            for rec in seed[bucket].get(dest_key, []):
                if rec.get("name") == attraction_name:
                    return rec
    return seed["by_name"].get(attraction_name)


def get_opening_hours(attraction_name: str, destination: str | None = None) -> dict:
    """查询景点开放时间：先查高德缓存，再查种子库，再回退模板；未知景点返回 is_known=False。closed_weekdays 中 0=周一。"""
    if destination:
        for rec in _cached_amap_attractions(destination):
            if rec.get("name") == attraction_name:
                return {
                    "name": rec["name"],
                    "is_known": True,
                    "open_time": rec.get("open_time", "09:00"),
                    "close_time": rec.get("close_time", "17:30"),
                    "closed_weekdays": list(rec.get("closed_weekdays") or []),
                    "ticket_price": float(rec.get("ticket_price", 0.0)),
                    "source": rec.get("source", "amap"),
                }
    rec = _seed_hours(attraction_name, destination)
    if rec is not None:
        return {
            "name": rec["name"],
            "is_known": True,
            "open_time": rec.get("open_time", "09:00"),
            "close_time": rec.get("close_time", "17:30"),
            "closed_weekdays": list(rec.get("closed_weekdays") or []),
            "ticket_price": float(rec.get("ticket_price", 0.0)),
            "source": rec.get("source", "seed"),
        }
    spec = _infer_spec(attraction_name, destination)
    if spec is None:
        return {
            "name": attraction_name,
            "is_known": False,
            "open_time": None,
            "close_time": None,
            "closed_weekdays": [],
        }
    return {
        "name": spec["name"],
        "is_known": True,
        "open_time": spec["open_time"],
        "close_time": spec["close_time"],
        "closed_weekdays": spec["closed_weekdays"],
        "ticket_price": spec["ticket_price"],
    }


def mock_search_hotels(destination: str, nights: int, guests: int = 2,
                       top_k: int = DEFAULT_OPTION_TOP_K) -> list[dict]:
    """返回按总价升序的 Top-K 酒店选项。"""
    options = []
    for tpl in _HOTEL_TEMPLATES:
        name = tpl.format(d=destination)
        rng = _rng(destination, name, "hotel")
        price_per_night = float(round(rng.uniform(MIN_HOTEL_PRICE, MAX_HOTEL_PRICE) / 10) * 10)
        options.append({
            "name": name,
            "destination": destination,
            "room_type": rng.choice(["标准双床房", "大床房", "家庭房", "经济单人间"]),
            "price_per_night": price_per_night,
            "nights": nights,
            "total_price": float(price_per_night * max(nights, 0)),
            "rating": round(rng.uniform(3.8, 4.9), 1),
            "distance_km": round(rng.uniform(0.3, 5.0), 1),
            "guests": guests,
        })
    options.sort(key=lambda x: x["total_price"])
    return options[:top_k]


def _city_centroids() -> dict[str, tuple[float, float]]:
    """从种子库（两数据源合并）聚合每个目的地的平均经纬度（至少有 N 条景点记录），供 300km 随机推荐使用。"""
    global _CITY_CENTROIDS
    if _CITY_CENTROIDS is None:
        coords_by_dest: dict[str, list[tuple[float, float]]] = {}
        seed = _load_seed()
        for bucket in ("primary", "secondary"):
            for dest, recs in seed[bucket].items():
                coords_by_dest.setdefault(dest, []).extend(
                    (r.get("lat"), r.get("lng")) for r in recs
                    if r.get("lat") is not None and r.get("lng") is not None
                )
        _CITY_CENTROIDS = {
            dest: (sum(c[0] for c in coords) / len(coords), sum(c[1] for c in coords) / len(coords))
            for dest, coords in coords_by_dest.items()
            if len(coords) >= SUGGEST_DESTINATION_MIN_SEED_COUNT
        }
    return _CITY_CENTROIDS


def suggest_destination(origin: str) -> str:
    """以出发地为中心随机抽取直线距离约 300km 上下的目的地城市（优先中文城市名）。"""
    geo = _amap_geocode(origin)
    centroids = _city_centroids()
    origin_key = _normalize_destination(origin)
    pool = {d: c for d, c in centroids.items() if d != origin_key}
    cjk_pool = {d: c for d, c in pool.items() if any("\u4e00" <= ch <= "\u9fff" for ch in d)}
    if geo:
        for candidate_pool in (cjk_pool, pool):
            for tolerance in (SUGGEST_DESTINATION_TOLERANCE_KM, SUGGEST_DESTINATION_TOLERANCE_KM * 2, 600.0):
                hits = []
                for dest, (lat, lng) in candidate_pool.items():
                    dist = _haversine_km(geo["lat"], geo["lng"], lat, lng)
                    if abs(dist - SUGGEST_DESTINATION_RADIUS_KM) <= tolerance:
                        hits.append(dest)
                if hits:
                    chosen = random.choice(sorted(hits))
                    logger.info("suggest_destination | origin=%s -> %s (pool=%d tolerance=%.0fkm)",
                                origin, chosen, len(hits), tolerance)
                    return chosen
    fallback_pool = cjk_pool or pool
    if fallback_pool:
        chosen = random.choice(sorted(fallback_pool))
        logger.warning("suggest_destination | origin=%s geocode_failed/tolerance_exhausted -> random %s",
                       origin, chosen)
        return chosen
    logger.warning("suggest_destination | origin=%s no_seed_cities -> fallback %s",
                   origin, FALLBACK_SUGGEST_DESTINATION)
    return FALLBACK_SUGGEST_DESTINATION


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """两经纬度点之间的球面直线距离（km）。"""
    radius = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))


def calculate_distance(origin: str, destination: str) -> dict:
    """两城市直线距离与火车/飞机/船预计耗时（高德地理编码 + haversine）。"""
    origin_name = _normalize_destination(origin)
    destination_name = _normalize_destination(destination)
    o_geo = _amap_geocode(origin_name) if origin_name else None
    d_geo = _amap_geocode(destination_name) if destination_name else None
    if not o_geo or not d_geo:
        return {"origin": origin_name, "destination": destination_name,
                "error": "地理编码失败，无法计算距离"}
    distance_km = round(_haversine_km(o_geo["lat"], o_geo["lng"], d_geo["lat"], d_geo["lng"]), 1)
    return {
        "origin": origin_name,
        "destination": destination_name,
        "distance_km": distance_km,
        "train_hours": round(distance_km / 100.0 * TRAIN_HOURS_PER_100KM, 2),
        "flight_hours": round(distance_km / 100.0 * FLIGHT_HOURS_PER_100KM, 2),
        "ship_hours": round(distance_km / 100.0 * SHIP_HOURS_PER_100KM, 2),
    }


def _format_duration(hours: float) -> str:
    """小时数转中文时长文本（如 2.4小时 / 1天5小时 / 45分钟）。"""
    if hours >= 24:
        days = int(hours // 24)
        rest = int(round(hours % 24))
        return f"{days}天{rest}小时" if rest else f"{days}天"
    if hours >= 1:
        return f"{hours:.1f}小时"
    return f"{int(round(hours * 60))}分钟"


def _clock_after(dep_time: str, hours: float) -> str:
    """出发时刻 + 耗时 → 到达时刻 HH:MM（跨天取模）。"""
    start = datetime.strptime(dep_time, "%H:%M")
    return (start + timedelta(hours=hours)).strftime("%H:%M")


def _shift_clock(dep_time: str, delta_minutes: int) -> str:
    start = datetime.strptime(dep_time, "%H:%M")
    minutes = (start.hour * 60 + start.minute + delta_minutes) % (24 * 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _transport_code(mode: str, rng: random.Random, origin: str, destination: str, index: int) -> tuple[str, str]:
    """生成交通班次号与运营方（mock 确定性）。"""
    if mode == "train":
        prefix = rng.choice(["G", "G", "D", "C"])
        return f"{prefix}{rng.randint(100, 9999)}", "铁路客运"
    if mode == "flight":
        airline = rng.choice(list(_AIRLINE_CODES.keys()))
        return f"{_AIRLINE_CODES[airline]}{rng.randint(1000, 9999)}", airline
    return f"{origin}—{destination} 客轮{index + 1}号", "轮渡客运"


def _train_price_per_person(code: str, distance_km: float) -> float:
    """铁路票价 = 基准票价率 × 里程 ×（1 ± 浮动比例），按车次前缀取 G/D/C 基准率。"""
    prefix = code[:1] if code[:1] in TRAIN_BASE_RATES else "G"
    rate = TRAIN_BASE_RATES[prefix]
    return round(rate * distance_km * (1 + TRAIN_PRICE_FLOAT_RATIO), 2)


def _flight_price_per_person(distance_km: float) -> float:
    """民航普通航线票价 = LOG(150, 距离×0.6) × 距离 × 1.1，取整到 10 元 + 燃油附加费。"""
    x = max(distance_km * 0.6, 1.0)
    base = math.log(x, 150) * distance_km * FLIGHT_PRICE_FACTOR
    rounded = round(base / FLIGHT_MIN_FARE_UNIT) * FLIGHT_MIN_FARE_UNIT
    fuel = FLIGHT_FUEL_SURCHARGE_SHORT if distance_km <= FLIGHT_FUEL_SHORT_KM else FLIGHT_FUEL_SURCHARGE_LONG
    return float(rounded + fuel)


def mock_search_transport(origin: str, destination: str, date: str | None = None,
                          passengers: int = 1,
                          top_k_per_mode: int = TRANSPORT_TOP_K_PER_MODE) -> list[dict]:
    """返回火车/飞机/船三种可切换交通方案（各 TopN）。
    距离 = 两城高德地理坐标直线距离(km)；票价：火车按铁路公式、飞机按民航公式、船暂按 1 元/km；
    耗时按每 100km 船 24h、火车 0.6h、飞机 0.3h。
    """
    origin = str(origin or "").strip()
    destination = str(destination or "").strip()
    o_geo = _amap_geocode(origin) if origin else None
    d_geo = _amap_geocode(destination) if destination else None
    if o_geo and d_geo:
        distance_km = _haversine_km(o_geo["lat"], o_geo["lng"], d_geo["lat"], d_geo["lng"])
    else:
        distance_km = FALLBACK_DISTANCE_KM
        logger.warning("transport_geo_fallback | origin=%s destination=%s -> %.1fkm",
                       origin, destination, distance_km)
    distance_km = round(distance_km, 1)
    date_text = date or "待定日期"

    options: list[dict] = []
    for mode, label, hours_per_100km, base_deps, seat in TRANSPORT_MODE_SPECS:
        duration_hours = round(distance_km / 100.0 * hours_per_100km, 2)
        rng = _rng(origin, destination, date_text, mode)
        for idx in range(top_k_per_mode):
            dep_time = _shift_clock(base_deps[idx % len(base_deps)], rng.randint(-20, 20))
            code, operator = _transport_code(mode, rng, origin, destination, idx)
            if mode == "train":
                price = _train_price_per_person(code, distance_km)
            elif mode == "flight":
                price = _flight_price_per_person(distance_km)
            else:
                price = round(distance_km * SHIP_PRICE_PER_KM, 2)
            options.append({
                "mode": mode,
                "mode_label": label,
                "code": code,
                "operator": operator,
                "origin": origin,
                "destination": destination,
                "date": date_text,
                "dep_time": dep_time,
                "arr_time": _clock_after(dep_time, duration_hours),
                "duration_hours": duration_hours,
                "duration_text": _format_duration(duration_hours),
                "distance_km": distance_km,
                "seat": seat,
                "price_per_person": price,
                "passengers": passengers,
            })
    return options
