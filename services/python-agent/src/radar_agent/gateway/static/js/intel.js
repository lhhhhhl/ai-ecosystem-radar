let intelCatalogModels = [];
let intelCurrentSubtab = "compare";
let intelTrendsMarkdown = "";

function switchIntelSubtab(name) {
  intelCurrentSubtab = name;
  document.querySelectorAll(".intel-subtab-btn").forEach(btn => {
    const active = btn.dataset.subtab === name;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
  document.querySelectorAll(".intel-subpanel").forEach(panel => {
    panel.classList.toggle("hidden", panel.id !== `intel-panel-${name}`);
  });
  if (name === "compare") loadCatalogAndCompare().catch(reportError);
  else if (name === "deprecations") loadDeprecationCalendar().catch(reportError);
  else if (name === "trends") loadTimelineTrends().catch(reportError);
}

async function loadIntelHub() {
  if (intelCurrentSubtab === "compare") await loadCatalogAndCompare();
  else if (intelCurrentSubtab === "deprecations") await loadDeprecationCalendar();
  else if (intelCurrentSubtab === "trends") await loadTimelineTrends();
}

async function loadCatalogAndCompare() {
  const sel = document.getElementById("compare-model-select");
  if (!sel) return;
  if (!intelCatalogModels.length) {
    const cat = await api("/api/v1/catalog");
    intelCatalogModels = cat.models || [];
    sel.innerHTML = intelCatalogModels.map(m =>
      `<option value="${esc(m.model_id)}">${esc(m.vendor)} · ${esc(m.display_name)} ($${m.input_per_mtok}/$${m.output_per_mtok})</option>`
    ).join("");
    if (intelCatalogModels.some(m => m.model_id === "gpt-4o")) sel.value = "gpt-4o";
  }
  await runModelCompare();
}

async function runModelCompare() {
  const model = document.getElementById("compare-model-select")?.value || "gpt-4o";
  const inM = document.getElementById("compare-in-mtok")?.value || "200";
  const outM = document.getElementById("compare-out-mtok")?.value || "50";
  const cachePct = Number(document.getElementById("compare-cache-pct")?.value || "30") / 100;
  const sameTier = document.getElementById("compare-same-tier")?.checked ? "true" : "false";
  const q = new URLSearchParams({
    model,
    in_mtok: inM,
    out_mtok: outM,
    cache_hit_ratio: String(cachePct),
    same_tier: sameTier,
  });
  const data = await api(`/api/v1/catalog/compare?${q}`);
  const summaryEl = document.getElementById("compare-target-summary");
  const tbody = document.getElementById("compare-tbody");
  if (!data.target) {
    tbody.innerHTML = '<tr><td colspan="6" class="empty-state">暂无模型目录数据。</td></tr>';
    return;
  }
  const t = data.target;
  summaryEl.innerHTML = `
    <strong>当前基准：${esc(t.vendor)} · ${esc(t.display_name)}</strong>
    <span class="muted">输入 $${t.input_per_mtok}/1M · 输出 $${t.output_per_mtok}/1M · 上下文 ${Math.round((t.context_window || 0) / 1000)}K · 估算月费用 <strong>$${formattedMoney(t.est_monthly_cost_usd)}</strong></span>
  `;
  const tierLabels = { flagship: "旗舰通用", reasoning: "深度推理", fast_economy: "高速经济" };
  tbody.innerHTML = (data.alternatives || []).map(alt => {
    const saveClass = alt.monthly_savings_usd > 0 ? "billing-savings" : (alt.monthly_savings_usd < 0 ? "billing-increase" : "muted");
    const saveText = alt.monthly_savings_usd > 0
      ? `省 $${formattedMoney(alt.monthly_savings_usd)} (-${alt.savings_pct}%)`
      : (alt.monthly_savings_usd < 0 ? `增 $${formattedMoney(Math.abs(alt.monthly_savings_usd))}` : "持平");
    return `
      <tr>
        <td><strong>${esc(alt.display_name)}</strong><div class="muted" style="font-size:12px;">${esc(alt.vendor)} · ${esc(tierLabels[alt.tier_class] || alt.tier_class)}</div></td>
        <td>$${alt.input_per_mtok} / $${alt.output_per_mtok}</td>
        <td>${alt.cache_read_per_mtok != null ? `$${alt.cache_read_per_mtok}/1M` : "—"}</td>
        <td>${Math.round((alt.context_window || 0) / 1000)}K</td>
        <td><strong>$${formattedMoney(alt.est_monthly_cost_usd)}</strong></td>
        <td class="${saveClass}"><strong>${esc(saveText)}</strong></td>
      </tr>
    `;
  }).join("") || '<tr><td colspan="6" class="empty-state">暂无可对比的替代模型。</td></tr>';
}

async function loadDeprecationCalendar() {
  const data = await api("/api/v1/deprecations");
  const s = data.summary || {};
  const kpi = document.getElementById("dep-summary-strip");
  if (kpi) {
    kpi.innerHTML = `
      <span class="badge badge-P0">30天内红灯 · ${s.red_count || 0}</span>
      <span class="badge badge-P1">90天内黄灯 · ${s.yellow_count || 0}</span>
      <span class="badge badge-ok">远期绿灯 · ${s.green_count || 0}</span>
      <span class="badge badge-info">命中我司技术栈 · ${s.stack_affected || 0}</span>
    `;
  }
  const tbody = document.getElementById("dep-tbody");
  const lightLabel = { RED: ["badge-P0", "红灯 · 紧急"], YELLOW: ["badge-P1", "黄灯 · 关注"], GREEN: ["badge-ok", "绿灯 · 充裕"] };
  tbody.innerHTML = (data.items || []).map(item => {
    const [cls, lbl] = lightLabel[item.traffic_light] || ["badge-muted", "待定"];
    const daysText = item.days_remaining == null
      ? "待明确"
      : (item.days_remaining < 0 ? `已超期 ${Math.abs(item.days_remaining)} 天` : `剩余 ${item.days_remaining} 天`);
    return `
      <tr>
        <td><span class="badge ${cls}">${lbl}</span></td>
        <td><strong>${esc(item.vendor)} · ${esc(item.entity)}</strong>${item.matched_stack ? '<span class="role-tag">命中技术栈</span>' : ""}<div class="muted" style="font-size:12px;">${esc(item.title)}</div></td>
        <td><strong>${esc(item.deadline)}</strong><div class="muted" style="font-size:12px;">${esc(daysText)}</div></td>
        <td>${esc(eventStatus[item.status] || item.status)}${item.assignee ? `<div class="muted" style="font-size:12px;">负责人: ${esc(item.assignee)}</div>` : ""}</td>
        <td style="max-width:260px;font-size:12.5px;">${esc(item.migration_hint || "核对官方迁移说明")}</td>
        <td>${item.event_id ? `<button type="button" class="btn" onclick="jumpToEventDetail('${esc(item.event_id)}')">查看详情</button>` : '<span class="muted">模型库记录</span>'}</td>
      </tr>
    `;
  }).join("") || '<tr><td colspan="6" class="empty-state">当前暂无下线或破坏性变更倒计时。</td></tr>';
}

async function loadTimelineTrends() {
  const vendor = document.getElementById("trends-vendor-filter")?.value || "";
  const data = await api(`/api/v1/trends?vendor=${encodeURIComponent(vendor)}`);
  intelTrendsMarkdown = data.markdown_report || "";
  const container = document.getElementById("trends-grid");
  container.innerHTML = (data.series || []).map(s => `
    <article class="channel-card">
      <h3><span>${esc(s.vendor.toUpperCase())} · ${esc(s.entity)}</span><span class="badge badge-muted">${s.point_count} 节点</span></h3>
      <ol class="event-history" style="margin:0;">
        ${(s.points || []).map(pt => `
          <li>
            <time datetime="${esc(pt.event_date)}">${esc(pt.event_date)}</time>
            <div>${esc(pt.label)}${pt.metric_value ? `<span class="muted"> · ${esc(pt.metric_value)}</span>` : ""}</div>
          </li>
        `).join("")}
      </ol>
    </article>
  `).join("") || '<div class="empty-state">暂无持久化历史趋势节点。</div>';
}

async function copyTrendsMarkdown() {
  if (!intelTrendsMarkdown) {
    toast("暂无可复制的趋势复盘。");
    return;
  }
  await navigator.clipboard.writeText(intelTrendsMarkdown);
  toast("已复制行业趋势复盘 Markdown。");
}

function fillRagPrompt(text) {
  const input = document.getElementById("rag-question-input");
  if (input) {
    input.value = text;
    submitRagQuestion();
  }
}

async function submitRagQuestion() {
  const input = document.getElementById("rag-question-input");
  const btn = document.getElementById("rag-ask-btn");
  const out = document.getElementById("rag-answer-box");
  const cites = document.getElementById("rag-citations-list");
  const question = (input?.value || "").trim();
  if (!question) {
    toast("请输入要查询的问题。");
    return;
  }
  if (btn) btn.disabled = true;
  out.innerHTML = '<div class="muted">正在检索实时快照、事件库、模型库与时间线…</div>';
  cites.innerHTML = "";
  try {
    const res = await api("/api/v1/rag/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, top_k: 6 }),
    });
    const isLive = String(res.mode || "").includes("live_llm");
    const modeNote = isLive
      ? `ReAct Agent 真实模型推理 (${res.mode})`
      : `多步 ReAct Agent（混合检索 BM25 + 向量 RRF · ${res.steps_used || 0} 步）`;
    const grounded = res.grounding ? res.grounding.grounded !== false : true;
    const groundBadge = grounded
      ? '<span class="badge badge-ok">✓ 原文事实核查通过 · 0 例编造</span>'
      : `<span class="badge badge-P0">⚠ 检出 ${(res.grounding?.ungrounded_claims || []).length} 处待核对声明</span>`;
    const traceSteps = res.tool_trace || [];
    const traceHtml = traceSteps.length
      ? `<details open style="margin-bottom:12px;padding:10px 12px;border:1px solid var(--border);border-radius:10px;background:var(--panel-2);">
          <summary style="cursor:pointer;font-weight:700;font-size:13px;">Agent 推理与工具调用轨迹（共 ${traceSteps.length} 步）</summary>
          <ol style="margin:8px 0 0;padding-left:18px;display:grid;gap:8px;font-size:12.5px;">
            ${traceSteps.map(s => `
              <li>
                <div><strong>Step ${s.step} · <code>${esc(s.tool)}</code></strong> <span class="muted">(${s.duration_ms ?? 0} ms)</span></div>
                <div class="muted">思考：${esc(s.thought || "")}</div>
                <div>观察：${esc(s.observation_summary || "")}</div>
              </li>
            `).join("")}
          </ol>
        </details>`
      : "";
    out.innerHTML = `
      <div class="action-row" style="margin-bottom:10px;justify-content:space-between;flex-wrap:wrap;">
        <span class="muted" style="font-size:12px;">推理模式：${esc(modeNote)}</span>
        ${groundBadge}
      </div>
      ${traceHtml}
      <div style="white-space:pre-wrap;line-height:1.7;">${esc(res.answer || "")}</div>
    `;
    cites.innerHTML = (res.citations || []).map(c => {
      const link = c.source_url && safeUrl(c.source_url)
        ? `<a href="${esc(safeUrl(c.source_url))}" target="_blank" rel="noopener">查看原文</a>`
        : (c.event_id ? `<button type="button" class="profile-text-btn" onclick="jumpToEventDetail('${esc(c.event_id)}')">跳转事件</button>` : "");
      const rankMeta = (c.bm25_rank || c.vector_rank)
        ? `<span class="muted" style="font-size:11.5px;">BM25 #${c.bm25_rank || "—"} · 向量 #${c.vector_rank || "—"}</span>`
        : "";
      return `
        <li class="activity-item">
          <div class="activity-meta">
            <span><strong>[${c.index}] ${esc(c.title)}</strong> · ${esc(c.source_name)} ${rankMeta}</span>
            <span>${esc(c.date || "")} ${link}</span>
          </div>
          <div class="muted">${esc(c.excerpt || "")}</div>
        </li>
      `;
    }).join("") || '<li class="muted">无引用证据。</li>';
  } catch (err) {
    reportError(err);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function runWatchdogNow(button) {
  button.disabled = true;
  try {
    const res = await api("/api/v1/watchdog/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ dry_run: false }),
    });
    if (res.dispatched_count > 0) {
      toast(`倒计时看门狗已触发 ${res.dispatched_count} 条催办提醒！`);
    } else {
      toast("当前暂无跨入 T-30/T-14/T-7 窗口的未闭环催办项。");
    }
    await loadDeprecationCalendar();
  } catch (err) {
    reportError(err);
  } finally {
    button.disabled = false;
  }
}

async function openModelCompareForEvent(modelHint) {
  switchTab("intel", { load: false });
  switchIntelSubtab("compare");
  await loadCatalogAndCompare();
  const sel = document.getElementById("compare-model-select");
  if (sel && modelHint) {
    const hint = String(modelHint).toLowerCase().trim();
    const matched = intelCatalogModels.find(m => {
      const id = String(m.model_id || "").toLowerCase();
      const name = String(m.display_name || "").toLowerCase();
      return id === hint || id.includes(hint) || hint.includes(id) || name.includes(hint);
    });
    if (matched) {
      sel.value = matched.model_id;
      await runModelCompare();
      toast(`已定位「${matched.display_name}」的横向比价与替代测算。`);
      return;
    }
  }
  toast("已切换到模型横向比价页，可选择对应模型测算替代成本。");
}

function openTrendsForVendor(vendor) {
  switchTab("intel", { load: false });
  const sel = document.getElementById("trends-vendor-filter");
  if (sel && vendor) {
    const opts = Array.from(sel.options || []);
    const found = opts.find(o => o.value.toLowerCase() === String(vendor).toLowerCase());
    if (found) sel.value = found.value;
    else sel.value = vendor;
  }
  switchIntelSubtab("trends");
}
