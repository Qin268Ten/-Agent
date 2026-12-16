# 使用教程（USAGE）

本教程覆盖从零部署到前端/API 使用的完整流程。项目根目录为 `Trip_Agent/`。

---

## 1. 环境要求

| 组件 | 版本/要求 | 说明 |
| :--- | :--- | :--- |
| Python | 3.11 | 建议使用独立虚拟环境 |
| Ollama | 已安装并启动 | 提供本地 LLM，无需云端密钥 |
| 模型 | `qwen3.5:4b` | 首次需拉取，约 3.1GB 显存 |
| 高德 Web 服务 Key | 可选 | 开通「地理编码」「多边形搜索」「天气预报」即可 |
| 磁盘 | 约 3GB 空闲 | 含模型；离线种子库重建另需约 1.5GB（Overture 1.2GB + OSM 1.8GB 原始数据） |

---

## 2. 安装 Python 依赖

```powershell
cd D:\Trip_Agent
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Git Bash 下激活虚拟环境：

```bash
source .venv/Scripts/activate
```

---

## 3. 启动 Ollama 并拉取模型

```bash
ollama --version          # 确认服务可用
ollama pull qwen3.5:4b
curl http://localhost:11434/api/version   # 确认 Ollama 正在监听
```

> 本项目在调用 LLM 时关闭了 qwen3.5 的思考模式（`LLM_REASONING=False`），否则 4B 模型单次结构化输出可能需要数十秒且容易失败。

---

## 4. 配置 `.env`

```powershell
copy .env.example .env
```

| 变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | 本地 Ollama 地址 |
| `OLLAMA_MODEL` | `qwen3.5:4b` | 使用的模型 |
| `OLLAMA_NUM_CTX` | `4096` | 上下文窗口（受显存限制） |
| `LLM_TIMEOUT` | `30` | 单次 LLM 调用超时秒数 |
| `CHECKPOINTER_BACKEND` | `sqlite` | `sqlite` 或 `memory` |
| `CHECKPOINT_DB_PATH` | `data/checkpoints.db` | 会话 checkpoint 路径 |
| `FLASK_HOST` / `FLASK_PORT` | `127.0.0.1` / `5000` | 服务监听地址与端口 |
| `AMAP_KEY` | 空 | 高德 Web 服务 Key；留空时自动回退离线种子库/模板 |
| `LOG_FILE` / `LOG_LEVEL` | `data/app.log` / `INFO` | 业务日志路径与级别 |
| `LOG_RETENTION_DAYS` | `30` | 历史日志保留天数，超期由定时清理任务删除（启动时 + 每 24 小时） |
| `PLANNER_TOOL_CALLING` | `false` | 灰度开关：`true` 时 planner 启用 LLM 自主 tool-calling（默认关闭，失败自动回退） |
| `PLANNER_MAX_TOOL_ROUNDS` | `3` | planner 工具调用最大轮次（总工具调用次数上限固定为 6） |
| `SUPERVISOR_AUTONOMY` | `false` | 灰度开关：`true` 时用 supervisor 自主路由替代固定边（默认关闭） |
| `SUPERVISOR_MAX_STEPS` | `12` | supervisor 最大决策步数硬上限（建议 10~12） |
| `USER_MEMORY_ENABLED` | `true` | 跨会话偏好记忆开关（SQLite 记录常用出发地/偏好/预算风格） |
| `MEMORY_DB_PATH` | `data/memory.db` | 偏好记忆 SQLite 路径（删除该文件即清空记忆） |

> `.env` 已被 `.gitignore` 忽略，请勿提交到仓库。

---

## 5. 高德 API 说明

本系统使用高德 Web 服务的三个接口（非 JS API）：

1. **地理编码** `geocode/geo`：城市名 → 中心坐标 / adcode。
2. **多边形搜索** `place/polygon`：以城市中心 ±0.12° 矩形范围查询类型 `110000`（风景名胜）POI，取前 4 页（每页 25 条，`extensions=all` 返回评分、营业时间、地址等）。
3. **天气预报** `weather/weatherInfo`：按 adcode 获取未来数日预报，行程日期命中时注入 planner Prompt。

行为说明：
- 高德结果内存缓存 6 小时（按城市）。
- 未配置 `AMAP_KEY` 或请求失败时自动回退离线景点种子库（第一数据源 Overture → 第二数据源 OSM），再回退模板景点。
- 高德营业时间为自由文本，代码会尝试解析 `open_time` / `opentime2`（如“09:00-17:30”“24小时营业”“周一 全天关闭”），解析失败按类别使用默认值。

---

## 6. 离线景点种子库（可选）

仓库不提交 `data/attractions_seed.json` 与原始数据，可按需重建。种子库由两个离源合并：
- **第一数据源 Overture places**：`data/china_places.parquet`
- **第二数据源 OpenStreetMap 中国 extract**：`data/china-latest.osm.pbf`（约 1.82GB，来源 `https://download.openstreetmap.fr/extracts/asia/china-latest.osm.pbf`，每日更新）

