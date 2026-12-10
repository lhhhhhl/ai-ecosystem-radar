function applyLlmPreset(provider) {
  const [url, light, strong] = LLM_PRESETS[provider];
  settingsField("cfg-llm-base-url").value = url;
  settingsField("cfg-llm-light-model").value = light;
  settingsField("cfg-llm-strong-model").value = strong;
  toast("已填入服务地址和模型。确认密钥后保存即可。");
}

function toggleSecret(inputId, button) {
  const input = settingsField(inputId);
  const show = input.type === "password";
  input.type = show ? "text" : "password";
  button.textContent = show ? "隐藏" : "显示";
}

function setBanner(id, kind, message) {
  const banner = settingsField(id);
  banner.className = kind ? `test-banner ${kind}` : "test-banner";
  banner.textContent = message;
}

function setSettingsBadge(id, on, enabledText, disabledText) {
  const badge = settingsField(id);
  badge.className = `badge ${on ? "badge-ok" : "badge-muted"}`;
  badge.textContent = on ? enabledText : disabledText;
}

function renderSavedSecret(inputId, statusId, clearId, saved) {
  const input = settingsField(inputId);
  input.value = "";
  input.type = "password";
  input.nextElementSibling.textContent = "显示";
  settingsField(statusId).textContent = saved ? "已设置" : "";
  settingsField(clearId).disabled = !saved;
}

function notificationNames(channels, cfg = currentSettings) {
  const names = [];
  if (channels.includes("feishu")) names.push("飞书");
  if (channels.includes("generic_webhook")) {
    const url = cfg.generic_webhook_url || "";
    names.push(url.includes("dingtalk.com") ? "钉钉" : url.includes("qyapi.weixin.qq.com") ? "企业微信" : "其他群机器人");
  }
  return names.join("、");
}

function renderSettingsState(cfg, group) {
  currentSettings = cfg;
  const channels = [];
  if (cfg.feishu_webhook_url) channels.push("feishu");
  if (cfg.generic_webhook_url) channels.push("generic_webhook");
  const names = notificationNames(channels, cfg);

  if (!group || group === "ai") {
    settingsField("cfg-llm-base-url").value = cfg.llm_base_url || "";
    settingsField("cfg-llm-light-model").value = cfg.llm_light_model || "";
    settingsField("cfg-llm-strong-model").value = cfg.llm_strong_model || "";
    renderSavedSecret("cfg-llm-api-key", "cfg-llm-key-status", "btn-clear-llm-key", cfg.llm_api_key_set);
    setSettingsBadge("cfg-llm-badge", cfg.live_llm_enabled, "已接入", "使用本地规则");
  }
  if (!group || group === "notifications") {
    settingsField("cfg-feishu-url").value = cfg.feishu_webhook_url || "";
    settingsField("cfg-generic-url").value = cfg.generic_webhook_url || "";
    renderSavedSecret("cfg-feishu-secret", "cfg-feishu-sec-badge", "btn-clear-feishu-secret", cfg.feishu_secret_set);
    renderSavedSecret("cfg-generic-secret", "cfg-generic-sec-badge", "btn-clear-generic-secret", cfg.generic_webhook_secret_set);
    setSettingsBadge("cfg-webhook-badge", channels.length, names, "尚未配置");
  }
  if (!group || group === "briefing") {
    settingsField("cfg-brief-auto-enabled").checked = Boolean(cfg.briefing_auto_enabled);
    settingsField("cfg-brief-auto-relevant").checked = Boolean(cfg.briefing_auto_only_relevant);
    settingsField("cfg-brief-auto-period").value = cfg.briefing_auto_period || "daily";
    settingsField("cfg-brief-auto-time").value = cfg.briefing_auto_time || "09:30";
  }
  if (!group || group === "github") {
    renderSavedSecret("cfg-github-token", "cfg-gh-badge", "btn-clear-github-token", cfg.github_token_set);
  }
  settingsField("cfg-brief-destination").textContent = names
    ? `简报会发到已配置的${names}群。`
    : "请先保存群通知设置，以便自动发送简报。";
  setSettingsBadge("cfg-brief-badge", cfg.briefing_auto_enabled && names, "自动发送已开启", cfg.briefing_auto_enabled ? "等待配置群" : "自动发送已关闭");
}

async function loadSettings() {
  try {
    const cfg = await api("/api/v1/settings");
    renderSettingsState(cfg);
    setBanner("settings-load-result", "", "");
  } catch {
    setBanner("settings-load-result", "err", "暂时无法读取设置，请稍后刷新页面重试。");
  }
  await loadBriefingStatus();
}

async function loadBriefingStatus() {
  const last = settingsField("cfg-brief-last");
  try {
    const status = await api("/api/v1/scheduler/status");
    const lastRun = status.briefing_last_sent_at;
    last.hidden = !lastRun;
    if (lastRun) {
      last.textContent = `上次执行时间 ${new Date(lastRun).toLocaleString("zh-CN")}`;
    }
  } catch {
    last.hidden = true;
  }
}

