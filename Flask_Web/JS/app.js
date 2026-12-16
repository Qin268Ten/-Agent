// ---- Config ----
// 前后端同端口：页面由 Flask（127.0.0.1:5000）托管，所有 API 用相对路径同源访问
const API_BASE = "";
const WEEKDAY_NAMES = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
const TEXT = {
    ready: "就绪",
    thinking: "处理中…",
    waiting: "待补充",
    done: "已完成",
    failed: "出错",
    thinkingBubble: "正在分析需求并生成方案，请稍候…"
};
const HISTORY_POLL_INTERVAL_MS = 3000;   // 侧边栏历史轮询周期
const HISTORY_IDLE_TICKS = 5;            // 空闲时隔几个周期刷新一次（约 15 秒）

// ---- Tailwind 主题配置（需在 tailwind CDN 脚本之后、页面渲染前执行） ----
tailwind.config = {
    darkMode: "class",
    theme: {
        extend: {
            colors: {
                primary: "#3b82f6",
                accent: "#10b981"
            }
        }
    }
};

// ---- 主题初始化：尽早执行，避免深色模式白屏闪烁 ----
(function initTheme() {
    const savedTheme = localStorage.getItem("theme");
    const systemDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
    const isDark = savedTheme ? savedTheme === "dark" : systemDark;

    document.documentElement.classList.toggle("dark", isDark);
})();

// ---- 会话状态 ----
const chatState = {
    threadId: null,      // 当前会话 thread_id（interrupt 恢复必须携带同一 thread_id）
    mode: "idle",        // idle: 无会话；waiting: 等待用户补充；done: 方案已生成
    busy: false          // 请求进行中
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

function clearChildren(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
}

function scrollChatToBottom() {
    const container = $("chat-container");
    container.scrollTop = container.scrollHeight;
}

function setStatusBadge(text, tone) {
    const badge = $("statusBadge");
    badge.textContent = text;
    badge.className = "hidden sm:inline-block px-2 py-0.5 rounded text-xs " + tone;
}

// ---- 右侧统一交互：点击框内等效放大并平滑显示小字说明（上下结构：标题 / 小字 / 金额） ----
function bindZoomToggle(cell) {
    cell.setAttribute("role", "button");
    cell.setAttribute("tabindex", "0");
    cell.setAttribute("aria-expanded", "false");
    const toggle = () => {
        const parent = cell.parentElement;
        const wasExpanded = cell.classList.contains("zoom-cell-expanded");
        if (parent) {
            parent.querySelectorAll(".zoom-cell-expanded").forEach((other) => {
                other.classList.remove("zoom-cell-expanded");
                other.setAttribute("aria-expanded", "false");
            });
        }
        if (!wasExpanded) {
            cell.classList.add("zoom-cell-expanded");
            cell.setAttribute("aria-expanded", "true");
        }
    };
    cell.addEventListener("click", toggle);
    cell.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            toggle();
        }
    });
}

function makeZoomCell(title, detail, amount) {
    const cell = el("div", "zoom-cell flex flex-col bg-slate-50 dark:bg-slate-800 p-3 rounded-lg border border-slate-100 dark:border-slate-700");
    cell.appendChild(el("div", "zoom-title text-sm font-medium text-slate-800 dark:text-slate-100", title));
    cell.appendChild(el("div", "zoom-detail text-xs text-slate-500 dark:text-slate-400 mt-0.5", detail || "—"));
    cell.appendChild(el("div", "zoom-amount text-sm font-bold text-green-600 dark:text-green-400 mt-1.5", amount));
    bindZoomToggle(cell);
    return cell;
}

// ---- 聊天消息 ----
function appendUserMessage(text) {
    const wrap = el("div", "flex justify-end gap-3");
    const bubble = el("div", "max-w-[80%] md:max-w-[70%] bg-blue-600 text-white px-4 py-3 rounded-2xl rounded-tr-none shadow-sm");
    bubble.appendChild(el("p", "whitespace-pre-wrap", text));
    const avatar = el("div", "w-8 h-8 rounded-full bg-slate-200 dark:bg-slate-700 flex-shrink-0 flex items-center justify-center mt-1");
    avatar.appendChild(el("i", "fa-solid fa-user text-slate-500 dark:text-slate-300 text-xs"));
    wrap.appendChild(bubble);
    wrap.appendChild(avatar);
    $("chat-container").appendChild(wrap);
    scrollChatToBottom();
}

