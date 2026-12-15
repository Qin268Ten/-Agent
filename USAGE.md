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
| 磁盘 | 约 3GB 空闲 | 含模型；离线种子库重建还需约 1.5GB |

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

> `.env` 已被 `.gitignore` 忽略，请勿提交到仓库。

---

## 5. 高德 API 说明

本系统使用高德 Web 服务的三个接口（非 JS API）：

1. **地理编码** `geocode/geo`：城市名 → 中心坐标 / adcode。
2. **多边形搜索** `place/polygon`：以城市中心 ±0.12° 矩形范围查询类型 `110000`（风景名胜）POI，取前 4 页（每页 25 条，`extensions=all` 返回评分、营业时间、地址等）。
3. **天气预报** `weather/weatherInfo`：按 adcode 获取未来数日预报，行程日期命中时注入 planner Prompt。

行为说明：
- 高德结果内存缓存 6 小时（按城市）。
- 未配置 `AMAP_KEY` 或请求失败时自动回退离线景点种子库，再回退模板景点。
- 高德营业时间为自由文本，代码会尝试解析 `open_time` / `opentime2`（如“09:00-17:30”“24小时营业”“周一 全天关闭”），解析失败按类别使用默认值。

---

## 6. 离线景点种子库（可选）

仓库不提交 `data/attractions_seed.json`（约 28MB）与原始 parquet，可按需重建：

### 6.1 安装种子构建依赖

```bash
pip install -r requirements-seed.txt
```

### 6.2 下载 Overture places 数据（中国范围，约 1.2GB，耗时较长）

```bash
python -m overturemaps download --bbox=73,18,135,54 -f geoparquet -t place -o data/china_places.parquet --connect_timeout 30 --request_timeout 120
```

### 6.3 构建种子库

```bash
python core/tools/build_attraction_seed.py
```

或在 `data/china_places.parquet` 路径不同的情况下指定参数：

```bash
python core/tools/build_attraction_seed.py --input data/china_places.parquet --output data/attractions_seed.json
```

构建逻辑：
- 地区：CN / HK / MO / TW；置信度 ≥ 0.5；同一城市同名去重；剔除酒店/公寓/停车场等噪声名称。
- taxonomy 白名单映射为 5 类：人文 / 自然 / 艺术 / 亲子 / 城市地标。
- 城市 locality 统一为中文（常见英文城市名映射表）。
- Overture 无票价/营业时间，这些字段按类别估算，并在 `meta.estimated_fields` 标注。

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

### 8.4 右侧结果面板

- **标题**：`xx地 · x日 · x人游`，下方显示人数、预算、日期范围与校验状态。
- **行程总览**：目的地、出发地、天数/人数/预算、偏好、必去景点、费用一句话结论。
- **每日行程**：按 DAY 时间轴展示景点、时间段、活动与时长。
- **酒店 Top3**：点击子框框内放大显示房型/价格/评分/距离。
- **交通方案**：顶部 Tab 切换 火车 / 飞机 / 船，各 3 条班次；点击子框放大显示路线、时间、耗时、座位、距离。
- **费用预估**：两列网格展示交通/住宿/门票/餐饮/市内交通，点击子框框内放大显示小字说明（如“交通 → 火车 G3907”），不改变网格排版。
- **方案校验**：PASS/FAIL、原因与重试次数；达 3 次重试时顶部出现警告横幅，输出妥协方案。
- **导出 PDF**：右侧底部按钮启用后点击，浏览器打印对话框选择“另存为 PDF”，打印样式只保留右侧面板。

### 8.5 侧边栏历史会话

- 自动列出历史会话（标题、状态：待补充 / 已完成 / 已完成·妥协、时间）。
- 点击历史项：恢复该会话的聊天记录与右侧面板，并高亮当前会话。
- 每条历史项右下角 `⋯` 菜单：
  - **转为 PDF**：打开该方案并唤起浏览器打印。
  - **删除**：确认后删除该会话的 checkpoint。
- 生成方案过程中，可以查询历史、删除**其他**历史会话；正在生成的会话本身禁止删除（返回 409 提示）。
- “新建对话”/右上角垃圾桶：清空当前会话视图并刷新历史列表。

### 8.6 深色模式

左下角按钮切换浅色/深色主题，选择会保存到浏览器 `localStorage`。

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
4. 用户指定必去景点（`must_visit`）全部出现。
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
种子库 + 高德确定方圆 12km 内没有匹配项。可换标准名称、或回复“继续”忽略后正常生成；也可重建更完整的种子库（见第 6 节）。

**Q4：种子库文件丢了/没下载？**  
不重建也能运行（退化为高德 + 模板景点）；需要离线数据时按第 6 节生成 `data/attractions_seed.json`。

**Q5：如何清空历史会话？**  
页面逐条删除，或停止服务后删除 `data/checkpoints.db*`（会清空全部会话）。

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
- [ ] 交通 Tab 切换火车/飞机/船，票价与耗时随距离变化
- [ ] 费用/酒店/交通子框点击框内放大并显示小字说明
- [ ] 历史会话可恢复、删除、转为 PDF；生成中可删除其他会话
- [ ] `data/app.log` 记录完整链路（query_clean → 各节点 → validator → api_plan）
