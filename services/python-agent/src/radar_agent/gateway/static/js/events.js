let currentEventQueue = "priority";
let currentDetailTab = "diff";
let allFetchedEvents = [];

function originBadgeHtml(origin) {
  return eventOrigin[origin] && origin !== "live" ? `<span class="badge badge-muted">${eventOrigin[origin]}</span>` : "";
}

function renderOriginBanner(overview) {
  const banner = document.getElementById("origin-banner");
  const examples = overview?.events_by_origin?.demo || 0;
  const live = overview?.events_by_origin?.live || 0;
  if (overview?.demo_mode) {
    banner.classList.remove("hidden");
    banner.innerHTML = `
      <div class="event-data-copy">
        <span class="badge badge-P1">演示模式</span>
        <span>切换右上角「研发 / 产品 / 运营」视角查看聚焦建议，不影响原始样例。</span>
      </div>
    `;
    return;
  }
  banner.classList.toggle("hidden", examples === 0 || Boolean(overview?.demo_purged));
  banner.innerHTML = (examples && !overview?.demo_purged) ? `
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;width:100%;">
      <div class="event-data-copy">
        <span class="badge badge-P1">体验数据</span>
        <span>${live ? `含 ${examples} 条样例与 ${live} 条实采动态，可快速切换关注栈：` : `当前为 ${examples} 条样例，可一键切到你的关注栈：`}</span>
      </div>
      <div class="action-row">
        <button type="button" class="btn btn-small" onclick="applyOnboardingPreset('cn_app', this)">国内栈</button>
        <button type="button" class="btn btn-small" onclick="applyOnboardingPreset('global_agent', this)">海外栈</button>
        <button type="button" class="btn btn-small" onclick="applyOnboardingPreset('self_hosted', this)">自建栈</button>
        <button type="button" class="btn btn-small" onclick="openSettingsTab()">配密钥</button>
        <button type="button" class="btn btn-small btn-primary" onclick="exitDemoAndStartLive(this)">清空演示</button>
      </div>
    </div>
  ` : "";
}

async function applyOnboardingPreset(presetId, button) {
  button.disabled = true;
  try {
    const res = await api("/api/v1/onboarding/complete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ preset_id: presetId, purge_demo: false, run_live: false }),
    });
    if (res.ok) {
      toast("已套用技术栈预设，与你相关的动态已自动置顶。");
      await Promise.allSettled([loadMetrics(), loadEvents()]);
    }
  } catch (err) {
    reportError(err);
  } finally {
    button.disabled = false;
  }
}

async function exitDemoAndStartLive(button) {
  button.disabled = true;
  try {
    const res = await api("/api/v1/onboarding/complete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ purge_demo: true, run_live: false }),
    });
    if (res.ok) {
      toast("已退出演示模式并清空演示数据，可前往「监控来源」开始真实采集。");
      await Promise.allSettled([loadMetrics(), loadEvents()]);
    }
  } catch (err) {
    reportError(err);
  } finally {
    button.disabled = false;
  }
}

function isPriorityEvent(ev) {
  if (!ev || ev.status === "RESOLVED" || ev.status === "DISMISSED") return false;
  return (
    ev.severity === "P0" ||
    (ev.severity === "P1" && Boolean(ev.relevance?.matched)) ||
    Boolean(ev.action_deadline) ||
    Boolean(ev.relevance?.cost_breakdown?.monthly_delta)
  );
}