function appendAiMessage(text) {
    const wrap = el("div", "flex gap-3");
    const avatar = el("div", "w-8 h-8 rounded-full bg-gradient-primary flex-shrink-0 flex items-center justify-center mt-1 text-white shadow-sm");
    avatar.appendChild(el("i", "fa-solid fa-robot text-xs"));
    const body = el("div", "max-w-[85%] md:max-w-[75%] min-w-0");
    const bubble = el("div", "bg-white dark:bg-slate-900 px-4 py-3 rounded-2xl rounded-tl-none shadow-sm border border-slate-100 dark:border-slate-800");
    const p = el("p", "whitespace-pre-wrap break-words", text);
    bubble.appendChild(p);
    body.appendChild(bubble);
    wrap.appendChild(avatar);
    wrap.appendChild(body);
    $("chat-container").appendChild(wrap);
    scrollChatToBottom();
    return p;
}

function appendTypingBubble() {
    const wrap = el("div", "flex gap-3");
    wrap.id = "typingBubble";
    const avatar = el("div", "w-8 h-8 rounded-full bg-gradient-primary flex-shrink-0 flex items-center justify-center mt-1 text-white shadow-sm");
    avatar.appendChild(el("i", "fa-solid fa-robot text-xs"));
    const bubble = el("div", "bg-white dark:bg-slate-900 inline-flex items-center gap-2 px-4 py-3 rounded-full shadow-sm border border-slate-100 dark:border-slate-800");
    const dots = el("div", "flex gap-1");
    for (let i = 0; i < 3; i++) dots.appendChild(el("div", "w-2 h-2 bg-slate-300 dark:bg-slate-600 rounded-full typing-dot"));
    bubble.appendChild(dots);
    bubble.appendChild(el("span", "text-xs text-slate-500 dark:text-slate-400", TEXT.thinkingBubble));
    wrap.appendChild(avatar);
    wrap.appendChild(bubble);
    $("chat-container").appendChild(wrap);
    scrollChatToBottom();
    return wrap;
}

function removeTypingBubble() {
    const node = $("typingBubble");
    if (node) node.remove();
}

// ---- API 调用 ----
async function apiPost(path, payload) {
    const resp = await fetch(API_BASE + path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
    });
    let data = {};
    try {
        data = await resp.json();
    } catch (err) {
        data = { status: "error", reason: "服务端返回无法解析" };
    }
    return { ok: resp.ok, data };
}

// ---- 侧边栏历史对话 ----
function formatHistoryTime(iso) {
    try {
        const d = new Date(iso);
        if (isNaN(d.getTime())) return "";
        return d.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
    } catch (err) {
        return "";
    }
}

function historyStatusText(session) {
    if (session.status === "interrupt") return "待补充";
    if (session.status === "running") return "进行中";
    if (session.status === "done") {
        return session.validation_result === "PASS" ? "已完成" : "已完成·妥协";
    }
    return "";
}

async function loadHistory() {
    const list = $("historyList");
    closeAllMenus();
    try {
        const resp = await fetch(API_BASE + "/api/history");
        const data = await resp.json();
        const sessions = data.sessions || [];
        clearChildren(list);
        if (!sessions.length) {
            list.appendChild(el("p", "px-4 py-2 text-sm text-slate-400 dark:text-slate-500", "暂无历史记录"));
            return;
        }
        sessions.forEach((session) => {
            const active = session.thread_id === chatState.threadId;
            const wrapper = el("div", "relative group");

            const btn = el("button", "w-full text-left pl-4 pr-8 py-2 rounded-lg transition-colors " +
                (active
                    ? "bg-blue-50 dark:bg-blue-500/10 text-blue-700 dark:text-blue-300 font-medium"
                    : "hover:bg-slate-100 dark:hover:bg-slate-800 text-slate-600 dark:text-slate-300"));
            btn.type = "button";
            btn.title = session.query || session.title;
            btn.appendChild(el("div", "truncate text-sm", session.title));
            const meta = [historyStatusText(session), formatHistoryTime(session.updated_at)].filter(Boolean).join(" · ");
            btn.appendChild(el("div", "text-[11px] text-slate-400 dark:text-slate-500 truncate", meta));
            btn.addEventListener("click", () => openHistory(session.thread_id));
            wrapper.appendChild(btn);

            // 框内右下角三点操作菜单（转为 PDF / 删除）
            const menuBtn = el("button", "absolute right-1 bottom-1 w-5 h-5 flex items-center justify-center rounded text-slate-400 hover:text-slate-700 dark:hover:text-slate-200 hover:bg-slate-200 dark:hover:bg-slate-700 text-sm leading-none");
            menuBtn.type = "button";
            menuBtn.title = "更多操作";
            menuBtn.setAttribute("aria-label", "更多操作");
            menuBtn.textContent = "⋯";
            menuBtn.addEventListener("click", (event) => {
                event.stopPropagation();
                toggleHistoryMenu(wrapper, session);
            });
            wrapper.appendChild(menuBtn);

            list.appendChild(wrapper);
        });
    } catch (err) {
        clearChildren(list);
        list.appendChild(el("p", "px-4 py-2 text-sm text-red-500", "历史记录加载失败"));
    }
}