运行时检索规则：候选景点检索按城市判断，第一数据源（Overture）有记录就只用第一数据源，搜不到（该城市无第一数据源记录）才回退第二数据源（OSM）；按名称查找景点（必去/指定日程/开放时间）按“第一数据源 → 第二数据源 → 高德”逐级回退。构建时同城同名景点保留第一数据源。

### 6.1 安装种子构建依赖

```bash
pip install -r requirements-seed.txt
```

### 6.2 下载第一数据源 Overture places（中国范围，约 1.2GB，耗时较长）

```bash
python -m overturemaps download --bbox=73,18,135,54 -f geoparquet -t place -o data/china_places.parquet --connect_timeout 30 --request_timeout 120
```

### 6.3 下载第二数据源 OSM 中国 extract（约 1.82GB）

```bash
curl -4 -L -C - --retry 5 --retry-delay 3 -o data/china-latest.osm.pbf "https://download.openstreetmap.fr/extracts/asia/china-latest.osm.pbf"
```

### 6.4 构建种子库

```bash
python core/tools/build_attraction_seed.py
```

指定路径或仅重建第一数据源：

```bash
python core/tools/build_attraction_seed.py --input data/china_places.parquet --osm-input data/china-latest.osm.pbf --output data/attractions_seed.json
python core/tools/build_attraction_seed.py --skip-osm
```

构建逻辑：
- 第一数据源（Overture）：地区 CN / HK / MO / TW；置信度 ≥ 0.5；同一城市同名去重；剔除酒店/公寓/停车场等噪声名称；taxonomy 白名单映射为 5 类（人文 / 自然 / 艺术 / 亲子 / 城市地标）；城市 locality 统一为中文。
- 第二数据源（OSM）：只解析 node/way，按 `tourism`（museum/gallery/artwork/viewpoint/zoo/aquarium/theme_park/water_park/attraction/yes）、`historic`、`leisure`（park/garden/nature_reserve）、`natural`（waterfall/cave_entrance/beach/hot_spring 等）、`amenity`（place_of_worship/theatre/arts_centre/planetarium）白名单筛选；泛 `tourism=attraction` 按名称关键词划分类别；用 DataV 行政区边界（自动下载并缓存到 `data/city_boundaries.json`，直辖市/港澳台按省级整体，其余取地级市）把 POI 归属到城市；与第一数据源同城同名时跳过。
- 两数据源均无真实票价/营业时间，按类别估算，并在 `meta.estimated_fields` 标注；记录用 `source` 字段区分（`overture_places` / `osm`），`meta.counts_by_source` 给出各自数量。
- OSM 解析需要约 5GB 可用内存（`with_locations` 缓存节点坐标）与数分钟时间。

---

## 7. 启动服务

在项目根目录执行：

```bash
python app.py
```

看到 `* Running on http://127.0.0.1:5000` 后，浏览器访问 <http://127.0.0.1:5000/>。  
健康检查：`curl http://127.0.0.1:5000/api/health`。

---

## 8. 前端使用教程

### 8.1 发起规划

在左侧聊天框输入需求，按 Enter 或点击纸飞机发送。完整需求示例：

> 从武汉出发去杭州玩3天，2个人，预算5000元，喜欢人文和自然

等待期间聊天气泡显示“正在分析需求并生成方案”，通常 20~60 秒（首次含高德拉取与模型冷加载）。

### 8.2 追问与恢复

缺少出发地 / 目的地 / 预算时会返回追问气泡，例如：

> 为了帮你规划行程，还需要补充：出发城市

直接在输入框回复（如“从武汉出发”）即可继续，无需重新描述。

### 8.3 默认值与特殊输入