function syncQueueTabsUI() {
  document.querySelectorAll(".triage-tab[data-queue]").forEach(btn => {
    const active = btn.dataset.queue === currentEventQueue;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
}

function setEventQueue(queue) {
  currentEventQueue = ["priority", "relevant", "all"].includes(queue) ? queue : "priority";
  const onlyRelEl = document.getElementById("filter-only-rel");
  if (onlyRelEl) onlyRelEl.checked = currentEventQueue === "relevant";
  syncQueueTabsUI();
  if (allFetchedEvents.length) {
    applyQueueAndRender();
  } else {
    loadEvents().catch(reportError);
  }
}

function onManualFilterChange() {
  const onlyRel = document.getElementById("filter-only-rel")?.checked;
  const sev = document.getElementById("filter-sev")?.value || "ALL";
  const origin = document.getElementById("filter-origin")?.value || "ALL";
  const cat = document.getElementById("filter-cat")?.value || "ALL";
  const status = document.getElementById("filter-status")?.value || "ALL";
  if (onlyRel) currentEventQueue = "relevant";
  else if (sev !== "ALL" || origin !== "ALL" || cat !== "ALL" || status !== "ALL") currentEventQueue = "all";
  syncQueueTabsUI();
  loadEvents().catch(reportError);
}

function resetEventFilters() {
  for (const name of ["origin", "sev", "cat", "status"]) document.getElementById(`filter-${name}`).value = "ALL";
  document.getElementById("filter-q").value = "";
  document.getElementById("filter-only-rel").checked = false;
  document.getElementById("filter-pin-rel").checked = true;
}

function openUrgentEvents() {
  resetEventFilters();
  currentEventQueue = "all";
  document.getElementById("filter-sev").value = "P0";
  syncQueueTabsUI();
  switchTab("events");
}

function debounceLoadEvents() {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(loadEvents, 200);
}

function applyQueueAndRender(eventIdToInclude, sampleChunkId) {
  const list = document.getElementById("event-list");
  const count = document.getElementById("event-count");
  const countBadge = document.getElementById("event-count-badge");
  const priorityEvents = allFetchedEvents.filter(isPriorityEvent);
  const relevantEvents = allFetchedEvents.filter(e => Boolean(e.relevance?.matched));

  const qPrio = document.getElementById("queue-count-priority");
  const qRel = document.getElementById("queue-count-relevant");
  const qAll = document.getElementById("queue-count-all");
  if (qPrio) qPrio.textContent = String(priorityEvents.length);
  if (qRel) qRel.textContent = String(relevantEvents.length);
  if (qAll) qAll.textContent = String(allFetchedEvents.length);

  if (eventIdToInclude || sampleChunkId) {
    const target = eventIdToInclude
      ? allFetchedEvents.find(e => e.id === eventIdToInclude)
      : allFetchedEvents.find(e => e.provenance?.some(p => p.chunk_id === sampleChunkId));
    if (target) {
      const inCurrent =
        (currentEventQueue === "priority" && priorityEvents.some(e => e.id === target.id)) ||
        (currentEventQueue === "relevant" && relevantEvents.some(e => e.id === target.id)) ||
        currentEventQueue === "all";
      if (!inCurrent) currentEventQueue = "all";
    }
  }

  const hasSearch = Boolean((document.getElementById("filter-q")?.value || "").trim());
  let visible = allFetchedEvents;
  if (currentEventQueue === "priority") {
    visible = (priorityEvents.length || hasSearch) ? priorityEvents : allFetchedEvents;
    if (!priorityEvents.length && !hasSearch && allFetchedEvents.length) currentEventQueue = "all";
  } else if (currentEventQueue === "relevant") {
    visible = relevantEvents;
  }
  syncQueueTabsUI();

  allEvents = visible;
  if (eventIdToInclude && allEvents.some(event => event.id === eventIdToInclude)) {
    selectedEventId = eventIdToInclude;
    const selected = allEvents.find(event => event.id === selectedEventId);
    selectedProvIndex = sampleChunkId
      ? Math.max(0, selected.provenance?.findIndex(source => source.chunk_id === sampleChunkId) ?? -1)
      : 0;
  } else if (!allEvents.some(event => event.id === selectedEventId)) {
    selectedEventId = allEvents[0]?.id || null;
    selectedProvIndex = 0;
  }

  const countLabel = `${allEvents.length} 条`;
  if (count) count.textContent = countLabel;
  if (countBadge) countBadge.textContent = countLabel;

  const onlyRelevant = currentEventQueue === "relevant" || Boolean(document.getElementById("filter-only-rel")?.checked);
  list.innerHTML = allEvents.length ? allEvents.map(eventListItem).join("") : `
    <div class="empty-state">
      <p>${onlyRelevant ? "没有符合筛选条件的相关动态。" : "当前队列暂无符合条件的动态。"}</p>
      ${onlyRelevant ? `<button type="button" class="btn" onclick="setEventQueue('all')">查看全部信号</button>` : `<button type="button" class="btn" onclick="resetEventFilters();setEventQueue('all')">清除筛选</button>`}
    </div>
  `;
  renderEventDetail();
  if (eventIdToInclude && eventIdToInclude === selectedEventId) focusEventDetail();
  if (eventIdToInclude && eventIdToInclude !== selectedEventId) toast("这条动态已不可用。");
}

async function loadEvents(eventIdToInclude, sampleChunkId) {
  clearTimeout(searchTimer);
  const request = ++eventRequestNumber;
  const query = new URLSearchParams({
    origin: document.getElementById("filter-origin").value,
    severity: document.getElementById("filter-sev").value,
    category: document.getElementById("filter-cat").value,
    status: document.getElementById("filter-status").value,
    q: document.getElementById("filter-q").value,
    role: currentRoleView && currentRoleView !== "all" ? currentRoleView : "",
    only_relevant: "false",
    pin_relevant: String(document.getElementById("filter-pin-rel").checked),
  });
  const list = document.getElementById("event-list");
  const count = document.getElementById("event-count");
  const countBadge = document.getElementById("event-count-badge");
  const searchIcon = document.getElementById("event-search-icon");
  if (!searchIcon.firstElementChild) searchIcon.innerHTML = icon("search");
  try {
    const data = await api(`/api/v1/events?${query}`);
    const events = data.events || [];
    if (!eventIdToInclude && sampleChunkId) {
      eventIdToInclude = events.find(event => event.provenance?.some(source => source.chunk_id === sampleChunkId))?.id;
      if (!eventIdToInclude) {
        const demoRes = await api("/api/v1/events?origin=demo").catch(() => null);
        const match = (demoRes?.events || []).find(event => event.provenance?.some(source => source.chunk_id === sampleChunkId));
        if (match?.id) {
          eventIdToInclude = match.id;
          if (!events.some(e => e.id === match.id)) events.unshift(match);
        }
      }
    }
    if (eventIdToInclude && !events.some(event => event.id === eventIdToInclude)) {
      const direct = await api(`/api/v1/events/${encodeURIComponent(eventIdToInclude)}`).catch(() => null);
      if (direct?.id) events.unshift(direct);
    }
    if (request !== eventRequestNumber) return;
    allFetchedEvents = events;
    applyQueueAndRender(eventIdToInclude, sampleChunkId);
  } catch (error) {
    if (request !== eventRequestNumber) return;
    console.error(error);
    allFetchedEvents = [];
    allEvents = [];
    selectedEventId = null;
    if (count) count.textContent = "";
    if (countBadge) countBadge.textContent = "";
    list.innerHTML = `<div class="empty-state"><p>动态暂时无法载入。</p><button class="btn" type="button" onclick="loadEvents()">重试</button></div>`;
    renderEventDetail();
  }
}

function severityBadge(severity) {
  return eventSeverity[severity] ? `<span class="badge badge-${severity}">${eventSeverity[severity]}</span>` : "";
}

function eventDisplayText(value) {
  return String(value ?? "")
    .replace(/\bL[0-4]\s*(?=采集层|去噪|归因|分级触达|反馈飞轮)/gi, "")
    .replace(/\bP[0-2]\b/g, word => eventSeverity[word])
    .replace(/破坏性兼容变更/g, "兼容性变更")
    .replace(/下线\/废弃通知/g, "下线通知")
    .replace(/生态关键异动/g, "更新")
    .replace(/历史基线/g, "较早的记录")
    .replace(/定价单元或计费规则发生实质变化/g, "定价或计费方式有变化")
    .replace(/Cache\/Batch/g, "缓存或批量处理")
    .replace(/Prompt Caching/g, "提示词缓存")
    .replace(/AB 成本验证/g, "比较实际费用")
    .replace(/\bInput (?=[$¥])/g, "输入 ")
    .replace(/\bOutput (?=[$¥])/g, "输出 ")
    .replace(/Migration Guide/g, "迁移指南")
    .replace(/完成灰度回归与契约测试/g, "测试升级后现有功能和接口是否正常")
    .replace(/切流/g, "切换流量")
    .replace(/底层依赖发生破坏性变更或下线/g, "依赖服务的旧功能可能不再兼容或将下线")
    .replace(/收敛旧架构/g, "逐步停用旧版架构")
    .replace(/当前 Sprint 高优保障项/g, "本轮开发的优先事项")
    .replace(/对齐回归验收指标/g, "确认升级后的验收标准")
    .replace(/自研胶水代码/g, "需要自行维护的集成代码")
    .replace(/沉淀 Demo 评估是否可替代现有自研 workaround/g, "做一个小样，评估能否替换当前的临时方案")
    .replace(/纳入本周产品竞品简报并在例会讨论是否立项 PoC/g, "在本周产品会上讨论是否制作原型");
}

function eventListItem(event) {
  const active = event.id === selectedEventId;
  const relevant = event.relevance?.matched;
  const cost = event.relevance?.cost_breakdown;
  return `
    <button type="button" class="event-item${active ? " selected" : ""}" data-event-id="${esc(event.id)}" aria-pressed="${active}" onclick="selectEvent(this.dataset.eventId)">
      <span class="event-meta"><span class="event-labels">${severityBadge(event.severity)}<span>${esc(event.vendor)}</span></span><span>${formatEventDate(event.first_seen_at)}</span></span>
      <span class="event-item-title">${esc(eventDisplayText(event.title))}</span>
      <span class="event-meta event-meta-bottom">
        <span>${[eventType[event.change_type], relevant ? "与我相关" : "", event.data_origin === "demo" ? "演示" : ""].filter(Boolean).join(" · ")}</span>
        ${cost && relevant && cost.monthly_delta ? `<span class="${cost.monthly_delta < 0 ? "event-money-save" : "event-money-up"}">${esc(fmtDeltaMoney(cost.monthly_delta, cost.symbol))}</span>` : ""}
      </span>
    </button>
  `;
}

function formatEventDate(value) {
  const date = new Date(value || "");
  return Number.isNaN(date.getTime()) ? "" : eventDate.format(date);
}

function selectEvent(id) {
  if (id !== selectedEventId) {
    selectedEventId = id;
    selectedProvIndex = 0;
    if (isPublicDemo() && currentDetailTab === "collab") currentDetailTab = "diff";
    for (const item of document.querySelectorAll("#event-list [data-event-id]")) {
      const selected = item.dataset.eventId === id;
      item.classList.toggle("selected", selected);
      item.setAttribute("aria-pressed", selected);
    }
    renderEventDetail();
    loadEventActivities(id).catch(() => {});
  }
  if (window.matchMedia("(max-width: 900px)").matches) focusEventDetail();
}

function focusEventDetail() {
  const detail = document.getElementById("event-detail");
  if (detail.closest(".hidden")) return;
  detail.focus({ preventScroll: true });
  detail.scrollIntoView({ block: "start" });
}

function highlightSplitDiff(beforeText, afterText) {
  const bLines = (beforeText || "").split("\n");
  const aLines = (afterText || "").split("\n");
  const maxLen = Math.max(bLines.length, aLines.length);
  let bHtml = "", aHtml = "";
  for (let i = 0; i < maxLen; i++) {
    const bl = bLines[i] ?? "";
    const al = aLines[i] ?? "";
    if (bl === al) {
      bHtml += `<div class="diff-line">${esc(bl) || "&nbsp;"}</div>`;
      aHtml += `<div class="diff-line">${esc(al) || "&nbsp;"}</div>`;
    } else {
      const bWords = bl.split(/(\s+)/);
      const aWords = al.split(/(\s+)/);
      const aSet = new Set(aWords);
      const bSet = new Set(bWords);
      const bMarked = bWords.map(w => w.trim() && !aSet.has(w) ? `<mark class="del">${esc(w)}</mark>` : esc(w)).join("");
      const aMarked = aWords.map(w => w.trim() && !bSet.has(w) ? `<mark class="add">${esc(w)}</mark>` : esc(w)).join("");
      bHtml += `<div class="diff-line removed">${bMarked || "&nbsp;"}</div>`;
      aHtml += `<div class="diff-line added">${aMarked || "&nbsp;"}</div>`;
    }
  }
  return { bHtml, aHtml };
}

function extractEventModelHint(event) {
  if (event?.relevance?.cost_breakdown?.model) return event.relevance.cost_breakdown.model;
  if (Array.isArray(event?.entities) && event.entities.length) return event.entities[0];
  const blob = `${event?.title || ""} ${event?.summary || ""}`.toLowerCase();
  for (const cand of ["deepseek-chat", "deepseek-reasoner", "gpt-4o", "gpt-4.1", "claude-3.5-sonnet", "claude-sonnet-4", "gemini-2.5-pro", "qwen-plus", "qwen-max", "doubao"]) {
    if (blob.includes(cand)) return cand;
  }
  return event?.vendor || "";
}

function setDetailTab(tab) {
  currentDetailTab = ["diff", "history", "collab"].includes(tab) ? tab : "diff";
  if (isPublicDemo() && currentDetailTab === "collab") currentDetailTab = "diff";
  renderEventDetail();
}

function renderRoleSectionCard(role, event, { spotlight = false } = {}) {
  const rd = event.rd_impact || {};
  const pm = event.pm_impact || {};
  const ops = event.ops_impact || {};
  const cls = spotlight ? "role-spotlight" : `event-impact ${role}-card`;
  if (role === "rd") {
    return `
      <section class="${cls}">
        <h3>研发行动清单<span class="role-tag">研发</span></h3>
        <div class="event-impact-labels">${eventRisk[rd.risk_level] || ""}${rd.breaking ? " · 可能影响现有调用" : ""}</div>
        ${rd.summary ? `<p>${esc(eventDisplayText(rd.summary))}</p>` : `<p class="muted">暂无研发侧分析。</p>`}
        ${eventImpactText("建议处理时间", rd.action_window)}
        ${eventImpactText("可能影响", rd.affected_components?.join("、"))}
        ${eventImpactList(rd.migration_steps)}
      </section>
    `;
  }
  if (role === "pm") {
    return `
      <section class="${cls}">
        <h3>产品与成本建议<span class="role-tag">产品</span></h3>
        ${pm.summary ? `<p>${esc(eventDisplayText(pm.summary))}</p>` : `<p class="muted">暂无产品与业务分析。</p>`}
        ${eventImpactText("成本影响", pm.cost_impact)}
        ${eventImpactText("市场动向", pm.competitive_signal)}
        ${eventImpactList(pm.product_opportunities)}
        ${eventImpactText("建议", pm.recommended_action)}
      </section>
    `;
  }
  return `
    <section class="${cls}">
      <h3>运营与对外同步<span class="role-tag">运营</span></h3>
      <div class="event-impact-labels">${opsUrgencyLabel[ops.urgency] || "常规观察"}</div>
      ${ops.summary ? `<p>${esc(eventDisplayText(ops.summary))}</p>` : `<p class="muted">暂无运营侧分析。</p>`}
      ${eventImpactText("终端客户影响", ops.customer_impact)}
      ${eventImpactText("套餐与定价提示", ops.pricing_packaging_hint)}
      ${eventImpactText("公告/传播切入点", ops.comms_draft_angle)}
    </section>
  `;
}

function renderEventCost(relevance) {
  const cost = relevance?.cost_breakdown;
  if (!cost) return "";
  const { symbol, monthly_delta: delta } = cost;
  const moneyTone = delta < 0 ? "event-money-save" : delta > 0 ? "event-money-up" : "";
  const hasOutputChange = cost.output_old != null && cost.output_new != null;
  const unit = cost.unit_label === "1M Tokens" ? "百万 Token" : cost.unit_label;
  const priceSnippet = `单价/${esc(unit)}：输入 ${esc(`${symbol}${cost.input_old}→${symbol}${cost.input_new}`)}${hasOutputChange ? ` · 输出 ${esc(`${symbol}${cost.output_old}→${symbol}${cost.output_new}`)}` : ""}`;
  return `
    <div class="cost-inline-bar${delta > 0 ? " up" : ""}" aria-label="预计费用变化">
      <div class="cost-inline-main">
        <span class="muted" style="font-weight:650;">预计月费用变化 · ${esc(cost.model)}</span>
        <span class="cost-inline-delta ${moneyTone}">${esc(fmtDeltaMoney(delta, symbol))}</span>
        <span class="muted">（年 ${esc(fmtDeltaMoney(delta * 12, symbol, "/年"))} · ${priceSnippet}）</span>
      </div>
      <div class="action-row">
        <button class="btn btn-small" type="button" onclick="openModelCompareForEvent('${esc(cost.model)}')">去横向比价 ↗</button>
        <button class="btn btn-small" data-local-only type="button" onclick="openProfileTab()">调整用量</button>
      </div>
    </div>
  `;
}

function eventImpactList(items) {
  return items?.length ? `<ul>${items.map(item => `<li>${esc(eventDisplayText(item))}</li>`).join("")}</ul>` : "";
}

function eventImpactText(label, value) {
  return value ? `<p class="event-impact-fact"><strong>${label}</strong> ${esc(eventDisplayText(value))}</p>` : "";
}

function renderComparison(provenance, anchor) {
  const demo = isPublicDemo();
  const heading = demo ? "样例快照前后对比" : "原文前后对比";
  const verifyBtn = `<button type="button" class="btn btn-small" onclick="runEventGroundingCheck(selectedEventId, this)">核对原文依据</button>`;
  if (!anchor) {
    return `
      <section>
        <div class="event-section-header"><h3>${heading}</h3>${verifyBtn}</div>
        <div id="event-grounding-result" class="test-banner" role="status"></div>
        <p class="muted">暂无可对比的版本。</p>
      </section>
    `;
  }
  const diff = highlightSplitDiff(anchor.before_excerpt, anchor.after_excerpt);
  const sourceUrl = safeUrl(anchor.source_url);
  return `
    <section id="event-comparison">
      <div class="event-section-header event-source-controls">
        <div class="action-row">
          ${provenance.length > 1 ? `
            <select aria-label="选择对比来源" onchange="selectEventSource(Number(this.value))">
              ${provenance.map((source, index) => `<option value="${index}" ${index === selectedProvIndex ? "selected" : ""}>${esc(source.source_name || `来源 ${index + 1}`)}</option>`).join("")}
            </select>
          ` : `<strong>${esc(anchor.source_name || "监控来源")}</strong>`}
          <span class="event-context">${[anchor.section_path, eventOperation[anchor.change_op]].filter(Boolean).map(esc).join(" · ")}</span>
        </div>
        <div class="action-row">
          ${verifyBtn}
          ${sourceUrl ? `<a class="event-source-link" href="${esc(sourceUrl)}" target="_blank" rel="noopener noreferrer">${demo ? "访问参考来源" : "打开原文"} ${icon("arrow-up-right")}</a>` : ""}
        </div>
      </div>
      <div id="event-grounding-result" class="test-banner" role="status"></div>
      <div class="diff-split">
        <div class="diff-pane">
          <h4 class="diff-pane-head before">旧版本</h4>
          <div class="diff-lines" tabindex="0" aria-label="旧版本原文">${anchor.before_excerpt ? diff.bHtml : `<span class="diff-empty">没有旧版内容</span>`}</div>
        </div>
        <div class="diff-pane">
          <h4 class="diff-pane-head after">新版本</h4>
          <div class="diff-lines" tabindex="0" aria-label="新版本原文">${anchor.after_excerpt ? diff.aHtml : `<span class="diff-empty">没有新版内容</span>`}</div>
        </div>
      </div>
    </section>
  `;
}

function selectEventSource(index) {
  selectedProvIndex = index;
  renderEventDetail();
  document.querySelector("#event-comparison select")?.focus({ preventScroll: true });
}

function renderEventDetail() {
  const event = allEvents.find(item => item.id === selectedEventId);
  const container = document.getElementById("event-detail");
  if (!event) {
    container.innerHTML = `<div class="empty-state event-detail-placeholder">${icon("activity")}<p>选择一条动态，查看影响和原文。</p></div>`;
    return;
  }
  const provenance = event.provenance || [];
  const anchor = provenance[selectedProvIndex] || provenance[0];
  const history = event.temporal_context || {};
  const tags = event.relevance?.matched_tags || [];
  const context = [event.vendor, eventType[event.change_type], formatEventDate(event.first_seen_at), provenance.length > 1 ? `${provenance.length} 个来源` : ""].filter(Boolean);
  const activities = event.activities || [];
  const modelHint = extractEventModelHint(event);
  const demo = isPublicDemo();
  if (demo && currentDetailTab === "collab") currentDetailTab = "diff";

  let primaryBtn = `<button type="button" class="btn btn-primary" onclick="copyMigrationTicket(selectedEventId, this)">复制迁移工单</button>`;
  let secondaryBtn = `<button type="button" class="btn" onclick="copyRepoGrepCmd(selectedEventId, this)">复制排查命令</button>`;
  if (currentRoleView === "pm" || (currentRoleView === "all" && event.change_type === "pricing")) {
    primaryBtn = `<button type="button" class="btn btn-primary" onclick="openModelCompareForEvent('${esc(modelHint)}')">去横向比价测算 ↗</button>`;
    secondaryBtn = `<button type="button" class="btn" onclick="copyMigrationTicket(selectedEventId, this)">复制迁移工单</button>`;
  } else if (currentRoleView === "ops") {
    primaryBtn = `<button type="button" class="btn btn-primary" onclick="openBriefingModal()">预览对外简报</button>`;
    secondaryBtn = `<button type="button" class="btn" onclick="setDetailTab('diff');runEventGroundingCheck(selectedEventId, this)">核对原文依据</button>`;
  }

  let impactSectionHtml = "";
  if (currentRoleView === "rd" || currentRoleView === "pm" || currentRoleView === "ops") {
    const otherRoles = ["rd", "pm", "ops"].filter(r => r !== currentRoleView);
    const otherLabel = otherRoles.map(r => ROLE_LABELS[r]).join("、");
    impactSectionHtml = `
      ${renderRoleSectionCard(currentRoleView, event, { spotlight: true })}
      <details class="other-roles-fold">
        <summary>查看其他两个视角（${otherLabel}）</summary>
        <div class="other-roles-grid">
          ${otherRoles.map(r => renderRoleSectionCard(r, event)).join("")}
        </div>
      </details>
    `;
  } else {
    impactSectionHtml = `
      <div class="impact-grid tri">
        ${renderRoleSectionCard("rd", event)}
        ${renderRoleSectionCard("pm", event)}
        ${renderRoleSectionCard("ops", event)}
      </div>
    `;
  }

  const historyHtml = `
    <section>
      <div class="event-section-header" style="margin-bottom:8px;">
        <h3>历史变动记录</h3>
        <button type="button" class="btn btn-small" onclick="openTrendsForVendor('${esc(event.vendor)}')">查看 ${esc(event.vendor)} 完整趋势 ↗</button>
      </div>
      ${history.delta_highlight ? `<p>${esc(eventDisplayText(history.delta_highlight))}</p>` : ""}
      ${history.history_points?.length ? `
        <ol class="event-history">
          ${history.history_points.map(point => `<li><time datetime="${esc(point.date)}">${esc(point.date)}</time><div>${esc(eventDisplayText(point.label))}${point.metric_value ? `<span class="muted">${esc(point.metric_value)}</span>` : ""}</div></li>`).join("")}
        </ol>
      ` : `<p class="muted">暂时没有更早的变动记录。</p>`}
    </section>
  `;

  const actorVal = currentActorName === "workbench-user" ? "" : currentActorName;
  const collabHtml = `
    <section data-local-only>
      <form class="workflow-box" onsubmit="event.preventDefault(); saveEventWorkflow(selectedEventId, this)">
        <div class="workflow-fields">
          <label>我的协作者昵称
            <input id="sidebar-actor-name" type="text" value="${esc(actorVal)}" placeholder="如：张伟（选填）" onchange="setActorName(this.value)" />
          </label>
          <label>负责人
            <input name="assignee" value="${esc(event.assignee || "")}" placeholder="如：张伟 / 待认领" />
          </label>
          <label>负责角色
            <select name="assignee_role">
              <option value="" ${!event.assignee_role ? "selected" : ""}>未指定</option>
              <option value="rd" ${event.assignee_role === "rd" ? "selected" : ""}>研发</option>
              <option value="pm" ${event.assignee_role === "pm" ? "selected" : ""}>产品</option>
              <option value="ops" ${event.assignee_role === "ops" ? "selected" : ""}>运营</option>
            </select>
          </label>
          <label>截止日期
            <input type="date" name="action_deadline" value="${esc(event.action_deadline || "")}" />
          </label>
          <label>当前状态
            <select name="status">
              ${Object.entries(eventStatus).map(([value, label]) => `<option value="${value}" ${event.status === value ? "selected" : ""}>${label}</option>`).join("")}
            </select>
          </label>
        </div>
        <div class="action-row">
          <input name="resolution_note" style="flex:1;min-width:220px;" value="${esc(event.resolution_note || "")}" placeholder="填写迁移计划、结论或暂缓原因…" />
          <button type="submit" class="btn btn-primary">保存处置信息</button>
        </div>
      </form>
      <div class="activity-form" style="margin-top:10px;">
        <input id="activity-comment-input" placeholder="添加协作备注（如：@研发 已确认核心服务未调用该版本）" />
        <button type="button" class="btn" onclick="submitEventComment(selectedEventId, this)">发表备注</button>
      </div>
      <ul class="activity-list" id="event-activity-list" style="margin-top:10px;">
        ${renderActivityItems(activities)}
      </ul>
      <div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--border);">
        <h3 style="margin-bottom:8px;">这条提醒准确吗？</h3>
        <div class="feedback-form">
          <button type="button" class="btn" onclick="submitFeedback(selectedEventId, 'up', this)">有用${event.feedback_up ? ` · ${event.feedback_up}` : ""}</button>
          <details class="feedback-reasons">
            <summary class="btn">误报或不准${event.feedback_down ? ` · ${event.feedback_down}` : ""}</summary>
            <div class="feedback-fields">
              <select id="fb-reason" aria-label="反馈原因">
                <option value="noise_formatting">只是排版变化</option>
                <option value="noise_other">内容无关</option>
                <option value="severity_too_high">提醒级别过高</option>
                <option value="severity_too_low">提醒级别过低</option>
                <option value="duplicate">已收到相同提醒</option>
                <option value="attribution_wrong">影响分析不准确</option>
              </select>
              <input id="fb-comment" aria-label="补充说明" placeholder="补充说明（选填）" />
              <button type="button" class="btn btn-primary" onclick="submitFeedback(selectedEventId, 'down', this)">提交反馈</button>
            </div>
          </details>
        </div>
      </div>
    </section>
  `;

  const tabBody = currentDetailTab === "history"
    ? historyHtml
    : currentDetailTab === "collab"
      ? collabHtml
      : renderComparison(provenance, anchor);

  container.innerHTML = `
    <div class="event-detail-head">
      <div class="event-detail-meta event-labels">${severityBadge(event.severity)}${originBadgeHtml(event.data_origin)}<span>${context.map(esc).join(" · ")}</span>${event.assignee ? `<span class="role-tag">负责人: ${esc(event.assignee)}</span>` : ""}${event.action_deadline ? `<span class="badge badge-P0">截止 ${esc(event.action_deadline)}</span>` : ""}</div>
      <h2 class="event-detail-heading">${esc(eventDisplayText(event.title))}</h2>
      ${event.summary ? `<p class="event-summary">${esc(eventDisplayText(event.summary))}</p>` : ""}
      <div class="event-section-header event-actions">
        ${event.relevance?.matched ? `<span class="event-match"><strong>与我相关</strong>${tags.length ? ` · ${tags.map(esc).join("、")}` : ""}</span>` : `<span class="muted" style="font-size:12px;">系统信号</span>`}
        <div class="action-row">
          ${primaryBtn}
          ${secondaryBtn}
          <details class="action-menu">
            <summary class="btn">更多操作 ▾</summary>
            <div class="action-menu-popover">
              <button type="button" class="btn" onclick="this.closest('details').open=false;setDetailTab('diff');runEventGroundingCheck(selectedEventId, this)">核对原文依据</button>
              <button type="button" class="btn" onclick="this.closest('details').open=false;openModelCompareForEvent('${esc(modelHint)}')">去横向比价测算 ↗</button>
              <button type="button" class="btn" onclick="this.closest('details').open=false;copyMigrationTicket(selectedEventId, this)">复制迁移工单</button>
              <button type="button" class="btn" onclick="this.closest('details').open=false;copyRepoGrepCmd(selectedEventId, this)">复制排查命令</button>
              <select aria-label="处理状态" data-local-only onchange="updateStatus(selectedEventId, this.value, this)">
                ${Object.entries(eventStatus).map(([value, label]) => `<option value="${value}" ${event.status === value ? "selected" : ""}>状态：${label}</option>`).join("")}
              </select>
              <button type="button" class="btn" data-local-only onclick="this.closest('details').open=false;dispatchNow(selectedEventId, this)">发送通知</button>
              <button type="button" class="btn" data-local-only onclick="this.closest('details').open=false;dispatchRolesNow(selectedEventId, this)">按关注组推送</button>
            </div>
          </details>
        </div>
      </div>
    </div>

    ${renderEventCost(event.relevance)}
    ${impactSectionHtml}

    <div class="detail-tabs" role="tablist" aria-label="详情证据与处置">
      <button type="button" class="detail-tab-btn${currentDetailTab === "diff" ? " active" : ""}" role="tab" aria-selected="${currentDetailTab === "diff"}" onclick="setDetailTab('diff')">原文对比与核验</button>
      <button type="button" class="detail-tab-btn${currentDetailTab === "history" ? " active" : ""}" role="tab" aria-selected="${currentDetailTab === "history"}" onclick="setDetailTab('history')">历史变化 (${history.history_points?.length || 0})</button>
      <button type="button" class="detail-tab-btn${currentDetailTab === "collab" ? " active" : ""}" role="tab" aria-selected="${currentDetailTab === "collab"}" data-local-only onclick="setDetailTab('collab')">处置与协作${activities.length ? ` (${activities.length})` : ""}</button>
    </div>
    <div class="detail-tab-panel">${tabBody}</div>
  `;
}

async function updateStatus(id, status, field) {
  field.disabled = true;
  try {
    const updated = await api(`/api/v1/events/${encodeURIComponent(id)}/status`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status }),
    });
    if (updated.status !== status) throw new Error();
    toast(`已标记为${eventStatus[status]}`);
    await loadEvents();
  } catch {
    field.value = allEvents.find(event => event.id === id)?.status || "OPEN";
    toast("无法更新处理状态，请重试。");
  } finally {
    field.disabled = false;
  }
}