function closeAllMenus() {
    document.querySelectorAll(".history-menu").forEach((node) => node.remove());
}

function toggleHistoryMenu(wrapper, session) {
    const existing = wrapper.querySelector(".history-menu");
    closeAllMenus();
    if (existing) return;

    const menu = el("div", "history-menu absolute right-1 bottom-6 z-20 w-28 bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-lg shadow-lg py-1 text-xs");
    const pdfBtn = el("button", "w-full text-left px-3 py-1.5 hover:bg-slate-100 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-200", "转为 PDF");
    pdfBtn.type = "button";
    pdfBtn.addEventListener("click", (event) => {
        event.stopPropagation();
        closeAllMenus();
        exportHistoryPdf(session.thread_id);
    });
    const delBtn = el("button", "w-full text-left px-3 py-1.5 hover:bg-red-50 dark:hover:bg-red-500/10 text-red-600 dark:text-red-400", "删除");
    delBtn.type = "button";
    delBtn.addEventListener("click", (event) => {
        event.stopPropagation();
        closeAllMenus();
        deleteHistory(session);
    });
    menu.appendChild(pdfBtn);
    menu.appendChild(delBtn);
    wrapper.appendChild(menu);
}

async function deleteHistory(session) {
    if (!window.confirm("确定删除历史记录「" + session.title + "」吗？")) return;
    try {
        const resp = await fetch(API_BASE + "/api/history/" + encodeURIComponent(session.thread_id), { method: "DELETE" });
        let data = {};
        try {
            data = await resp.json();
        } catch (err) {
            data = {};
        }
        if (!resp.ok) {
            appendAiMessage("删除失败：" + (data.reason || "未知错误"));
            return;
        }
        if (chatState.threadId === session.thread_id && !chatState.busy) {
            resetSession();
        } else {
            loadHistory();
        }
    } catch (err) {
        appendAiMessage("删除异常：" + (err && err.message ? err.message : "未知错误"));
    }
}

async function exportHistoryPdf(threadId) {
    if (chatState.busy) return;
    if (chatState.threadId !== threadId || chatState.mode !== "done") {
        await openHistory(threadId);
    }
    // 浏览器打印对话框中选择“另存为 PDF”；打印样式只保留右侧行程面板
    setTimeout(() => window.print(), 300);
}

async function openHistory(threadId) {
    if (chatState.busy || !threadId) return;
    let data = {};
    try {
        const resp = await fetch(API_BASE + "/api/status/" + encodeURIComponent(threadId));
        try {
            data = await resp.json();
        } catch (err) {
            data = { status: "error", reason: "服务端返回无法解析" };
        }
        if (!resp.ok || data.status === "error") {
            appendAiMessage("加载历史对话失败：" + (data.reason || "未知错误"));
            return;
        }
    } catch (err) {
        appendAiMessage("加载历史对话异常：" + (err && err.message ? err.message : "未知错误"));
        return;
    }

    const values = data.values || {};
    chatState.threadId = threadId;
    chatState.lastResult = null;
    const container = $("chat-container");
    clearChildren(container);
    if (values.user_query) appendUserMessage(values.user_query);

    if (data.status === "interrupt") {
        chatState.mode = "waiting";
        setStatusBadge(TEXT.waiting, "bg-blue-100 dark:bg-blue-500/15 text-blue-700 dark:text-blue-300");
        $("chatTitle").textContent = "待补充信息的行程规划";
        appendAiMessage((data.question || "还需要补充一些信息") + "\n（请直接在下方输入补充信息）");
        resetPanel();
        $("planTitle").textContent = "等待补充信息";
        $("planStatus").textContent = "待补充";
        $("planPlaceholder").textContent = "该会话正在等待你补充信息，请在左侧回答后继续生成方案。";
    } else if (data.status === "done") {
        chatState.mode = "done";
        chatState.lastResult = values;
        setStatusBadge(TEXT.done, "bg-green-100 dark:bg-green-500/15 text-green-700 dark:text-green-300");
        $("chatTitle").textContent = values.destination ? "行程已生成：" + values.destination : "行程已生成";
        renderResult(values);
        appendAiMessage(values.destination
            ? "已恢复历史方案：" + values.destination + " " + values.days + " 天行程，详情见右侧面板。"
            : "已恢复历史方案。");
    } else {
        chatState.mode = "done";
        setStatusBadge(TEXT.ready, "bg-green-100 dark:bg-green-500/15 text-green-700 dark:text-green-300");
        appendAiMessage("该会话当前状态：" + data.status);
    }
    loadHistory();
}

