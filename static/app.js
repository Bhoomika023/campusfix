"use strict";

const $ = (id) => document.getElementById(id);

let complaints = [];

const statuses = ["Pending", "In progress", "Resolved"];

const highlightHigh =
  document.body.classList.contains("highlight-high");

const deployedCategories = [
  ...$("category-filter").options
]
  .map(option => option.value)
  .filter(Boolean);

function urgent(row) {
  return row.priority === "High" &&
         row.status !== "Resolved";
}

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

// API communication

async function api(path, options = {}) {
  const method = (options.method || "GET").toUpperCase();
  const headers = new Headers(options.headers || {});

  if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
    headers.set(
      "X-CSRF-Token",
      document.querySelector('meta[name="csrf-token"]').content
    );
  }

  const response = await fetch(path, {
    ...options,
    headers
  });

  if (response.status === 401 && path !== "/api/deploy") {
    window.location.assign("/");
    throw new Error(
      "Administrator session expired. Sign in again."
    );
  }

  if (!response.ok) {
    let data = {};

    try {
      data = await response.json();
    } catch (_) {}

    throw new Error(
      data.error || "Request failed (" + response.status + ")."
    );
  }

  return response.json();
}

// Category analytics

function renderAnalytics() {
  const container = $("analytics-rows");

  if (!container) return;

  const counts = new Map(
    deployedCategories.map(category => [category, 0])
  );

  for (const row of complaints) {
    counts.set(
      row.category,
      (counts.get(row.category) || 0) + 1
    );
  }

  container.replaceChildren();

  for (const [category, count] of counts) {
    const line = element("div", undefined, "analytics-row");
    const bar = element("progress");

    bar.max = Math.max(complaints.length, 1);
    bar.value = count;

    bar.setAttribute(
      "aria-label",
      category + ": " + count + " complaints"
    );

    line.append(
      element("span", category),
      bar,
      element("strong", String(count))
    );

    container.append(line);
  }
}

// Application health monitoring

async function checkHealth() {
  try {
    const data = await api("/health", {
      cache: "no-store"
    });

    if (data.status !== "ok") {
      throw new Error("Unhealthy");
    }

    $("health").textContent = "● System online";

    if (
      String(data.version) !==
        $("app-version").textContent.trim() &&
      !releaseWatcher
    ) {
      window.location.reload();
    }

    $("health").className = "health";

  } catch (_) {
    $("health").textContent = "● Service unavailable";
    $("health").className = "health offline";
  }
}

// Dashboard and complaint rendering

function render() {
  $("total").textContent = complaints.length;

  $("pending").textContent = complaints.filter(
    x => x.status === "Pending"
  ).length;

  $("progress").textContent = complaints.filter(
    x => x.status === "In progress"
  ).length;

  $("resolved").textContent = complaints.filter(
    x => x.status === "Resolved"
  ).length;

  renderAnalytics();

  const categorySelect = $("category-filter");

  const known = new Set(
    [...categorySelect.options].map(
      option => option.value
    )
  );

  for (const category of new Set(
    complaints.map(row => row.category)
  )) {
    if (!known.has(category)) {
      const option = element("option", category);
      option.value = category;
      categorySelect.append(option);
    }
  }

  const statusFilter = $("status-filter").value;
  const categoryFilter = $("category-filter").value;

  const rows = complaints.filter(
    x =>
      (!statusFilter || x.status === statusFilter) &&
      (!categoryFilter || x.category === categoryFilter)
  );

  if (highlightHigh) {
    rows.sort(
      (a, b) => Number(urgent(b)) - Number(urgent(a))
    );
  }

  const container = $("complaints");
  container.replaceChildren();

  if (!rows.length) {
    container.append(
      element(
        "p",
        "No matching complaints. Register a campus issue to get started.",
        "empty"
      )
    );

    return;
  }

  for (const row of rows) {
    const card = element(
      "article",
      undefined,
      "issue" +
        (highlightHigh && urgent(row)
          ? " urgent-issue"
          : "")
    );

    const head = element(
      "div",
      undefined,
      "issue-heading"
    );

    const badgeClass =
      highlightHigh && urgent(row)
        ? "high"
        : row.priority === "High"
        ? "neutral"
        : row.priority.toLowerCase();

    head.append(
      element("h3", row.title),
      element(
        "span",
        row.priority + " priority",
        "pill " + badgeClass
      )
    );

    const meta = element(
      "p",
      row.category + " · " + row.location,
      "muted"
    );

    const description = element("p", row.description);

const bottom = element(
  "div",
  undefined,
  "issue-bottom"
);

function createControl(labelText, field, options) {
  const label = element("label", labelText);
  const select = element("select");

  for (const value of options) {
    const option = element("option", value);
    option.value = value;
    select.append(option);
  }

  select.value = row[field];

  select.addEventListener("change", async () => {
    select.disabled = true;

    try {
      await api("/api/complaints/" + row.id, {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json"
        },
        body: JSON.stringify({
          [field]: select.value
        })
      });

      message(labelText + " updated successfully.");

      await load();

    } catch (error) {
      message(error.message, true);
      select.value = row[field];
      select.disabled = false;
    }
  });

  label.append(select);
  return label;
}

bottom.append(
  element("small", "#" + row.id),
  createControl("Status", "status", statuses),
  createControl("Priority", "priority", [
    "Low",
    "Medium",
    "High"
  ]),
  createControl("Category", "category", [
    ...new Set([...deployedCategories, row.category])
  ])
);
    container.append(card);
  }
}

