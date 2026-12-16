"""构建离线景点种子库 data/attractions_seed.json：第一数据源 Overture places，第二数据源 OpenStreetMap 中国 extract。

用法：python core/tools/build_attraction_seed.py [--input 路径] [--osm-input 路径] [--output 路径] [--skip-osm]
说明：
- 第一数据源：data/china_places.parquet 按 taxonomy 白名单筛选。
- 第二数据源：data/china-latest.osm.pbf 按 tourism/historic/leisure/natural/amenity 标签筛选，
  用 DataV 行政区边界（缓存 data/city_boundaries.json）把 POI 归属到地级市；与第一数据源同城同名时保留第一数据源。
- Overture / OSM 数据不含票价与营业时间，按类别给估算默认值（meta.estimated_fields 标注）。
- OSM 解析依赖 osmium（pip install osmium，见 requirements-seed.txt）。
"""
import argparse
import json
import struct
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pyarrow.compute as pc
import pyarrow.parquet as pq

# ---- Config ----
BASE_DIR = Path(__file__).resolve().parent.parent.parent    # 项目根目录（core/tools → core → root）
DEFAULT_INPUT = BASE_DIR / "data" / "china_places.parquet"  # 输入：Overture places geoparquet
DEFAULT_OUTPUT = BASE_DIR / "data" / "attractions_seed.json"  # 输出：离线景点种子库
TARGET_COUNTRIES = ("CN", "HK", "MO", "TW")                 # 允许的国家/地区代码
MIN_CONFIDENCE = 0.5                                        # 最低置信度阈值
SOURCE_NAME = "overture_places"                             # 种子来源标记
# 名称噪声关键词：Overture 把部分酒店/公寓误标为景点（如 park/historic_site），按名称剔除
NOISE_NAME_KEYWORDS = ("hotel", "hostel", "apartment", "公寓", "酒店", "宾馆", "旅馆", "招待所", "民宿",
                       "hyatt", "hilton", "sheraton", "marriott", "westin", "crowne plaza", "radisson",
                       "kempinski", "shangri-la", "ritz-carlton", "停车场", "parking")

TAXONOMY_TO_CATEGORY = {
    # 人文
    "historic_site": "人文", "monument": "人文", "memorial_site": "人文", "palace": "人文",
    "castle": "人文", "fort": "人文", "cultural_center": "人文", "lighthouse": "人文",
    "buddhist_place_of_worship": "人文", "taoist_place_of_worship": "人文",
    "christian_place_of_worship": "人文", "roman_catholic_place_of_worship": "人文",
    "muslim_place_of_worship": "人文", "hindu_place_of_worship": "人文",
    "place_of_worship": "人文", "shrine": "人文",
    # 艺术
    "museum": "艺术", "history_museum": "艺术", "art_museum": "艺术", "science_museum": "艺术",
    "civilization_museum": "艺术", "modern_art_museum": "艺术", "childrens_museum": "艺术",
    "community_museum": "艺术", "computer_museum": "艺术", "aviation_museum": "艺术",
    "design_museum": "艺术", "art_gallery": "艺术", "sculpture_statue": "艺术",
    "theatre_venue": "艺术", "opera_and_ballet": "艺术", "music_venue": "艺术",
    "planetarium": "艺术", "observatory": "艺术",
    # 自然
    "park": "自然", "national_park": "自然", "botanical_garden": "自然", "garden": "自然",
    "mountain": "自然", "lake": "自然", "river": "自然", "waterfall": "自然", "beach": "自然",
    "cave": "自然", "forest": "自然", "nature_reserve": "自然", "island": "自然",
    "hot_springs": "自然", "hiking_trail": "自然", "scenic_lookout": "自然", "viewpoint": "自然",
    # 亲子
    "zoo": "亲子", "aquarium": "亲子", "petting_zoo": "亲子", "amusement_park": "亲子",
    "water_park": "亲子", "fairgrounds": "亲子", "playground": "亲子", "ski_resort_area": "亲子",
    # 城市地标
    "bridge": "城市地标", "pier": "城市地标",
}