// ---- 右侧面板：重置 / 渲染 ----
function resetPanel() {
    $("planPlaceholder").textContent = "在左侧输入旅行需求后，这里会展示每日行程、酒店航班选项、预算汇总和校验结果。系统发现信息缺失时会先向你追问。";
    $("planTitle").textContent = "等待生成行程";
    $("planStatus").textContent = "未开始";
    $("planMetaPeople").textContent = "—";
    $("planMetaBudget").textContent = "—";
    $("planMetaDate").textContent = "日期未定";
    $("planPlaceholder").classList.remove("hidden");
    ["warningBanner", "overviewCard", "hotelCard", "transportCard", "budgetCard", "validationCard"].forEach((id) => $(id).classList.add("hidden"));
    ["dailyPlanList", "overviewBody", "hotelList", "transportTabs", "transportList", "budgetBody", "validationBody"].forEach((id) => clearChildren($(id)));
    $("exportBtn").disabled = true;
}

function formatDateRange(dates, days) {
    const start = dates && dates.start;
    const end = dates && dates.end;
    if (start && end) return start + " ~ " + end;
    if (start) return start + " 起 · " + days + "天";
    return days + "天";
}

function renderResult(r) {
    // 先重置面板，避免切换历史会话时旧内容/旧警告残留
    resetPanel();
    $("planPlaceholder").classList.add("hidden");

    // 顶部信息
    $("planTitle").textContent = r.destination + " · " + r.days + "日 · " + r.travelers + "人游";
    $("planStatus").textContent = r.validation_result === "PASS" ? "已通过校验" : "妥协方案";
    $("planMetaPeople").textContent = r.travelers + "人";
    $("planMetaBudget").textContent = (r.cost_summary && r.cost_summary.budget_unlimited) ? "预算不限" : ("总预算 ¥" + r.budget_total);
    $("planMetaDate").textContent = formatDateRange(r.dates, r.days);

    // 妥协/重试警告横幅
    if (r.final_warning) {
        const banner = $("warningBanner");
        banner.textContent = r.final_warning;
        banner.classList.remove("hidden");
    }

    // 行程总览
    const overview = $("overviewBody");
    const overviewLines = [
        "目的地：" + r.destination + (r.origin && r.origin !== "未指定" ? "（从 " + r.origin + " 出发）" : ""),
        "行程：" + r.days + " 天，" + r.travelers + " 人，预算：" + ((r.cost_summary && r.cost_summary.budget_unlimited) ? "不限" : ("¥" + r.budget_total)),
        "偏好：" + ((r.preferences && r.preferences.length) ? r.preferences.join("、") : "不限")
    ];
    if (r.must_visit && r.must_visit.length) overviewLines.push("必去景点：" + r.must_visit.join("、"));
    if (r.scheduled_visits && r.scheduled_visits.length) overviewLines.push("指定日程：" + r.scheduled_visits.map((sv) => "第" + sv.day + "天 " + sv.name).join("、"));
    if (r.cost_summary && r.cost_summary.summary_text) overviewLines.push(r.cost_summary.summary_text);
    overviewLines.forEach((line) => overview.appendChild(el("p", "", line)));

    // 每日行程时间轴
    const planList = $("dailyPlanList");
    (r.daily_plan || []).forEach((day) => {
        const card = el("div", "bg-white dark:bg-slate-900 rounded-xl overflow-hidden shadow-sm border border-slate-100 dark:border-slate-800");
        const head = el("div", "bg-blue-600 text-white px-4 py-2 text-sm font-bold flex justify-between items-center");
        head.appendChild(el("span", "", "DAY " + day.day));
        let subtitle = day.date || "";
        if (day.date) {
            const wd = WEEKDAY_NAMES[(new Date(day.date + "T00:00:00").getDay() + 6) % 7];
            subtitle = day.date + " " + wd;
        }
        head.appendChild(el("span", "text-xs font-normal opacity-90", subtitle || "第 " + day.day + " 天"));
        card.appendChild(head);

        const body = el("div", "p-4 space-y-3");
        (day.items || []).forEach((item) => {
            const row = el("div", "flex gap-3");
            const rail = el("div", "flex flex-col items-center");
            rail.appendChild(el("div", "w-2 h-2 rounded-full bg-blue-500 mt-1.5"));
            const content = el("div", "min-w-0");
            content.appendChild(el("p", "text-sm font-medium text-slate-800 dark:text-slate-100", item.name));
            const metaBits = [];
            if (item.time) metaBits.push(item.time);
            if (item.activity) metaBits.push(item.activity);
            if (item.duration_hours) metaBits.push("约" + item.duration_hours + "小时");
            content.appendChild(el("p", "text-xs text-slate-500 dark:text-slate-400", metaBits.join(" · ")));
            row.appendChild(rail);
            row.appendChild(content);
            body.appendChild(row);
        });
        if (!day.items || !day.items.length) {
            body.appendChild(el("p", "text-xs text-slate-400", "当天暂无安排"));
        }
        card.appendChild(body);
        planList.appendChild(card);
    });

    // 酒店 Top3
    const hotels = r.hotel_options || [];
    if (hotels.length) {
        $("hotelCard").classList.remove("hidden");
        const hotelList = $("hotelList");
        hotels.forEach((h, idx) => {
            const detail = h.room_type + " · " + h.price_per_night + "元/晚 × " + h.nights + "晚 · 评分" + h.rating + " · 距中心" + h.distance_km + "km";
            hotelList.appendChild(makeZoomCell((idx + 1) + ". " + h.name, detail, "¥" + h.total_price));
        });
    }

    // 交通方案（火车 / 飞机 / 船 可切换）
    const transports = r.transport_options || [];
    if (transports.length) {
        $("transportCard").classList.remove("hidden");
        const tabs = $("transportTabs");
        const list = $("transportList");
        const modeOrder = [["train", "火车"], ["flight", "飞机"], ["ship", "船"]];
        const groups = {};
        transports.forEach((t) => {
            if (!groups[t.mode]) groups[t.mode] = [];
            groups[t.mode].push(t);
        });
        let activeMode = (modeOrder.find(([mode]) => groups[mode] && groups[mode].length) || ["train"])[0];

        function renderTransportList(mode) {
            clearChildren(list);
            (groups[mode] || []).forEach((t, idx) => {
                const detailBits = [
                    t.origin + " → " + t.destination,
                    t.dep_time + " - " + t.arr_time,
                    "耗时" + t.duration_text
                ];
                if (t.seat) detailBits.push(t.seat);
                detailBits.push("约" + t.distance_km + " km");
                list.appendChild(makeZoomCell(
                    (idx + 1) + ". " + t.code + (t.operator ? " · " + t.operator : ""),
                    detailBits.join(" · "),
                    "¥" + t.price_per_person + "/人"
                ));
            });
        }

        function renderTransportTabs() {
            clearChildren(tabs);
            modeOrder.forEach(([mode, label]) => {
                if (!groups[mode] || !groups[mode].length) return;
                const active = mode === activeMode;
                const btn = el("button", "px-3 py-1.5 rounded-lg text-xs font-medium transition-colors " +
                    (active
                        ? "bg-blue-600 text-white"
                        : "bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 hover:bg-slate-200 dark:hover:bg-slate-700"),
                    label + "（" + groups[mode].length + "）");
                btn.type = "button";
                btn.addEventListener("click", () => {
                    activeMode = mode;
                    renderTransportTabs();
                    renderTransportList(mode);
                });
                tabs.appendChild(btn);
            });
        }

        renderTransportTabs();
        renderTransportList(activeMode);
    }

    // 费用预估
    const cs = r.cost_summary || {};
    if (cs.lines && cs.lines.length) {
        $("budgetCard").classList.remove("hidden");
        const budgetBody = $("budgetBody");

        const grid = el("div", "grid grid-cols-2 gap-3 text-sm");
        cs.lines.forEach((line) => {
            grid.appendChild(makeZoomCell(line.item, line.detail || "—", "¥" + line.amount));
        });
        budgetBody.appendChild(grid);

        const totalRow = el("div", "flex justify-between items-center text-sm pt-1");
        totalRow.appendChild(el("span", "text-slate-500 dark:text-slate-400", "合计 / 预算"));
        totalRow.appendChild(el("span", cs.over_budget ? "font-bold text-red-600 dark:text-red-400" : "font-bold text-green-600 dark:text-green-400",
            "¥" + cs.total + " / " + (cs.budget_unlimited ? "预算不限" : ("¥" + cs.budget))));
        budgetBody.appendChild(totalRow);

        if (!cs.budget_unlimited) {
            const diffRow = el("div", "text-xs " + (cs.over_budget ? "text-red-600 dark:text-red-400" : "text-green-600 dark:text-green-400"));
            diffRow.textContent = cs.over_budget ? ("超出预算 ¥" + cs.diff) : ("预算结余 ¥" + Math.abs(cs.diff));
            budgetBody.appendChild(diffRow);
        }

        if (cs.advice && cs.advice.length) {
            const adviceBox = el("div", "bg-slate-50 dark:bg-slate-800 rounded-lg p-3 text-xs text-slate-600 dark:text-slate-300 space-y-1");
            adviceBox.appendChild(el("div", "font-medium text-slate-700 dark:text-slate-200", "优化建议"));
            cs.advice.forEach((text) => adviceBox.appendChild(el("p", "", "· " + text)));
            budgetBody.appendChild(adviceBox);
        }
    }

    // 方案校验
    $("validationCard").classList.remove("hidden");
    const validationBody = $("validationBody");
    const pass = r.validation_result === "PASS";
    validationBody.appendChild(el("p", pass ? "font-medium text-green-600 dark:text-green-400" : "font-medium text-red-600 dark:text-red-400",
        "校验结果：" + (r.validation_result || "未知")));
    if (r.validation_reason) validationBody.appendChild(el("p", "", "原因：" + r.validation_reason));
    validationBody.appendChild(el("p", "text-xs text-slate-500 dark:text-slate-400", "已重试次数：" + (r.retry_count || 0)));

    // 方案已渲染完成，允许导出当前方案为 PDF
    $("exportBtn").disabled = false;
}