// Load complaints from SQLite through Flask

async function load() {
  try {
    complaints = await api("/api/complaints", {
      cache: "no-store"
    });

    render();

  } catch (err) {
    $("complaints").replaceChildren(
      element("p", err.message, "empty")
    );
  }

  checkHealth();
}

// Dashboard filters

$("status-filter").addEventListener("change", render);

$("category-filter").addEventListener("change", render);

$("refresh").addEventListener("click", load);

// Administrator deployment management

const deployForm = $("deployment-form");

const deployButton =
  deployForm.querySelector("button[type=submit]");

const commitLink = $("commit-link");

let releaseWatcher = null;

function deployMessage(text, kind = "") {
  $("deploy-message").textContent = text;
  $("deploy-message").className = kind;
}

// Monitor the new deployed version

function watchDeployment(commit) {
  if (releaseWatcher) {
    clearInterval(releaseWatcher);
  }

  const started = Date.now();

  let checking = false;

  releaseWatcher = setInterval(async () => {
    if (Date.now() - started > 15 * 60 * 1000) {
      clearInterval(releaseWatcher);

      deployButton.disabled = false;

      deployMessage(
        "Deployment has not been confirmed. Check Jenkins before retrying.",
        "error"
      );

      return;
    }

    if (checking) return;

    checking = true;

    try {
      const health = await api("/health", {
        cache: "no-store"
      });

      const version = String(
        health.version || ""
      ).toLowerCase();

      if (
        health.status === "ok" &&
        /^[0-9a-f]{7,40}$/.test(version) &&
        commit.toLowerCase().startsWith(version)
      ) {
        clearInterval(releaseWatcher);

        deployMessage(
          "New release is healthy. Reloading; sign in to view the updated dashboard...",
          "success"
        );

        window.location.reload();
      }

    } catch (_) {
      // The container may briefly be unavailable during deployment.

    } finally {
      checking = false;
    }

  }, 5000);
}

// Save configuration and trigger CI/CD pipeline

deployForm.addEventListener("submit", async event => {
  event.preventDefault();

  deployButton.disabled = true;

  commitLink.hidden = true;

  deployMessage(
    "Submitting approved configuration to GitHub..."
  );

  const fields = deployForm.elements;

  const payload = {
    admin_key: fields.admin_key.value,

    name: fields.name.value,

    theme: fields.theme.value,

    announcement: fields.announcement.value,

    new_category: fields.new_category.value,

    highlight_high_priority:
      fields.highlight_high_priority.checked,

    show_analytics:
      fields.show_analytics.checked
  };

  try {
    const result = await api("/api/deploy", {
      method: "POST",

      headers: {
        "Content-Type": "application/json"
      },

      body: JSON.stringify(payload)
    });

    if (result.status === "unchanged") {
      deployMessage(result.message);

      deployButton.disabled = false;

      return;
    }

    if (
      result.status !== "committed" ||
      !/^[0-9a-f]{40}$/i.test(result.commit)
    ) {
      throw new Error(
        "Deployment response was unexpected. Check GitHub before retrying."
      );
    }

    commitLink.href =
      "https://github.com/Bhoomika023/campusfix/commit/" +
      result.commit;

    commitLink.hidden = false;

    deployMessage(
      "GitHub commit " +
      result.commit.slice(0, 12) +
      " created. Waiting for Jenkins, tests and Docker deployment...",
      "success"
    );

    watchDeployment(result.commit);

  } catch (error) {
    deployMessage(error.message, "error");

    deployButton.disabled = false;

  } finally {
    fields.admin_key.value = "";
    payload.admin_key = "";
  }
});

// Initialize dashboard

load();

setInterval(checkHealth, 15000);