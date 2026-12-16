// ---- Config ----
// 与后端同源：data.html 由 Flask 托管（127.0.0.1:5000），接口用相对路径
const API_BASE = "";
const SVG_NS = "http://www.w3.org/2000/svg";
const STYLE_PALETTE = [
    "#2563eb", "#10b981", "#f59e0b", "#8b5cf6", "#ef4444",
    "#06b6d4", "#ec4899", "#84cc16", "#f97316", "#64748b"
];
const SANKEY_WIDTH = 860;                // 桑基图 viewBox 宽度
const SANKEY_PADDING_X = 24;             // 桑基图左右内边距
const SANKEY_TOP_PAD = 30;               // 桑基图顶部标题留白
const SANKEY_NODE_WIDTH = 150;           // 桑基图节点固定宽度
const SANKEY_NODE_HEIGHT = 36;           // 桑基图节点固定高度（左侧地名框与右侧风格框统一）
const SANKEY_NODE_GAP = 16;              // 同列节点间距
const SANKEY_MIN_LINK_WIDTH = 2;         // 连线最小宽度（px）
const SANKEY_MAX_LINK_WIDTH = 36;        // 连线最大宽度（px，按最大连线归一化后上限固定）
const SANKEY_HIT_STROKE_WIDTH = 16;      // 线条透明命中区最小宽度（细线也容易悬停）
const PAGE_SIZE = 50;                    // 表格每页条数
const TOAST_DURATION_MS = 2600;          // 提示 toast 自动消失时间
const DELETE_CONFIRM_TIMEOUT_MS = 4000;  // 二次点击确认删除的有效窗口
const FIELD_MAX_LEN = 120;               // 与服务端 VIZ_FIELD_MAX_LEN 一致
const NAME_COLLATOR = new Intl.Collator("zh-Hans-CN", { numeric: true, sensitivity: "base" });  // 中文按拼音 A-Z、英文按字母 A-Z
const SOURCE_SHORT = {
    overture_places: "第一数据源",
    osm: "第二数据源",
    manual: "手动新增"
};
const SOURCE_CLASS = {
    overture_places: "source-overture",
    osm: "source-osm",
    manual: "source-manual"
};

// ---- 状态 ----
const vizState = {
    items: [],
    sourceFilter: "",
    sankey: { locations: [], style: "", sort: "count" },
    editingId: null,
    pendingDeleteId: null,
    deleteTimer: null,
    toastTimer: null,
    search: "",
    styleFilter: "",
    page: 1,
    styleColors: new Map()
};

// ---- DOM 工具 ----
function $(id) {
    return document.getElementById(id);
}

function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
}

function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
}

function svgEl(tag, attrs, text) {
    const node = document.createElementNS(SVG_NS, tag);
    Object.entries(attrs || {}).forEach(([key, value]) => node.setAttribute(key, String(value)));
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
}

function truncateLabel(text, maxLen) {
    const value = String(text || "");
    return value.length > maxLen ? value.slice(0, maxLen - 1) + "…" : value;
}

// 中文优先（含汉字的排前面），其次 A-Z：中文按拼音、英文按字母
function hasCjk(text) {
    return /[\u3400-\u9fff\uf900-\ufaff]/.test(String(text || ""));
}

function compareText(a, b) {
    const groupA = hasCjk(a) ? 0 : 1;
    const groupB = hasCjk(b) ? 0 : 1;
    if (groupA !== groupB) return groupA - groupB;
    return NAME_COLLATOR.compare(String(a || ""), String(b || ""));
}

// 景点顺序：城市 A-Z（中文城市优先），再景点 A-Z（同城中文景点优先）
function sortItems(items) {
    return items.sort((a, b) =>
        compareText(a.location, b.location) ||
        compareText(a.name, b.name) ||
        compareText(a.style, b.style) ||
        String(a.id).localeCompare(String(b.id)));
}

function showToast(message, isError) {
    const toast = $("toast");
    toast.textContent = message;
    toast.className = "toast" + (isError ? " error" : "");
    toast.hidden = false;
    clearTimeout(vizState.toastTimer);
    vizState.toastTimer = setTimeout(() => { toast.hidden = true; }, TOAST_DURATION_MS);
}