// ---- 发送 / 恢复流程 ----
function createThreadId() {
    // 新会话由前端预分配 thread_id，便于侧边栏立即显示并高亮“进行中”
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
        return window.crypto.randomUUID().replace(/-/g, "");
    }
    return Date.now().toString(36) + Math.random().toString(36).slice(2, 10);
}

let historyIdleTicks = 0;  // 非生成状态下累计的轮询次数

function tickHistory() {
    if (document.hidden) return;
    if (document.querySelector(".history-menu")) return;  // 不打断已展开的操作菜单
    if (chatState.busy) {
        historyIdleTicks = 0;
        loadHistory();
        return;
    }
    historyIdleTicks += 1;
    if (historyIdleTicks >= HISTORY_IDLE_TICKS) {
        historyIdleTicks = 0;
        loadHistory();
    }
}

async function handleSend() {
    if (chatState.busy) return;
    const input = $("chatInput");
    const text = input.value.trim();
    if (!text) return;

    input.value = "";
    input.style.height = "auto";
    appendUserMessage(text);

    const isResume = chatState.mode === "waiting" && chatState.threadId;
    const prevThreadId = chatState.threadId;
    if (!isResume) {
        chatState.threadId = createThreadId();
    }
    const typing = appendTypingBubble();
    chatState.busy = true;
    $("sendBtn").disabled = true;
    setStatusBadge(TEXT.thinking, "bg-yellow-100 dark:bg-yellow-500/15 text-yellow-700 dark:text-yellow-300");
    loadHistory();

    try {
        const result = isResume
            ? await apiPost("/api/resume", { thread_id: chatState.threadId, answer: text })
            : await apiPost("/api/plan", { query: text, thread_id: chatState.threadId });
        removeTypingBubble();

        const data = result.data || {};
        if (data.status === "interrupt") {
            chatState.threadId = data.thread_id;
            chatState.mode = "waiting";
            setStatusBadge(TEXT.waiting, "bg-blue-100 dark:bg-blue-500/15 text-blue-700 dark:text-blue-300");
            appendAiMessage(data.question + "\n（请直接在下方输入补充信息）");
            loadHistory();
        } else if (data.status === "done") {
            chatState.threadId = data.thread_id;
            chatState.mode = "done";
            chatState.lastResult = data.result;
            setStatusBadge(TEXT.done, "bg-green-100 dark:bg-green-500/15 text-green-700 dark:text-green-300");
            $("chatTitle").textContent = "行程已生成：" + (data.result.destination || "旅行");
            renderResult(data.result);
            const passText = data.result.validation_result === "PASS"
                ? "方案已通过校验，详情请看右侧面板。"
                : "方案未完全通过校验，已按当前结果给出妥协方案，详情见右侧。";
            appendAiMessage("已为你生成 " + data.result.destination + " " + data.result.days + " 天行程方案。" + passText);
            loadHistory();
        } else {
            if (!isResume) chatState.threadId = prevThreadId;
            const reason = data.reason || "请求失败，请稍后重试";
            setStatusBadge(TEXT.failed, "bg-red-100 dark:bg-red-500/15 text-red-700 dark:text-red-300");
            appendAiMessage("请求未通过：" + reason);
        }
    } catch (err) {
        if (!isResume) chatState.threadId = prevThreadId;
        removeTypingBubble();
        setStatusBadge(TEXT.failed, "bg-red-100 dark:bg-red-500/15 text-red-700 dark:text-red-300");
        appendAiMessage("网络或服务异常：" + (err && err.message ? err.message : "未知错误"));
    } finally {
        chatState.busy = false;
        $("sendBtn").disabled = false;
        typing.remove();
        loadHistory();
    }
}