# 类别默认字段（估算值）：票价元、开放时间、建议时长h、闭馆星期(0=周一)
CATEGORY_DEFAULTS = {
    "人文": {"ticket_price": 0.0, "open_time": "08:30", "close_time": "17:30",
             "duration_hours": 2.0, "closed_weekdays": []},
    "艺术": {"ticket_price": 0.0, "open_time": "09:00", "close_time": "17:00",
             "duration_hours": 2.0, "closed_weekdays": [0]},
    "自然": {"ticket_price": 30.0, "open_time": "08:00", "close_time": "17:30",
             "duration_hours": 2.5, "closed_weekdays": []},
    "亲子": {"ticket_price": 80.0, "open_time": "09:00", "close_time": "18:00",
             "duration_hours": 3.0, "closed_weekdays": []},
    "城市地标": {"ticket_price": 0.0, "open_time": "00:00", "close_time": "23:59",
                 "duration_hours": 1.0, "closed_weekdays": []},
}
# 个别 taxonomy 覆盖默认值
TAXONOMY_OVERRIDES = {
    "museum": {"closed_weekdays": [0]},
    "amusement_park": {"ticket_price": 150.0, "duration_hours": 4.0},
    "zoo": {"ticket_price": 30.0, "duration_hours": 3.0},
    "aquarium": {"ticket_price": 80.0, "duration_hours": 2.5},
    "water_park": {"ticket_price": 60.0, "duration_hours": 3.5},
    "mountain": {"ticket_price": 60.0, "duration_hours": 3.5},
    "cave": {"ticket_price": 40.0, "duration_hours": 1.5},
    "hot_springs": {"ticket_price": 80.0, "duration_hours": 2.0},
    "botanical_garden": {"ticket_price": 20.0},
    "national_park": {"ticket_price": 50.0, "duration_hours": 3.5},
}

# 大陆常见英文 locality → 中文城市名
CN_CITY_MAP = {
    "Shanghai": "上海", "Beijing": "北京", "Guangzhou": "广州", "Shenzhen": "深圳",
    "Hangzhou": "杭州", "Nanjing": "南京", "Chongqing": "重庆", "Suzhou": "苏州",
    "Xiamen": "厦门", "Xi'an": "西安", "Xian": "西安", "Chengdu": "成都",
    "Dongguan": "东莞", "Fuzhou": "福州", "Wuhan": "武汉", "Tianjin": "天津",
    "Kunming": "昆明", "Qingdao": "青岛", "Changsha": "长沙", "Ningbo": "宁波",
    "Dalian": "大连", "Wuxi": "无锡", "Foshan": "佛山", "Zhuhai": "珠海",
    "Shenyang": "沈阳", "Harbin": "哈尔滨", "Jinan": "济南", "Guilin": "桂林",
    "Zhangjiajie": "张家界", "Dayong": "张家界", "Changzhou": "常州", "Nanning": "南宁",
    "Dali": "大理", "Zhengzhou": "郑州", "zhengzhou": "郑州", "Hefei": "合肥",
    "Haikou": "海口", "Zhongdian": "香格里拉", "Huangshan": "黄山", "Yangzhou": "扬州",
    "Kunshan": "昆山", "Guiyang": "贵阳", "Zhenjiang": "镇江", "Nanchang": "南昌",
    "Lhasa": "拉萨", "Yangshuo": "阳朔", "Luoyang": "洛阳", "Taiyuan": "太原",
    "Zayton": "泉州", "Quanzhou": "泉州", "Jinhua": "金华", "Chaozhou": "潮州",
    "Ürümqi": "乌鲁木齐", "Urumqi": "乌鲁木齐", "Huizhou": "惠州", "Changchun": "长春",
    "Shantou": "汕头", "Liuzhou": "柳州", "Dunhuang": "敦煌", "Wenzhou": "温州",
    "Huzhou": "湖州", "Yantai": "烟台", "Sanya": "三亚", "Sanyachen": "三亚",
    "Zhangzhou": "漳州", "Weifang": "潍坊", "Xining": "西宁", "Suchou": "苏州",
    "Qingyuan": "清远", "Putian": "莆田", "Jinghong": "景洪", "Yichang": "宜昌",
    "Yinchuan": "银川", "Pingyao": "平遥", "Qinhuangdao": "秦皇岛", "Shaoxing": "绍兴",
    "Lanzhou": "兰州", "Songling": "苏州", "Kaifeng": "开封", "Chengde": "承德",
    "Shenjiamen": "舟山", "Meizhou": "梅州", "Zhangye": "张掖", "Datong": "大同",
    "Shunde": "佛山", "Jilin": "吉林", "Shuangliu": "成都", "Wuzhen": "乌镇",
    "Taizhou": "台州", "Nantong": "南通", "Huaian": "淮安", "Jiangmen": "江门",
    "Shaoguan": "韶关", "Wutaishan": "五台山", "Jianshui": "建水", "Hohhot": "呼和浩特",
    "Baoding": "保定", "Taian": "泰安", "Zhongshan": "中山", "Heqing": "鹤庆",
    "Ganzhou": "赣州", "Xiaoshan": "杭州", "Qufu": "曲阜", "Weihai": "威海",
    "Qionghai": "琼海", "Shigatse": "日喀则", "Chenzhou": "郴州", "Anshun": "安顺",
    "Wuyishan": "武夷山", "Wuyi": "武夷山", "Lintong": "西安", "Huayin": "华阴",
    "Jinjiang": "晋江", "Chuxiong": "楚雄", "Fenghuang": "凤凰", "Jiujiang": "九江",
    "Pudong": "上海", "Huangpu": "上海", "Xianyang": "咸阳", "Yanqing": "北京",
    "Changping": "北京", "Dandong": "丹东", "Turpan": "吐鲁番", "Jiangning": "南京",
    "Yanan": "延安", "Hailar": "海拉尔", "Beihai": "北海", "Zhanjiang": "湛江",
    "Jingdezhen": "景德镇", "Fuyang": "阜阳", "Xingzi": "庐山", "Changde": "常德",
    "Wuhu": "芜湖", "Xuzhou": "徐州", "Zibo": "淄博", "Xinhui": "江门", "Anhai": "晋江",
    "Nanyue": "南岳", "Kangding": "康定", "Zigong": "自贡", "Leshan": "乐山",
    "Emei": "峨眉山", "Jiaxing": "嘉兴", "Wudangshan": "武当山", "Changshu": "常熟",
    "Yixing": "宜兴", "Shijiazhuang": "石家庄", "Anyang": "安阳", "Yangjiang": "阳江",
    "Doumen": "珠海", "Gulangyu": "厦门", "Yueyang": "岳阳", "Dengfeng": "登封",
    "Taicang": "太仓", "Shanwei": "汕尾", "Macau": "澳门", "Wanchai": "香港",
    "Beiyuan": "北京", "Kanggar": "阿里", "Xordang": "日喀则", "Weizhouxu": "北海",
}
TW_EN_MAP = {
    "Taipei": "台北", "New Taipei": "新北", "Taichung": "台中", "Kaohsiung": "高雄",
    "Tainan": "台南", "Taoyuan": "桃园", "Hsinchu": "新竹", "Keelung": "基隆",
    "Chiayi": "嘉义", "Changhua": "彰化", "Taitung": "台东", "Hualien": "花莲",
    "Pingtung": "屏东", "Yilan": "宜兰", "Nantou": "南投", "Penghu": "澎湖",
}
DEFAULT_CITY_BY_COUNTRY = {"HK": "香港", "MO": "澳门"}