function setStatus(text) {
    $("statusLine").textContent = text;
}

// ---- API ----
async function apiRequest(path, options) {
    const opts = Object.assign({ headers: { "Content-Type": "application/json" } }, options || {});
    const resp = await fetch(API_BASE + path, opts);
    let data = {};
    try {
        data = await resp.json();
    } catch (err) {
        data = {};
    }
    if (!resp.ok || data.status === "error") {
        throw new Error(data.reason || ("请求失败（HTTP " + resp.status + "）"));
    }
    return data;
}

// ---- 数据筛选与统计 ----
function getSourceItems() {
    if (!vizState.sourceFilter) return vizState.items;
    return vizState.items.filter((it) => it.source === vizState.sourceFilter);
}

function getSankeyItems() {
    const selected = vizState.sankey.locations;
    if (!selected.length) return [];
    const selectedSet = new Set(selected);
    let items = getSourceItems().filter((it) => selectedSet.has(it.location));
    if (vizState.sankey.style) {
        items = items.filter((it) => it.style === vizState.sankey.style);
    }
    return items;
}

function countBy(items, key) {
    const counts = new Map();
    items.forEach((it) => {
        const value = it[key];
        counts.set(value, (counts.get(value) || 0) + 1);
    });
    return counts;
}

function sortedEntries(map, sortMode) {
    const entries = Array.from(map.entries());
    if (sortMode === "name") {
        return entries.sort((a, b) => compareText(a[0], b[0]));
    }
    return entries.sort((a, b) => (b[1] - a[1]) || compareText(a[0], b[0]));
}

function rebuildStyleColors() {
    const styles = Array.from(new Set(vizState.items.map((it) => it.style))).sort(compareText);
    vizState.styleColors = new Map(styles.map((style, idx) => [style, STYLE_PALETTE[idx % STYLE_PALETTE.length]]));
}

function colorForStyle(style) {
    return vizState.styleColors.get(style) || OTHER_COLOR;
}

// ---- 顶部统计 ----
function renderSourceStats() {
    const counts = countBy(vizState.items, "source");
    const total = vizState.items.length.toLocaleString();
    const first = (counts.get("overture_places") || 0).toLocaleString();
    const second = (counts.get("osm") || 0).toLocaleString();
    const manual = (counts.get("manual") || 0).toLocaleString();
    $("sourceStats").textContent = "共 " + total + " 条：第一数据源 " + first + " / 第二数据源 " + second + " / 手动新增 " + manual;
}

function renderKpis(sourceItems) {
    $("kpiTotal").textContent = sourceItems.length.toLocaleString();
    $("kpiLocations").textContent = new Set(sourceItems.map((it) => it.location)).size.toLocaleString();
    $("kpiStyles").textContent = new Set(sourceItems.map((it) => it.style)).size.toLocaleString();
}

