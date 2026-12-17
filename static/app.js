"use strict";
const $ = (id) => document.getElementById(id);
const form = $("complaint-form");
let complaints = [];
const statuses = ["Pending", "In progress", "Resolved"];

function element(tag, text, cls) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
function message(text, error = false) {
  $("message").textContent = text;
  $("message").className = error ? "error" : "";
}
async function api(path, options = {}) {
  const response = await fetch(path, options);
  if (!response.ok) {
    let data = {};
    try { data = await response.json(); } catch (_) {}
    throw new Error(data.error || "Request failed (" + response.status + ").");
  }
  return response.json();
}
async function checkHealth() {
  try {
    const data = await api("/health", {cache: "no-store"});
    if (data.status !== "ok") throw new Error("Unhealthy");
    $("health").textContent = "● System online";
    $("health").className = "health";
  } catch (_) {
    $("health").textContent = "● Service unavailable";
    $("health").className = "health offline";
  }
}
function render() {
  $("total").textContent = complaints.length;
  $("pending").textContent = complaints.filter(x => x.status === "Pending").length;
  $("progress").textContent = complaints.filter(x => x.status === "In progress").length;
  $("resolved").textContent = complaints.filter(x => x.status === "Resolved").length;
  const statusFilter = $("status-filter").value;
  const categoryFilter = $("category-filter").value;
  const rows = complaints.filter(x => (!statusFilter || x.status === statusFilter) &&
    (!categoryFilter || x.category === categoryFilter));
  const container = $("complaints");
  container.replaceChildren();
  if (!rows.length) {
    container.append(element("p", "No matching complaints. Report an issue to get started.", "empty"));
    return;
  }
  for (const row of rows) {
    const card = element("article", undefined, "issue");
    const head = element("div", undefined, "issue-heading");
    head.append(element("h3", row.title), element("span", row.priority + " priority", "pill " + row.priority.toLowerCase()));
    const meta = element("p", row.category + " · " + row.location, "muted");
    const description = element("p", row.description);
    const bottom = element("div", undefined, "issue-bottom");
    const select = element("select");
    select.setAttribute("aria-label", "Status of complaint " + row.id);
    for (const status of statuses) {
      const option = element("option", status);
      option.value = status;
      select.append(option);
    }
    select.value = row.status;
    select.addEventListener("change", async () => {
      select.disabled = true;
      try {
        await api("/api/complaints/" + row.id, {
          method: "PATCH", headers: {"Content-Type":"application/json"},
          body: JSON.stringify({status: select.value})
        });
        await load();
      } catch (err) {
        message(err.message, true);
        select.value = row.status;
        select.disabled = false;
      }
    });
    bottom.append(element("small", "#" + row.id + " · " + row.created_at + " UTC"), select);
    card.append(head, meta, description, bottom);
    container.append(card);
  }
}
async function load() {
  try {
    complaints = await api("/api/complaints", {cache: "no-store"});
    render();
  } catch (err) {
    $("complaints").replaceChildren(element("p", err.message, "empty"));
  }
  checkHealth();
}
form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const submit = form.querySelector("button");
  submit.disabled = true;
  try {
    const data = Object.fromEntries(new FormData(form));
    await api("/api/complaints", {
      method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(data)
    });
    form.reset();
    message("Complaint submitted successfully.");
    await load();
  } catch (err) {
    message(err.message, true);
  } finally { submit.disabled = false; }
});
$("status-filter").addEventListener("change", render);
$("category-filter").addEventListener("change", render);
$("refresh").addEventListener("click", load);
load();
setInterval(checkHealth, 15000);