# ---- OSM 第二数据源 Config ----
DEFAULT_OSM_INPUT = BASE_DIR / "data" / "china-latest.osm.pbf"       # OSM 中国 extract 输入
DEFAULT_BOUNDARIES_FILE = BASE_DIR / "data" / "city_boundaries.json"  # DataV 城市边界缓存
OSM_SOURCE_NAME = "osm"                                              # 第二数据源标记
OSM_CONFIDENCE_CJK = 0.8                                             # OSM 中文名记录置信度（优先展示）
OSM_CONFIDENCE_OTHER = 0.65                                          # OSM 非中文名记录置信度
OSM_ENTITY_FILTER_KEYS = ("tourism", "historic", "leisure", "natural", "amenity")  # 进入过滤器的 OSM 标签键
DATAV_PROVINCES_URL = "https://geo.datav.aliyun.com/areas_v3/bound/100000_full.json"  # 省级边界列表
DATAV_PROVINCE_URL = "https://geo.datav.aliyun.com/areas_v3/bound/{adcode}_full.json"  # 各省下级城市边界
DATAV_TIMEOUT_SECONDS = 20                                           # 边界下载请求超时（秒）
MUNICIPALITY_PROVINCE_CITIES = {"110000": "北京", "120000": "天津", "310000": "上海", "500000": "重庆"}
SAR_PROVINCE_CITIES = {"810000": ("香港", "HK"), "820000": ("澳门", "MO"), "710000": ("台湾", "TW")}
SKIP_CITY_NAME_KEYWORDS = ("直辖县级行政区划",)                       # 非地级市汇总特征，跳过
# 自治州/地区官方全称 → 常用目的地短名（与 Overture 目的地命名对齐）
OSM_CITY_ALIASES = {
    "延边朝鲜族自治州": "延边", "恩施土家族苗族自治州": "恩施", "湘西土家族苗族自治州": "湘西",
    "阿坝藏族羌族自治州": "阿坝", "甘孜藏族自治州": "甘孜", "凉山彝族自治州": "凉山",
    "黔东南苗族侗族自治州": "黔东南", "黔南布依族苗族自治州": "黔南", "黔西南布依族苗族自治州": "黔西南",
    "楚雄彝族自治州": "楚雄", "红河哈尼族彝族自治州": "红河", "文山壮族苗族自治州": "文山",
    "西双版纳傣族自治州": "西双版纳", "大理白族自治州": "大理", "德宏傣族景颇族自治州": "德宏",
    "怒江傈僳族自治州": "怒江", "迪庆藏族自治州": "迪庆", "临夏回族自治州": "临夏",
    "甘南藏族自治州": "甘南", "海北藏族自治州": "海北", "黄南藏族自治州": "黄南",
    "海南藏族自治州": "海南州", "果洛藏族自治州": "果洛", "玉树藏族自治州": "玉树",
    "海西蒙古族藏族自治州": "海西", "昌吉回族自治州": "昌吉", "博尔塔拉蒙古自治州": "博尔塔拉",
    "巴音郭楞蒙古自治州": "巴音郭楞", "克孜勒苏柯尔克孜自治州": "克孜勒苏", "伊犁哈萨克自治州": "伊犁",
    "神农架林区": "神农架",
}
OSM_TOURISM_CATEGORY = {
    "museum": "艺术", "gallery": "艺术", "artwork": "艺术", "viewpoint": "自然",
    "zoo": "亲子", "aquarium": "亲子", "theme_park": "亲子", "water_park": "亲子",
}
OSM_GENERIC_TOURISM_VALUES = ("attraction", "yes")                  # 泛景点类，按名称关键词划分类别
OSM_HISTORIC_VALUES = frozenset({
    "castle", "monument", "memorial", "ruins", "archaeological_site", "temple", "fort", "palace",
    "city_gate", "citywalls", "battlefield", "manor", "tomb", "church", "monastery", "mosque", "shrine",
})
OSM_LEISURE_CATEGORY = {"park": "自然", "garden": "自然", "nature_reserve": "自然"}
OSM_NATURAL_VALUES = frozenset({
    "waterfall", "cave_entrance", "beach", "hot_spring", "arch", "gorge", "glacier", "volcano", "spring",
})
OSM_AMENITY_CATEGORY = {"place_of_worship": "人文", "theatre": "艺术", "arts_centre": "艺术", "planetarium": "艺术"}
# 泛景点按名称关键词划分类别（顺序即优先级：亲子→艺术→人文→自然→城市地标）
OSM_NAME_CATEGORY_RULES = (
    ("亲子", ("动物园", "水族馆", "海底", "海洋公园", "游乐园", "乐园", "儿童", "主题公园", "亲子",
             "海洋馆", "马戏", "恐龙园", "欢乐谷", "方特")),
    ("艺术", ("博物馆", "美术馆", "艺术", "科技馆", "展览馆", "大剧院", "剧院", "音乐厅", "天文馆", "画廊")),
    ("人文", ("纪念馆", "故居", "遗址", "陵", "祠", "书院", "寺", "庙", "观", "教堂", "清真", "古镇", "古城",
             "古村", "文化", "历史", "宫", "城堡", "城墙", "文庙")),
    ("自然", ("公园", "湿地", "森林", "风景区", "风景名胜", "景区", "瀑布", "海滩", "海岛", "沙滩", "自然",
             "溶洞", "峡谷", "草原", "温泉", "湖", "山", "岛", "峰", "地质公园")),
    ("城市地标", ("广场", "步行街", "老街", "古街", "商业街", "街区", "码头", "桥", "灯光", "地标", "外滩", "天际线")),
)
# 个别 OSM taxonomy 覆盖默认值
OSM_TAXONOMY_OVERRIDES = {
    "tourism=theme_park": {"ticket_price": 150.0, "duration_hours": 4.0},
    "tourism=zoo": {"ticket_price": 30.0, "duration_hours": 3.0},
    "tourism=aquarium": {"ticket_price": 80.0, "duration_hours": 2.5},
    "tourism=water_park": {"ticket_price": 60.0, "duration_hours": 3.5},
    "natural=waterfall": {"ticket_price": 40.0},
    "natural=hot_spring": {"ticket_price": 80.0},
}


