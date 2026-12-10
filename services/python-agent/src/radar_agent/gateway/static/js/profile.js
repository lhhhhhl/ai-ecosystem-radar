async function loadProfileAndBilling() {
  const fields = document.getElementById("profile-fields");
  const status = document.getElementById("profile-loading");
  fields.disabled = true;
  status.textContent = "正在读取关注设置…";

  const billing = loadBillingOverview();
  try {
    const profile = await api("/api/v1/profile");
    if (profile.error) throw new Error(profile.error);
    renderStackProfileForm(profile);
    fields.disabled = false;
    status.textContent = "";
  } catch {
    status.textContent = "暂时无法读取关注设置。重新打开此页面可重试。";
  }
  await billing;
}

async function loadBillingOverview() {
  try {
    const overview = await api("/api/v1/overview");
    if (overview.error) throw new Error(overview.error);
    renderBillingOverview(overview);
  } catch {
    document.getElementById("billing-kpis").textContent = "暂时无法读取费用估算。";
    document.getElementById("billing-items").replaceChildren();
  }
}

let currentProfileInputMode = "tokens";

function setProfileInputMode(mode) {
  currentProfileInputMode = ["spend", "tokens", "csv"].includes(mode) ? mode : "tokens";
  document.querySelectorAll(".profile-mode-btn").forEach(btn => {
    const active = btn.dataset.mode === currentProfileInputMode;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
  ["spend", "tokens", "csv"].forEach(m => {
    const el = document.getElementById(`profile-mode-${m}`);
    if (el) el.classList.toggle("hidden", m !== currentProfileInputMode);
  });
}

function loadCsvFileIntoTextarea(input) {
  const file = input.files?.[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {
    const box = document.getElementById("profile-csv-text");
    if (box) box.value = String(reader.result || "");
  };
  reader.readAsText(file, "utf-8");
}

async function importUsageCsvNow(button) {
  const csvText = (document.getElementById("profile-csv-text")?.value || "").trim();
  if (!csvText) {
    toast("请先选择 CSV 文件或粘贴账单内容。");
    return;
  }
  button.disabled = true;
  try {
    const res = await api("/api/v1/profile/import-usage-csv", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ csv_text: csvText, merge: true }),
    });
    if (res.error) {
      toast(res.error);
      return;
    }
    if (res.profile) renderStackProfileForm(res.profile);
    await Promise.allSettled([loadMetrics(), loadEvents(), loadBillingOverview()]);
    const cacheNote = res.detected_cache_hit_ratio != null ? `，自动识别缓存命中率 ${Math.round(res.detected_cache_hit_ratio * 100)}%` : "";
    toast(`已解析 ${res.rows_parsed} 行，导入 ${res.imported_models} 个模型用量${cacheNote}`);
  } catch (err) {
    reportError(err);
  } finally {
    button.disabled = false;
  }
}

function renderStackProfileForm(profile) {
  for (const [kind, available, selected] of [
    ["vendor", profile.available_vendors, profile.vendors],
    ["entity", profile.available_libraries, profile.entities],
  ]) {
    const active = new Set((selected || []).map(name => name.toLowerCase()));
    const choices = new Map((available || []).map(name => [name.toLowerCase(), name]));
    for (const name of selected || []) {
      if (!choices.has(name.toLowerCase())) choices.set(name.toLowerCase(), name);
    }
    document.getElementById(`profile-${kind}-chips`).innerHTML = Array.from(choices, ([key, name]) =>
      `<button type="button" class="chip" data-val="${esc(name)}" aria-pressed="${active.has(key)}"
        onclick="this.setAttribute('aria-pressed', this.getAttribute('aria-pressed') !== 'true')">${esc(name)}</button>`
    ).join("");
  }

  document.getElementById("profile-keywords").value = (profile.custom_keywords || []).join("，");
  document.getElementById("profile-in-mtok").value = profile.monthly_input_mtok ?? 200;
  document.getElementById("profile-out-mtok").value = profile.monthly_output_mtok ?? 50;

  setProfileInputMode(profile.input_mode || "tokens");
  const spendEl = document.getElementById("profile-monthly-spend");
  if (spendEl) spendEl.value = profile.monthly_spend || "";
  const spendCcy = document.getElementById("profile-spend-currency");
  if (spendCcy) spendCcy.value = profile.spend_currency || "CNY";
  const presetEl = document.getElementById("profile-workload-preset");
  if (presetEl) presetEl.value = profile.workload_preset || "agent_code";

  const cachePct = Math.round((profile.cache_hit_ratio || 0) * 100);
  const longPct = Math.round((profile.long_context_ratio || 0) * 100);
  const batchPct = Math.round((profile.batch_ratio || 0) * 100);
  const cacheEl = document.getElementById("profile-cache-ratio");
  if (cacheEl) { cacheEl.value = cachePct; document.getElementById("lbl-cache-pct").textContent = `${cachePct}%`; }
  const longEl = document.getElementById("profile-longctx-ratio");
  if (longEl) { longEl.value = longPct; document.getElementById("lbl-longctx-pct").textContent = `${longPct}%`; }
  const batchEl = document.getElementById("profile-batch-ratio");
  if (batchEl) { batchEl.value = batchPct; document.getElementById("lbl-batch-pct").textContent = `${batchPct}%`; }
  const fxEl = document.getElementById("profile-fx-rate");
  if (fxEl) fxEl.value = profile.usd_cny_rate ?? 7.2;

  const suggestions = [...(profile.available_libraries || []), ...(profile.available_vendors || [])];
  document.getElementById("usage-name-suggestions").innerHTML = suggestions.map(name =>
    `<option value="${esc(name)}"></option>`
  ).join("");
  document.getElementById("profile-usage-rows").replaceChildren();
  document.getElementById("profile-usage-details").open = Boolean(profile.usage?.length);
  for (const row of profile.usage || []) addUsageRow(row);
}