// ---- 风格分布：环形图 + 图例 ----
function renderStyleChart(sourceItems) {
    const box = $("styleChart");
    clear(box);
    const entries = sortedEntries(countBy(sourceItems, "style"));
    if (!entries.length) {
        box.appendChild(el("p", "empty", "暂无数据"));
        return;
    }
    const total = entries.reduce((sum, entry) => sum + entry[1], 0);
    const wrap = el("div", "donut-wrap");
    const size = 230;
    const cx = 115;
    const cy = 115;
    const radius = 78;
    const strokeWidth = 30;
    const circumference = 2 * Math.PI * radius;
    const svg = svgEl("svg", {
        viewBox: "0 0 " + size + " " + size,
        class: "donut-svg",
        role: "img",
        "aria-label": "风格分布环形图"
    });
    svg.appendChild(svgEl("circle", {
        cx: cx, cy: cy, r: radius, fill: "none", stroke: "#e2e8f0", "stroke-width": strokeWidth
    }));
    let offset = 0;
    entries.forEach(([style, count]) => {
        const fraction = count / total;
        const length = fraction * circumference;
        const dash = Math.max(length - 1.5, 0.5);
        const circle = svgEl("circle", {
            cx: cx, cy: cy, r: radius, fill: "none", stroke: colorForStyle(style),
            "stroke-width": strokeWidth,
            "stroke-dasharray": dash + " " + circumference,
            "stroke-dashoffset": -offset,
            transform: "rotate(-90 " + cx + " " + cy + ")"
        });
        circle.appendChild(svgEl("title", {}, style + "：" + count.toLocaleString() + " 个（" + (fraction * 100).toFixed(1) + "%）"));
        svg.appendChild(circle);
        offset += length;
    });
    svg.appendChild(svgEl("text", {
        x: cx, y: cy - 2, "text-anchor": "middle", "font-size": 26, "font-weight": 700, fill: "#0f172a"
    }, total.toLocaleString()));
    svg.appendChild(svgEl("text", {
        x: cx, y: cy + 18, "text-anchor": "middle", "font-size": 12, fill: "#64748b"
    }, "景点总数"));
    wrap.appendChild(svg);

    const legend = el("ul", "donut-legend");
    entries.forEach(([style, count]) => {
        const li = el("li");
        const swatch = el("span", "legend-swatch");
        swatch.style.background = colorForStyle(style);
        li.appendChild(swatch);
        li.appendChild(el("span", "legend-name", style));
        li.appendChild(el("span", "legend-count", count.toLocaleString() + " · " + (count / total * 100).toFixed(1) + "%"));
        legend.appendChild(li);
    });
    wrap.appendChild(legend);
    box.appendChild(wrap);
}

// ---- 地点分布：全部地点横向柱状图（容器内滚动） ----
function renderLocationChart(sourceItems) {
    const box = $("locationChart");
    clear(box);
    const entries = sortedEntries(countBy(sourceItems, "location"));
    if (!entries.length) {
        box.appendChild(el("p", "empty", "暂无数据"));
        return;
    }
    const maxCount = entries[0][1];
    const width = 640;
    const rowHeight = 28;
    const topPad = 6;
    const labelWidth = 120;
    const valueWidth = 64;
    const barArea = width - labelWidth - valueWidth - 10;
    const height = topPad * 2 + entries.length * rowHeight;
    const svg = svgEl("svg", {
        viewBox: "0 0 " + width + " " + height,
        role: "img",
        "aria-label": "地点分布柱状图"
    });
    entries.forEach(([location, count], idx) => {
        const y = topPad + idx * rowHeight;
        const barHeight = 16;
        const barY = y + (rowHeight - barHeight) / 2;
        const barWidth = Math.max(2, (count / maxCount) * barArea);
        svg.appendChild(svgEl("text", {
            x: labelWidth - 10, y: y + rowHeight / 2 + 4, "text-anchor": "end",
            "font-size": 12, fill: "#334155"
        }, truncateLabel(location, 9)));
        const rect = svgEl("rect", {
            x: labelWidth, y: barY, width: barWidth, height: barHeight, rx: 4,
            fill: idx === 0 ? "#1d4ed8" : "#60a5fa"
        });
        rect.appendChild(svgEl("title", {}, location + "：" + count.toLocaleString() + " 个景点"));
        svg.appendChild(rect);
        svg.appendChild(svgEl("text", {
            x: labelWidth + barWidth + 8, y: y + rowHeight / 2 + 4,
            "font-size": 12, fill: "#475569", "font-weight": 600
        }, count.toLocaleString()));
    });
    box.appendChild(svg);
    box.scrollTop = 0;
}

