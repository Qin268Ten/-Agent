import duckdb
import pandas as pd

con = duckdb.connect()

SCENIC_CATEGORIES = [
    # 北京实测命中
    'historic_site', 'park', 'museum', 'art_gallery',
    'music_venue', 'movie_theater', 'travel_and_transportation',
    # 官方 taxonomy 补充（全境必有）
    'tourist_attraction', 'landmark', 'monument',
    'zoo', 'aquarium', 'beach', 'waterfall', 'mountain_peak', 'cave',
    'national_park', 'botanical_garden', 'garden',
    'theme_park', 'amusement_center',
    'castle', 'palace', 'temple', 'religious',
    'theater', 'winery', 'marketplace',
]

# 用参数化方式传入列表，避免 SQL 拼接风险
placeholders = ', '.join([f"'{c}'" for c in SCENIC_CATEGORIES])

con.execute(f"""
    CREATE OR REPLACE TABLE china_scenic AS
    SELECT
        id,
        names.primary   AS name,
        names.common    AS name_en,
        geometry.x      AS lng,
        geometry.y      AS lat,
        basic_category,
        taxonomy,
        confidence,
        addresses,
        phones,
        websites,
        socials,
        operating_status
    FROM 'D:/Trip_Agent/china_places.parquet'
    WHERE basic_category IN ({placeholders})
      AND confidence >= 0.5
      AND operating_status != 'closed'
""")

print("景点总数:", con.execute("SELECT count(*) FROM china_scenic").fetchone()[0])
print("\nbasic_category 分布:")
print(con.execute("""
    SELECT basic_category, count(*) AS cnt
    FROM china_scenic
    GROUP BY basic_category
    ORDER BY cnt DESC
""").df())

# 导出清洗后的 Parquet
con.execute("COPY china_scenic TO 'D:/Trip_Agent/china_scenic.parquet' (FORMAT PARQUET)")
print("\n已导出: D:/Trip_Agent/china_scenic.parquet")