async function dispatchNow(id, button) {
  button.disabled = true;
  try {
    const result = await api(`/api/v1/events/${encodeURIComponent(id)}/dispatch`, { method: "POST" });
    if (result.status !== "SENT") throw new Error();
    const simulated = result.delivery?.response_body?.includes("dry-run");
    toast(simulated ? "尚未配置通知渠道。可在设置中添加。" : "通知已发送。");
  } catch {
    toast("发送失败，请检查设置中的通知渠道。");
  } finally {
    button.disabled = false;
  }
}

async function submitFeedback(id, vote, button) {
  const reason_tag = vote === "up" ? "accurate" : document.getElementById("fb-reason").value;
  const comment = vote === "down" ? document.getElementById("fb-comment").value : "";
  button.disabled = true;
  try {
    const updated = await api(`/api/v1/events/${encodeURIComponent(id)}/feedback`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ vote, reason_tag, comment, reviewer: "workbench-user" }),
    });
    if (!updated.feedback_id) throw new Error();
    const event = allEvents.find(item => item.id === id);
    if (event) {
      event.feedback_up = updated.feedback_up;
      event.feedback_down = updated.feedback_down;
    }
    if (id === selectedEventId) renderEventDetail();
    toast("已收到你的反馈。");
  } catch {
    toast("暂时无法提交反馈，请重试。");
  } finally {
    button.disabled = false;
  }
}

