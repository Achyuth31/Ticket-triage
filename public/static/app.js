"use strict";

const byId = (id) => document.getElementById(id);
const bodyInput = byId("body");
const subjectInput = byId("subject");
const errorList = byId("errors");
const statusElement = byId("status");
const filters = ["category", "priority", "team"];
const priorities = ["P1", "P2", "P3", "P4"];
let config;
let results = [];
let categoryChart;
let priorityChart;
let busy = false;

const themeToggle = byId("theme-toggle");
function setTheme(dark) {
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  themeToggle.textContent = dark ? "Light theme" : "Dark theme";
  themeToggle.setAttribute("aria-pressed", String(dark));
  if (typeof Chart !== "undefined") {
    Chart.defaults.color = dark ? "#d0b9a9" : "#6d5a50";
    if (categoryChart) categoryChart.update();
    if (priorityChart) priorityChart.update();
  }
}
try { setTheme(localStorage.getItem("triage-theme") === "dark"); } catch { setTheme(false); }
themeToggle.addEventListener("click", () => {
  const dark = document.documentElement.dataset.theme !== "dark";
  setTheme(dark);
  try { localStorage.setItem("triage-theme", dark ? "dark" : "light"); } catch {}
});

async function api(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Request failed.");
  return data;
}

function message(text) {
  statusElement.textContent = text;
  statusElement.hidden = !text;
}

function showErrors(errors) {
  errorList.replaceChildren(...errors.map((text) => {
    const item = document.createElement("li");
    item.textContent = text;
    return item;
  }));
  errorList.hidden = errors.length === 0;
}

function setBusy(value) {
  busy = value;
  document.querySelectorAll("[data-action]").forEach((button) => { button.disabled = value || !config; });
}

function updateCount() {
  byId("count").textContent = bodyInput.value.length.toLocaleString() + " / 2,000";
}

async function refresh() {
  results = await api("/api/results");
  renderResults();
  renderCharts();
}

function mountChart(element, type, horizontal, colors) {
  return new Chart(element, {
    type,
    data: { labels: [], datasets: [{ data: [], backgroundColor: colors, borderRadius: 5, maxBarThickness: 32 }] },
    options: {
      responsive: true, maintainAspectRatio: false, animation: false,
      indexAxis: horizontal ? "y" : "x",
      plugins: { legend: { display: false } },
      scales: horizontal ? { x: { beginAtZero: true, ticks: { precision: 0 } } }
        : { y: { beginAtZero: true, ticks: { precision: 0 } } },
    },
  });
}

function renderCharts() {
  const counts = (key, labels) => labels.map((label) => results.filter((result) => result[key] === label).length);
  const categoryCounts = counts("category", config.categories);
  const priorityCounts = counts("priority", priorities);
  byId("total").textContent = results.length;
  byId("critical").textContent = priorityCounts[0];
  byId("high").textContent = priorityCounts[1];
  byId("normal").textContent = priorityCounts[2];
  byId("low").textContent = priorityCounts[3];

  if (typeof Chart !== "undefined") {
    categoryChart ||= mountChart(byId("category-chart"), "bar", true, "#b74b2c");
    priorityChart ||= mountChart(byId("priority-chart"), "bar", false, ["#ae4541", "#d49643", "#b74b2c", "#879c9b"]);
    for (const [chart, labels, values] of [
      [categoryChart, config.categories, categoryCounts],
      [priorityChart, priorities, priorityCounts],
    ]) {
      chart.data.labels = labels;
      chart.data.datasets[0].data = values;
      chart.update();
    }
  } else {
    document.querySelectorAll(".chart-slot").forEach((slot) => { slot.hidden = true; });
  }

  for (const [id, labels, values] of [
    ["category-summary", config.categories, categoryCounts],
    ["priority-summary", priorities, priorityCounts],
  ]) {
    byId(id).textContent = labels.map((label, index) => [label, values[index]])
      .filter((pair) => pair[1] > 0).map((pair) => pair.join(": ")).join(" · ") || "No tickets yet.";
  }
}

function cell(text) {
  const td = document.createElement("td");
  td.textContent = text;
  return td;
}

function openReply(result) {
  byId("reply-context").textContent = result.subject || result.ticket_id || "Ticket " + result.id;
  byId("draft").value = result.reply;
  byId("copy-status").textContent = "";
  byId("reply-dialog").showModal();
}