function resetSession() {
    if (chatState.busy) return;
    chatState.threadId = null;
    chatState.mode = "idle";
    chatState.lastResult = null;

    const container = $("chat-container");
    clearChildren(container);
    appendAiMessage("你好，我是旅行规划师。告诉我目的地、天数、预算、出行人数和偏好，我来帮你生成完整行程方案。");
    $("chatTitle").textContent = "新对话";
    setStatusBadge(TEXT.ready, "bg-green-100 dark:bg-green-500/15 text-green-700 dark:text-green-300");
    resetPanel();
    loadHistory();
    $("chatInput").focus();
}

// ---- 页面初始化 ----
document.addEventListener("DOMContentLoaded", () => {
    // 主题切换
    const themeToggle = $("themeToggle");
    const themeIcon = $("themeIcon");
    const themeLabel = $("themeLabel");

    function syncThemeUI() {
        const isDark = document.documentElement.classList.contains("dark");
        if (isDark) {
            themeIcon.className = "fa-solid fa-sun text-yellow-300";
            themeLabel.textContent = "切换浅色模式";
        } else {
            themeIcon.className = "fa-solid fa-moon text-slate-500";
            themeLabel.textContent = "切换深色模式";
        }
    }

    themeToggle.addEventListener("click", () => {
        const isDark = document.documentElement.classList.toggle("dark");
        localStorage.setItem("theme", isDark ? "dark" : "light");
        syncThemeUI();
    });
    syncThemeUI();

    // 输入与发送
    const input = $("chatInput");
    $("sendBtn").addEventListener("click", handleSend);
    input.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            handleSend();
        }
    });
    input.addEventListener("input", () => {
        input.style.height = "auto";
        input.style.height = Math.min(input.scrollHeight, 120) + "px";
    });

    // 点击空白处关闭历史项操作菜单
    document.addEventListener("click", closeAllMenus);

    // 新建 / 清空对话
    $("newChatBtn").addEventListener("click", resetSession);
    $("clearBtn").addEventListener("click", resetSession);

    // 右侧底部：导出当前方案为 PDF（浏览器打印 → 另存为 PDF）
    $("exportBtn").addEventListener("click", () => window.print());

    // 侧边栏历史及时更新：生成中每 3 秒刷新；空闲约 15 秒一次；切回页面/窗口聚焦立即刷新
    setInterval(tickHistory, HISTORY_POLL_INTERVAL_MS);
    document.addEventListener("visibilitychange", () => {
        if (!document.hidden) loadHistory();
    });
    window.addEventListener("focus", loadHistory);

    resetPanel();
    loadHistory();
});