// ---- 地点 → 风格 桑基图（输入地点后显示；带宽按数量等比） ----
function buildSankeyData(items) {
    const styleCounts = countBy(items, "style");
    const sortMode = vizState.sankey.sort;
    const linkCounts = new Map();
    const usedLocations = new Set();
    items.forEach((it) => {
        usedLocations.add(it.location);
        const key = it.location + "\u0000" + it.style;
        linkCounts.set(key, (linkCounts.get(key) || 0) + 1);
    });
    const leftTotals = new Map();
    const links = [];
    linkCounts.forEach((count, key) => {
        const parts = key.split("\u0000");
        links.push({ source: parts[0], target: parts[1], count: count });
        leftTotals.set(parts[0], (leftTotals.get(parts[0]) || 0) + count);
    });
    const left = Array.from(usedLocations).sort((a, b) => {
        if (sortMode === "name") return compareText(a, b);
        return ((leftTotals.get(b) || 0) - (leftTotals.get(a) || 0)) || compareText(a, b);
    });
    const right = Array.from(new Set(styleCounts.keys())).sort((a, b) => {
        if (sortMode === "name") return compareText(a, b);
        return ((styleCounts.get(b) || 0) - (styleCounts.get(a) || 0)) || compareText(a, b);
    });
    return { left: left, right: right, links: links, leftTotals: leftTotals, styleCounts: styleCounts };
}

function showSankeyTooltip(text, event) {
    const tip = $("sankeyTooltip");
    tip.textContent = text;
    tip.hidden = false;
    moveSankeyTooltip(event);
}

function moveSankeyTooltip(event) {
    const tip = $("sankeyTooltip");
    if (!tip || tip.hidden) return;
    tip.style.left = (event.clientX + 14) + "px";
    tip.style.top = (event.clientY + 14) + "px";
}

function hideSankeyTooltip() {
    const tip = $("sankeyTooltip");
    if (tip) tip.hidden = true;
}

function bindSankeyTooltip(target, text) {
    target.addEventListener("mouseenter", (event) => showSankeyTooltip(text, event));
    target.addEventListener("mousemove", moveSankeyTooltip);
    target.addEventListener("mouseleave", hideSankeyTooltip);
}

function renderSankeyChips() {
    const box = $("sankeyChips");
    clear(box);
    if (!vizState.sankey.locations.length) {
        box.appendChild(el("span", "chips-empty", "未选择地点"));
        return;
    }
    vizState.sankey.locations.forEach((location) => {
        const chip = el("span", "chip");
        chip.appendChild(el("span", "chip-text", location));
        const removeBtn = el("button", "chip-remove", "×");
        removeBtn.type = "button";
        removeBtn.title = "移除 " + location;
        removeBtn.setAttribute("aria-label", "移除 " + location);
        removeBtn.addEventListener("click", () => removeSankeyLocation(location));
        chip.appendChild(removeBtn);
        box.appendChild(chip);
    });
}

function addSankeyLocation() {
    const input = $("sankeyLocationInput");
    const raw = input.value.trim();
    if (!raw) return;
    const available = new Set(getSourceItems().map((it) => it.location));
    let matched = available.has(raw) ? raw : null;
    if (!matched) {
        const lower = raw.toLowerCase();
        const found = Array.from(available).find((loc) => loc.toLowerCase() === lower);
        if (found) matched = found;
    }
    if (!matched) {
        showToast("未找到地点：" + raw + "（请从输入建议中选择）", true);
        return;
    }
    if (!vizState.sankey.locations.includes(matched)) {
        vizState.sankey.locations.push(matched);
        renderSankeyChips();
        renderSankeyChart();
        setStatus("桑基图已添加地点：" + matched);
    }
    input.value = "";
    input.focus();
}

function removeSankeyLocation(location) {
    vizState.sankey.locations = vizState.sankey.locations.filter((loc) => loc !== location);
    renderSankeyChips();
    renderSankeyChart();
}

