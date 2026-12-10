function openBriefingModal() {
  const dialog = settingsField("briefing-modal");
  if (dialog.open) return;
  setBanner("briefing-push-result", "", "");
  dialog.showModal();
  refreshBriefing();
}

function closeBriefingModal() {
  const dialog = settingsField("briefing-modal");
  if (dialog.open) dialog.close();
}

function updateBriefingChoice(group, value) {
  document.querySelectorAll(`#briefing-${group}-group .seg-btn`).forEach(button => {
    const selected = button.dataset.val === value;
    button.classList.toggle("active", selected);
    button.setAttribute("aria-pressed", selected);
  });
  refreshBriefing();
}

function setBriefingPeriod(period) {
  briefingPeriod = period;
  updateBriefingChoice("period", period);
}

function setBriefingStyle(style) {
  briefingStyle = style;
  updateBriefingChoice("style", style);
}

function briefingSelection() {
  return {
    period: briefingPeriod,
    style: briefingStyle,
    severity: fieldValue("briefing-sev"),
    only_relevant: settingsField("briefing-only-rel").checked,
  };
}

function syncBriefingActions() {
  const ready = Boolean(latestBriefingData && latestBriefingData.markdown);
  settingsField("btn-copy-briefing").disabled = !ready;
  settingsField("btn-download-briefing").disabled = !ready;
  settingsField("btn-push-briefing").disabled = !ready || briefingSending;
}

async function refreshBriefing() {
  const request = ++briefingRequest;
  const query = new URLSearchParams(briefingSelection());
  const meta = settingsField("briefing-meta");
  const text = settingsField("briefing-markdown");
  latestBriefingData = null;
  meta.textContent = "正在生成简报…";
  text.value = "";
  syncBriefingActions();
  try {
    const data = await api(`/api/v1/briefing?${query}`);
    if (request !== briefingRequest) return;
    latestBriefingData = data;
    text.value = data.markdown || "";
    meta.textContent = `${data.date} · 收录 ${data.total_events} 条动态，其中 ${data.relevant_events} 条与我相关`;
  } catch {
    if (request === briefingRequest) meta.textContent = "生成简报失败，请稍后重试。";
  } finally {
    if (request === briefingRequest) syncBriefingActions();
  }
}

async function copyBriefingMarkdown() {
  const field = settingsField("briefing-markdown");
  if (!field.value.trim()) return;
  try {
    await navigator.clipboard.writeText(field.value);
    toast("简报已复制。");
  } catch {
    field.focus();
    field.select();
    toast(document.execCommand("copy") ? "简报已复制。" : "请按 Ctrl+C 复制选中的简报。");
  }
}

function downloadBriefingMarkdown() {
  const text = settingsField("briefing-markdown").value;
  if (!text.trim()) return;
  const blob = new Blob([text], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `ai-radar-${latestBriefingData.period}-${latestBriefingData.date}.md`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function pushBriefingToWebhook() {
  briefingSending = true;
  syncBriefingActions();
  setBanner("briefing-push-result", "info", "正在发送简报…");
  try {
    const result = await api("/api/v1/briefing/send", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(briefingSelection()),
    });
    const names = notificationNames(result.sent || []);
    if (result.mode === "dry_run") {
      setBanner("briefing-push-result", "info", "简报已生成。请在设置里配置群机器人后再发送。");
    } else if (result.ok) {
      setBanner("briefing-push-result", "ok", names ? `简报已发到${names}群。` : "简报已发到群。");
    } else {
      setBanner("briefing-push-result", "err", `${names ? `${names}群已收到。其他群发送失败。` : "发送失败。"}请检查群通知设置后重试。`);
    }
    loadDeliveries();
  } catch {
    setBanner("briefing-push-result", "err", "暂时无法发送简报，请稍后重试。");
  } finally {
    briefingSending = false;
    syncBriefingActions();
  }
}
