"use strict";

const el = id => document.getElementById(id);
const fmt = number => number.toLocaleString();
const lineCount = n => fmt(n) + (n === 1 ? " line" : " lines");
const phases = ["upload", "preview", "result"];
const titles = {queued: "Queued", running: "Coding invoices", pausing: "Pausing", paused: "Paused", complete: "Complete"};
let configured = false, selected, selectionKey, currentJob, timer, view = 0;

function node(tag, text) {
  const element = document.createElement(tag);
  element.textContent = text;
  return element;
}

function alertUser(message = "") {
  el("alert").hidden = !message;
  el("alert").textContent = message;
}

async function api(url, options = {}) {
  const response = await fetch(url, {cache: "no-store", ...options});
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const error = Error(body.detail || "Server returned HTTP " + response.status);
    error.status = response.status;
    throw error;
  }
  return response.json();
}

function show(phase) {
  clearTimeout(timer);
  view++;
  alertUser();
  phases.forEach(id => el(id).hidden = id !== phase);
  el("format-help").hidden = phase === "result";
  el("review-help").hidden = phase !== "result";
  document.querySelectorAll(".steps li").forEach((step, i) => {
    step.removeAttribute("aria-current");
    if (phases[i] === phase) step.setAttribute("aria-current", "step");
    step.classList.toggle("done", i < phases.indexOf(phase));
  });
}

function metrics(id, numbers) {
  el(id).replaceChildren(...Object.entries(numbers).map(([label, value]) => {
    const item = node("div", label);
    item.prepend(node("strong", fmt(value)));
    return item;
  }));
}

async function health() {
  try {
    const status = await api("/health");
    configured = status.model_configured;
    el("health").textContent = configured ? "Model configured" : "Preview only";
    el("health").classList.toggle("ready", configured);
    return status.history_before;
  } catch {
    configured = false;
    el("health").classList.remove("ready");
    el("health").textContent = "Server offline";
  }
}

async function recent() {
  try {
    const jobs = await api("/v2/jobs");
    el("recent").replaceChildren(...jobs.map(job => {
      const button = node("button", "");
      button.className = "link";
      const label = node("span", job.format.toUpperCase() + " · " + lineCount(job.total));
      label.append(node("small", new Date(job.created_at).toLocaleString([], {
        month: "short", day: "numeric", hour: "numeric", minute: "2-digit"
      }) + " · " + job.job_id.slice(0, 8)));
      const status = node("em", job.status === "running" ? job.progress_pct + "%" : titles[job.status]);
      status.className = job.status;
      button.append(label, status);
      button.onclick = () => openJob(job.job_id);
      return button;
    }));
    if (!jobs.length) el("recent").append(node("p", "Your last five jobs will appear here. Reopen a job to check progress or download results."));
  } catch {
    el("recent").replaceChildren(node("p", "Could not load recent jobs. Refresh to try again."));
  }
}

function home() {
  history.replaceState(null, "", "/upload");
  selected = currentJob = undefined;
  el("file").value = "";
  show("upload");
  health();
  recent();
}

function csvPost(body, headers = {}) {
  return {method: "POST", body, headers: {"Content-Type": "text/csv", ...headers}};
}