function renderSankeyChart() {
    const box = $("sankeyChart");
    clear(box);
    hideSankeyTooltip();
    if (!vizState.sankey.locations.length) {
        box.appendChild(el("p", "empty", "请输入地点并点击“添加”（或回车）后显示该地点的桑基图，可添加多个地点"));
        return;
    }
    const data = buildSankeyData(getSankeyItems());
    if (!data.links.length) {
        box.appendChild(el("p", "empty", "所选地点在当前筛选条件下暂无数据"));
        return;
    }
    const width = SANKEY_WIDTH;
    const topPad = SANKEY_TOP_PAD;
    const nodeWidth = SANKEY_NODE_WIDTH;
    const nodeHeight = SANKEY_NODE_HEIGHT;
    const nodeGap = SANKEY_NODE_GAP;
    const leftX = SANKEY_PADDING_X;
    const rightX = width - SANKEY_PADDING_X - nodeWidth;
    const leftHeight = data.left.length * nodeHeight + (data.left.length - 1) * nodeGap;
    const rightHeight = data.right.length * nodeHeight + (data.right.length - 1) * nodeGap;
    const height = Math.max(leftHeight, rightHeight) + topPad * 2;
    const leftPos = new Map();
    const rightPos = new Map();
    let cursorY = topPad + (height - topPad * 2 - leftHeight) / 2;
    data.left.forEach((loc) => {
        leftPos.set(loc, { x: leftX, y: cursorY, w: nodeWidth, h: nodeHeight });
        cursorY += nodeHeight + nodeGap;
    });
    cursorY = topPad + (height - topPad * 2 - rightHeight) / 2;
    data.right.forEach((style) => {
        rightPos.set(style, { x: rightX, y: cursorY, w: nodeWidth, h: nodeHeight });
        cursorY += nodeHeight + nodeGap;
    });

    const maxLink = Math.max.apply(null, data.links.map((link) => link.count).concat([1]));
    const svg = svgEl("svg", {
        viewBox: "0 0 " + width + " " + height,
        role: "img",
        "aria-label": "地点与风格关系桑基图"
    });
    // 先画连线（位于节点下方）：线宽按数量线性比例，封顶于 SANKEY_MAX_LINK_WIDTH
    data.links.slice().sort((a, b) => b.count - a.count).forEach((link) => {
        const lp = leftPos.get(link.source);
        const rp = rightPos.get(link.target);
        const x1 = lp.x + lp.w;
        const y1 = lp.y + lp.h / 2;
        const x2 = rp.x;
        const y2 = rp.y + rp.h / 2;
        const midX = (x1 + x2) / 2;
        const rawWidth = (link.count / maxLink) * SANKEY_MAX_LINK_WIDTH;
        const linkWidth = Math.max(SANKEY_MIN_LINK_WIDTH, Math.min(SANKEY_MAX_LINK_WIDTH, rawWidth));
        const color = colorForStyle(link.target);
        const curveD = "M " + x1 + " " + y1 + " C " + midX + " " + y1 + ", " + midX + " " + y2 + ", " + x2 + " " + y2;
        const visible = svgEl("path", {
            d: curveD,
            fill: "none",
            stroke: color,
            "stroke-width": linkWidth,
            "stroke-opacity": 0.42,
            "stroke-linecap": "round"
        });
        const hit = svgEl("path", {
            d: curveD,
            fill: "none",
            stroke: "transparent",
            "stroke-width": Math.max(SANKEY_HIT_STROKE_WIDTH, linkWidth + 4),
            "pointer-events": "stroke"
        });
        const group = svgEl("g", { class: "sankey-link" });
        group.appendChild(visible);
        group.appendChild(hit);
        bindSankeyTooltip(group, link.source + " → " + link.target + "：" + link.count.toLocaleString() + " 个景点");
        svg.appendChild(group);
    });

    data.left.forEach((loc) => {
        const p = leftPos.get(loc);
        const group = svgEl("g");
        group.appendChild(svgEl("rect", {
            x: p.x, y: p.y, width: p.w, height: p.h, rx: 7, fill: "#1e40af"
        }));
        group.appendChild(svgEl("text", {
            x: p.x + p.w / 2, y: p.y + p.h / 2 + 4, "text-anchor": "middle", "font-size": 12, fill: "#fff", "font-weight": 600
        }, truncateLabel(loc, 9)));
        bindSankeyTooltip(group, loc + "：" + (data.leftTotals.get(loc) || 0).toLocaleString() + " 个景点");
        svg.appendChild(group);
    });

    data.right.forEach((style) => {
        const p = rightPos.get(style);
        const group = svgEl("g");
        group.appendChild(svgEl("rect", {
            x: p.x, y: p.y, width: p.w, height: p.h, rx: 7, fill: colorForStyle(style)
        }));
        group.appendChild(svgEl("text", {
            x: p.x + p.w / 2, y: p.y + p.h / 2 + 4, "text-anchor": "middle", "font-size": 12, fill: "#fff", "font-weight": 600
        }, truncateLabel(style, 9)));
        bindSankeyTooltip(group, style + "：" + (data.styleCounts.get(style) || 0).toLocaleString() + " 个景点");
        svg.appendChild(group);
    });

    svg.appendChild(svgEl("text", { x: leftX, y: 16, "font-size": 11, fill: "#64748b" }, "地点"));
    svg.appendChild(svgEl("text", { x: rightX, y: 16, "font-size": 11, fill: "#64748b" }, "风格"));
    box.appendChild(svg);
    box.scrollTop = 0;
}