def _parse_point(geom) -> tuple[float, float] | None:
    """解析 WKB Point（小端）为 (lat, lng)。"""
    if geom is None:
        return None
    try:
        if geom[:5] == b"\x01\x01\x00\x00\x00" and len(geom) >= 21:
            lng, lat = struct.unpack("<dd", geom[5:21])
            return round(lat, 6), round(lng, 6)
    except Exception:
        return None
    return None


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def _strip_tw_admin_suffix(locality: str) -> str:
    """台湾行政区名去掉 市/縣/鎮/鄉 后缀作为目的地。"""
    for suffix in ("市", "縣", "縣", "鎮", "鄉"):
        if locality.endswith(suffix) and len(locality) > len(suffix) + 1:
            return locality[: -len(suffix)].strip()
    return locality.strip()


def _normalize_destination(country: str, locality: str | None) -> str | None:
    if not locality or not str(locality).strip():
        return None
    loc = " ".join(str(locality).split())
    if country in DEFAULT_CITY_BY_COUNTRY:
        return DEFAULT_CITY_BY_COUNTRY[country]
    if country == "TW":
        if _has_cjk(loc):
            return _strip_tw_admin_suffix(loc)
        return TW_EN_MAP.get(loc, loc)
    if country == "CN":
        if _has_cjk(loc):
            return loc[:-1] if loc.endswith("市") and len(loc) > 2 else loc
        if loc in CN_CITY_MAP:
            return CN_CITY_MAP[loc]
        # 大小写不敏感兜底（如 zhengzhou）
        for en, cn in CN_CITY_MAP.items():
            if en.lower() == loc.lower():
                return cn
        return loc
    return loc


