"""从 china_places.parquet 的 taxonomy 筛选景点类别，构建离线景点种子库 data/attractions_seed.json。

用法：python tools/build_attraction_seed.py [--input 路径] [--output 路径]
说明：Overture 数据不含票价与营业时间，这两个字段按类别给估算默认值（meta.estimated_fields 标注）。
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


def build_seed(input_path: Path, output_path: Path) -> dict:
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
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps({"meta": meta, "attractions": records}, ensure_ascii=False), encoding="utf-8")
    return meta


def main() -> None:
    parser = argparse.ArgumentParser(description="构建 Overture 离线景点种子库")
    parser.add_argument("--input", default=str(DEFAULT_INPUT))
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    args = parser.parse_args()
    meta = build_seed(Path(args.input), Path(args.output))
    print(f"seed written: {args.output} total={meta['total']}")
    print("by_country:", meta["counts_by_country"])
    print("by_category:", meta["counts_by_category"])
    print("top_destinations:", meta["top_destinations"])
    print("stats:", meta["stats"])


if __name__ == "__main__":
    main()