function renderActivityItems(activities) {
  if (!activities || !activities.length) {
    return '<li class="muted" style="font-size:12.5px;">暂无协作记录，可认领负责人或添加备注。</li>';
  }
  return activities.map(act => {
    const roleLbl = ROLE_LABELS[act.actor_role] || act.actor_role || "";
    const ts = act.created_at ? formatEventDate(act.created_at) : "";
    return `
      <li class="activity-item">
        <div class="activity-meta">
          <span><strong>${esc(act.actor_name)}</strong>${roleLbl ? ` · ${esc(roleLbl)}` : ""}</span>
          <span>${esc(ts)}</span>
        </div>
        <div>${esc(act.content || act.action_type)}</div>
      </li>
    `;
  }).join("");
}

async function loadEventActivities(eventId) {
  if (!eventId) return;
  const data = await api(`/api/v1/events/${encodeURIComponent(eventId)}/activities`);
  const ev = allEvents.find(item => item.id === eventId);
  if (ev) ev.activities = data.activities || [];
  if (eventId === selectedEventId) {
    const ul = document.getElementById("event-activity-list");
    if (ul) ul.innerHTML = renderActivityItems(data.activities || []);
  }
}

async function saveEventWorkflow(eventId, form) {
  const btn = form.querySelector('button[type="submit"]');
  if (btn) btn.disabled = true;
  try {
    const payload = {
      assignee: form.querySelector('[name="assignee"]').value.trim(),
      assignee_role: form.querySelector('[name="assignee_role"]').value,
      action_deadline: form.querySelector('[name="action_deadline"]').value.trim(),
      status: form.querySelector('[name="status"]').value,
      resolution_note: form.querySelector('[name="resolution_note"]').value.trim(),
    };
    const updated = await api(`/api/v1/events/${encodeURIComponent(eventId)}/workflow`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (updated?.id) {
      allEvents = allEvents.map(item => item.id === eventId ? updated : item);
      renderEventDetail();
      toast("已保存处置与协作信息。");
    }
  } catch (err) {
    reportError(err);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function submitEventComment(eventId, button) {
  const input = document.getElementById("activity-comment-input");
  const content = (input?.value || "").trim();
  if (!content) {
    toast("请先输入协作备注内容。");
    return;
  }
  button.disabled = true;
  try {
    await api(`/api/v1/events/${encodeURIComponent(eventId)}/activities`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action_type: "comment", content }),
    });
    input.value = "";
    await loadEventActivities(eventId);
    toast("已添加协作备注。");
  } catch (err) {
    reportError(err);
  } finally {
    button.disabled = false;
  }
}