def _attraction_record(row_id, country, destination, name, taxonomy, confidence, lat, lng) -> dict:
    category = TAXONOMY_TO_CATEGORY[taxonomy]
    defaults = dict(CATEGORY_DEFAULTS[category])
    defaults.update(TAXONOMY_OVERRIDES.get(taxonomy, {}))
    return {
        "id": f"overture:{row_id}",
        "name": name,
        "destination": destination,
        "country": country,
        "category": category,
        "tags": [category],
        "taxonomy": taxonomy,
        "ticket_price": defaults["ticket_price"],
        "open_time": defaults["open_time"],
        "close_time": defaults["close_time"],
        "closed_weekdays": list(defaults["closed_weekdays"]),
        "recommended_duration_hours": defaults["duration_hours"],
        "lat": lat,
        "lng": lng,
        "confidence": round(float(confidence), 3) if confidence is not None else None,
        "source": SOURCE_NAME,
    }


def _normalize_osm_city(raw: str) -> str:
    """OSM 行政区名规范化：别名表优先，否则去掉 特别行政区/自治州/地区/盟/市 后缀。"""
    name = " ".join(str(raw or "").split())
    if not name:
        return ""
    if name in OSM_CITY_ALIASES:
        return OSM_CITY_ALIASES[name]
    for suffix in ("特别行政区", "自治州", "地区", "盟", "市"):
        if name.endswith(suffix) and len(name) > len(suffix) + 1:
            return name[: -len(suffix)].strip()
    return name


def _geometry_outer_rings(geometry: dict) -> list[list[list[float]]]:
    rings: list[list[list[float]]] = []
    gtype = geometry.get("type")
    coords = geometry.get("coordinates") or []
    if gtype == "Polygon":
        if coords:
            rings.append(coords[0])
    elif gtype == "MultiPolygon":
        for poly in coords:
            if poly:
                rings.append(poly[0])
    return rings


def _build_city_entry(name: str, adcode, country: str, geometry: dict) -> dict | None:
    if not name:
        return None
    rings = _geometry_outer_rings(geometry)
    if not rings:
        return None
    xs = [pt[0] for ring in rings for pt in ring]
    ys = [pt[1] for ring in rings for pt in ring]
    if not xs or not ys:
        return None
    return {
        "name": name,
        "adcode": adcode,
        "country": country,
        "bbox": [min(xs), min(ys), max(xs), max(ys)],
        "polygons": rings,
    }


def _fetch_city_boundaries(cache_path: Path) -> list[dict]:
    """获取 DataV 全国地级市边界（带本地缓存）：直辖市/港澳台按省级整体，其余取 level=city 的下级行政区。"""
    if cache_path.exists():
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            if data.get("cities"):
                return data["cities"]
        except Exception:
            pass
    import requests

    cities: list[dict] = []
    provinces = requests.get(DATAV_PROVINCES_URL, timeout=DATAV_TIMEOUT_SECONDS).json().get("features", [])
    for feat in provinces:
        props = feat.get("properties") or {}
        adcode = str(props.get("adcode") or "")
        if adcode in MUNICIPALITY_PROVINCE_CITIES:
            entry = _build_city_entry(MUNICIPALITY_PROVINCE_CITIES[adcode], adcode, "CN",
                                      feat.get("geometry") or {})
            if entry:
                cities.append(entry)
            continue
        if adcode in SAR_PROVINCE_CITIES:
            cname, ccode = SAR_PROVINCE_CITIES[adcode]
            entry = _build_city_entry(cname, adcode, ccode, feat.get("geometry") or {})
            if entry:
                cities.append(entry)
            continue
        try:
            feats = requests.get(DATAV_PROVINCE_URL.format(adcode=adcode),
                                 timeout=DATAV_TIMEOUT_SECONDS).json().get("features", [])
        except Exception:
            feats = []
        city_feats = [f for f in feats if (f.get("properties") or {}).get("level") == "city"]
        if not city_feats:
            # 无下级城市边界时按整省作为单一目的地兜底
            entry = _build_city_entry(_normalize_osm_city(props.get("name") or ""), adcode, "CN",
                                      feat.get("geometry") or {})
            if entry:
                cities.append(entry)
            continue
        for cf in city_feats:
            cp = cf.get("properties") or {}
            raw_name = str(cp.get("name") or "")
            if any(k in raw_name for k in SKIP_CITY_NAME_KEYWORDS):
                continue
            cname = _normalize_osm_city(raw_name)
            if not cname:
                continue
            entry = _build_city_entry(cname, cp.get("adcode"), "CN", cf.get("geometry") or {})
            if entry:
                cities.append(entry)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps({"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "cities": cities}, ensure_ascii=False),
        encoding="utf-8",
    )
    return cities


def _point_in_ring(x: float, y: float, ring: list) -> bool:
    inside = False
    n = len(ring)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi) + xi):
            inside = not inside
        j = i
    return inside