| 情况 | 行为 |
| :--- | :--- |
| 说“随便推荐/没想好去哪” | 以出发地为中心随机推荐约 300km 上下的城市（如武汉 → 常德/宜昌/景德镇等） |
| 未提天数 | 默认 5 天 |
| 未提人数 | 默认 1 人 |
| 未提偏好/无偏好 | `preferences=[]`，按置信度与评分排序候选 |
| 预算充足/不考虑预算 | 记为预算不限，跳过超支校验，面板显示“预算不限” |
| 指定必去景点（如“一定要去上海迪士尼”） | 模糊匹配为规范景点名并强制排进行程；找不到会提示“未找到以下景点：…”，可核对名称、换一个或回复“继续”忽略 |
| 指定某天去某景点（如“第三天去迪士尼”） | 提取为 `scheduled_visits`（第几天+景点名），该景点同时按必去景点处理并强制排在指定天；该天闭馆时无法排入，校验会失败并在 3 次重试后输出妥协方案与警告；天数超出范围时丢弃日期要求仅保留必去 |

### 8.4 右侧结果面板

- **标题**：`xx地 · x日 · x人游`，下方显示人数、预算、日期范围与校验状态。
- **行程总览**：目的地、出发地、天数/人数/预算、偏好、必去景点、指定日程、费用一句话结论。
- **每日行程**：按 DAY 时间轴展示景点、时间段、活动与时长。
- **酒店 Top3**：点击子框框内放大显示房型/价格/评分/距离。
- **交通方案**：顶部 Tab 切换 火车 / 飞机 / 船，各 3 条班次；点击子框放大显示路线、时间、耗时、座位、距离。
- **费用预估**：两列网格展示交通/住宿/门票/餐饮/市内交通，点击子框框内放大显示小字说明（如“交通 → 火车 G3907”），不改变网格排版。
- **方案校验**：PASS/FAIL、原因与重试次数；达 3 次重试时顶部出现警告横幅，输出妥协方案。
- **导出 PDF**：右侧底部按钮启用后点击，浏览器打印对话框选择“另存为 PDF”，打印样式只保留右侧面板。

### 8.5 侧边栏历史会话

- 自动列出历史会话（标题、状态：待补充 / 已完成 / 已完成·妥协 / 进行中、时间）。
- 自动及时刷新：生成中每 3 秒刷新一次（新会话预分配 `thread_id`，发起后即出现在列表并高亮为“进行中”）；空闲约 15 秒刷新一次；切回页面或窗口获得焦点时立即刷新，不打断已展开的 `⋯` 菜单。
- 点击历史项：恢复该会话的聊天记录与右侧面板，并高亮当前会话。
- 每条历史项右下角 `⋯` 菜单：
  - **转为 PDF**：打开该方案并唤起浏览器打印。
  - **删除**：确认后删除该会话的 checkpoint。
- 生成方案过程中，可以查询历史、删除**其他**历史会话；正在生成的会话本身禁止删除（返回 409 提示）。
- “新建对话”/右上角垃圾桶：清空当前会话视图并刷新历史列表。

### 8.6 深色模式

左下角按钮切换浅色/深色主题，选择会保存到浏览器 `localStorage`。

### 8.7 景点数据可视化页（独立访问）

主页面不提供入口，直接在浏览器打开 <http://127.0.0.1:5000/data.html>。

- 数据源：种子库两数据源全量合并（第一数据源 Overture 69,515 + 第二数据源 OSM 74,562 = 144,077 条）；首次打开若 `data/viz_attractions.json` 不存在会自动由 `data/attractions_seed.json` 生成精简可编辑清单（`地点名字 / 景点名 / 风格 / 来源`，约 18MB）。
- 顶部**数据源筛选**：全部数据源 / 第一数据源（Overture）/ 第二数据源（OSM）/ 手动新增，切换后 KPI、全部图表与表格同步过滤。
- 图表（原生 SVG，无外部图表库）：
  - 风格分布环形图；
  - 地点分布柱状图：全部地点按数量降序，容器内滚动查看；
  - 地点→风格桑基图：默认不显示，需在输入框输入地点（带下拉建议，中文优先按 A-Z 排序）后回车或点击“添加”，可添加多个地点并以标签展示、点 `×` 移除；左右节点均为固定 150×36 框，连线宽度按景点数量线性比例绘制并封顶 36px（最小 2px），鼠标悬停线条或节点显示具体数字；支持风格筛选与按数量/名称排序，表格数据增删改后即时联动；未输入地点时给出提示，不再一次性展示全部 1800+ 地点。
