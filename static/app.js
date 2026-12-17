"use strict";

const $ = id => document.getElementById(id);

const statuses = ["Pending", "In progress", "Resolved"];
const priorities = ["Low", "Medium", "High"];

const pages = [
  "overview",
  "complaints",
  "analytics",
  "settings",
  "deployment"
];

const flagNames = [
  "highlight_high_priority",
  "show_analytics",
  "department_assignment",
  "resolution_notes",
  "overdue_tracking",
  "csv_export",
  "urgent_first",
  "department_performance"
];

let complaints = [];
let site = null;
let departments = [];
let currentPage = 1;
let watcher = null;
let saving = false;

const pageSize = 8;

// DOM utility functions

function el(tag, text, cls) {
  const node = document.createElement(tag);

  if (text !== undefined) {
    node.textContent = text;
  }

  if (cls) {
    node.className = cls;
  }

  return node;
}

function set(id, value) {
  if ($(id)) {
    $(id).textContent = value;
  }
}

function message(value, error = false) {
  set("message", value);

  $("message").className =
    error ? "error" : "success";
}

// Sidebar navigation

function navigate() {
  const name = location.hash.slice(1);

  const active = pages.includes(name)
    ? name
    : "overview";

  for (const p of pages) {
    $(p).hidden = p !== active;
  }

  document.querySelectorAll("[data-nav]").forEach(link => {
    const selected = link.hash === "#" + active;

    link.classList.toggle("active", selected);

    if (selected) {
      link.setAttribute("aria-current", "page");
    } else {
      link.removeAttribute("aria-current");
    }
  });
}

window.addEventListener("hashchange", navigate);

navigate();

// API communication and CSRF protection

async function api(path, options = {}) {
  const method = (options.method || "GET").toUpperCase();

  const headers = new Headers(options.headers || {});

  if (!["GET", "HEAD"].includes(method)) {
    headers.set(
      "X-CSRF-Token",
      document.querySelector(
        'meta[name="csrf-token"]'
      ).content
    );
  }

  const response = await fetch(path, {
    ...options,
    headers,
    cache: "no-store"
  });

  let data = {};

  try {
    data = await response.json();
  } catch (_) {}

  if (
    response.status === 401 &&
    path !== "/api/deploy"
  ) {
    location.assign("/");

    throw Error("Sign in again.");
  }

  if (!response.ok) {
    throw Error(
      data.error ||
      "Request failed (" + response.status + ")"
    );
  }

  return data;
}

// Priority and overdue tracking

function urgent(row) {
  return (
    row.status !== "Resolved" &&
    row.priority === "High"
  );
}

function timestamp(row) {
  return Date.parse(
    String(row.created_at).replace(" ", "T") + "Z"
  );
}

function overdue(row) {
  return (
    site.overdue_tracking &&
    row.status !== "Resolved" &&
    Date.now() - timestamp(row) >
      site.overdue_hours * 3600000
  );
}

// Populate filter options

function fillOptions(select, values) {
  const previous = select.value;
  const first = select.options[0];

  select.replaceChildren(first);

  for (const value of values) {
    const option = el("option", value);

    option.value = value;

    select.append(option);
  }

  if (values.includes(previous)) {
    select.value = previous;
  }
}

// Dashboard overview

function overview() {
  const resolved = complaints.filter(
    x => x.status === "Resolved"
  ).length;

  set("total", complaints.length);

  set(
    "pending",
    complaints.filter(
      x => x.status === "Pending"
    ).length
  );

  set(
    "progress",
    complaints.filter(
      x => x.status === "In progress"
    ).length
  );

  set("resolved", resolved);

  const rate = complaints.length
    ? Math.round(100 * resolved / complaints.length)
    : 0;

  set("resolution-rate", rate + "%");

  $("resolution-bar").value = rate;

  set(
    "overdue-count",
    site.overdue_tracking
      ? complaints.filter(overdue).length
      : "Disabled"
  );

  set(
    "demo-count",
    complaints.filter(x => x.is_demo).length
  );

  const list = complaints
    .filter(urgent)
    .sort((a, b) => timestamp(a) - timestamp(b));

  set("urgent-count", list.length);

  const queue = $("urgent-list");

  queue.replaceChildren();

  for (const row of list.slice(0, 5)) {
    const item = el(
      "div",
      undefined,
      "urgent-row"
    );

    item.append(
      el("strong", row.title),

      el(
        "small",
        "#" + row.id +
        " · " + row.location +
        " · " + row.status
      )
    );

    queue.append(item);
  }

  if (!list.length) {
    queue.append(
      el(
        "p",
        "No unresolved high-priority complaints.",
        "muted"
      )
    );
  }
}