def _find_city_for_point(lat: float, lng: float, cities: list[dict]) -> dict | None:
    for city in cities:
        minx, miny, maxx, maxy = city["bbox"]
        if not (minx <= lng <= maxx and miny <= lat <= maxy):
            continue
        for ring in city["polygons"]:
            if _point_in_ring(lng, lat, ring):
                return city
    return None


def _classify_osm_name(name: str) -> str:
    for category, keywords in OSM_NAME_CATEGORY_RULES:
        if any(k in name for k in keywords):
            return category
    return "城市地标"


def _classify_osm(tags, name: str) -> tuple[str, str] | None:
    """按 OSM 标签判定 (taxonomy, category)；不在白名单返回 None。"""
    tourism = str(tags.get("tourism") or "").strip().lower()
    if tourism in OSM_TOURISM_CATEGORY:
        return f"tourism={tourism}", OSM_TOURISM_CATEGORY[tourism]
    if tourism in OSM_GENERIC_TOURISM_VALUES:
        return f"tourism={tourism}", _classify_osm_name(name)
    historic = str(tags.get("historic") or "").strip().lower()
    if historic in OSM_HISTORIC_VALUES:
        return f"historic={historic}", "人文"
    leisure = str(tags.get("leisure") or "").strip().lower()
    if leisure in OSM_LEISURE_CATEGORY:
        return f"leisure={leisure}", OSM_LEISURE_CATEGORY[leisure]
    natural = str(tags.get("natural") or "").strip().lower()
    if natural in OSM_NATURAL_VALUES:
        return f"natural={natural}", "自然"
    amenity = str(tags.get("amenity") or "").strip().lower()
    if amenity in OSM_AMENITY_CATEGORY:
        return f"amenity={amenity}", OSM_AMENITY_CATEGORY[amenity]
    return None


def _osm_name(tags) -> str:
    for key in ("name:zh", "name:zh-Hans", "name:zh-CN", "name"):
        value = tags.get(key)
        if value and str(value).strip():
            return " ".join(str(value).split())
    return ""


def _osm_entity_location(obj) -> tuple[float, float] | None:
    """取 OSM entity 坐标：node 用自身坐标，way 用各节点坐标均值（需 with_locations）。"""
    try:
        if obj.is_node():
            loc = obj.location
            return (loc.lat, loc.lon) if loc.valid() else None
        if obj.is_way():
            lat_sum = lng_sum = 0.0
            count = 0
            for node in obj.nodes:
                try:
                    lat, lng = node.lat, node.lon
                except Exception:
                    continue
                lat_sum += lat
                lng_sum += lng
                count += 1
            if count:
                return lat_sum / count, lng_sum / count
    except Exception:
        return None
    return None


def _osm_attraction_record(osm_type: str, osm_id, country: str, destination: str, name: str,
                           taxonomy: str, category: str, lat: float, lng: float) -> dict:
    defaults = dict(CATEGORY_DEFAULTS[category])
    defaults.update(OSM_TAXONOMY_OVERRIDES.get(taxonomy, {}))
    return {
        "id": f"osm:{osm_type}/{osm_id}",
        "name": name,
        "destination": destination,
        "country": country,
        "category": category,
        "tags": [category],
        "taxonomy": taxonomy,
        "ticket_price": defaults["ticket_price"],
        "open_time": defaults["open_time"],
        "close_time": defaults["close_time"],
        "closed_weekdays": list(defaults["closed_weekdays"]),
        "recommended_duration_hours": defaults["duration_hours"],
        "lat": round(lat, 6),
        "lng": round(lng, 6),
        "confidence": OSM_CONFIDENCE_CJK if _has_cjk(name) else OSM_CONFIDENCE_OTHER,
        "source": OSM_SOURCE_NAME,
    }


