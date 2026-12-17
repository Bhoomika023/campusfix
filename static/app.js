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

(function () {

    const deployForm = document.getElementById(
        "deployment-form"
    );

    const deployButton = document.getElementById(
        "deploy-button"
    );

    const deployStatus = document.getElementById(
        "deployment-status"
    );

    if (!deployForm) return;

    async function watchDeployment(targetVersion) {

        deployButton.disabled = true;

        for (let attempt = 0; attempt < 120; attempt++) {

            try {
                const response = await fetch("/health", {
                    cache: "no-store"
                });

                if (response.ok) {
                    const health = await response.json();

                    if (
                        health.status === "ok" &&
                        health.version === targetVersion
                    ) {
                        sessionStorage.removeItem(
                            "campusfix-target-version"
                        );

                        deployStatus.textContent =
                            "Deployment successful! Refreshing website...";

                        setTimeout(() => {
                            window.location.reload();
                        }, 1500);

                        return;
                    }
                }

            } catch (error) {
                // The application may briefly restart.
            }

            deployStatus.textContent =
                "Waiting for Jenkins to deploy version "
                + targetVersion
                + ". Check the Jenkins pipeline for details.";

            await new Promise(resolve =>
                setTimeout(resolve, 5000)
            );
        }

        sessionStorage.removeItem("campusfix-target-version");

        deployStatus.textContent =
            "Deployment not verified yet. Check Jenkins.";

        deployButton.disabled = false;
    }

    deployForm.addEventListener("submit", async function (event) {

        event.preventDefault();

        deployButton.disabled = true;

        deployStatus.textContent =
            "Submitting configuration to GitHub...";

        const keyInput = document.getElementById(
            "deployment-key"
        );

        const deployKey = keyInput.value;
        keyInput.value = "";

        const configuration = {
            name: document.getElementById("deploy-name").value,
            theme: document.getElementById("deploy-theme").value,
            announcement: document.getElementById(
                "deploy-announcement"
            ).value
        };

        try {
            const response = await fetch("/api/admin/deploy", {
                method: "POST",

                headers: {
                    "Content-Type": "application/json",
                    "X-Deployment-Key": deployKey
                },

                body: JSON.stringify(configuration)
            });

            const result = await response.json();

            if (!response.ok) {
                throw new Error(result.error);
            }

            deployStatus.textContent =
                "GitHub commit created. Jenkins will start automatically.";

            sessionStorage.setItem(
                "campusfix-target-version",
                result.version
            );

            await watchDeployment(result.version);

        } catch (error) {

            deployStatus.textContent =
                "Deployment request failed: " + error.message;

            deployButton.disabled = false;
        }
    });

    const pendingVersion = sessionStorage.getItem(
        "campusfix-target-version"
    );

    if (pendingVersion &&
        /^[0-9a-f]{12}$/.test(pendingVersion)) {

        watchDeployment(pendingVersion);
    }

})();