// ---- 可编辑表格（分页） ----
function getTableFilteredItems() {
    const base = getSourceItems();
    const keyword = vizState.search.trim().toLowerCase();
    return base.filter((it) => {
        if (vizState.styleFilter && it.style !== vizState.styleFilter) return false;
        if (!keyword) return true;
        return [it.location, it.name, it.style].some((value) => value.toLowerCase().includes(keyword));
    });
}

function renderStyleOptions(sourceItems) {
    const styles = Array.from(new Set(sourceItems.map((it) => it.style))).sort(compareText);
    const select = $("styleFilter");
    clear(select);
    const allOption = el("option", "", "全部风格");
    allOption.value = "";
    select.appendChild(allOption);
    styles.forEach((style) => {
        const option = el("option", "", style);
        option.value = style;
        select.appendChild(option);
    });
    if (vizState.styleFilter && !styles.includes(vizState.styleFilter)) {
        vizState.styleFilter = "";
    }
    select.value = vizState.styleFilter;

    // 桑基图风格下拉
    const sankeyStyle = $("sankeyStyle");
    clear(sankeyStyle);
    const sankeyAll = el("option", "", "全部风格");
    sankeyAll.value = "";
    sankeyStyle.appendChild(sankeyAll);
    styles.forEach((style) => {
        const option = el("option", "", style);
        option.value = style;
        sankeyStyle.appendChild(option);
    });
    if (vizState.sankey.style && !styles.includes(vizState.sankey.style)) {
        vizState.sankey.style = "";
    }
    sankeyStyle.value = vizState.sankey.style;

    // 桑基图地点输入建议（中文优先、A-Z 排序）
    const locations = Array.from(new Set(sourceItems.map((it) => it.location))).sort(compareText);
    const locationDatalist = $("sankeyLocationOptions");
    clear(locationDatalist);
    locations.forEach((location) => {
        const option = document.createElement("option");
        option.value = location;
        locationDatalist.appendChild(option);
    });
    renderSankeyChips();

    const datalist = $("styleOptions");
    clear(datalist);
    styles.forEach((style) => {
        const option = document.createElement("option");
        option.value = style;
        datalist.appendChild(option);
    });
}

function makeInputCell(inputId, value, placeholder, withStyleList) {
    const td = document.createElement("td");
    const input = document.createElement("input");
    input.className = "cell-input";
    input.id = inputId;
    input.value = value;
    input.placeholder = placeholder;
    input.maxLength = FIELD_MAX_LEN;
    if (withStyleList) input.setAttribute("list", "styleOptions");
    td.appendChild(input);
    return td;
}

function makeSourceCell(item) {
    const td = document.createElement("td");
    const label = SOURCE_SHORT[item.source] || item.source || "未知";
    const badge = el("span", "source-badge " + (SOURCE_CLASS[item.source] || "source-manual"), label);
    badge.title = item.source;
    td.appendChild(badge);
    return td;
}