def build_osm_seed(osm_path: Path, boundaries_file: Path,
                   exclude_keys: set[tuple[str, str]] | None = None) -> tuple[list[dict], dict]:
    """解析 OSM 中国 pbf，按标签白名单抽取景点并归属到城市；与第一数据源同城同名时跳过。"""
    import osmium

    cities = _fetch_city_boundaries(boundaries_file)
    cities_by_name = {c["name"]: c for c in cities}
    print(f"osm parse start | cities={len(cities)} file={osm_path.name}", flush=True)
    stats = Counter()
    by_category = Counter()
    by_destination = Counter()
    dedup: dict[tuple[str, str], dict] = {}
    processor = osmium.FileProcessor(str(osm_path)).with_locations().with_filter(
        osmium.filter.KeyFilter(*OSM_ENTITY_FILTER_KEYS)
    )
    for obj in processor:
        if obj.is_relation():
            continue
        stats["matched_entities"] += 1
        if stats["matched_entities"] % 500000 == 0:
            print(f"osm progress | matched={stats['matched_entities']} kept={len(dedup)}", flush=True)
        tags = obj.tags
        name = _osm_name(tags)
        if not name:
            stats["skipped_no_name"] += 1
            continue
        lowered = name.lower()
        if any(k in lowered for k in NOISE_NAME_KEYWORDS):
            stats["skipped_noise_name"] += 1
            continue
        classified = _classify_osm(tags, name)
        if classified is None:
            stats["skipped_unclassified"] += 1
            continue
        taxonomy, category = classified
        loc = _osm_entity_location(obj)
        if loc is None:
            stats["skipped_bad_geometry"] += 1
            continue
        lat, lng = loc
        city = _find_city_for_point(lat, lng, cities)
        if city is None:
            # 边界外（边境邻国/简化边界外）只接受能匹配已收录地级市的 addr:city，避免外国地名混入
            city = cities_by_name.get(_normalize_osm_city(tags.get("addr:city") or ""))
            if city is None:
                stats["skipped_no_city"] += 1
                continue
        destination, country = city["name"], city["country"]
        key = (destination, lowered)
        if exclude_keys and key in exclude_keys:
            stats["skipped_primary_duplicate"] += 1
            continue
        osm_type = "node" if obj.is_node() else "way"
        record = _osm_attraction_record(osm_type, obj.id, country, destination, name,
                                        taxonomy, category, lat, lng)
        old = dedup.get(key)
        if old is None:
            dedup[key] = record
        else:
            stats["deduplicated"] += 1
    records = list(dedup.values())
    records.sort(key=lambda r: (r["destination"], r["name"]))
    stats["kept_unique"] = len(records)
    for r in records:
        by_category[r["category"]] += 1
        by_destination[r["destination"]] += 1
    meta = {
        "source": OSM_SOURCE_NAME,
        "input_file": osm_path.name,
        "cities_loaded": len(cities),
        "filter_keys": list(OSM_ENTITY_FILTER_KEYS),
        "total": len(records),
        "counts_by_category": dict(by_category),
        "top_destinations": dict(by_destination.most_common(30)),
        "stats": dict(stats),
    }
    return records, meta


def build_overture_seed(input_path: Path) -> tuple[list[dict], dict]:
    """解析 Overture places parquet，返回 (第一数据源记录列表, meta)。"""
    table = pq.read_table(input_path, columns=[
        "id", "names", "addresses", "geometry", "taxonomy", "basic_category",
        "confidence", "operating_status",
    ], use_threads=True).combine_chunks()

    addrs = table.column("addresses").chunk(0)
    flat = pc.list_flatten(addrs)
    countries = np.array([str(c) for c in flat.field("country").to_pylist()])
    parents = pc.list_parent_indices(addrs).to_numpy()
    target_mask = np.isin(countries, TARGET_COUNTRIES)
    candidate_rows = np.unique(parents[target_mask])

    names_col = table.column("names").chunk(0)
    primaries = names_col.field("primary").to_pylist()
    tax_col = table.column("taxonomy").chunk(0)
    prim = tax_col.field("primary").to_pylist()
    geoms = table.column("geometry").to_pylist()
    conf = table.column("confidence").to_pylist()
    status = table.column("operating_status").to_pylist()
    ids = table.column("id").to_pylist()
    addr_lists = addrs.to_pylist()

    stats = Counter()
    by_country = Counter()
    by_category = Counter()
    by_destination = Counter()
    dedup: dict[tuple[str, str], dict] = {}

    for idx in candidate_rows:
        idx = int(idx)
        taxonomy = prim[idx]
        if taxonomy not in TAXONOMY_TO_CATEGORY:
            continue
        stats["whitelist_rows"] += 1
        if status[idx] == "closed":
            stats["skipped_closed"] += 1
            continue
        confidence = conf[idx]
        if confidence is None or confidence < MIN_CONFIDENCE:
            stats["skipped_low_confidence"] += 1
            continue
        name = " ".join(str(primaries[idx] or "").split())
        if not name:
            stats["skipped_no_name"] += 1
            continue
        lowered_name = name.lower()
        if any(k in lowered_name for k in NOISE_NAME_KEYWORDS):
            stats["skipped_noise_name"] += 1
            continue

        country = None
        locality = None
        for addr in (addr_lists[idx] or []):
            c = str(addr.get("country"))
            if c in TARGET_COUNTRIES:
                country = c
                locality = addr.get("locality")
                break
        destination = _normalize_destination(country, locality)
        if not destination:
            stats["skipped_no_locality"] += 1
            continue
        lat_lng = _parse_point(geoms[idx])
        if lat_lng is None:
            stats["skipped_bad_geometry"] += 1
            continue

        key = (destination, name.lower())
        record = _attraction_record(ids[idx], country, destination, name, taxonomy,
                                    confidence, lat_lng[0], lat_lng[1])
        old = dedup.get(key)
        if old is None:
            dedup[key] = record
            stats["kept_unique"] += 1
        else:
            stats["deduplicated"] += 1
            if (record["confidence"] or 0) > (old["confidence"] or 0):
                dedup[key] = record

    records = list(dedup.values())
    records.sort(key=lambda r: (r["destination"], -(r["confidence"] or 0), r["name"]))
    for r in records:
        by_country[r["country"]] += 1
        by_category[r["category"]] += 1
        by_destination[r["destination"]] += 1

    meta = {
        "source": SOURCE_NAME,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "input_file": input_path.name,
        "bbox": "73,18,135,54",
        "target_countries": list(TARGET_COUNTRIES),
        "min_confidence": MIN_CONFIDENCE,
        "taxonomy_whitelist": sorted(TAXONOMY_TO_CATEGORY.keys()),
        "estimated_fields": ["ticket_price", "open_time", "close_time", "closed_weekdays",
                             "recommended_duration_hours", "category"],
        "total": len(records),
        "counts_by_country": dict(by_country),
        "counts_by_category": dict(by_category),
        "top_destinations": dict(by_destination.most_common(30)),
        "stats": dict(stats),
    }
    return records, meta