async function dispatchRolesNow(eventId, button) {
  button.disabled = true;
  try {
    const res = await api(`/api/v1/events/${encodeURIComponent(eventId)}/dispatch-roles`, { method: "POST" });
    if (!res.matched_count) {
      toast("当前没有匹配该事件级别或类型的启用关注组。");
      return;
    }
    const names = (res.deliveries || []).map(d => d.channel_name).join("、");
    toast(`已按规则路由推送至：${names}`);
    await loadEventActivities(eventId);
  } catch (err) {
    reportError(err);
  } finally {
    button.disabled = false;
  }
}

async function copyMigrationTicket(eventId, button) {
  button.disabled = true;
  try {
    const demo = isPublicDemo();
    const ticket = await api(`/api/v1/events/${encodeURIComponent(eventId)}/ticket`, demo ? undefined : { method: "POST" });
    if (!ticket.issue_markdown) throw new Error();
    await navigator.clipboard.writeText(ticket.issue_markdown);
    toast("已复制标准迁移工单 Markdown（可直接粘贴到 GitHub Issue / Jira / 飞书任务）。");
    if (!demo) await loadEventActivities(eventId);
  } catch (err) {
    reportError(err);
  } finally {
    button.disabled = false;
  }
}

async function copyRepoGrepCmd(eventId, button) {
  button.disabled = true;
  try {
    const ticket = await api(`/api/v1/events/${encodeURIComponent(eventId)}/ticket`);
    const cmd = ticket.grep_commands?.ripgrep;
    if (!cmd) throw new Error();
    await navigator.clipboard.writeText(cmd);
    toast(`已复制代码库排查命令：${cmd}`);
  } catch (err) {
    reportError(err);
  } finally {
    button.disabled = false;
  }
}