async function preview(file) {
  const stamp = ++view;
  alertUser();
  const label = el("choose").querySelector("span");
  label.textContent = "Checking file…";
  try {
    if (!file || !file.name.toLowerCase().endsWith(".csv")) throw Error("Select one CSV file.");
    if (file.size > 16 * 1024 * 1024) throw Error("Split the file into uploads of 16 MiB or less.");
    const [data, cutoff] = await Promise.all([api("/v2/jobs/preview", csvPost(file)), health()]);
    if (stamp !== view) return;
    selected = file;
    selectionKey = crypto.randomUUID();
    el("filename").textContent = file.name;
    metrics("counts", {"Total lines": data.total, "Ready to code": data.valid, "Invalid": data.invalid});
    const notices = [];
    if (cutoff) notices.push("Historical examples are restricted to dates before " + cutoff + ".");
    if (data.ignored_columns.length) notices.push("Ignored historical fields — " + data.ignored_columns.join(", "));
    if (data.invalid) notices.push("Invalid lines will appear in the results for review. They skip the model.");
    for (const issue of data.issues) {
      const error = issue.errors[0];
      notices.push("Row " + issue.row + " · " + (error.field || "line") + " · " + error.message);
    }
    el("notice").replaceChildren(...notices.map(msg => node("p", msg)));
    document.querySelector("#preview tbody").replaceChildren(...data.examples.map(line => {
      const row = document.createElement("tr");
      for (const key of ["invoice_id", "vendor", "amount"]) row.append(node("td", line[key] ?? "—"));
      return row;
    }));
    el("run").disabled = data.valid > 0 && !configured;
    el("run").textContent = data.valid ? "Run coding" : "Create validation report";
    el("cost").textContent = !data.valid ? "No lines will be sent to the model." : configured ?
      "Running sends " + fmt(data.valid) + (data.valid === 1 ? " valid line" : " valid lines") + " and supporting context to OpenAI. Usage charges apply." :
      "Preview is free. To run coding, restart python run.py with your OpenAI API key, then refresh this page.";
    show("preview");
    el("filename").focus({preventScroll: true});
  } catch (e) {
    if (stamp === view) alertUser(e.message);
  } finally {
    label.textContent = "Browse files";
    el("file").value = "";
  }
}

// Allocate the last hundredths to the largest remainders so the displayed shares total 100%.
function shares(counts, total) {
  const units = counts.map(n => Math.floor(n * 10000 / total));
  const left = 10000 - units.reduce((sum, n) => sum + n, 0);
  const order = counts.map((n, index) => ({index, remainder: n * 10000 % total}));
  order.sort((a, b) => b.remainder - a.remainder);
  for (let i = 0; i < left; i++) units[order[i].index]++;
  return units.map(n => (n / 100).toFixed(2) + "%");
}

function renderOutcomes(job) {
  // A review flag can accompany a decision. The other finished statuses always require review.
  const clear = job.completed - job.requires_review;
  const rows = [
    ["Decision without review", clear],
    ["Decision needing review", job.decided - clear],
    ["Abstained", job.abstained],
    ["Invalid input", job.invalid],
    ["Processing error", job.errors]
  ];
  if (job.pending) rows.push(["Pending", job.pending]);
  const percentages = shares(rows.map(([, count]) => count), job.total);
  document.querySelector("#outcomes tbody").replaceChildren(...rows.map(([label, count], i) => {
    const tr = document.createElement("tr");
    const heading = node("th", label);
    heading.scope = "row";
    tr.append(heading, node("td", fmt(count)), node("td", percentages[i]));
    return tr;
  }));
  el("total").textContent = fmt(job.total);
  el("review-note").textContent = job.requires_review
    ? lineCount(job.requires_review) + (job.requires_review === 1 ? " needs" : " need") +
      " review across the outcomes above."
    : job.pending ? "No lines flagged for review so far." : "No lines flagged for review.";
  el("summary").hidden = false;
}

function render(job) {
  currentJob = job;
  el("status").textContent = job.status === "complete" ? "Processing complete" : titles[job.status];
  el("jobid").textContent = job.format.toUpperCase() + " · Job " + job.job_id.slice(0, 8);
  el("jobid").title = job.job_id;
  el("percent").textContent = job.progress_pct + "%";
  el("completed").textContent = fmt(job.completed) + " of " + lineCount(job.total) + " processed";
  document.querySelector("progress").value = 100 * job.completed / job.total;

  renderOutcomes(job);
  const complete = job.status === "complete", paused = job.status === "paused";
  const info = {
    queued: "Waiting for the local worker. You can leave this page while the server runs.",
    running: "You can close this tab. Keep the server running to continue processing.",
    pausing: "Finishing calls already in progress.",
    paused: "Completed lines are saved. Resuming sends pending lines to OpenAI and may incur charges.",
    complete: ""
  };
  el("message").textContent = [job.message, info[job.status]].filter(Boolean).join(" ");
  el("control").hidden = complete;
  el("control").disabled = job.status === "pausing" || (paused && !configured);
  el("control").textContent = paused ? "Resume coding" : "Pause";
  el("export").hidden = !complete;
  el("export").href = job.download_url;
}