def build_seed(input_path: Path, output_path: Path, osm_input: Path | None = None,
               boundaries_path: Path | None = None) -> dict:
    """合并两数据源写出种子库：Overture 为第一数据源，OSM 为第二数据源（同城同名以第一数据源为准）。"""
    records, primary_meta = build_overture_seed(input_path)
    counts_by_source = {SOURCE_NAME: len(records)}
    secondary_meta = None
    if osm_input is not None:
        osm_path = Path(osm_input)
        if not osm_path.exists():
            raise FileNotFoundError(f"OSM 输入文件不存在：{osm_path}")
        exclude = {(r["destination"], r["name"].lower()) for r in records}
        osm_records, secondary_meta = build_osm_seed(
            osm_path, Path(boundaries_path or DEFAULT_BOUNDARIES_FILE), exclude
        )
        records.extend(osm_records)
        counts_by_source[OSM_SOURCE_NAME] = len(osm_records)

    by_country, by_category, by_destination = Counter(), Counter(), Counter()
    for r in records:
        by_country[r["country"]] += 1
        by_category[r["category"]] += 1
        by_destination[r["destination"]] += 1

    meta = {
        "source": "+".join(counts_by_source.keys()),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "input_file": input_path.name,
        "osm_input_file": Path(osm_input).name if osm_input is not None else None,
        "target_countries": list(TARGET_COUNTRIES),
        "estimated_fields": primary_meta.get("estimated_fields", []),
        "total": len(records),
        "counts_by_source": counts_by_source,
        "counts_by_country": dict(by_country),
        "counts_by_category": dict(by_category),
        "top_destinations": dict(by_destination.most_common(30)),
        "primary_source": primary_meta,
        "secondary_source": secondary_meta,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps({"meta": meta, "attractions": records}, ensure_ascii=False), encoding="utf-8")
    return meta


def main() -> None:
    parser = argparse.ArgumentParser(description="构建离线景点种子库（Overture 第一数据源 + OSM 第二数据源）")
    parser.add_argument("--input", default=str(DEFAULT_INPUT))
    parser.add_argument("--osm-input", default=str(DEFAULT_OSM_INPUT))
    parser.add_argument("--boundaries", default=str(DEFAULT_BOUNDARIES_FILE))
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--skip-osm", action="store_true", help="仅重建第一数据源（不并入 OSM）")
    args = parser.parse_args()
    meta = build_seed(
        Path(args.input), Path(args.output),
        osm_input=None if args.skip_osm else Path(args.osm_input),
        boundaries_path=Path(args.boundaries),
    )
    print(f"seed written: {args.output} total={meta['total']}")
    print("by_source:", meta["counts_by_source"])
    print("by_country:", meta["counts_by_country"])
    print("by_category:", meta["counts_by_category"])
    print("top_destinations:", meta["top_destinations"])
    print("primary stats:", meta["primary_source"].get("stats"))
    if meta.get("secondary_source"):
        print("secondary stats:", meta["secondary_source"].get("stats"))
        print("osm top_destinations:", meta["secondary_source"].get("top_destinations"))


if __name__ == "__main__":
    main()