async function runEventGroundingCheck(eventId, button) {
  const banner = document.getElementById("event-grounding-result");
  button.disabled = true;
  if (banner) {
    banner.className = "test-banner info";
    banner.textContent = "正在对照原文 Diff 与时间线证据校验价格、日期与版本号…";
  }
  try {
    const res = await api("/api/v1/eval/grounding-check", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ event_id: eventId }),
    });
    if (res.error) throw new Error(res.error);
    const claims = (res.checked_claims || []).map(c => `${c.type}:${c.value}`).join("、");
    if (res.grounded) {
      const msg = res.checked_count
        ? `原文核对通过：已核对 ${res.checked_count} 处关键价格/日期/版本号（${claims}），均与原文一致。`
        : `原文核对通过：影响分析与原文证据一致，未发现无依据的价格、日期或版本号。`;
      if (banner) {
        banner.className = "test-banner ok";
        banner.textContent = msg;
      }
      toast("原文核对通过，所有关键数据均有依据。");
    } else {
      const bad = (res.ungrounded_claims || []).map(c => `${c.type}:${c.value}`).join("、");
      const msg = `发现 ${res.ungrounded_count} 处未在原文中找到依据的表述：${bad}`;
      if (banner) {
        banner.className = "test-banner err";
        banner.textContent = msg;
      }
      toast(msg);
    }
  } catch (err) {
    if (banner) {
      banner.className = "test-banner err";
      banner.textContent = "溯源校验未能完成，请稍后重试。";
    }
    reportError(err);
  } finally {
    button.disabled = false;
  }
}
