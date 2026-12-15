# FRONTEND_DESIGN.md - Flask_Web 前端页面设计（待选模板后实现）

## 1. 定位
`Flask_Web/` 单页应用（原生 HTML/CSS/JS，样式与脚本已分别切出到 `style.css`、`app.js`），只调用后端 JSON API，不承载业务逻辑。
**端口对齐**：由 Flask 直接托管 `Flask_Web` 静态目录（`GET /` 返回 `index.html`），前端与 API 同源同端口（默认 `127.0.0.1:5000`），`app.js` 中 `API_BASE = ""` 使用相对路径访问 `/api/*`，无需单独前端端口或 CORS；健康检查接口为 `GET /api/health`。

## 2. 交互状态机
1. **输入态**：输入框 + 「生成方案」按钮。
2. **追问态**：调用 `POST /api/plan`（或 `/api/resume`）返回 `status: interrupt` → 展示 `question` 气泡和输入框，继续 `POST /api/resume`；可多轮。
3. **生成中**：`status: running` 或请求等待中，展示五节点进度提示（分析→规划→比价→核算→校验）。
4. **完成态**：`status: done` → 渲染结果；`final_warning` 非空时置顶警告横幅。
5. **拒绝/错误态**：`status: rejected/error` → 展示 `reason`，允许修改后重试。
6. **侧边栏历史对话**：`GET /api/history` 从 checkpointer 枚举会话（标题、状态、更新时间），点击调用 `GET /api/status/<thread_id>` 恢复对话与右侧面板；新会话完成/追问后自动刷新列表。每条历史项右下角有 `⋯` 操作菜单：**转为 PDF**（打开该方案后调用浏览器打印，打印样式只保留右侧面板）、**删除**（确认后调用 `DELETE /api/history/<thread_id>` 删除会话 checkpoint）。

## 3. 结果区模块（对应 TripState 字段）
- **行程摘要条**：右侧标题显示「xx地 · x日 · x人游」，并展示日期范围、预算（预算不限时显示“预算不限”）、偏好标签。
- **每日行程时间轴**：`daily_plan` → 按天卡片，每条 `time / name / activity / duration_hours`。
- **酒店 Top3**：`hotel_options` 卡片（名称、房型、每晚价、总价、评分、距离）。
- **交通方案**：`transport_options` 按火车/飞机/船分组，顶部 Tab 可切换，卡片显示班次、起止时间、耗时、座位/舱位与单人票价。
- **右侧子项统一交互**：酒店 Top3、交通方案、预算分项的每个子框统一为上下结构（标题 / 小字说明 / 金额）；默认只显示标题和金额，点击后框内等效放大（`translateY + scale` 平滑过渡）并淡入小字说明，再次点击或点击同组其他子框收起/切换，不改变外层网格或列表排版。
- **校验结果**：`validation_result`（PASS/FAIL）+ `validation_reason`；`retry_count` 次数提示。

## 4. 页面布局（模板无关的骨架）
- 顶部栏：标题 + 会话状态徽标（进行中/待补充/已完成）。
- 主区：左侧对话与输入（占 40%），右侧结果面板（占 60%；移动端上下堆叠）。
- 结果面板内顺序：警告横幅 → 行程摘要 → 每日时间轴 → 预算汇总 → 酒店/航班选项 → 校验信息。