// Analytics chart rendering

function chart(container, entries, max) {
  if (!container) return;

  container.replaceChildren();

  for (const [name, count, value] of entries) {
    const row = el(
      "div",
      undefined,
      "analytics-row"
    );

    const bar = el("progress");

    bar.max = Math.max(max, 1);
    bar.value = count;

    bar.setAttribute(
      "aria-label",
      name + " " + value
    );

    row.append(
      el("span", name),
      bar,
      el("strong", value)
    );

    container.append(row);
  }
}

// Category and department analytics

function analytics() {
  const categories = [
    ...new Set([
      ...site.categories,
      ...complaints.map(x => x.category)
    ])
  ];

  const counts = categories.map(c => {
    const n = complaints.filter(
      x => x.category === c
    ).length;

    return [c, n, String(n)];
  });

  chart(
    $("analytics-rows"),
    counts,
    Math.max(...counts.map(x => x[1]), 1)
  );

  const teams = departments.map(d => {
    const rows = complaints.filter(
      x => x.department === d
    );

    const n = rows.filter(
      x => x.status === "Resolved"
    ).length;

    return [
      d,
      rows.length
        ? Math.round(n / rows.length * 100)
        : 0,

      n + "/" + rows.length
    ];
  });

  chart($("department-rows"), teams, 100);
}

// Save complaint modifications

async function saveField(row, field, value, control) {
  if (saving) return;

  saving = true;

  const controls = [
    ...$("complaint-list").querySelectorAll(
      "select,textarea,button"
    )
  ];

  controls.forEach(item => {
    item.disabled = true;
  });

  try {
    const updated = await api(
      "/api/complaints/" + row.id,
      {
        method: "PATCH",

        headers: {
          "Content-Type": "application/json"
        },

        body: JSON.stringify({
          [field]: value
        })
      }
    );

    const index = complaints.findIndex(
      x => x.id === row.id
    );

    if (index !== -1) {
      complaints[index] = updated;
    }

    message(
      "Complaint #" + row.id + " updated."
    );

    render();

  } catch (error) {
    message(error.message, true);

    if (
      control &&
      control.tagName === "SELECT"
    ) {
      control.value = row[field];
    }

  } finally {
    saving = false;

    controls.forEach(item => {
      item.disabled = false;
    });
  }
}

// Editable complaint controls

function control(row, field, name, choices) {
  const label = el("label", name);
  const select = el("select");

  for (const value of choices) {
    const option = el("option", value);

    option.value = value;

    select.append(option);
  }

  select.value = row[field];

  select.addEventListener("change", () => {
    saveField(
      row,
      field,
      select.value,
      select
    );
  });

  label.append(select);

  return label;
}

// Render an individual complaint card

function complaintCard(row) {
  const card = el(
    "article",
    undefined,
    "issue" +
    (
      site.highlight_high_priority && urgent(row)
        ? " urgent-issue"
        : ""
    )
  );

  const head = el(
    "div",
    undefined,
    "issue-heading"
  );

  const text = el("div");

  const tags = el(
    "div",
    undefined,
    "tags"
  );

  text.append(
    el(
      "small",
      "CF-" + String(row.id).padStart(3, "0")
    ),

    el("h3", row.title)
  );

  tags.append(
    el(
      "span",
      row.priority + " priority",
      "pill " + row.priority.toLowerCase()
    ),

    el(
      "span",
      row.status,
      "pill " +
      (
        row.status === "Resolved"
          ? "resolved"
          : ""
      )
    )
  );

  if (overdue(row)) {
    tags.append(
      el("span", "Overdue", "pill overdue")
    );
  }

  if (row.is_demo) {
    tags.append(
      el("span", "Demo", "pill demo")
    );
  }

  head.append(text, tags);

  const meta = el(
    "p",
    row.location +
    " · " + row.category +
    " · " + row.department,
    "muted"
  );

  const description = el(
    "p",
    row.description
  );

  const controls = el(
    "div",
    undefined,
    "controls"
  );

  controls.append(
    control(
      row,
      "status",
      "Status",
      statuses
    ),

    control(
      row,
      "priority",
      "Priority",
      priorities
    ),

    control(
      row,
      "category",
      "Category",
      [
        ...new Set([
          ...site.categories,
          row.category
        ])
      ]
    )
  );

  if (site.department_assignment) {
    controls.append(
      control(
        row,
        "department",
        "Department",
        departments
      )
    );
  }

  card.append(
    head,
    meta,
    description,

    el(
      "small",
      "Received " + row.created_at + " UTC"
    ),

    controls
  );

  // Resolution notes feature

  if (site.resolution_notes) {
    const notes = el(
      "label",
      "Resolution notes",
      "notes"
    );

    const input = el("textarea");

    const button = el(
      "button",
      "Save notes",
      "secondary"
    );

    input.value = row.resolution_notes || "";
    input.rows = 2;
    input.maxLength = 1000;

    button.type = "button";

    button.addEventListener("click", () => {
      saveField(
        row,
        "resolution_notes",
        input.value,
        button
      );
    });

    notes.append(input, button);

    card.append(notes);
  }

  return card;
}

