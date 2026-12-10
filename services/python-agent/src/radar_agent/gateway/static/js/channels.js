const ROLE_META = {
  rd: { label: "研发视角", badge: "R&D" },
  pm: { label: "产品视角", badge: "PM" },
  ops: { label: "运营视角", badge: "OPS" },
};

let currentChannels = [];

async function loadRoleChannels() {
  const container = document.getElementById("role-channels-grid");
  if (!container) return;
  const data = await api("/api/v1/channels");
  currentChannels = data.channels || [];
  renderRoleChannels();
}

function renderRoleChannels() {
  const container = document.getElementById("role-channels-grid");
  if (!container) return;
  if (!currentChannels.length) {
    container.innerHTML = '<div class="empty-state">暂无团队关注组配置。</div>';
    return;
  }
  container.innerHTML = currentChannels.map(ch => {
    const meta = ROLE_META[ch.role] || { label: ch.role, badge: ch.role.toUpperCase() };
    return `
      <form class="channel-card" data-role="${esc(ch.role)}" onsubmit="event.preventDefault(); saveRoleChannel('${esc(ch.role)}', this)">
        <h3>
          <span>${esc(ch.name)} <span class="role-tag">${esc(meta.badge)}</span></span>
          <label class="checkbox-label"><input type="checkbox" name="enabled" ${ch.enabled ? "checked" : ""}> 启用</label>
        </h3>
        <p class="form-hint">${esc(ch.description || "")}</p>
        <div class="form-group">
          <label class="form-label">最低提醒级别</label>
          <select name="min_severity">
            <option value="P0" ${ch.min_severity === "P0" ? "selected" : ""}>仅紧急 (P0)</option>
            <option value="P1" ${ch.min_severity === "P1" ? "selected" : ""}>紧急与重要 (P0/P1)</option>
            <option value="P2" ${ch.min_severity === "P2" ? "selected" : ""}>全部级别 (P0/P1/P2)</option>
          </select>
        </div>
        <div class="form-group">
          <label class="form-label">专属群机器人 Webhook（留空复用全局）</label>
          <input type="url" name="webhook_url" value="${esc(ch.webhook_url || "")}" placeholder="https://open.feishu.cn/open-apis/bot/v2/hook/..." />
        </div>
        <div class="form-group">
          <label class="form-label">每日简报时间</label>
          <input type="time" name="digest_time" value="${esc(ch.digest_time || "09:30")}" />
        </div>
        <div class="action-row">
          <button type="submit" class="btn btn-primary">保存${esc(meta.label)}路由</button>
        </div>
      </form>
    `;
  }).join("");
}

async function saveRoleChannel(role, form) {
  const btn = form.querySelector('button[type="submit"]');
  if (btn) btn.disabled = true;
  try {
    const payload = {
      enabled: form.querySelector('[name="enabled"]').checked,
      min_severity: form.querySelector('[name="min_severity"]').value,
      webhook_url: form.querySelector('[name="webhook_url"]').value.trim(),
      digest_time: form.querySelector('[name="digest_time"]').value || "09:30",
    };
    const res = await api(`/api/v1/channels/${encodeURIComponent(role)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (res.channel) {
      currentChannels = currentChannels.map(c => c.role === role ? res.channel : c);
    }
    toast(`已保存${ROLE_META[role]?.label || role}关注组配置`);
  } catch (err) {
    reportError(err);
  } finally {
    if (btn) btn.disabled = false;
  }
}