- 数据排序：中文（含汉字）记录优先、英文记录在后；城市按 A-Z 排序（中文按拼音），同城市内景点按 A-Z 排序（中文景点在前、英文景点在后）。表格、地点输入建议与桑基图“按名称排序”均遵循此规则。
- 可编辑表格：每页 50 条分页；顶部表单新增景点（来源记为“手动新增”）；行内“编辑 → 保存/取消”修改；“删除”需连续点击两次确认；支持关键词搜索与风格筛选。
- 所有增删改通过 `/api/viz/attractions` 写入服务端 JSON 文件（服务端带缓存，按文件 mtime+size 失效），刷新或换浏览器后仍然保留。
- 静态资源目录：`Flask_Web/CSS/`（style.css、data.css）、`Flask_Web/JS/`（app.js、data.js）；纯静态托管，不需要 Flask `templates/` 目录。

---

## 9. API 调用示例

### 9.1 完整规划流程（Python）

```python
import json
import requests

BASE = "http://127.0.0.1:5000"


def post(path, payload):
    resp = requests.post(BASE + path, json=payload, timeout=180)
    return resp.status_code, resp.json()


# 1) 发起规划
code, data = post("/api/plan", {"query": "从武汉出发去杭州玩3天，2个人，预算5000元，喜欢人文和自然"})
print(code, data["status"])

# 2) 若返回 interrupt，则用同一 thread_id 恢复
if data["status"] == "interrupt":
    print("追问：", data["question"])
    tid = data["thread_id"]
    code, data = post("/api/resume", {"thread_id": tid, "answer": "从武汉出发"})

if data["status"] == "done":
    result = data["result"]
    print(result["destination"], result["days"], result["travelers"])
    print([[i["name"] for i in day["items"]] for day in result["daily_plan"]])
    print("总费用：", result["cost_summary"]["total"], "校验：", result["validation_result"])
```

### 9.2 其他接口

```python
# 查询状态
requests.get(f"{BASE}/api/status/{thread_id}")

# 历史列表
requests.get(f"{BASE}/api/history")

# 删除会话
requests.delete(f"{BASE}/api/history/{thread_id}")

# 可视化清单（地点名字-景点名-风格）
requests.get(f"{BASE}/api/viz/attractions")
requests.post(f"{BASE}/api/viz/attractions", json={"location": "北京", "name": "故宫博物院", "style": "人文"})
requests.put(f"{BASE}/api/viz/attractions/{item_id}", json={"location": "北京", "name": "故宫", "style": "人文"})
requests.delete(f"{BASE}/api/viz/attractions/{item_id}")
```

### 9.3 返回状态说明

- `interrupt`：`{"status":"interrupt","thread_id":"...","question":"...","missing_info":[...],"missing_attractions":[...]}`
- `done`：`{"status":"done","thread_id":"...","result":{...TripState...}}`
- `rejected`：预清洗未通过，HTTP 400，`{"status":"rejected","reason":"..."}`
- `error`：HTTP 400/404/409/500，`{"status":"error","reason":"..."}`

> Windows 下用 `curl -d '{"query":"中文..."}'` 可能因控制台编码把中文发成乱码，建议使用上面的 Python `requests` 示例（或 `curl --data-binary @utf8.json`）。

---

## 10. 日志查看

业务日志在 `data/app.log`（UTF-8）：

```powershell
Get-Content data/app.log -Tail 50 -Encoding UTF8
```

常见日志标记：

| 标记 | 含义 |
| :--- | :--- |
| `query_clean` | 预清洗结果：原始输入、清洗后文本、是否通过、拒绝原因 |
| `amap_pois` / `amap_weather` | 高德拉取结果（页数/条数/预报天数） |
| `llm_structured` | 结构化输出耗时、尝试次数、失败/修复/放弃 |
| `analyst done` / `interrupt` | 提取要素、默认值、缺失追问 |
| `planner start/done` | 候选来源、必去景点、重试原因、最终每日景点 |
| `tool_calling` / `llm_tool_round` / `tool_call` | tool-calling 开关、每轮工具请求数、工具名/参数/耗时/成功失败、是否回退确定性流程 |
| `supervisor` | 自主路由每步决策（合法集合、next、reason）、拒绝/回退、最大步数触发 |
| `reflection` | 校验失败反思记录（失败原因、已尝试景点、工具摘要、修正建议）、重复跳过 |
| `memory_hints` / `memory_hit` / `remember_trip` / `memory_writer` | 偏好记忆读取、补全哪些字段、成功写入、跳过（非 PASS） |
| `tool_degrade` | 工具降级：高德失败回退种子库、搜索无结果放宽偏好/简化关键词、回退模板 |
| `booker done` | 酒店 Top3、三种交通班次 |
| `budgeter done` / `validator done` | 费用汇总、校验裁决与重试计数 |
| `route` | 条件边走向（`planner` / `end`） |
| `api_plan` / `api_resume` / `api_history` / `api_delete_history` | 接口结果与耗时 |