function renderTable() {
    const tbody = $("tableBody");
    clear(tbody);
    const list = getTableFilteredItems();
    const totalPages = Math.max(1, Math.ceil(list.length / PAGE_SIZE));
    if (vizState.page > totalPages) vizState.page = totalPages;
    if (vizState.page < 1) vizState.page = 1;
    const start = (vizState.page - 1) * PAGE_SIZE;
    const pageItems = list.slice(start, start + PAGE_SIZE);
    $("tableEmpty").hidden = list.length > 0;
    pageItems.forEach((item, idx) => {
        const tr = document.createElement("tr");
        const editing = vizState.editingId === item.id;
        if (editing) tr.className = "editing";
        tr.appendChild(el("td", "col-index", String(start + idx + 1)));
        if (editing) {
            tr.appendChild(makeInputCell("edit-location-" + item.id, item.location, "地点名字", false));
            tr.appendChild(makeInputCell("edit-name-" + item.id, item.name, "景点名", false));
            tr.appendChild(makeInputCell("edit-style-" + item.id, item.style, "风格", true));
            tr.appendChild(makeSourceCell(item));
            const actions = el("td", "col-actions");
            const group = el("div", "action-group");
            const saveBtn = el("button", "btn btn-primary btn-sm", "保存");
            saveBtn.type = "button";
            saveBtn.addEventListener("click", () => saveEdit(item.id));
            const cancelBtn = el("button", "btn btn-sm", "取消");
            cancelBtn.type = "button";
            cancelBtn.addEventListener("click", () => {
                vizState.editingId = null;
                renderTable();
            });
            group.appendChild(saveBtn);
            group.appendChild(cancelBtn);
            actions.appendChild(group);
            tr.appendChild(actions);
        } else {
            const locTd = el("td", "", item.location);
            locTd.title = item.location;
            const nameTd = el("td", "", item.name);
            nameTd.title = item.name;
            tr.appendChild(locTd);
            tr.appendChild(nameTd);
            const styleTd = document.createElement("td");
            const badge = el("span", "style-badge", item.style);
            badge.style.background = colorForStyle(item.style);
            styleTd.appendChild(badge);
            tr.appendChild(styleTd);
            tr.appendChild(makeSourceCell(item));
            const actions = el("td", "col-actions");
            const group = el("div", "action-group");
            const editBtn = el("button", "btn btn-sm", "编辑");
            editBtn.type = "button";
            editBtn.addEventListener("click", () => {
                vizState.editingId = item.id;
                vizState.pendingDeleteId = null;
                renderTable();
            });
            const deleting = vizState.pendingDeleteId === item.id;
            const delBtn = el("button", "btn btn-danger btn-sm", deleting ? "确认删除？" : "删除");
            delBtn.type = "button";
            delBtn.addEventListener("click", () => requestDelete(item.id));
            group.appendChild(editBtn);
            group.appendChild(delBtn);
            actions.appendChild(group);
            tr.appendChild(actions);
        }
        tbody.appendChild(tr);
    });

    $("pageInfo").textContent = list.length
        ? "第 " + vizState.page + " / " + totalPages + " 页 · 共 " + list.length.toLocaleString() + " 条（每页 " + PAGE_SIZE + " 条）"
        : "共 0 条";
    $("prevPage").disabled = vizState.page <= 1;
    $("nextPage").disabled = vizState.page >= totalPages;
}

async function saveEdit(id) {
    const payload = {
        location: $("edit-location-" + id).value.trim(),
        name: $("edit-name-" + id).value.trim(),
        style: $("edit-style-" + id).value.trim()
    };
    if (!payload.location || !payload.name || !payload.style) {
        showToast("地点名字、景点名、风格均不能为空", true);
        return;
    }
    try {
        const data = await apiRequest("/api/viz/attractions/" + encodeURIComponent(id), {
            method: "PUT",
            body: JSON.stringify(payload)
        });
        const idx = vizState.items.findIndex((it) => it.id === id);
        if (idx >= 0) vizState.items[idx] = data.item;
        sortItems(vizState.items);
        vizState.editingId = null;
        showToast("已保存修改");
        renderAll();
        setStatus("已保存修改：" + data.item.location + " · " + data.item.name + " · " + data.item.style);
    } catch (err) {
        showToast("保存失败：" + err.message, true);
    }
}

function requestDelete(id) {
    if (vizState.pendingDeleteId === id) {
        clearTimeout(vizState.deleteTimer);
        vizState.pendingDeleteId = null;
        deleteItem(id);
        return;
    }
    vizState.pendingDeleteId = id;
    clearTimeout(vizState.deleteTimer);
    vizState.deleteTimer = setTimeout(() => {
        vizState.pendingDeleteId = null;
        renderTable();
    }, DELETE_CONFIRM_TIMEOUT_MS);
    renderTable();
}