async function updateSettings(payload, group, bannerId, message) {
  const form = settingsField(bannerId).closest("form");
  const submit = form.querySelector("[type='submit']");
  if (submit.disabled) return;
  submit.disabled = true;
  setBanner(bannerId, "info", "正在保存…");
  try {
    const cfg = await api("/api/v1/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (cfg?.error) {
      setBanner(bannerId, "err", cfg.error);
      return;
    }
    renderSettingsState(cfg, group);
    setBanner(bannerId, "ok", message);
  } catch {
    setBanner(bannerId, "err", "保存失败，请检查连接后重试。");
  } finally {
    submit.disabled = false;
  }
}

function saveLlmSettings() {
  const payload = {
    llm_base_url: fieldValue("cfg-llm-base-url"),
    llm_light_model: fieldValue("cfg-llm-light-model"),
    llm_strong_model: fieldValue("cfg-llm-strong-model"),
  };
  const key = fieldValue("cfg-llm-api-key");
  if (key) payload.llm_api_key = key;
  return updateSettings(payload, "ai", "llm-test-result", "模型设置已保存。");
}

function clearLlmKey() {
  return updateSettings({ clear_llm_api_key: true }, "ai", "llm-test-result", "已清除密钥，现在使用本地规则分析。");
}

async function testLlmConnection() {
  const button = settingsField("btn-test-llm");
  button.disabled = true;
  setBanner("llm-test-result", "info", "正在测试模型连接…");
  try {
    const result = await api("/api/v1/settings/test-llm", { method: "POST" });
    if (result?.error) {
      setBanner("llm-test-result", "err", result.error);
      return;
    }
    const failure = currentSettings.llm_api_key_set
      ? "连接失败，请检查服务地址、访问密钥和模型名称。"
      : "请保存访问密钥后再测试。";
    setBanner("llm-test-result", result.ok ? "ok" : "err", result.ok ? `${result.model} 已成功响应。` : failure);
  } catch {
    setBanner("llm-test-result", "err", "暂时无法测试，请检查连接后重试。");
  } finally {
    button.disabled = false;
  }
}

function saveWebhookSettings() {
  const payload = {
    feishu_webhook_url: fieldValue("cfg-feishu-url"),
    generic_webhook_url: fieldValue("cfg-generic-url"),
  };
  const feishuSecret = fieldValue("cfg-feishu-secret");
  const genericSecret = fieldValue("cfg-generic-secret");
  if (feishuSecret) payload.feishu_secret = feishuSecret;
  if (genericSecret) payload.generic_webhook_secret = genericSecret;
  return updateSettings(payload, "notifications", "webhook-test-result", "群通知设置已保存。");
}

function clearWebhookSecret(field) {
  return updateSettings({ [`clear_${field}`]: true }, "notifications", "webhook-test-result", "已清除签名密钥。");
}

async function testWebhookConnection() {
  const button = settingsField("btn-test-webhook");
  button.disabled = true;
  setBanner("webhook-test-result", "info", "正在向已配置的群发送测试消息…");
  try {
    const result = await api("/api/v1/settings/test-webhook", { method: "POST" });
    if (result?.error) {
      setBanner("webhook-test-result", "err", result.error);
      return;
    }
    const names = notificationNames(result.sent || []);
    if (result.ok) {
      setBanner("webhook-test-result", "ok", `测试消息已发到${names}群。`);
    } else if (!currentSettings.feishu_webhook_url && !currentSettings.generic_webhook_url) {
      setBanner("webhook-test-result", "err", "请先保存群机器人的地址。");
    } else {
      setBanner("webhook-test-result", "err", `${names ? `${names}群已收到。其他群发送失败。` : "发送失败。"}请检查对应群的机器人地址和签名密钥。`);
    }
  } catch {
    setBanner("webhook-test-result", "err", "暂时无法发送测试消息，请稍后重试。");
  } finally {
    button.disabled = false;
  }
}

async function saveBriefingSettings() {
  const payload = {
    briefing_auto_enabled: settingsField("cfg-brief-auto-enabled").checked,
    briefing_auto_only_relevant: settingsField("cfg-brief-auto-relevant").checked,
    briefing_auto_period: fieldValue("cfg-brief-auto-period"),
    briefing_auto_time: fieldValue("cfg-brief-auto-time"),
  };
  await updateSettings(payload, "briefing", "briefing-settings-result", "定时简报设置已保存。");
  await loadBriefingStatus();
}

function saveGithubToken() {
  const token = fieldValue("cfg-github-token");
  if (!token) {
    setBanner("github-settings-result", "info", "请输入要保存的 GitHub 访问令牌。");
    return;
  }
  return updateSettings({ github_token: token }, "github", "github-settings-result", "GitHub 访问令牌已保存。");
}

function clearGithubToken() {
  return updateSettings({ clear_github_token: true }, "github", "github-settings-result", "已清除 GitHub 访问令牌。");
}

let briefingPeriod = "daily";
let briefingStyle = "compact";
let latestBriefingData = null;
let briefingRequest = 0;
let briefingSending = false;