// Search, filters and sorting

function filtered() {
  const q = $("search")
    .value
    .trim()
    .toLowerCase();

  const fields = [
    "status",
    "category",
    "priority",
    "department",
    "location"
  ];

  const rows = complaints.filter(row => {
    const text = [
      row.id,
      row.title,
      row.description,
      row.location,
      row.category,
      row.department
    ]
      .join(" ")
      .toLowerCase();

    return (
      (!q || text.includes(q)) &&

      fields.every(
        field =>
          !$(field + "-filter").value ||
          row[field] ===
            $(field + "-filter").value
      ) &&

      (
        !$("overdue-filter")?.checked ||
        overdue(row)
      )
    );
  });

  const sort = $("sort").value;

  rows.sort((a, b) => {
    if (sort === "oldest") {
      return (
        timestamp(a) - timestamp(b) ||
        a.id - b.id
      );
    }

    if (sort === "urgent") {
      const rank = row =>
        row.status === "Resolved"
          ? -1
          : priorities.indexOf(row.priority);

      return (
        rank(b) - rank(a) ||

        Number(overdue(b)) -
        Number(overdue(a)) ||

        timestamp(a) - timestamp(b) ||

        a.id - b.id
      );
    }

    return (
      timestamp(b) - timestamp(a) ||
      b.id - a.id
    );
  });

  return rows;
}

// Render dashboard and complaint list

function render() {
  if (!site) return;

  overview();
  analytics();

  fillOptions(
    $("location-filter"),
    [
      ...new Set(
        complaints.map(x => x.location)
      )
    ].sort()
  );

  fillOptions(
    $("category-filter"),
    [
      ...new Set([
        ...site.categories,
        ...complaints.map(x => x.category)
      ])
    ]
  );

  const rows = filtered();

  const totalPages = Math.max(
    1,
    Math.ceil(rows.length / pageSize)
  );

  currentPage = Math.min(
    currentPage,
    totalPages
  );

  const list = $("complaint-list");

  list.replaceChildren();

  for (
    const row of rows.slice(
      (currentPage - 1) * pageSize,
      currentPage * pageSize
    )
  ) {
    list.append(complaintCard(row));
  }

  if (!rows.length) {
    list.append(
      el(
        "p",
        "No matching complaints.",
        "empty"
      )
    );
  }

  set(
    "result-count",
    rows.length + " matching complaints"
  );

  set(
    "page-count",
    "Page " + currentPage + " of " + totalPages
  );

  $("previous").disabled =
    currentPage <= 1;

  $("next").disabled =
    currentPage >= totalPages;
}

// Load complaints and deployed settings

async function load() {
  try {
    const [config, rows] = await Promise.all([
      api("/api/site"),
      api("/api/complaints")
    ]);

    site = config.site;
    departments = config.departments;
    complaints = rows;

    render();

  } catch (error) {
    message(error.message, true);
  }
}

// Filter event listeners

for (const id of [
  "search",
  "status-filter",
  "category-filter",
  "priority-filter",
  "department-filter",
  "location-filter",
  "sort",
  "overdue-filter"
]) {
  $(id)?.addEventListener(
    id === "search" ? "input" : "change",
    () => {
      currentPage = 1;

      render();
    }
  );
}

// Clear all filters

$("clear-filters").addEventListener("click", () => {
  for (const id of [
    "search",
    "status-filter",
    "category-filter",
    "priority-filter",
    "department-filter",
    "location-filter"
  ]) {
    $(id).value = "";
  }

  if ($("overdue-filter")) {
    $("overdue-filter").checked = false;
  }

  $("sort").value =
    site?.urgent_first
      ? "urgent"
      : "newest";

  currentPage = 1;

  render();
});

// Pagination

$("previous").addEventListener("click", () => {
  currentPage--;

  render();
});

$("next").addEventListener("click", () => {
  currentPage++;

  render();
});

$("refresh").addEventListener("click", load);

// Administrator deployment management

const form = $("deployment-form");

const submit = form.querySelector(
  "button[type=submit]"
);

