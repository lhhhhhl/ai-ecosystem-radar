let allEvents = [];
let selectedEventId = null;
let selectedProvIndex = 0;
let searchTimer = null;
let currentRoleView = localStorage.getItem("radar_role_view") || "all";
let currentActorName = localStorage.getItem("radar_actor_name") || "workbench-user";

const ROLE_LABELS = { all: "全部视角", rd: "研发", pm: "产品", ops: "运营" };

function isPublicDemo() {
  return document.body.dataset.demo === "true";
}

function setRoleView(role) {
  currentRoleView = ["all", "rd", "pm", "ops"].includes(role) ? role : "all";
  localStorage.setItem("radar_role_view", currentRoleView);
  syncRoleSwitcherUI();
  if (!document.getElementById("tab-events")?.classList.contains("hidden")) {
    loadEvents().catch(reportError);
  } else if (selectedEventId) {
    renderEventDetail();
  }
}

function setActorName(name) {
  currentActorName = (name || "").trim() || "workbench-user";
  localStorage.setItem("radar_actor_name", currentActorName);
}

function syncRoleSwitcherUI() {
  document.querySelectorAll(".role-pill[data-role]").forEach(btn => {
    const active = btn.dataset.role === currentRoleView;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
  const actorInput = document.getElementById("sidebar-actor-name");
  if (actorInput && actorInput.value !== currentActorName) {
    actorInput.value = currentActorName === "workbench-user" ? "" : currentActorName;
  }
}

function esc(str) {
  return String(str ?? "").replace(/[&<>"']/g, s => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[s]));
}

const icons = {
  activity: '<path d="M2 12h4l3-7 4 14 3-7h6"/>',
  target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
  alert: '<path d="m10.3 4.7-7.7 13A1.5 1.5 0 0 0 4 20h16a1.5 1.5 0 0 0 1.4-2.3l-7.7-13a2 2 0 0 0-3.4 0Z"/><path d="M12 9v4m0 3h.01"/>',
  wallet: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 9h18m-6 5h3"/>',
  radio: '<circle cx="12" cy="12" r="2"/><path d="M8.5 8.5a5 5 0 0 0 0 7m7-7a5 5 0 0 1 0 7m-10-10a9 9 0 0 0 0 13m13-13a9 9 0 0 1 0 13"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M19.5 13.5v-3l-2-.6-.6-1.4 1-1.9-2.1-2.1-1.9 1-1.4-.6-.6-2h-3l-.6 2-1.4.6-1.9-1-2.1 2.1 1 1.9-.6 1.4-2 .6v3l2 .6.6 1.4-1 1.9 2.1 2.1 1.9-1 1.4.6.6 2h3l.6-2 1.4-.6 1.9 1 2.1-2.1-1-1.9.6-1.4 2-.6Z" transform="translate(1.5)"/>',
  file: '<path d="M13 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V10Zm0 0v7h7M8 14h8m-8 3h6"/>',
  "arrow-up-right": '<path d="M7 17 17 7M7 7h10v10"/>',
  search: '<circle cx="11" cy="11" r="6"/><path d="m16 16 4 4"/>',
};

function icon(name) {
  return `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icons[name] || ""}</svg>`;
}

function safeUrl(value) {
  try {
    const url = new URL(value);
    return ["https:", "http:"].includes(url.protocol) ? url.href : "";
  } catch {
    return "";
  }
}

const pages = {
  events: ["最新动态", "先看今天最需要处理的更新，切换角色视角聚焦对应行动。"],
  intel: ["比价与问答", "模型横向比价、下线倒计时日历、价格趋势复盘与有据可查的问答。"],
  profile: ["我的关注与费用", "选择你使用的模型、工具和厂商，按实际用量估算价格变化。"],
  sources: ["监控来源", "覆盖定价页、官方公告、开源发布与状态页，支持自动检查与异常降级。"],
  settings: ["设置", "配置 AI 模型、群通知、关注组路由与定时简报。"],
  l1: ["去噪测试台", "查看系统自动拦截的无意义变动，或输入任意新旧文本现场测试过滤与影响分析。"],
  l4: ["准确度评测", "用历史标注样本与真实难例检验提醒准确度、漏报率与过滤参数。"],
};

const pageLoaders = {
  events: () => loadEvents(),
  intel: () => loadIntelHub(),
  profile: () => loadProfileAndBilling(),
  sources: () => isPublicDemo()
    ? Promise.all([loadSources(), loadSourcePacks()])
    : Promise.all([loadSources(), loadSourcePacks(), loadSchedulerStatus(), loadPresets()]),
  settings: () => Promise.all([loadSettings(), loadDeliveries(), loadRoleChannels()]),
  l1: () => loadChunks(),
  l4: () => loadEvalAndPolicy(),
};

let toastTimer;
function toast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 3600);
}

function reportError(error) {
  console.error(error);
  const msg = String(error?.message || "");
  toast(msg.includes("在线演示环境") ? msg : "操作未完成，请稍后重试。");
}

function switchTab(name, { load = true } = {}) {
  if (!pages[name]) return;
  const demo = isPublicDemo();
  if (demo && ["profile", "settings"].includes(name)) return;
  for (const page of Object.keys(pages)) {
    document.getElementById("tab-" + page).classList.toggle("hidden", page !== name);
  }
  document.querySelectorAll(".tab-btn").forEach(button => {
    const active = button.dataset.tab === name;
    button.classList.toggle("active", active);
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  const title = document.getElementById("page-title");
  const demoTitles = {
    sources: ["监控来源", "内置 160+ 官方定价页、发布日志、开源仓库与状态页目录，在线环境提供全量只读浏览。"],
    l1: ["去噪测试台", "查看自动拦截的噪音明细，或输入任意文本现场演练过滤与影响分析（不改动演示数据）。"],
    l4: ["准确度评测", "基于标注样本与真实线上难例，实时查看查准率、召回率、原文核对率与参数对比。"],
  };
  const [heading, description] = (demo && demoTitles[name]) ? demoTitles[name] : pages[name];
  title.textContent = heading;
  document.getElementById("page-description").textContent = description;
  document.getElementById("kpi-strip").hidden = name !== "events";
  document.getElementById("page-briefing").hidden = name !== "events";
  const roleSeg = document.querySelector(".role-seg");
  if (roleSeg) roleSeg.hidden = name !== "events";
  title.focus({ preventScroll: true });
  window.scrollTo(0, 0);
  if (load) return pageLoaders[name]().catch(reportError);
}

function openProfileTab() {
  if (isPublicDemo()) {
    switchTab("intel", { load: false });
    return switchIntelSubtab("compare");
  }
  return switchTab("profile");
}

function openEventsOnlyRelevant() {
  resetEventFilters();
  if (typeof setEventQueue === "function") {
    switchTab("events", { load: false });
    return setEventQueue("relevant");
  }
  document.getElementById("filter-only-rel").checked = true;
  return switchTab("events");
}

function openSettingsTab() {
  closeBriefingModal();
  return switchTab("settings");
}

function openDeveloperTools() {
  return switchTab("l1");
}

async function api(url, opts) {
  const actorRole = currentRoleView === "all" ? "pm" : currentRoleView;
  const headers = {
    "X-Actor-Name": currentActorName || "workbench-user",
    "X-Actor-Role": actorRole,
    ...(opts?.headers || {}),
  };
  const res = await fetch(url, { ...(opts || {}), headers });
  const data = await res.json();
  if (res.status === 403 && data?.error) toast(data.error);
  return data;
}

const eventSeverity = { P0: "紧急", P1: "重要", P2: "一般" };
const eventStatus = {
  OPEN: "待处理",
  IN_PROGRESS: "处理中",
  ACKNOWLEDGED: "已确认",
  RESOLVED: "已解决",
  DISMISSED: "已忽略",
};
const opsUrgencyLabel = { IMMEDIATE: "需立即响应", MONITOR: "持续关注", LOW: "常规观察" };
const eventType = {
  pricing: "定价调整", deprecation: "下线通知", breaking_change: "兼容性变更",
  release: "版本发布", product_feature: "新功能", security: "安全更新",
};
const eventOrigin = { live: "实际监控", manual: "手动添加", demo: "演示数据" };
const eventRisk = { HIGH: "高风险", MEDIUM: "中等风险", LOW: "低风险" };
const eventOperation = { ADDED: "新增内容", REMOVED: "移除内容", MODIFIED: "修改内容" };
const eventDate = new Intl.DateTimeFormat("zh-CN", { year: "numeric", month: "short", day: "numeric" });
let eventRequestNumber = 0;

function formattedMoney(value) {
  return Number(value || 0).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function fmtDeltaMoney(delta, symbol, unit = "/月") {
  const amount = `${symbol}${formattedMoney(Math.abs(delta))}${unit}`;
  return delta < 0 ? `省 ${amount}` : delta > 0 ? `多花 ${amount}` : amount;
}

function metricCard({ name, symbol, value, note, action, kind }) {
  return `
    <button class="kpi-compact-card metric-card ${kind || ""}" type="button" onclick="${action}" title="${esc(note)}">
      <span class="metric-icon">${icon(symbol)}</span>
      <span class="kpi-compact-body">
        <span class="kpi-label">${name}</span>
        <span class="kpi-val">${value}</span>
      </span>
      <span class="kpi-compact-sub">${note}</span>
    </button>
  `;
}

async function loadMetrics() {
  const [m, ov, sources] = await Promise.all([
    api("/api/v1/metrics").catch(() => null),
    api("/api/v1/overview").catch(() => null),
    api("/api/v1/sources").catch(() => null),
  ]);
  if (ov?.demo_mode) document.body.dataset.demo = "true";
  const demo = isPublicDemo();
  const sourceList = sources?.sources;
  const activeSources = sourceList?.filter(source => source.enabled).length;
  const p0Count = m?.events_by_tier?.P0 ?? ov?.events_by_severity?.P0 ?? 0;
  const navPill = document.getElementById("nav-urgent-pill");
  if (navPill) {
    navPill.textContent = p0Count ? `${p0Count}` : "";
    navPill.classList.toggle("hidden", !p0Count);
  }
  const costValues = [];
  for (const [delta, symbol] of [[ov?.monthly_delta_usd, "$"], [ov?.monthly_delta_cny, "¥"]]) {
    if (!delta) continue;
    costValues.push(`<span class="${delta < 0 ? "event-money-save" : "event-money-up"}">${esc(fmtDeltaMoney(delta, symbol, ""))}</span>`);
  }
  const hasEstimate = ov?.pricing_impacts?.some(impact => impact.matched);
  if (!costValues.length && hasEstimate) costValues.push("<span>无变化</span>");
  document.getElementById("kpi-strip").innerHTML = [
    { name: "紧急提醒", symbol: "alert", value: p0Count, note: "点击仅看紧急", action: "openUrgentEvents()", kind: "metric-alert" },
    { name: "与我相关", symbol: "target", value: ov?.relevant_events ?? "—", note: "命中关注栈", action: "openEventsOnlyRelevant()" },
    { name: "月费用变化", symbol: "wallet", value: costValues.join("") || "—", note: demo ? "去比价测算" : "点击调关注用量", action: demo ? "switchTab('intel')" : "openProfileTab()", kind: "metric-cost" },
    { name: "监控来源", symbol: "radio", value: activeSources ?? "—", note: sourceList ? `共 ${sourceList.length} 源` : "查看信源", action: "switchTab('sources')" },
  ].map(metricCard).join("");

  const decisions = {
    PASSED: "保留", FILTERED_BOILERPLATE: "页面固定内容", FILTERED_WHITESPACE: "空白调整",
    FILTERED_SIMHASH: "内容近似", FILTERED_TYPO: "轻微文字修正",
  };
  const breakdown = document.getElementById("l1-breakdown");
  if (breakdown) {
    breakdown.innerHTML = Object.entries(m?.l1_breakdown || {}).map(([key, value]) =>
      `<span class="badge ${key === "PASSED" ? "badge-info" : "badge-muted"}">${esc(decisions[key] || "其他")} · ${esc(value)}</span>`
    ).join("");
  }
  renderOriginBanner(ov);
}