---

## 11. 校验与重试规则

校验员（纯规则）检查以下项目，任一不满足则 `FAIL` 并写明原因：

1. 行程覆盖第 1..days 天且每天有安排。
2. 景点在景点库中存在且不在当日闭馆日。
3. 全行程景点不重复。
4. 用户指定必去景点（`must_visit`）全部出现；指定日期安排（`scheduled_visits`）的景点落在对应天。
5. 需要住宿时酒店选项齐全，交通方案非空。
6. `cost_summary` 与 `calculate_budget` 复算一致（容差 0.01 元）。
7. 总费用不超过预算（预算不限时跳过）。

`FAIL` 后 `retry_count + 1` 并打回 planner 重新规划（携带失败原因）；达到 3 次强制结束，输出当前妥协方案并写入 `final_warning`。

---

## 12. 常见问题（FAQ）

**Q1：生成很慢或超时？**  
先确认 Ollama 已加载模型（`ollama ps`），首次请求含模型冷启动；确认 `.env` 中 `LLM_TIMEOUT` 足够；查看 `data/app.log` 中 `llm_structured` 记录的耗时与失败信息。

**Q2：高德数据没生效？**  
检查 `.env` 的 `AMAP_KEY` 是否为高德「Web 服务」Key 且开通了地理编码/多边形搜索/天气预报；查看日志 `amap_fail` / `amap_error`（如 `INVALID_USER_KEY`、权限不足）；无 key 会自动使用种子库/模板。

**Q3：提示景点不存在？**  
离线种子库（第一数据源 Overture → 第二数据源 OSM）与高德均没有匹配项。可换标准名称、或回复“继续”忽略后正常生成；也可重建更完整的种子库（见第 6 节）。

**Q4：种子库文件丢了/没下载？**  
不重建也能运行（退化为高德 + 模板景点）；需要离线数据时按第 6 节生成 `data/attractions_seed.json`。

**Q5：如何清空历史会话？**  
页面逐条删除，或停止服务后删除 `data/checkpoints.db*`（会清空全部会话）。跨会话偏好记忆存于 `data/memory.db`，删除该文件（或设 `USER_MEMORY_ENABLED=false`）即可清空/关闭记忆。

**Q6：修改端口/切换内存模式跑测试？**  
`.env` 中改 `FLASK_PORT`；或临时 `CHECKPOINTER_BACKEND=memory` 启动，不落盘 checkpoint。

**Q7：生成过程中删不了当前会话？**  
设计如此：正在生成的会话删除会与写入冲突，接口返回 409；其他历史会话可正常删除。

**Q8：PDF 是服务端生成的吗？**  
不是，调用浏览器打印并选择“另存为 PDF”，打印样式只保留右侧行程面板。

---

## 13. 手动验收清单

- [ ] `GET /api/health` 返回 `{"status":"ok",...}`
- [ ] 完整需求能生成方案，右侧标题显示 `xx地 · x日 · x人游`
- [ ] 缺出发地/预算时返回追问，补充后同一 `thread_id` 能继续
- [ ] 说“随便推荐”能随机出约 300km 城市；未提天数/人数得到 5 天 / 1 人
- [ ] “预算充足”后显示预算不限且不触发超支重试
- [ ] 指定必去景点被排进行程；不存在的景点会提示用户
- [ ] “第三天去某景点”被排在第 3 天且全行程只出现一次
- [ ] 交通 Tab 切换火车/飞机/船，票价与耗时随距离变化
- [ ] 费用/酒店/交通子框点击框内放大并显示小字说明
- [ ] 历史会话可恢复、删除、转为 PDF；生成中可删除其他会话
- [ ] `data/app.log` 记录完整链路（query_clean → 各节点 → validator → api_plan）
