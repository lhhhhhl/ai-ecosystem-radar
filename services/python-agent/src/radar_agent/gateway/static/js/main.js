document.querySelectorAll("[data-icon]").forEach(node => { node.innerHTML = icon(node.dataset.icon); });
syncRoleSwitcherUI();
document.getElementById("scheduler-form").addEventListener("submit", saveSchedulerSettings);
document.getElementById("source-form").addEventListener("submit", addCustomSource);
setInterval(() => {
  if (isPublicDemo()) return;
  const sources = document.getElementById("tab-sources");
  if (sources.classList.contains("hidden")) return;
  loadSchedulerStatus({ updateForm: false }).catch(console.error);
  if (!sources.contains(document.activeElement)) loadSources().catch(console.error);
}, 30000);
const entryParams = new URLSearchParams(location.search);
Promise.all([
  loadMetrics(),
  loadEvents(entryParams.get("event"), entryParams.get("sample")),
]).catch(reportError);