async function poll(id, stamp) {
  try {
    const job = await api("/v2/jobs/" + encodeURIComponent(id));
    if (stamp !== view) return;
    alertUser();
    if (currentJob && job.status !== currentJob.status) recent();
    render(job);
    if (["complete", "paused"].includes(job.status)) return;
  } catch (e) {
    if (stamp !== view) return;
    if (e.status === 404) {
      el("status").textContent = "Job unavailable";
      alertUser("This server has no record of that job. Check the link or choose a recent job.");
      return;
    }
    alertUser("Could not refresh progress. " + e.message + " Reconnecting…");
  }
  timer = setTimeout(() => poll(id, stamp), 1500);
}

async function openJob(id, job) {
  show("result");
  history.replaceState(null, "", "/upload?job=" + encodeURIComponent(id));
  currentJob = undefined;
  el("summary").hidden = el("control").hidden = el("export").hidden = true;
  el("status").textContent = "Loading job…";
  el("status").focus({preventScroll: true});
  for (const key of ["completed", "jobid", "percent", "message"]) el(key).replaceChildren();
  document.querySelector("progress").value = 0;
  if (job) render(job);
  const stamp = view;
  recent();
  await health();
  if (stamp === view) poll(id, stamp);
}

el("run").onclick = async () => {
  const stamp = view;
  el("run").disabled = true;
  alertUser();
  try {
    const job = await api("/v2/jobs", csvPost(selected, {"Idempotency-Key": selectionKey}));
    if (view === stamp) openJob(job.job_id, job);
    else recent();
  } catch (e) {
    if (view === stamp) {
      alertUser(e.message + " Check recent jobs before selecting a new file. Retry here to reuse the same job key.");
      el("run").disabled = false;
      recent();
    }
  }
};

el("control").onclick = async () => {
  clearTimeout(timer);
  const stamp = ++view;
  const action = currentJob.status === "paused" ? "resume" : "pause";
  el("control").disabled = true;
  try {
    const job = await api(currentJob.status_url + "/" + action, {method: "POST"});
    if (view === stamp) openJob(job.job_id, job);
  } catch (e) {
    if (view === stamp) {
      alertUser(e.message + " Refresh the page to check job status.");
      el("control").disabled = false;
    }
  }
};

el("drop").onclick = () => el("file").click();
el("file").onchange = event => {
  if (event.target.files.length) preview(event.target.files[0]);
};
el("drop").ondragover = event => {
  event.preventDefault();
  event.dataTransfer.dropEffect = "copy";
  el("drop").classList.add("hover");
};
el("drop").ondragleave = event => {
  if (!el("drop").contains(event.relatedTarget)) el("drop").classList.remove("hover");
};
el("drop").ondrop = event => {
  event.preventDefault();
  el("drop").classList.remove("hover");
  const files = event.dataTransfer.files;
  if (files.length === 1) preview(files[0]);
  else alertUser("Drop one CSV at a time.");
};
el("sample").onclick = async () => {
  try {
    const response = await fetch("/assets/sample-invoices.csv");
    if (!response.ok) throw Error("Could not load sample data.");
    preview(new File([await response.blob()], "sample-invoices.csv"));
  } catch (e) { alertUser(e.message); }
};
document.querySelectorAll(".reset").forEach(button => button.onclick = home);
const id = new URLSearchParams(location.search).get("job");
if (id && /^[0-9a-f-]{32,64}$/.test(id)) openJob(id);
else home();
