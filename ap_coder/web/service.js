"use strict";

const el = id => document.getElementById(id);
const refresh = el("refresh");

async function check() {
  if (refresh) refresh.disabled = true;
  try {
    const response = await fetch("/health", {cache: "no-store", signal: AbortSignal.timeout(6000)});
    if (!response.ok) throw Error();
    const info = await response.json();
    if (typeof info.model_configured !== "boolean") throw Error();
    const enabled = info.model_configured;
    el("health").textContent = enabled ? "Model configured" : "Preview only";
    el("health").classList.toggle("ready", enabled);
    if (!refresh) return;
    el("api-state").textContent = "Online";
    el("mode").textContent = enabled ? "Live coding enabled" : "Preview only";
    el("key").textContent = enabled ? "Configured" : "Missing";
    el("model").textContent = info.model;
    el("effort").textContent = info.reasoning_effort;
    const scheduled = (info.amendments || []).map(a => a.version + " from " + a.effective_from);
    el("policy").textContent = ["Version " + info.policy_version + " today", ...scheduled].join(" · ");
    el("cutoff").textContent = info.history_before ? "Before " + info.history_before : "Before each invoice date";
    el("guidance").textContent = enabled ?
      "A key is present. Provider access, credit and quota have not been checked." :
      "You can explore the API and preview files. To enable coding, restart python run.py and enter your key at the hidden prompt.";
    el("checked").textContent = "Last checked at " + new Date().toLocaleTimeString();
  } catch {
    el("health").textContent = "API unreachable";
    el("health").classList.remove("ready");
    if (!refresh) return;
    document.querySelectorAll("#checks dd").forEach(cell => cell.textContent = "—");
    el("api-state").textContent = "Unreachable";
    el("checked").textContent = "The local health check failed.";
    el("guidance").textContent = "Check that python run.py is still running, then try again.";
  } finally {
    if (refresh) refresh.disabled = false;
  }
}

if (refresh) refresh.onclick = check;
const copy = el("copy");
if (copy) copy.onclick = async () => {
  const command = document.querySelector(".command code");
  try {
    await navigator.clipboard.writeText(command.textContent);
    copy.textContent = "Copied";
  } catch {
    const range = document.createRange();
    range.selectNodeContents(command);
    window.getSelection().removeAllRanges();
    window.getSelection().addRange(range);
    copy.textContent = "Selected";
  }
  setTimeout(() => copy.textContent = "Copy", 1800);
};
check();