function renderResults() {
  const visible = results.filter((result) => filters.every((key) => {
    const value = byId("filter-" + key).value;
    return !value || result[key] === value;
  }));
  const rows = visible.map((result) => {
    const row = document.createElement("tr");
    const heading = cell(result.subject || result.ticket_id || "Ticket " + result.id);
    const detail = document.createElement("div");
    detail.className = "muted";
    const source = { sample: "Sample ticket", demo: "Offline demo" }[result.engine] || "Gemini";
    detail.textContent = [result.subject && result.ticket_id, source].filter(Boolean).join(" · ");
    heading.append(detail);
    const priority = document.createElement("span");
    priority.className = "chip " + result.priority;
    priority.textContent = result.priority;
    const priorityCell = cell("");
    priorityCell.append(priority);
    const reply = document.createElement("button");
    reply.type = "button";
    reply.textContent = "Review";
    reply.className = "secondary";
    reply.addEventListener("click", () => openReply(result));
    const replyCell = cell("");
    replyCell.append(reply);
    row.append(heading, cell(result.category), priorityCell, cell(result.sentiment), cell(result.team), replyCell);
    return row;
  });
  byId("result-rows").replaceChildren(...rows);
  byId("results-count").textContent = visible.length + " of " + results.length;
  byId("empty").textContent = results.length ? "No tickets match these filters." : "Triaged tickets will appear here.";
  byId("empty").hidden = Boolean(visible.length);
  byId("table-wrap").hidden = !visible.length;
}

async function submit(tickets) {
  const headers = { "Content-Type": "application/json" };
  if (config.access_required) headers["X-Triage-Code"] = byId("access-code").value.trim();
  return api("/api/triage", { method: "POST", headers, body: JSON.stringify({ tickets }) });
}

async function run(action) {
  if (busy || !config) return;
  setBusy(true);
  showErrors([]);
  try {
    await action();
  } catch (error) {
    showErrors([error.message]);
    message("");
  } finally {
    setBusy(false);
  }
}

byId("single-form").addEventListener("submit", (event) => {
  event.preventDefault();
  run(async () => {
    message("Triaging ticket…");
    await submit([{ subject: subjectInput.value, body: bodyInput.value }]);
    message("Ticket triaged and saved.");
    await refresh();
  });
});

byId("csv-form").addEventListener("submit", (event) => {
  event.preventDefault();
  run(async () => {
    message("Checking CSV…");
    const form = new FormData();
    form.append("file", byId("csv-file").files[0]);
    const parsed = await api("/api/csv", { method: "POST", body: form });
    const errors = parsed.errors.map((row) => "CSV line " + row.row + ". " + row.message);
    let saved = 0;
    for (let start = 0; start < parsed.tickets.length; start += config.batch_size) {
      const group = parsed.tickets.slice(start, start + config.batch_size);
      message("Triaging " + (start + 1) + "–" + (start + group.length) + " of " + parsed.tickets.length + " valid rows…");
      try {
        const response = await submit(group.map((item) => item.ticket));
        saved += response.saved;
      } catch (error) {
        const remaining = parsed.tickets.slice(start).map((item) => item.row).join(", ");
        errors.push("Remaining CSV lines (" + remaining + ") were not submitted successfully. " +
          error.message + " To retry, upload just those lines with the header.");
        break;
      }
    }
    message(saved + " tickets saved." + (errors.length ? " See the row details below." : ""));
    showErrors(errors);
    await refresh();
  });
});

const examples = [
  ["Duplicate card charge", "I see the same amount charged twice for one order. I’m frustrated and need someone to check it today."],
  ["Unfamiliar wallet transfers", "Two transfers just appeared in my wallet that I did not make. I can still get into the app."],
  ["Missing side dish", "My food delivery arrived but the fries were missing from the bag."],
  ["Login keeps failing", "The app says my account is locked out and I cannot sign in to see my documents."],
];
let exampleIndex = 0;
byId("sample").addEventListener("click", () => {
  [subjectInput.value, bodyInput.value] = examples[exampleIndex % examples.length];
  exampleIndex += 1;
  updateCount();
  bodyInput.focus();
});
bodyInput.addEventListener("input", updateCount);
filters.forEach((key) => byId("filter-" + key).addEventListener("change", renderResults));
byId("close-dialog").addEventListener("click", () => byId("reply-dialog").close());
byId("copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(byId("draft").value);
    byId("copy-status").textContent = "Copied.";
  } catch {
    byId("draft").focus();
    byId("draft").select();
    byId("copy-status").textContent = "Text selected. Press Ctrl+C or Command+C.";
  }
});

async function init() {
  setBusy(true);
  try {
    config = await api("/api/config");
    byId("access-wrap").hidden = !config.access_required;
    for (const [filter, choices] of [["category", config.categories], ["team", config.teams]]) {
      const select = byId("filter-" + filter);
      choices.forEach((choice) => select.add(new Option(choice, choice)));
    }
    await refresh();
  } catch (error) {
    showErrors(["Could not load the workspace. Refresh to retry. " + error.message]);
  } finally {
    setBusy(false);
  }
}
init();