function toggleAllChips(kind, selected) {
  document.querySelectorAll(`#profile-${kind}-chips .chip`).forEach(button => {
    button.setAttribute("aria-pressed", selected);
  });
}

function addUsageRow(usage) {
  const row = document.createElement("div");
  row.className = "profile-usage-row";
  const input = usage?.input_mtok ?? document.getElementById("profile-in-mtok").value;
  const output = usage?.output_mtok ?? document.getElementById("profile-out-mtok").value;
  row.innerHTML = `
    <label class="profile-field profile-usage-name">
      <span>模型或厂商</span>
      <input class="u-name" list="usage-name-suggestions" value="${esc(usage?.name)}" placeholder="例如 deepseek-chat" />
    </label>
    <label class="profile-field">
      <span>输入（百万 Token/月）</span>
      <input type="number" class="u-in" min="0" step="any" value="${esc(input)}" />
    </label>
    <label class="profile-field">
      <span>输出（百万 Token/月）</span>
      <input type="number" class="u-out" min="0" step="any" value="${esc(output)}" />
    </label>
    <button type="button" class="profile-text-btn" onclick="this.parentElement.remove(); document.getElementById('profile-add-usage').focus()">移除</button>
  `;
  document.getElementById("profile-usage-rows").appendChild(row);
  if (!usage) row.querySelector(".u-name").focus();
}

async function saveStackProfile() {
  const selected = kind => Array.from(
    document.querySelectorAll(`#profile-${kind}-chips [aria-pressed="true"]`), button => button.dataset.val
  );
  const usage = Array.from(document.querySelectorAll(".profile-usage-row"), row => ({
    name: row.querySelector(".u-name").value.trim(),
    input_mtok: Number(row.querySelector(".u-in").value),
    output_mtok: Number(row.querySelector(".u-out").value),
  })).filter(row => row.name);

  await updateStackProfile({
    vendors: selected("vendor"),
    entities: selected("entity"),
    custom_keywords: document.getElementById("profile-keywords").value.split(/[,，\n]+/).map(s => s.trim()).filter(Boolean),
    input_mode: currentProfileInputMode,
    monthly_spend: Number(document.getElementById("profile-monthly-spend")?.value || 0),
    spend_currency: document.getElementById("profile-spend-currency")?.value || "CNY",
    workload_preset: document.getElementById("profile-workload-preset")?.value || "agent_code",
    monthly_input_mtok: Number(document.getElementById("profile-in-mtok").value),
    monthly_output_mtok: Number(document.getElementById("profile-out-mtok").value),
    cache_hit_ratio: Number(document.getElementById("profile-cache-ratio")?.value || 0) / 100,
    long_context_ratio: Number(document.getElementById("profile-longctx-ratio")?.value || 0) / 100,
    batch_ratio: Number(document.getElementById("profile-batch-ratio")?.value || 0) / 100,
    usd_cny_rate: Number(document.getElementById("profile-fx-rate")?.value || 7.2),
    usage,
  }, "已保存关注与 FinOps 测算参数");
}

async function resetStackProfile() {
  await updateStackProfile({
    vendors: ["DeepSeek", "OpenAI", "Anthropic", "vLLM"],
    entities: ["deepseek-chat", "gpt-4-turbo", "gpt-4o", "claude-code", "vllm", "mcp"],
    custom_keywords: [],
    input_mode: "tokens",
    monthly_spend: 0,
    spend_currency: "CNY",
    workload_preset: "agent_code",
    monthly_input_mtok: 200,
    monthly_output_mtok: 50,
    cache_hit_ratio: 0,
    long_context_ratio: 0,
    batch_ratio: 0,
    usd_cny_rate: 7.2,
    usage: [],
  }, "已恢复默认关注和用量");
}

