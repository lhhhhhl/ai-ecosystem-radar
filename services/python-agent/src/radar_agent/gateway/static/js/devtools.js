async function loadChunks() {
  const dec = document.getElementById("chunk-filter").value;
  const data = await api(`/api/v1/chunks?decision=${encodeURIComponent(dec)}&limit=80`);
  document.getElementById("chunks-tbody").innerHTML = (data.chunks || []).map(c => `
    <tr>
      <td><strong>${esc(c.vendor)}</strong><div style="color:var(--muted);font-size:11px;">${esc(c.section_path)}</div></td>
      <td><span class="badge ${c.l1_decision==='PASSED'?'badge-info':'badge-ok'}">${c.l1_decision === 'PASSED' ? '已通过' : '已过滤'}</span><div style="color:var(--muted);font-size:11px;">${esc(c.l1_reason)}</div></td>
      <td>${c.simhash_dist}</td>
      <td style="font-family:var(--mono);font-size:11.5px;max-width:340px;">${esc((c.after_text||"").slice(0,110))}</td>
    </tr>
  `).join("");
}

function fillPreset(kind) {
  if (kind === "price") {
    document.getElementById("sb-source").value = "deepseek-pricing";
    document.getElementById("sb-vendor").value = "DeepSeek";
    document.getElementById("sb-cat").value = "llm_vendor";
    document.getElementById("sb-ctype").value = "pricing_cell";
    document.getElementById("sb-section").value = "Model Pricing > deepseek-reasoner";
    document.getElementById("sb-before").value = "| deepseek-reasoner | $0.55 / 1M | $2.19 / 1M |";
    document.getElementById("sb-after").value = "| deepseek-reasoner | $0.28 / 1M (-49% price cut) | $1.10 / 1M (-49.8%) |";
  } else if (kind === "noise") {
    document.getElementById("sb-source").value = "openai-changelog";
    document.getElementById("sb-vendor").value = "OpenAI";
    document.getElementById("sb-cat").value = "llm_vendor";
    document.getElementById("sb-ctype").value = "markdown_block";
    document.getElementById("sb-section").value = "Page Footer";
    document.getElementById("sb-before").value = "Updated 2 minutes ago\nSign in\nPrivacy Policy";
    document.getElementById("sb-after").value = "Updated 18 minutes ago\nSign in\nPrivacy Policy";
  } else {
    document.getElementById("sb-source").value = "openai-pricing";
    document.getElementById("sb-vendor").value = "OpenAI";
    document.getElementById("sb-cat").value = "llm_vendor";
    document.getElementById("sb-ctype").value = "markdown_block";
    document.getElementById("sb-section").value = "Legacy Models > gpt-4-turbo";
    document.getElementById("sb-before").value = "gpt-4-turbo pricing: $10.00 input / $30.00 output.";
    document.getElementById("sb-after").value = "gpt-4-turbo is deprecated and will be shut down on 2026-09-01; migrate active integrations to gpt-4.1 or gpt-4o.";
  }
}

async function submitSandbox(button) {
  const payload = {
    source_id: document.getElementById("sb-source").value,
    vendor: document.getElementById("sb-vendor").value,
    category: document.getElementById("sb-cat").value,
    chunk_type: document.getElementById("sb-ctype").value,
    section_path: document.getElementById("sb-section").value,
    change_op: "MODIFIED",
    before_text: document.getElementById("sb-before").value,
    after_text: document.getElementById("sb-after").value,
  };
  if (button) button.disabled = true;
  try {
    const endpoint = isPublicDemo() ? "/api/v1/sandbox/dry-run" : "/api/v1/ingest/chunk";
    const res = await api(endpoint, {
      method: "POST",
      headers: {"Content-Type":"application/json"},
      body: JSON.stringify(payload),
    });
    if (res.error) throw new Error(res.error);
    const out = isPublicDemo()
      ? { trace: res.trace, event: res.event, grounding_check: res.grounding }
      : res.trace;
    document.getElementById("sandbox-output").textContent = JSON.stringify(out, null, 2);
    toast(isPublicDemo() ? "模拟测试完成（即时演练，不影响已有数据）。" : "变更测试已完成。");
    if (!isPublicDemo()) {
      await loadMetrics();
      await loadChunks();
      await loadEvents();
    }
  } finally {
    if (button) button.disabled = false;
  }
}

