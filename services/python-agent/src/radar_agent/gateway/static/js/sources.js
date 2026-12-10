function fmtShortTime(iso) {
  const date = new Date(iso || "");
  return Number.isNaN(date.getTime()) ? "—" : date.toLocaleString("zh-CN", {
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
  });
}

function summarizeCheck(result) {
  return `检查 ${result.sources_checked ?? 0} 个来源 · ${result.http_304_hits ?? 0} 个无更新 · ${result.failures ?? 0} 个失败 · 新增 ${result.new_events_created ?? 0} 条动态`;
}

async function sourceRequest(url, method, payload) {
  const res = await fetch(url, {
    method,
    headers: { "Content-Type": "application/json" },
    body: payload === undefined ? undefined : JSON.stringify(payload),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "请求未完成");
  return data;
}

async function loadSchedulerStatus({ updateForm = true } = {}) {
  const st = await api("/api/v1/scheduler/status");
  const badge = document.getElementById("sched-status-badge");
  badge.textContent = !st.enabled ? "已暂停" : st.running ? "运行中" : "等待启动";
  badge.className = `badge ${!st.enabled ? "badge-muted" : st.running ? "badge-ok" : "badge-info"}`;
  defaultSourceInterval = st.default_interval_minutes || 60;
  if (updateForm) {
    document.getElementById("cfg-sched-enabled").checked = Boolean(st.enabled);
    document.getElementById("cfg-sched-interval").value = defaultSourceInterval;
  }
  document.getElementById("sched-meta").innerHTML = `
    <div>最近检查 ${fmtShortTime(st.last_run)} · 下次预计 ${fmtShortTime(st.next_run)}</div>
    <div>${Number(st.sources_enabled || 0)} 个来源已启用${st.sources_failing ? ` · ${Number(st.sources_failing)} 个来源检查失败` : ""}</div>`;
  document.getElementById("patrol-history-tbody").innerHTML = (st.history || []).map(h => `
    <tr><td>${fmtShortTime(h.at)}</td><td>${esc(patrolTriggers[h.trigger] || "检查")}</td>
    <td>${esc(h.sources_checked == null ? h.summary : summarizeCheck(h))}</td></tr>
  `).join("") || '<tr><td colspan="3" class="empty-state">暂无检查记录。</td></tr>';
}

async function saveSchedulerSettings(event) {
  event.preventDefault();
  const button = event.submitter;
  if (button) button.disabled = true;
  try {
    await sourceRequest("/api/v1/settings", "PUT", {
      scheduler_enabled: document.getElementById("cfg-sched-enabled").checked,
      scheduler_interval_minutes: Number(document.getElementById("cfg-sched-interval").value),
    });
    toast("自动检查设置已保存。");
    await loadSchedulerStatus();
  } catch (error) {
    reportError(error);
  } finally {
    if (button) button.disabled = false;
  }
}

async function checkSources(button, action, runningText) {
  const out = document.getElementById("collect-result");
  out.textContent = runningText;
  if (out.closest(".hidden")) toast(runningText);
  if (button) button.disabled = true;
  try {
    const result = await action();
    const message = result ? summarizeCheck(result) : "当前没有需要检查的来源。";
    out.textContent = message;
    toast(message);
    await Promise.all([loadMetrics(), loadSources(), loadSchedulerStatus({ updateForm: false }), loadDeliveries(), loadEvents()]);
  } catch (error) {
    out.textContent = "检查未完成，请稍后重试。";
    reportError(error);
  } finally {
    if (button) button.disabled = false;
  }
}

function triggerSchedulerTick(button) {
  return checkSources(button, async () => {
    const result = await sourceRequest("/api/v1/scheduler/tick", "POST", { force: true });
    return result.collected;
  }, "正在检查到期来源…");
}

function runCollect(mode, button) {
  return checkSources(button, () => sourceRequest("/api/v1/collect/run", "POST", { mode }), "正在检查来源…");
}

async function purgeDemoData() {
  if (!confirm("确定清除演示数据吗？")) return;
  try {
    const res = await sourceRequest("/api/v1/demo/purge", "POST");
    toast(`已清除 ${res.removed_events || 0} 条演示动态。`);
    await Promise.all([loadMetrics(), loadEvents(), loadDeliveries()]);
  } catch (error) {
    reportError(error);
  }
}

async function loadPresets() {
  if (!cachedPresets.length) {
    const data = await api("/api/v1/sources/presets");
    cachedPresets = data.presets || [];
  }
  document.getElementById("presets-bar").innerHTML = cachedPresets.map((preset, index) => `
    <button type="button" class="btn btn-small" onclick="applyPresetSource(${index})">${esc(preset.name)}</button>
  `).join("");
}

function applyPresetSource(index) {
  const preset = cachedPresets[index];
  ["target", "name", "vendor"].forEach(field => {
    document.getElementById("sub-" + field).value = preset[field] || "";
  });
  document.getElementById("sub-cat").value = preset.category || "oss_framework";
  document.getElementById("sub-type").value = preset.source_type || "";
  document.getElementById("sub-fallback").value = preset.fallback_url || "";
  document.getElementById("sub-target").focus();
  toast("地址已填入，可继续测试或添加。");
}

function readSourceForm() {
  const input = field => document.getElementById("sub-" + field).value.trim();
  return {
    target: input("target"),
    name: input("name"),
    vendor: input("vendor"),
    category: input("cat"),
    source_type: input("type"),
    poll_interval_minutes: Number(input("interval") || defaultSourceInterval),
    fallback_url: input("fallback"),
    fetch_now: document.getElementById("sub-fetch-now").checked,
  };
}

function showSourceResult(message, kind = "") {
  const out = document.getElementById("probe-output");
  out.className = `test-banner ${kind}`;
  out.textContent = message;
  return out;
}

async function probeCustomSource(button) {
  if (!document.getElementById("source-form").reportValidity()) return;
  const payload = readSourceForm();
  if (!payload.target) return showSourceResult("请输入来源地址。", "err");
  button.disabled = true;
  showSourceResult("正在测试地址…");
  try {
    const result = await sourceRequest("/api/v1/sources/probe", "POST", payload);
    if (!result.ok) return showSourceResult("暂时无法读取这个地址，请确认地址和网络后重试。", "err");
    const type = sourceTypes[result.source?.source_type] || "网页";
    const out = showSourceResult(`连接成功 · ${type} · 读到 ${result.sections_count} 段内容`, "ok");
    if (result.preview?.length) {
      const preview = document.createElement("ul");
      for (const item of result.preview) {
        const line = document.createElement("li");
        line.textContent = `${item.section} · ${(item.excerpt || "").slice(0, 120)}`;
        preview.append(line);
      }
      out.append(preview);
    }
  } catch (error) {
    showSourceResult("地址测试失败，请确认地址后重试。", "err");
  } finally {
    button.disabled = false;
  }
}

async function addCustomSource(event) {
  event.preventDefault();
  const payload = readSourceForm();
  if (!payload.target) return showSourceResult("请输入来源地址。", "err");
  const button = event.submitter;
  if (button) button.disabled = true;
  showSourceResult(payload.fetch_now ? "正在添加并检查来源…" : "正在添加来源…");
  try {
    const data = await sourceRequest("/api/v1/sources", "POST", payload);
    document.getElementById("source-form").reset();
    const result = data.collection;
    const check = result ? (result.failures ? "，首次检查失败" : `，首次检查新增 ${result.new_events_created} 条动态`) : "";
    showSourceResult(`已添加「${data.source.name}」${check}。`, result?.failures ? "err" : "ok");
    await Promise.all([loadMetrics(), loadSources(), loadSchedulerStatus({ updateForm: false }), loadEvents(), loadDeliveries()]);
  } catch (error) {
    showSourceResult("添加来源失败，请确认地址是否有效或已添加。", "err");
  } finally {
    if (button) button.disabled = false;
  }
}

async function toggleSourceEnabled(control) {
  try {
    await sourceRequest(`/api/v1/sources/${encodeURIComponent(control.dataset.id)}`, "PATCH", { enabled: control.checked });
    toast(control.checked ? "已启用来源。" : "已暂停来源。");
    await Promise.all([loadSources(), loadSchedulerStatus({ updateForm: false }), loadMetrics()]);
  } catch (error) {
    control.checked = !control.checked;
    reportError(error);
  }
}

async function updateSourceInterval(control) {
  if (!control.reportValidity()) {
    control.value = control.defaultValue;
    return;
  }
  try {
    const minutes = Number(control.value);
    await sourceRequest(`/api/v1/sources/${encodeURIComponent(control.dataset.id)}`, "PATCH", { poll_interval_minutes: minutes });
    control.defaultValue = String(minutes);
    toast(`已改为每 ${minutes} 分钟检查一次。`);
    await loadSchedulerStatus({ updateForm: false });
  } catch (error) {
    control.value = control.defaultValue;
    reportError(error);
  }
}

function collectSingleSource(button) {
  const { id, name } = button.dataset;
  return checkSources(button, () => sourceRequest("/api/v1/collect/run", "POST", {
    mode: "live", source_ids: [id],
  }), `正在检查「${name}」…`);
}

async function deleteCustomSource(button) {
  const { id, name } = button.dataset;
  if (!confirm(`确定删除「${name}」吗？`)) return;
  try {
    await sourceRequest(`/api/v1/sources/${encodeURIComponent(id)}`, "DELETE");
    toast(`已删除「${name}」。`);
    await Promise.all([loadMetrics(), loadSources(), loadSchedulerStatus({ updateForm: false })]);
  } catch (error) {
    reportError(error);
  }
}

async function refreshSourceStatus(button) {
  button.disabled = true;
  try {
    await Promise.all([loadSources(), loadSchedulerStatus({ updateForm: false }), loadMetrics()]);
  } catch (error) {
    reportError(error);
  } finally {
    button.disabled = false;
  }
}

const sourceTierLabels = {
  1: "T1 结构化定价",
  2: "T2 工程可靠",
  3: "T3 产品商业",
  4: "T4 早期风险",
};

async function loadSources() {
  const { sources = [] } = await api("/api/v1/sources");
  const degraded = sources.filter(s => s.health_state === "DEGRADED_FALLBACK").length;
  const broken = sources.filter(s => s.health_state === "BROKEN").length;
  const extra = [degraded ? `${degraded} 个已降级` : "", broken ? `${broken} 个异常` : ""].filter(Boolean).join(" · ");
  document.getElementById("sources-count").textContent =
    `共 ${sources.length} 个来源 · ${sources.filter(source => source.enabled).length} 个已启用${extra ? ` · ${extra}` : ""}`;
  document.getElementById("sources-tbody").innerHTML = sources.map(source => {
    const name = esc(source.name);
    const data = `data-id="${esc(source.id)}" data-name="${name}"`;
    const url = safeUrl(source.source_type === "github_releases" && source.repo
      ? `https://github.com/${source.repo}/releases` : source.url);
    const healthMap = {
      HEALTHY: ["健康", "ok"],
      DEGRADED_FALLBACK: ["已降级·受限", "P1"],
      BROKEN: ["检查失败", "P0"],
      PENDING: ["待检查", "muted"],
    };
    const [hLabel, hCls] = healthMap[source.health_state] || ["待检查", "muted"];
    const tierTag = sourceTierLabels[source.tier] || "T2 工程可靠";
    const demo = isPublicDemo();
    return `<tr>
      <td data-local-only><input type="checkbox" ${data} ${source.enabled ? "checked" : ""} aria-label="监控 ${name}" onchange="toggleSourceEnabled(this)"></td>
      <td>${url ? `<a class="source-name" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${name}</a>` : `<strong>${name}</strong>`}
        <div class="muted">${esc(tierTag)} · ${sourceTypes[source.source_type] || source.source_type}${source.fallback_url ? " · 已设备用" : ""}</div></td>
      <td>${esc(sourceCategories[source.category] || "其他")}${source.vendor ? `<div class="muted">${esc(source.vendor)}</div>` : ""}</td>
      <td>${demo ? `${Number(source.poll_interval_minutes || 60)} 分钟` : `<input type="number" min="5" max="1440" required ${data} value="${Number(source.poll_interval_minutes || 60)}" aria-label="${name}的检查间隔（分钟）" onchange="updateSourceInterval(this)">`}</td>
      <td><span class="badge badge-${hCls}" title="${esc(source.health_note || "")}">${hLabel}</span>${source.health_state === "DEGRADED_FALLBACK" || source.health_state === "BROKEN" ? `<div class="muted" style="font-size:11.5px;max-width:210px;">${esc(source.health_note || "")}</div>` : ""}</td>
      <td>${fmtShortTime(source.last_fetched_at)}</td>
      <td data-local-only><div class="action-row">
        <button type="button" class="btn btn-small" ${data} onclick="collectSingleSource(this)">检查</button>
        <button type="button" class="btn btn-small btn-warn" ${data} onclick="deleteCustomSource(this)">删除</button>
      </div></td>
    </tr>`;
  }).join("") || '<tr><td colspan="7" class="empty-state">还没有监控来源。可在上方添加。</td></tr>';
}

const notificationChannels = { feishu: "群通知 / 邮件", daily_digest: "重要提醒简报", archive: "动态存档" };

async function loadDeliveries() {
  const { deliveries = [] } = await api("/api/v1/deliveries?limit=60");
  const labels = { P0: "紧急", P1: "重要", P2: "一般" };
  document.getElementById("deliveries-tbody").innerHTML = deliveries.map(record => {
    const status = record.status === "FAILED" ? ["发送失败", "danger"]
      : record.status === "PENDING" ? ["等待发送", "muted"]
      : record.channel === "archive" ? ["已存档", "muted"]
      : (record.response_body || "").includes("dry-run") ? ["未实发", "muted"] : ["已发送", "ok"];
    return `<tr><td>${esc(record.event_title || "动态提醒")}</td>
      <td>${labels[record.severity] || "—"}</td>
      <td>${esc(notificationChannels[record.channel] || "群通知")}</td>
      <td><span class="badge badge-${status[1]}">${status[0]}</span></td>
      <td>${fmtShortTime(record.sent_at)}</td></tr>`;
  }).join("") || '<tr><td colspan="5" class="empty-state">暂无发送记录。</td></tr>';
}

async function sendDigest() {
  try {
    const result = await sourceRequest("/api/v1/digest/send", "POST");
    toast(result.count ? `已生成 ${result.count} 条重要提醒，请查看发送记录。` : "没有待发送的重要提醒。");
    await loadDeliveries();
  } catch (error) {
    reportError(error);
  }
}

const LLM_PRESETS = {
  openai: ["https://api.openai.com/v1", "gpt-4o-mini", "gpt-4o"],
  deepseek: ["https://api.deepseek.com/v1", "deepseek-chat", "deepseek-reasoner"],
  bailian: ["https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-turbo", "qwen-max"],
  openrouter: ["https://openrouter.ai/api/v1", "openai/gpt-4o-mini", "anthropic/claude-3.7-sonnet"],
};
const settingsField = id => document.getElementById(id);
const fieldValue = id => settingsField(id).value.trim();
let currentSettings = {};

async function loadSourcePacks() {
  const grid = document.getElementById("source-packs-grid");
  const summary = document.getElementById("source-packs-summary");
  if (!grid) return;
  const data = await api("/api/v1/sources/packs");
  if (summary) {
    summary.textContent = isPublicDemo()
      ? `内置精选总库 ${data.total_builtin_catalog || 0} 源（默认核心 ${data.core_count || 0} 源 + 8 大领域扩展包 ${data.packs_source_count || 0} 源）· 在线演示环境提供全量目录只读浏览。`
      : `内置精选总库 ${data.total_builtin_catalog || 0} 源（默认核心 ${data.core_count || 0} 源 + 8 大领域扩展包 ${data.packs_source_count || 0} 源）· 当前已启用/已添加共 ${data.installed_total || 0} 个来源，亦可在上方自由添加任意自定义 URL。`;
  }
  const packs = data.packs || [];
  grid.innerHTML = packs.map(p => {
    const allInstalled = p.installed_count >= p.total_count;
    return `
      <article class="channel-card">
        <h3>
          <span>${esc(p.name)}</span>
          <span class="badge ${allInstalled ? "badge-ok" : "badge-muted"}">${isPublicDemo() ? `${p.total_count} 源` : `${p.installed_count} / ${p.total_count}`}</span>
        </h3>
        <p class="form-hint" style="margin:0;">${esc(p.description || "")}</p>
        <div class="action-row" data-local-only>
          <button type="button" class="btn ${allInstalled ? "" : "btn-primary"}" ${allInstalled ? "disabled" : ""} onclick="installSourcePack('${esc(p.id)}', this)">
            ${allInstalled ? "已全部订阅" : `一键订阅整包 (+${p.total_count - p.installed_count})`}
          </button>
        </div>
        <details>
          <summary style="font-size:12.5px;cursor:pointer;">查看包内 ${p.total_count} 个信源${isPublicDemo() ? "" : "（支持单选）"}</summary>
          <ul class="activity-list" style="margin-top:8px;max-height:200px;overflow-y:auto;">
            ${(p.sources || []).map(s => `
              <li class="activity-item" style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
                <div>
                  <strong>${esc(s.name)}</strong>
                  <div class="muted" style="font-size:11.5px;">${esc(s.vendor)} · ${esc(sourceTierLabels[s.tier] || "T2")}</div>
                </div>
                ${s.installed
                  ? '<span class="badge badge-ok">已订阅</span>'
                  : `<button type="button" class="btn btn-small" data-local-only onclick="installSinglePackSource('${esc(p.id)}', '${esc(s.id)}', this)">+ 订阅</button>`}
              </li>
            `).join("")}
          </ul>
        </details>
      </article>
    `;
  }).join("") || '<div class="empty-state">暂无内置信源包。</div>';
}

async function installSourcePack(packId, button) {
  button.disabled = true;
  try {
    const res = await api(`/api/v1/sources/packs/${encodeURIComponent(packId)}/install`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    if (res.error) throw new Error(res.error);
    toast(`已为「${res.pack_name}」新增 ${res.added_count} 个监控源。`);
    await Promise.all([loadSources(), loadSourcePacks(), loadMetrics()]);
  } catch (err) {
    reportError(err);
  } finally {
    button.disabled = false;
  }
}

async function installSinglePackSource(packId, sourceId, button) {
  button.disabled = true;
  try {
    const res = await api(`/api/v1/sources/packs/${encodeURIComponent(packId)}/install`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source_ids: [sourceId] }),
    });
    if (res.error) throw new Error(res.error);
    toast(res.added_count ? "已添加到监控来源。" : "该来源已在监控列表中。");
    await Promise.all([loadSources(), loadSourcePacks(), loadMetrics()]);
  } catch (err) {
    reportError(err);
  } finally {
    button.disabled = false;
  }
}