function releaseMessage(text, error = false) {
  set("deploy-message", text);

  $("deploy-message").className =
    error ? "error" : "success";

  set("release-state", text);
}

// GitHub commit tracking

function recordCommit(commit) {
  set(
    "release-commit",
    commit.slice(0, 12)
  );

  $("commit-link").href =
    "https://github.com/Bhoomika023/campusfix/commit/" +
    commit;

  $("commit-link").hidden = false;
}

function stopWatching() {
  if (watcher !== null) {
    clearInterval(watcher);
  }

  watcher = null;
}

// Application health monitoring

async function health() {
  try {
    const result = await api("/health");

    if (result.status !== "ok") {
      throw Error("Unhealthy");
    }

    set("health", "● System online");

    $("health").className = "health";

    set("release-health", "Healthy");

    set(
      "release-version",
      result.version
    );

    if (
      watcher === null &&

      String(result.version) !==
        $("app-version").textContent.trim()
    ) {
      location.reload();
    }

  } catch (_) {
    set(
      "health",
      "● Service unavailable"
    );

    $("health").className =
      "health offline";

    set(
      "release-health",
      "Unavailable"
    );
  }
}

// Monitor Jenkins deployment using the live version

function watch(commit) {
  stopWatching();

  const start = Date.now();

  let checking = false;

  watcher = setInterval(async () => {
    if (
      Date.now() - start >
      15 * 60 * 1000
    ) {
      stopWatching();

      submit.disabled = false;

      releaseMessage(
        "Not confirmed after 15 minutes. " +
        "Check Jenkins before retrying.",
        true
      );

      return;
    }

    if (checking) {
      return;
    }

    checking = true;

    try {
      const h = await api("/health");

      const ver = String(
        h.version || ""
      ).toLowerCase();

      if (
        h.status === "ok" &&

        /^[a-f0-9]{7,40}$/.test(ver) &&

        commit.toLowerCase().startsWith(ver)
      ) {
        stopWatching();

        releaseMessage(
          "New release is healthy. " +
          "Sign in again after reload."
        );

        location.reload();
      }

    } catch (_) {
      // The application may temporarily be
      // unavailable during container replacement.

    } finally {
      checking = false;
    }

  }, 5000);
}

// Save administrator settings and trigger CI/CD

form.addEventListener("submit", async event => {
  event.preventDefault();

  submit.disabled = true;

  releaseMessage(
    "Submitting configuration to GitHub..."
  );

  const fields = form.elements;

  const payload = {
    admin_key: fields.admin_key.value,

    name: fields.name.value,

    theme: fields.theme.value,

    announcement: fields.announcement.value,

    new_category: fields.new_category.value,

    overdue_hours: Number(
      fields.overdue_hours.value
    )
  };

  // All eight deployable feature settings

  for (const field of flagNames) {
    payload[field] = fields[field].checked;
  }

  try {
    const result = await api(
      "/api/deploy",
      {
        method: "POST",

        headers: {
          "Content-Type": "application/json"
        },

        body: JSON.stringify(payload)
      }
    );

    if (result.status === "unchanged") {
      releaseMessage(result.message);

      submit.disabled = false;

      return;
    }

    if (
      result.status !== "committed" ||

      !(/^[a-f0-9]{40}$/i.test(result.commit))
    ) {
      throw Error(
        "Unexpected deployment response; " +
        "check GitHub."
      );
    }

    recordCommit(result.commit);

    try {
      sessionStorage.setItem(
        "campusfix-requested-release",
        result.commit
      );

    } catch (_) {}

    releaseMessage(
      "Committed to GitHub. Waiting for " +
      "Jenkins and container deployment."
    );

    watch(result.commit);

    location.hash = "deployment";

  } catch (error) {
    releaseMessage(
      error.message,
      true
    );

    submit.disabled = false;

  } finally {
    fields.admin_key.value = "";

    payload.admin_key = "";
  }
});

// Restore last requested release in this browser

try {
  const commit = sessionStorage.getItem(
    "campusfix-requested-release"
  );

  if (
    commit &&
    /^[a-f0-9]{40}$/i.test(commit)
  ) {
    recordCommit(commit);

    const version = $("app-version")
      .textContent
      .trim()
      .toLowerCase();

    if (
      /^[a-f0-9]{7,40}$/.test(version) &&

      commit.toLowerCase().startsWith(version)
    ) {
      releaseMessage(
        "Requested release is running."
      );

    } else {
      releaseMessage(
        "Previous request recorded. " +
        "Check Jenkins for its outcome."
      );
    }
  }

} catch (_) {}

// Initialize the professional dashboard

load();

health();

setInterval(health, 15000);