async function loadEvalAndPolicy() {
  const [pol, rep] = await Promise.all([
    api("/api/v1/policy"),
    api("/api/v1/eval/latest").catch(() => null),
  ]);
  document.getElementById("policy-banner").textContent =
    `当前规则：相似度容忍阈值 ${pol.simhash_threshold}，最少变动词数 ${pol.min_substantive_tokens}`;
  if (rep && !rep.error) renderEvalReport(rep);
}

function renderEvalReport(rep) {
  const modeBanner = rep.is_live_llm
    ? `<span class="badge badge-ok">真实 LLM 评测 (${esc(rep.eval_mode)})</span>`
    : `<span class="badge badge-P1">本地规则评测</span>`;
  const groundPct = ((rep.grounding_pass_rate ?? 1) * 100).toFixed(1);
  const hallCount = rep.hallucination_fail_count ?? 0;
  const splits = rep.dataset_breakdown || {};
  const splitLabels = {
    synthetic_golden: "合成回归集 (Golden)",
    real_world_hard_cases: "预置难例 (Hard Cases)",
    online_feedback: "线上反馈回流集 (Flywheel)",
  };
  const splitHtml = Object.keys(splits).length
    ? `<div class="sub-card" style="margin-top:12px;">
        <strong>各数据集评测结果</strong>
        <div class="table-scroll" style="margin-top:8px;">
          <table>
            <thead><tr><th>数据集分组</th><th>样本数</th><th>L1 拦截 / 漏报</th><th>查准率</th><th>召回率</th><th>F1</th></tr></thead>
            <tbody>
              ${Object.entries(splits).map(([k, v]) => `
                <tr>
                  <td><strong>${esc(splitLabels[k] || k)}</strong></td>
                  <td>${v.total}</td>
                  <td>${v.l1_filtered} / <span style="color:${v.l1_false_negatives ? 'var(--p0)' : 'var(--ok)'}">${v.l1_false_negatives}</span></td>
                  <td>${(v.precision * 100).toFixed(1)}%</td>
                  <td>${(v.recall * 100).toFixed(1)}%</td>
                  <td><strong>${(v.f1_score * 100).toFixed(2)}%</strong></td>
                </tr>
              `).join("")}
            </tbody>
          </table>
        </div>
      </div>`
    : "";

  document.getElementById("eval-kpis").innerHTML = `
    <div class="kpi-card" style="grid-column:1/-1;min-height:auto;padding:10px 14px;display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;">
      <span>评测引擎模式：${modeBanner}</span>
      <span class="muted">原文证据核对通过率：<strong style="color:${hallCount ? 'var(--p0)' : 'var(--ok)'}">${groundPct}%</strong>（未核对过关 ${hallCount} 例）</span>
    </div>
    <div class="kpi-card"><div class="kpi-label">样本集规模</div><div class="kpi-val">${rep.dataset_size}</div><div class="kpi-sub">${rep.signal_sample_count} 信号 / ${rep.noise_sample_count} 噪音</div></div>
    <div class="kpi-card"><div class="kpi-label">过滤率（0 成本）</div><div class="kpi-val" style="color:var(--ok)">${(rep.l1_denoise_rate*100).toFixed(1)}%</div><div class="kpi-sub">漏报 ${rep.l1_false_negatives}</div></div>
    <div class="kpi-card"><div class="kpi-label">识别查准率 / 召回率</div><div class="kpi-val">${(rep.precision*100).toFixed(1)}% / ${(rep.recall*100).toFixed(1)}%</div><div class="kpi-sub">F1: ${(rep.f1_score*100).toFixed(2)}% | 分级准确率 ${(rep.severity_accuracy*100).toFixed(1)}%</div></div>
    <div class="kpi-card"><div class="kpi-label">同源更新合并率</div><div class="kpi-val">${(rep.cluster_dedup_rate * 100).toFixed(1)}%</div><div class="kpi-sub">${rep.expected_unique_clusters} 组事件 · 过滤后省 ${rep.cost_savings_vs_no_l1_pct}% 模型分析成本</div></div>
  `;
  const fw = document.getElementById("flywheel-result");
  if (fw && splitHtml) fw.innerHTML = splitHtml;
}

function renderGridRows(gridResults) {
  document.getElementById("grid-tbody").innerHTML = (gridResults || []).map(g => `
    <tr>
      <td>${g.simhash_threshold}</td>
      <td>${g.min_substantive_tokens}</td>
      <td>${(g.l1_denoise_rate*100).toFixed(1)}%</td>
      <td style="color:${g.l1_false_negatives===0?'var(--ok)':'var(--p0)'}">${g.l1_false_negatives}</td>
      <td>${(g.precision*100).toFixed(2)}%</td>
      <td>${(g.recall*100).toFixed(2)}%</td>
      <td><strong>${(g.f1_score*100).toFixed(2)}%</strong></td>
      <td>$${Number(g.avg_cost_per_valid_signal_usd).toFixed(5)}</td>
    </tr>
  `).join("");
}