async function updateStackProfile(payload, message) {
  const fields = document.getElementById("profile-fields");
  fields.disabled = true;
  try {
    const updated = await api("/api/v1/profile", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (updated.error) throw new Error(updated.error);
    renderStackProfileForm(updated);
    await Promise.allSettled([loadMetrics(), loadEvents(), loadBillingOverview()]);
    toast(message);
  } catch {
    toast("保存关注设置失败，请重试");
  } finally {
    fields.disabled = false;
  }
}

function billingMoney(amount, symbol) {
  return symbol + Math.abs(amount).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

function billingDirection(amount, symbol) {
  if (amount === 0) return "费用持平";
  return `${amount < 0 ? "少花" : "多花"} ${billingMoney(amount, symbol)}`;
}

function billingTone(amount) {
  return amount < 0 ? "billing-savings" : amount > 0 ? "billing-increase" : "";
}

function renderBillingOverview(overview) {
  const impacts = overview.pricing_impacts || [];
  const matched = impacts.filter(item => item.matched);
  const currencies = [
    { code: "USD", label: "美元", symbol: "$", total: Number(overview.monthly_delta_usd || 0) },
    { code: "CNY", label: "人民币", symbol: "¥", total: Number(overview.monthly_delta_cny || 0) },
  ].filter(currency => matched.some(item => item.cost_breakdown.currency === currency.code));
  const summary = document.getElementById("billing-kpis");
  if (currencies.length) {
    summary.innerHTML = `<div class="billing-summary">${currencies.map(({ label, symbol, total }) => `
      <div class="billing-summary-line">
        <span class="muted">${label} · 预计每月</span>
        <strong class="${billingTone(total)}">${billingDirection(total, symbol)}</strong>
        <span class="muted">${total ? `按一年估算 ${billingDirection(total * 12, symbol)}` : "按当前月用量估算"}</span>
      </div>`).join("")}</div>`;
  } else {
    summary.innerHTML = `<p class="empty-state">你关注的模型和工具暂无可估算的价格变动。</p>`;
  }

  if (impacts.length && overview.events_by_origin?.demo) {
    summary.insertAdjacentHTML("beforeend", '<p class="form-hint">当前包含演示动态，估算可能采用演示价格。</p>');
  }
  const list = document.getElementById("billing-items");
  const ordered = [...matched, ...impacts.filter(item => !item.matched)];
  list.innerHTML = ordered.map(item => {
    const cost = item.cost_breakdown;
    const delta = Number(cost.monthly_delta);
    const symbol = cost.symbol;
    const priceUnit = cost.unit_label === "千 Tokens" ? "千 Token" : "百万 Token";
    const priceChange = (oldPrice, newPrice) => esc(`${symbol}${oldPrice} → ${symbol}${newPrice}`);
    const outputPrice = cost.output_old != null && cost.output_new != null
      ? `<dt>输出单价</dt><dd>${priceChange(cost.output_old, cost.output_new)}</dd>`
      : "";
    const rangeHtml = delta !== 0 && cost.monthly_delta_low != null && cost.monthly_delta_high != null
      ? `<span class="muted">估算区间 ${esc(billingMoney(cost.monthly_delta_low, symbol))} ~ ${esc(billingMoney(cost.monthly_delta_high, symbol))}</span>`
      : "";
    const assumptionsHtml = (cost.assumptions || []).length
      ? `<dt>测算假设</dt><dd>${cost.assumptions.map(a => esc(a)).join("<br>")}</dd>`
      : "";
    return `<li class="profile-price-item">
      <div class="profile-price-head">
        <div>
          <h4>${esc(cost.model)}</h4>
          <p class="muted">${esc(item.vendor)} · ${item.matched ? "与你相关" : "未关注"}</p>
        </div>
        <div class="profile-price-delta">
          <strong class="${billingTone(delta)}">${delta ? "每月" : ""}${billingDirection(delta, symbol)}</strong>
          <span class="muted">${esc(billingMoney(cost.monthly_old_cost, symbol))} → ${esc(billingMoney(cost.monthly_new_cost, symbol))}</span>
          ${rangeHtml}
        </div>
      </div>
      <div class="profile-price-actions">
        <details>
          <summary>查看估算依据与 FinOps 假设</summary>
          <dl>
            <dt>每月用量</dt><dd>输入 ${esc(cost.monthly_input_mtok)} / 输出 ${esc(cost.monthly_output_mtok)} 百万 Token</dd>
            <dt>用量来源</dt><dd>${esc(cost.usage_basis.replace("全局默认", "默认"))}</dd>
            <dt>输入单价</dt><dd>${priceChange(cost.input_old, cost.input_new)}</dd>
            ${outputPrice}
            <dt>计费单位</dt><dd>每${priceUnit}</dd>
            ${assumptionsHtml}
          </dl>
        </details>
        <button class="profile-text-btn" type="button" data-event-id="${esc(item.event_id)}" onclick="jumpToEventDetail(this.dataset.eventId)">查看变更</button>
      </div>
    </li>`;
  }).join("") || '<li class="empty-state">暂无带有明确价格的变动记录。</li>';
}

function jumpToEventDetail(eventId) {
  ["filter-origin", "filter-sev", "filter-cat", "filter-status"].forEach(id => {
    const filter = document.getElementById(id);
    if (filter) filter.value = "ALL";
  });
  document.getElementById("filter-q").value = "";
  document.getElementById("filter-only-rel").checked = false;
  switchTab("events", { load: false });
  loadEvents(eventId);
}