async function deleteItem(id) {
    const target = vizState.items.find((it) => it.id === id);
    try {
        await apiRequest("/api/viz/attractions/" + encodeURIComponent(id), { method: "DELETE" });
        vizState.items = vizState.items.filter((it) => it.id !== id);
        if (vizState.editingId === id) vizState.editingId = null;
        showToast("已删除");
        renderAll();
        setStatus("已删除：" + (target ? target.location + " · " + target.name : id));
    } catch (err) {
        showToast("删除失败：" + err.message, true);
    }
}

async function handleAdd(event) {
    event.preventDefault();
    const payload = {
        location: $("newLocation").value.trim(),
        name: $("newName").value.trim(),
        style: $("newStyle").value.trim()
    };
    if (!payload.location || !payload.name || !payload.style) {
        showToast("请填写地点名字、景点名和风格", true);
        return;
    }
    try {
        const data = await apiRequest("/api/viz/attractions", {
            method: "POST",
            body: JSON.stringify(payload)
        });
        vizState.items.push(data.item);
        sortItems(vizState.items);
        if (vizState.sourceFilter && vizState.sourceFilter !== "manual") {
            vizState.sourceFilter = "";
            $("sourceFilter").value = "";
        }
        $("newLocation").value = "";
        $("newName").value = "";
        $("newStyle").value = "";
        showToast("已新增景点");
        renderAll();
        setStatus("已新增：" + data.item.location + " · " + data.item.name + " · " + data.item.style);
        $("newLocation").focus();
    } catch (err) {
        showToast("新增失败：" + err.message, true);
    }
}

// ---- 汇总渲染 ----
function renderAll() {
    rebuildStyleColors();
    const sourceItems = getSourceItems();
    renderSourceStats();
    renderStyleOptions(sourceItems);
    renderKpis(sourceItems);
    renderStyleChart(sourceItems);
    renderLocationChart(sourceItems);
    renderSankeyChart();
    renderTable();
}

async function loadData() {
    setStatus("正在加载数据…");
    try {
        const data = await apiRequest("/api/viz/attractions");
        vizState.items = sortItems(data.items || []);
        renderAll();
        setStatus("数据已加载，共 " + vizState.items.length.toLocaleString() + " 条 · " + new Date().toLocaleTimeString());
    } catch (err) {
        showToast("加载失败：" + err.message, true);
        setStatus("加载失败：" + err.message);
    }
}

document.addEventListener("DOMContentLoaded", () => {
    $("addForm").addEventListener("submit", handleAdd);
    $("sourceFilter").addEventListener("change", (event) => {
        vizState.sourceFilter = event.target.value;
        vizState.page = 1;
        vizState.editingId = null;
        vizState.pendingDeleteId = null;
        renderAll();
    });
    $("sankeyAddLocation").addEventListener("click", addSankeyLocation);
    $("sankeyLocationInput").addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
            event.preventDefault();
            addSankeyLocation();
        }
    });
    $("sankeyStyle").addEventListener("change", (event) => {
        vizState.sankey.style = event.target.value;
        renderSankeyChart();
    });
    $("sankeySort").addEventListener("change", (event) => {
        vizState.sankey.sort = event.target.value;
        renderSankeyChart();
    });
    $("searchInput").addEventListener("input", (event) => {
        vizState.search = event.target.value;
        vizState.page = 1;
        vizState.editingId = null;
        renderTable();
    });
    $("styleFilter").addEventListener("change", (event) => {
        vizState.styleFilter = event.target.value;
        vizState.page = 1;
        vizState.editingId = null;
        renderTable();
    });
    $("prevPage").addEventListener("click", () => {
        if (vizState.page > 1) {
            vizState.page -= 1;
            vizState.editingId = null;
            vizState.pendingDeleteId = null;
            renderTable();
        }
    });
    $("nextPage").addEventListener("click", () => {
        vizState.page += 1;
        vizState.editingId = null;
        vizState.pendingDeleteId = null;
        renderTable();
    });
    loadData();
});