async function runGridPreview(button) {
  if (button) button.disabled = true;
  try {
    const res = await api("/api/v1/eval/grid-preview", { method: "POST" });
    if (res.error) throw new Error(res.error);
    const rec = res.recommended_policy || {};
    renderGridRows(res.grid_results);
    const note = document.createElement("div");
    note.className = "sub-card";
    note.style.marginTop = "10px";
    note.innerHTML = `
      <strong>参数对比完成（共 ${res.combined_dataset_size} 条样本）：</strong>
      推荐配置 <code>相似度阈值=${rec.simhash_threshold}, 最少变动词=${rec.min_substantive_tokens}</code> ·
      漏报 <strong>${rec.l1_false_negatives}</strong> · 综合 F1 <strong>${((rec.f1_score || 0) * 100).toFixed(2)}%</strong> ·
      单条分析成本 <strong>$${Number(rec.avg_cost_per_valid_signal_usd || 0).toFixed(5)}</strong>
      <span class="badge badge-ok">实时测算</span>
    `;
    const fw = document.getElementById("flywheel-result");
    if (fw) {
      const prev = fw.querySelector(".grid-preview-banner");
      if (prev) prev.remove();
      note.classList.add("grid-preview-banner");
      fw.prepend(note);
    }
    toast(`参数对比完成：最优 F1 ${((rec.f1_score || 0) * 100).toFixed(2)}%`);
  } finally {
    if (button) button.disabled = false;
  }
}

async function runEvalNow() {
  const rep = await api("/api/v1/eval/run", {
    method: "POST",
    headers: {"Content-Type":"application/json"},
    body: JSON.stringify({ include_flywheel: true, run_tag: "l4-workbench-manual" }),
  });
  renderEvalReport(rep);
  toast(`评测完成，F1 为 ${(rep.f1_score*100).toFixed(2)}%`);
}

async function runFlywheelOptimize() {
  const res = await api("/api/v1/flywheel/optimize", {
    method: "POST",
    headers: {"Content-Type":"application/json"},
    body: JSON.stringify({ auto_promote: true }),
  });
  if (res.report) renderEvalReport(res.report);
  const rec = res.recommended_policy || {};
  document.getElementById("flywheel-result").innerHTML = `
    <div class="sub-card" style="margin-top:10px;">
      <strong>规则优化已完成。</strong>
      读取反馈 ${res.exported_feedback_records || 0} 条 → 新增核查样本 ${res.added_flywheel_samples || 0} 条（评测样本共 ${res.combined_dataset_size} 条）·
      推荐规则 <code>simhash=${rec.simhash_threshold}, min_tokens=${rec.min_substantive_tokens}</code>
      ${res.promoted ? '<span class="badge badge-ok">已启用</span>' : ''}
    </div>
  `;
  document.getElementById("grid-tbody").innerHTML = (res.grid_results || []).map(g => `
    <tr>
      <td>${g.simhash_threshold}</td>
      <td>${g.min_substantive_tokens}</td>
      <td>${(g.l1_denoise_rate*100).toFixed(1)}%</td>
      <td style="color:${g.l1_false_negatives===0?'var(--ok)':'var(--p0)'}">${g.l1_false_negatives}</td>
      <td>${(g.precision*100).toFixed(2)}%</td>
      <td>${(g.recall*100).toFixed(2)}%</td>
      <td><strong>${(g.f1_score*100).toFixed(2)}%</strong></td>
      <td>$${Number(g.avg_cost_per_valid_signal_usd).toFixed(5)}</td>
    </tr>
  `).join("");
  await loadMetrics();
  await loadEvalAndPolicy();
  toast(res.promoted ? "已启用推荐规则。" : "规则评测已完成。");
}

const sourceTypes = {
  github_releases: "GitHub 发布记录",
  rss_feed: "RSS / Atom 订阅",
  html_changelog: "官网更新页",
  markdown_raw: "Markdown 文件",
  pricing_table: "定价页",
};
const sourceCategories = { llm_vendor: "模型厂商", oss_framework: "开源框架", ai_product: "AI 产品" };
const patrolTriggers = { scheduler: "自动检查", manual_tick: "手动检查到期来源", manual: "手动检查" };
let cachedPresets = [];
let defaultSourceInterval = 60;
