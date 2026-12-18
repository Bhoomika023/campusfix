import base64
import binascii
import copy
import csv
import io
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import threading
import unicodedata
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler

from flask import Response, Flask, jsonify, redirect, render_template, request, session, url_for

BASE_CATEGORIES = ("Wi-Fi", "Classroom", "Laboratory", "Electricity", "Sanitation", "Other")
CATEGORIES = BASE_CATEGORIES  # Compatibility for existing imports.
PRIORITIES = ("Low", "Medium", "High")
STATUSES = ("Pending", "In progress", "Resolved")
GITHUB_URL = "https://api.github.com/repos/Bhoomika023/campusfix/contents/templates/index.html"
SECRET_DIR = Path("/run/campusfix-secrets")
CONFIG_MARKER = re.compile(r"(?m)^<!-- CAMPUSFIX_CONFIG: ([A-Za-z0-9+/=]+) -->\r?$")
DEPLOY_LOCK = threading.Lock()

DEPARTMENTS = ("Unassigned", "IT Support", "Electrical Maintenance", "Infrastructure",
               "Housekeeping", "Water Maintenance", "Campus Administration")
DEPARTMENT_BY_CATEGORY = {
    "Wi-Fi": "IT Support", "Laboratory": "IT Support",
    "Classroom": "Infrastructure", "Electricity": "Electrical Maintenance",
    "Sanitation": "Housekeeping", "Water Supply": "Water Maintenance",
    "Other": "Campus Administration",
}
FEATURES = {
    "highlight_high_priority": ("Priority highlighting", "Highlight unresolved high-priority issues."),
    "show_analytics": ("Category analytics", "Display counts by complaint category."),
    "department_assignment": ("Department assignment", "Assign issues to a responsible team."),
    "resolution_notes": ("Resolution notes", "Record the action taken on an issue."),
    "overdue_tracking": ("Overdue tracking", "Flag unresolved complaints past the configured time limit."),
    "csv_export": ("CSV report export", "Download the complaint register."),
    "urgent_first": ("Urgent complaints first", "Offer automatic priority-based sorting."),
    "department_performance": ("Department performance", "Display resolved and open counts by team."),
}

DEFAULT_SITE = {
    "name": "CampusFix",
    "theme": "blue",
    "announcement": "Report campus issues and follow their progress in one place.",
    "categories": list(BASE_CATEGORIES),
    "highlight_high_priority": False,
    "show_analytics": False,
    "department_assignment": True,
    "resolution_notes": True,
    "overdue_tracking": True,
    "csv_export": True,
    "urgent_first": True,
    "department_performance": True,
    "overdue_hours": 72,
    "workflow": list(STATUSES),
    "priority_levels": [{"name": name, "hours": 72} for name in PRIORITIES],
    "departments": list(DEPARTMENTS),
    "department_routes": {c: DEPARTMENT_BY_CATEGORY.get(c, "Unassigned") for c in BASE_CATEGORIES},
    "fallback_department": "Unassigned",
    "aliases": {"status": {}, "priority": {}, "department": {}},
    "automation_rules": [],
    "custom_fields": [],
    "archived_fields": [],
    "resolution_policies": [],
}
LEGACY_FIELDS = {"name", "theme", "announcement"}
SITE_FIELDS = set(DEFAULT_SITE)


def clean_text(value, field, limit):
    if not isinstance(value, str):
        raise ValueError("Invalid " + field)
    value = value.strip()
    if not value or len(value) > limit:
        raise ValueError(f"{field} must contain 1–{limit} characters.")
    if any(unicodedata.category(char).startswith("C") for char in value):
        raise ValueError(f"{field} must contain visible single-line text.")
    return value


def validate_site(data):
    if not isinstance(data, dict) or not LEGACY_FIELDS.issubset(data) or not set(data).issubset(SITE_FIELDS):
        raise ValueError("Invalid site configuration fields.")
    # Legacy global SLA becomes the initial deadline for every priority.
    data = copy.deepcopy(data)
    if "priority_levels" not in data:
        data["priority_levels"] = [
            {"name": name, "hours": data.get("overdue_hours", 72)} for name in PRIORITIES
        ]
    # Older deployments contain only name, theme and announcement.
    data = {**copy.deepcopy(DEFAULT_SITE), **data}
    result = {
        "name": clean_text(data["name"], "Site name", 48),
        "announcement": clean_text(data["announcement"], "Announcement", 240),
    }
    if data["theme"] not in ("blue", "green", "purple"):
        raise ValueError("Invalid theme.")
    result["theme"] = data["theme"]
    items = data["categories"]
    if not isinstance(items, list) or not 6 <= len(items) <= 24:
        raise ValueError("Use between 6 and 24 complaint categories.")
    categories = [clean_text(item, "Category", 40) for item in items]
    if len({item.casefold() for item in categories}) != len(categories):
        raise ValueError("Category names must be unique.")
    if not set(BASE_CATEGORIES).issubset(categories):
        raise ValueError("The original complaint categories must be retained.")
    result["categories"] = categories
    for field in FEATURES:
        if type(data[field]) is not bool:
            raise ValueError(f"{field} must be true or false.")
        result[field] = data[field]
    hours = data["overdue_hours"]
    if type(hours) is not int or not 12 <= hours <= 720:
        raise ValueError("Overdue time must be 12–720 hours.")
    result["overdue_hours"] = hours

    def names(items, field, required, maximum):
        if not isinstance(items, list) or not len(required) <= len(items) <= maximum:
            raise ValueError(f"Invalid {field} list.")
        values = [clean_text(x, field, 40) for x in items]
        if len({x.casefold() for x in values}) != len(values):
            raise ValueError(f"{field} names must be unique.")
        if not set(required).issubset(values):
            raise ValueError(f"Original {field} names must be retained.")
        return values

    workflow = names(data["workflow"], "workflow stage", ("Pending", "Resolved"), 12)
    if workflow[0] != "Pending" or workflow[-1] != "Resolved":
        raise ValueError("Workflow must begin with Pending and end with Resolved.")
    result["workflow"] = workflow

    tiers = data["priority_levels"]
    if not isinstance(tiers, list) or any(
        not isinstance(t, dict) or set(t) != {"name", "hours"} for t in tiers
    ):
        raise ValueError("Invalid priority rules.")
    labels = names([t["name"] for t in tiers], "priority", (), 10)
    if not labels:
        raise ValueError("At least one priority is required.")
    deadlines = [t["hours"] for t in tiers]
    if any(type(h) is not int or not 1 <= h <= 720 for h in deadlines):
        raise ValueError("Each priority deadline must be 1–720 whole hours.")
    if any(a < b for a, b in zip(deadlines, deadlines[1:])):
        raise ValueError("Higher priorities cannot have longer deadlines than lower priorities.")
    result["priority_levels"] = [{"name": n, "hours": h} for n, h in zip(labels, deadlines)]

    teams = names(data["departments"], "department", ("Unassigned",), 24)
    result["departments"] = teams
    routes = data["department_routes"]
    if not isinstance(routes, dict) or not set(routes).issubset(categories):
        raise ValueError("Invalid routing categories.")
    fallback = data["fallback_department"]
    if fallback not in teams:
        raise ValueError("Fallback department must be configured.")
    result["fallback_department"] = fallback
    result["department_routes"] = {}
    for category in categories:
        team = routes.get(category, DEPARTMENT_BY_CATEGORY.get(category) if DEPARTMENT_BY_CATEGORY.get(category) in teams else fallback)
        if team is not None and team not in teams:
            raise ValueError("Routing rules must target a configured department or use the fallback.")
        result["department_routes"][category] = team
    result.update(validate_extensions(data, result))
    return result


def priority_names(site):
    return [tier["name"] for tier in site["priority_levels"]]


def valid_transition(workflow, current, target):
    if target not in workflow:
        return False
    # Legacy workflow keeps its previous unrestricted behavior.
    if workflow == list(STATUSES):
        return True
    return current in workflow and abs(workflow.index(target) - workflow.index(current)) <= 1


def complaint_deadline(row, site):
    hours = next((tier["hours"] for tier in site["priority_levels"]
                  if tier["name"] == row["priority"]), site["overdue_hours"])
    created = datetime.fromisoformat(row["created_at"]).replace(tzinfo=timezone.utc)
    return created + timedelta(hours=hours)


def public_complaint(row, site):
    result = effective_record(row, site)
    result["deadline_at"] = complaint_deadline(result, site).isoformat()
    result["custom_values"] = json.loads(result.get("custom_values") or "{}")
    result["resolution_blockers"] = resolution_blockers(result, site)
    return result


def active_names(site, field):
    return {"status": site["workflow"], "priority": priority_names(site),
            "department": site["departments"]}[field]


def validate_extensions(data, site):
    """Validate only declarative, allowlisted configuration; never execute user code."""
    aliases = data["aliases"]
    if not isinstance(aliases, dict) or set(aliases) != {"status", "priority", "department"}:
        raise ValueError("Invalid migration map.")
    for field, mapping in aliases.items():
        if not isinstance(mapping, dict) or len(mapping) > 200:
            raise ValueError("Too many retired names.")
        names = active_names(site, field)
        for old, target in mapping.items():
            if clean_text(old, "Retired name", 40) != old or old in names or target not in names:
                raise ValueError("Invalid retired-name replacement.")
    def collection(key, limit):
        items = data[key]
        if not isinstance(items, list) or len(items) > limit or any(not isinstance(x, dict) for x in items):
            raise ValueError(f"Invalid {key}.")
        return copy.deepcopy(items)

    fields = collection("custom_fields", 18)
    archived = collection("archived_fields", 200)
    field_ids = set()
    labels = set()
    for field in fields + archived:
        if set(field) != {"id", "label", "type", "required", "category", "options"}:
            raise ValueError("Invalid custom field structure.")
        fid = field["id"]
        if not isinstance(fid, str) or not re.fullmatch(r"f_[a-f0-9]{16}", fid) or fid in field_ids:
            raise ValueError("Custom field IDs must be unique.")
        field_ids.add(fid)
        field["label"] = clean_text(field["label"], "Field label", 48)
        if field in fields:
            if field["label"].casefold() in labels:
                raise ValueError("Custom field names must be unique.")
            labels.add(field["label"].casefold())
        if field["type"] not in ("text", "number", "date", "select", "checkbox", "textarea"):
            raise ValueError("Invalid field type.")
        if type(field["required"]) is not bool or field["category"] not in ["", *site["categories"]]:
            raise ValueError("Invalid custom field scope.")
        options = field["options"]
        if not isinstance(options, list) or len(options) > 20:
            raise ValueError("Invalid dropdown options.")
        field["options"] = [clean_text(x, "Dropdown option", 60) for x in options]
        if len(set(field["options"])) != len(options):
            raise ValueError("Duplicate dropdown options.")
        if field["type"] == "select" and not options:
            raise ValueError("Dropdown fields require options.")
        if field["type"] != "select" and options:
            raise ValueError("Only dropdown fields may have options.")

    rules = collection("automation_rules", 30)
    choices = {"category": site["categories"], "status": site["workflow"],
               "priority": priority_names(site), "department": site["departments"]}
    for rule in rules:
        if set(rule) != {"name", "field", "operator", "value", "action", "target", "enabled"}:
            raise ValueError("Invalid automation rule.")
        rule["name"] = clean_text(rule["name"], "Rule name", 48)
        field, op, val, action, target = (rule[k] for k in ("field", "operator", "value", "action", "target"))
        if type(rule["enabled"]) is not bool:
            raise ValueError("Rule enabled must be boolean.")
        if field in choices:
            if op not in ("equals", "not_equals") or val not in choices[field]:
                raise ValueError("Automation condition references an unavailable value.")
        elif field == "location":
            if op not in ("equals", "not_equals", "contains"):
                raise ValueError("Invalid location condition.")
            rule["value"] = clean_text(val, "Location condition", 100)
        elif field == "overdue_hours":
            if op != "at_least" or type(val) is not int or not 1 <= val <= 8760:
                raise ValueError("Overdue condition must be 1–8760 hours.")
        else:
            raise ValueError("Unknown automation condition.")
        if action == "priority":
            if target not in priority_names(site):
                raise ValueError("Automation priority is unavailable.")
        elif action == "department":
            if target not in site["departments"] or not site["department_assignment"]:
                raise ValueError("Automation department is unavailable or assignment disabled.")
        elif action == "review_flag":
            if target is not True:
                raise ValueError("Review automation must flag for review.")
        else:
            raise ValueError("Unknown automation action.")

    policies = collection("resolution_policies", 30)
    active_fields = {f["id"]: f for f in fields}
    for policy in policies:
        if set(policy) != {"name", "scope", "value", "requirement", "field_id"}:
            raise ValueError("Invalid resolution policy.")
        policy["name"] = clean_text(policy["name"], "Policy name", 48)
        if policy["scope"] == "all":
            if policy["value"] != "":
                raise ValueError("All-complaint policy cannot have a scope value.")
        elif policy["scope"] in ("category", "priority"):
            if policy["value"] not in choices[policy["scope"]]:
                raise ValueError("Resolution policy references an unavailable value.")
        else:
            raise ValueError("Invalid policy scope.")
        requirement = policy["requirement"]
        if requirement in ("field_filled", "field_checked"):
            f = active_fields.get(policy["field_id"])
            if not f or (requirement == "field_checked" and f["type"] != "checkbox"):
                raise ValueError("Resolution policy references an invalid custom field.")
            if f["category"] and not (policy["scope"] == "category" and policy["value"] == f["category"]):
                raise ValueError("Policy scope must match its category-specific field.")
        elif requirement in ("notes", "department", "review_cleared"):
            if policy["field_id"] != "":
                raise ValueError("Unexpected policy field.")
            if requirement == "notes" and not site["resolution_notes"]:
                raise ValueError("Enable resolution notes before requiring them.")
            if requirement == "department" and not site["department_assignment"]:
                raise ValueError("Enable department assignment before requiring it.")
        else:
            raise ValueError("Invalid resolution requirement.")
    return {"aliases": copy.deepcopy(aliases), "custom_fields": fields, "archived_fields": archived,
            "automation_rules": rules, "resolution_policies": policies}


def effective_record(row, site):
    """Logical migration: resolve retired labels without destructively replacing SQLite values."""
    result = dict(row)
    for field in ("status", "priority", "department"):
        value = result[field]
        result[field] = site["aliases"][field].get(value, value)
    return result


def field_value_valid(field, value):
    if value is None or value == "":
        return True
    kind = field["type"]
    if kind in ("text", "textarea"):
        return isinstance(value, str) and len(value) <= (1000 if kind == "textarea" else 200) and "\x00" not in value
    if kind == "number":
        return type(value) in (int, float) and abs(value) <= 1e12 and math.isfinite(value)
    if kind == "checkbox":
        return type(value) is bool
    if kind == "select":
        return isinstance(value, str) and value in field["options"]
    if kind == "date":
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return False
        try:
            datetime.strptime(value, "%Y-%m-%d")
            return True
        except ValueError:
            return False
    return False


def values_dict(record):
    value = record.get("custom_values", "{}")
    return json.loads(value) if isinstance(value, str) else dict(value)


def merge_custom_values(prior, candidate, changes, site):
    original = values_dict(prior)
    fields = {f["id"]: f for f in site["custom_fields"] if not f["category"] or f["category"] == candidate["category"]}
    for fid, value in changes.items():
        f = fields.get(fid)
        if not f or not field_value_valid(f, value):
            raise ValueError("Invalid or unavailable custom field value.")
        if value is None or value == "":
            original.pop(fid, None)
        else:
            original[fid] = value
    return original


def has_value(field, value):
    return field_value_valid(field, value) and value is not None and value != "" and (
        not isinstance(value, str) or bool(value.strip()))


def resolution_blockers(record, site):
    values = values_dict(record)
    fields = {f["id"]: f for f in site["custom_fields"]}
    blockers = []
    for f in fields.values():
        if (not f["category"] or f["category"] == record["category"]) and f["required"]:
            if not has_value(f, values.get(f["id"])):
                blockers.append(f["label"] + " is required")
    for policy in site["resolution_policies"]:
        if policy["scope"] != "all" and record[policy["scope"]] != policy["value"]:
            continue
        requirement = policy["requirement"]
        if requirement == "notes":
            passed = bool(record.get("resolution_notes", "").strip())
        elif requirement == "department":
            passed = record.get("department") in site["departments"] and record["department"] != "Unassigned"
        elif requirement == "review_cleared":
            passed = not record.get("review_flag")
        elif requirement == "field_checked":
            passed = values.get(policy["field_id"]) is True
        else:
            passed = has_value(fields[policy["field_id"]], values.get(policy["field_id"]))
        if not passed:
            blockers.append(policy["name"])
    return blockers


def automation_updates(record, site, now=None):
    if record["status"] == "Resolved":
        return {}
    now = now or datetime.now(timezone.utc)
    updates = {}
    for rule in site["automation_rules"]:
        if not rule["enabled"] or rule["action"] in updates:
            continue
        field, op, val = rule["field"], rule["operator"], rule["value"]
        if field == "overdue_hours":
            match = (now - complaint_deadline(record, site)).total_seconds() >= val * 3600
        else:
            actual = record[field]
            match = (actual == val if op == "equals" else actual != val if op == "not_equals"
                     else val.casefold() in str(actual).casefold())
        if match:
            if field == "overdue_hours" and rule["action"] == "priority":
                priorities = priority_names(site)
                if record["priority"] in priorities and priorities.index(rule["target"]) <= priorities.index(record["priority"]):
                    continue  # An overdue escalation may increase urgency only.
            updates[rule["action"]] = rule["target"]
    return updates


def write_updates(db, complaint_id, updates):
    if not updates:
        return
    if not set(updates).issubset({"status", "priority", "category", "department", "resolution_notes", "custom_values", "review_flag"}):
        raise ValueError("Invalid database update.")
    db.execute("UPDATE complaints SET " + ", ".join(f"{k} = ?" for k in updates) + " WHERE id = ?",
               [*updates.values(), complaint_id])


def prepare_release(current, data, rows):
    """Compose cumulative aliases and archive schema definitions. No writes during preview."""
    if not isinstance(data, dict):
        raise ValueError("Send a configuration object.")
    baseline = {"name", "theme", "announcement", "new_category", "overdue_hours",
                "workflow", "priority_levels", "departments", "department_routes", *FEATURES}
    optional = {"fallback_department", "automation_rules", "custom_fields", "resolution_policies",
                "replacements", "admin_key", "preview_hash"}
    if not baseline.issubset(data) or not set(data).issubset(baseline | optional):
        raise ValueError("Invalid deployment request fields.")
    config = copy.deepcopy(current)
    for key in (baseline - {"new_category"}) | {"fallback_department", "automation_rules", "custom_fields", "resolution_policies"}:
        if key in data:
            config[key] = copy.deepcopy(data[key])
    category = data["new_category"]
    if not isinstance(category, str):
        raise ValueError("Invalid category.")
    if category.strip():
        category = clean_text(category, "New category", 40)
        if category.casefold() in {x.casefold() for x in config["categories"]}:
            raise ValueError("This category already exists.")
        config["categories"].append(category)
    replacements = data.get("replacements", {})
    if not isinstance(replacements, dict) or not set(replacements).issubset({"status", "priority", "department"}):
        raise ValueError("Invalid replacement map.")
    # Do not trust precomputed aliases or archives supplied by the client.
    config["aliases"] = {"status": {}, "priority": {}, "department": {}}
    config["archived_fields"] = copy.deepcopy(current["archived_fields"])
    if not isinstance(config["custom_fields"], list) or any(not isinstance(f, dict) or not isinstance(f.get("id"), str) for f in config["custom_fields"]):
        raise ValueError("Invalid custom fields.")
    new_ids = {f["id"] for f in config["custom_fields"]}
    config["archived_fields"].extend(f for f in current["custom_fields"] if f["id"] not in new_ids)
    # Validate structure and references before composing aliases.
    proposed = validate_site(config)
    migrations = []
    for field in config["aliases"]:
        old, new = active_names(current, field), active_names(proposed, field)
        removed = set(old) - set(new)
        mapping = replacements.get(field, {})
        if not isinstance(mapping, dict) or set(mapping) != removed or any(v not in new for v in mapping.values()):
            raise ValueError(f"Choose a replacement for every removed {field}.")
        if {n.casefold() for n in new} & {n.casefold() for n in current["aliases"][field]}:
            raise ValueError(f"Retired {field} names cannot be reused.")
        if {n.casefold() for n in removed} & {n.casefold() for n in new}:
            raise ValueError("Case-only renames are not supported; use a distinct name.")
        if field == "status" and "Resolved" in mapping.values():
            raise ValueError("Retired open stages cannot map to Resolved; resolve complaints through the normal policy checks.")
        proposed["aliases"][field] = {
            old_name: mapping.get(target, target) for old_name, target in current["aliases"][field].items()
        }
        proposed["aliases"][field].update(mapping)
        for old_name, target in sorted(mapping.items()):
            count = sum(effective_record(row, current)[field] == old_name for row in rows)
            migrations.append({"field": field, "from": old_name, "to": target, "complaints": count})
    proposed = validate_site(proposed)
    changed_rows = 0
    invalid = 0
    deadline_changes = 0
    before_blocked = after_blocked = 0
    for row in rows:
        before, after = effective_record(row, current), effective_record(row, proposed)
        changed_rows += any(before[k] != after[k] for k in ("status", "priority", "department"))
        deadline_changes += complaint_deadline(before, current) != complaint_deadline(after, proposed)
        values = values_dict(after)
        invalid += sum(f["id"] in values and not field_value_valid(f, values[f["id"]]) for f in proposed["custom_fields"])
        if before["status"] != "Resolved":
            before_blocked += bool(resolution_blockers(before, current))
        if after["status"] != "Resolved":
            after_blocked += bool(resolution_blockers(after, proposed))
    changed = [k for k in proposed if proposed[k] != current[k]]
    # Hash the proposed configuration, not live complaint counts (which can change during preview).
    digest = hashlib.sha256(json.dumps(proposed, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return proposed, {"hash": digest, "changed": changed, "migrations": migrations,
                      "affected_complaints": changed_rows, "deadline_changes": deadline_changes,
                      "invalid_custom_values": invalid, "before_blocked": before_blocked,
                      "after_blocked": after_blocked, "archived_fields": len(proposed["archived_fields"]) - len(current["archived_fields"])}


def read_site_config(html):
    matches = CONFIG_MARKER.findall(html)
    if len(matches) != 1:
        raise ValueError("Missing or duplicate CampusFix configuration marker.")
    if matches[0] == "DEFAULT":
        return copy.deepcopy(DEFAULT_SITE)
    decoded = base64.b64decode(matches[0], validate=True).decode("utf-8")
    return validate_site(json.loads(decoded))


def replace_site_config(html, site):
    site = validate_site(site)
    if len(CONFIG_MARKER.findall(html)) != 1:
        raise ValueError("Missing or duplicate CampusFix configuration marker.")
    encoded = base64.b64encode(
        json.dumps(site, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).decode("ascii")
    return CONFIG_MARKER.sub(lambda _: f"<!-- CAMPUSFIX_CONFIG: {encoded} -->", html, count=1)


def read_secret(filename):
    try:
        return (SECRET_DIR / filename).read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeError):
        return ""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def github_request(method, token, payload=None):
    if not re.fullmatch(r"(?:github_pat_|ghp_)[A-Za-z0-9_]+", token):
        raise ValueError("Saved GitHub token has an invalid format. Replace it with a valid token.")
    url = GITHUB_URL + ("?ref=main" if method == "GET" else "")
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "CampusFix-WebDeploy",
    }
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = Request(url, data=body, headers=headers, method=method)
    with build_opener(NoRedirect()).open(req, timeout=20) as response:
        return json.loads(response.read(2 * 1024 * 1024))


# Fictional educational records only. Seed once per persistent database.
DEMO_ISSUES = [
    ("Campus network outage", "Wi-Fi", "Library", "High", "In progress", 5, "Access points are dropping connections."),
    ("Drinking water unavailable", "Other", "Main Block", "High", "Pending", 5, "Water dispenser is empty.", "Water Maintenance"),
    ("Computer will not start", "Laboratory", "CSE Lab 2", "High", "Pending", 4, "One workstation fails to boot."),
    ("Projector image flickers", "Classroom", "Room 204", "Medium", "In progress", 3, "Image disappears intermittently."),
    ("Loose switchboard cover", "Electricity", "Block A", "High", "Pending", 4, "Cover needs safe inspection."),
    ("Washroom cleaning required", "Sanitation", "Block B", "Medium", "Pending", 2, "Cleaning supplies need replenishment."),
    ("Broken classroom bench", "Classroom", "Room 102", "Low", "Resolved", 8, "A bench needed repair."),
    ("Slow internet connection", "Wi-Fi", "Seminar Hall", "Medium", "Resolved", 6, "Connection slowed during lectures."),
    ("Keyboard keys not responding", "Laboratory", "ECE Lab", "Low", "Resolved", 7, "Keyboard needed replacement."),
    ("Exhaust fan not operating", "Electricity", "Chemistry Lab", "High", "In progress", 4, "Fan stopped running."),
    ("Leaking wash basin", "Sanitation", "Ground Floor", "Medium", "Pending", 3, "Water collects below the basin.", "Water Maintenance"),
    ("Notice board frame damaged", "Other", "Administration Block", "Low", "Pending", 1, "Frame requires repair."),
    ("Wi-Fi dead zone", "Wi-Fi", "Reading Room", "Medium", "In progress", 2, "Signal is weak near study desks."),
    ("Lab mouse missing", "Laboratory", "CSE Lab 1", "Low", "Resolved", 4, "A replacement was required."),
    ("Whiteboard surface damaged", "Classroom", "Room 301", "Medium", "Pending", 2, "Writing surface is peeling."),
    ("Corridor lights not working", "Electricity", "Block C", "Medium", "In progress", 3, "Two lights require service."),
    ("Blocked floor drain", "Sanitation", "Sports Complex", "High", "Pending", 6, "Drainage is restricted.", "Water Maintenance"),
    ("Ceiling leak after rain", "Other", "Auditorium", "High", "In progress", 6, "Water marks appeared on ceiling.", "Infrastructure"),
    ("Network login failure", "Wi-Fi", "CSE Block", "High", "Pending", 1, "Device cannot authenticate."),
    ("Printer paper jam", "Laboratory", "Computer Centre", "Medium", "Resolved", 3, "Printer was jammed."),
    ("Classroom door latch loose", "Classroom", "Room 105", "Low", "Pending", 1, "Latch must be tightened."),
    ("Power socket not functioning", "Electricity", "Library", "High", "In progress", 2, "Socket has no supply."),
    ("Overflowing waste bin", "Sanitation", "Canteen", "Medium", "Resolved", 2, "Waste needed removal."),
    ("Directional sign missing", "Other", "Main Entrance", "Low", "Pending", 1, "Replace missing sign."),
    ("Unstable video conference", "Wi-Fi", "Conference Room", "Medium", "In progress", 3, "Calls disconnect frequently."),
    ("Monitor display failure", "Laboratory", "CSE Lab 3", "High", "Pending", 5, "Screen does not display output."),
    ("Classroom fan noisy", "Classroom", "Room 205", "Medium", "Resolved", 6, "Fan made excessive noise.", "Electrical Maintenance"),
    ("Emergency light battery low", "Electricity", "Stairwell", "High", "Pending", 2, "Battery needs testing."),
    ("Soap dispenser empty", "Sanitation", "Library Washroom", "Low", "Resolved", 1, "Dispenser needed refill."),
    ("Water cooler leaking", "Other", "Canteen", "Medium", "In progress", 4, "Water pools under cooler.", "Water Maintenance"),
]


def migrate_database(db, seed_demo):
    # Serialize migrations and seed marker together. No rows are deleted.
    db.execute("BEGIN IMMEDIATE")
    columns = {row["name"] for row in db.execute("PRAGMA table_info(complaints)")}
    for name, definition in {
        "department": "TEXT NOT NULL DEFAULT 'Unassigned'",
        "resolution_notes": "TEXT NOT NULL DEFAULT ''",
        "is_demo": "INTEGER NOT NULL DEFAULT 0",
        "custom_values": "TEXT NOT NULL DEFAULT '{}'",
        "review_flag": "INTEGER NOT NULL DEFAULT 0",
    }.items():
        if name not in columns:
            db.execute(f"ALTER TABLE complaints ADD COLUMN {name} {definition}")
    db.execute("CREATE TABLE IF NOT EXISTS campusfix_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    if not seed_demo or db.execute(
        "SELECT 1 FROM campusfix_meta WHERE key = 'demo_seed_v1'"
    ).fetchone():
        return
    now = datetime.now(timezone.utc)
    for title, category, location, priority, status, days, description, *team in DEMO_ISSUES:
        department = team[0] if team else DEPARTMENT_BY_CATEGORY.get(category, "Unassigned")
        notes = "Demonstration: issue closed after inspection." if status == "Resolved" else ""
        created = (now - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        db.execute("""INSERT INTO complaints
            (title, category, location, priority, status, description, created_at,
             department, resolution_notes, is_demo)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)""",
            (title, category, location, priority, status, description, created, department, notes))
    db.execute("INSERT INTO campusfix_meta (key, value) VALUES ('demo_seed_v1', '1')")


def csv_cell(value):
    # Prevent spreadsheet formula execution from arbitrary complaint text.
    text = str(value if value is not None else "")
    if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")):
        return "'" + text
    return text


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.update(
        DATABASE=os.environ.get("DATABASE_PATH", str(Path("data") / "campusfix.db")),
        VERSION=os.environ.get("APP_VERSION", "local-dev"),
        MAX_CONTENT_LENGTH=128 * 1024,
        SEED_DEMO_DATA=None,
        SECRET_KEY=secrets.token_bytes(32),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        # This project serves HTTP on 127.0.0.1; use Secure cookies with HTTPS.
        SESSION_COOKIE_SECURE=False,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=4),
    )
    if test_config:
        app.config.update(test_config)
    template_path = Path(app.root_path) / "templates" / "index.html"
    site = validate_site(read_site_config(template_path.read_text(encoding="utf-8")))
    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)

    def connect():
        db = sqlite3.connect(app.config["DATABASE"], timeout=5)
        db.row_factory = sqlite3.Row
        return db

    with closing(connect()) as db, db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS complaints (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                priority TEXT NOT NULL,
                location TEXT NOT NULL,
                description TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Pending',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # CREATE TABLE does not begin a write transaction with SQLite's default mode.
        db.commit()
        seed_demo = app.config["SEED_DEMO_DATA"]
        migrate_database(db, not app.testing if seed_demo is None else seed_demo)

    def csrf_token():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return session["csrf"]

    def valid_key(value, expected):
        if not isinstance(value, str) or not isinstance(expected, str):
            return False
        if not expected:
            return False
        try:
            return secrets.compare_digest(value.encode("utf-8"), expected.encode("utf-8"))
        except UnicodeError:
            return False

    def key_fingerprint(key):
        return hmac.new(app.secret_key, key.encode("utf-8"), hashlib.sha256).hexdigest()

    def authenticated():
        key = read_secret("admin-key.txt")
        stored = session.get("admin")
        return bool(key) and valid_key(stored, key_fingerprint(key))

    def render_dashboard(login_error=None, status=200):
        return render_template(
            "index.html", version=app.config["VERSION"],
            categories=site["categories"], priorities=priority_names(site),
            statuses=site["workflow"], site=site, authenticated=authenticated(),
            departments=site["departments"], features=FEATURES,
            csrf_token=csrf_token(), login_error=login_error,
        ), status

    @app.before_request
    def protect_admin_api():
        if not request.path.startswith("/api/"):
            return None
        if not authenticated():
            return jsonify(error="Administrator login required. Refresh and sign in."), 401
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            if not valid_key(request.headers.get("X-CSRF-Token"), session.get("csrf")):
                return jsonify(error="Security token expired. Refresh and sign in again."), 403
        return None

    @app.get("/")
    def home():
        return render_dashboard()

    @app.post("/login")
    def login():
        if not valid_key(request.form.get("csrf_token"), session.get("csrf")):
            return render_dashboard("Security token expired. Refresh and try again.", 403)
        key = read_secret("admin-key.txt")
        if not key:
            return render_dashboard("Administrator key is not configured in the container.", 503)
        if not valid_key(request.form.get("admin_key"), key):
            return render_dashboard("Incorrect administrator key.", 401)
        session.clear()
        session["admin"] = key_fingerprint(key)
        session.permanent = True
        csrf_token()
        return redirect(url_for("home"), code=303)

    @app.post("/logout")
    def logout():
        if not valid_key(request.form.get("csrf_token"), session.get("csrf")):
            return render_dashboard("Security token expired. Refresh and try again.", 403)
        session.clear()
        return redirect(url_for("home"), code=303)

    @app.get("/health")
    def health():
        try:
            with closing(connect()) as db:
                db.execute("SELECT id FROM complaints LIMIT 1").fetchone()
            return jsonify(status="ok", version=app.config["VERSION"])
        except sqlite3.Error:
            return jsonify(status="error"), 503

    @app.get("/api/site")
    def get_site():
        return jsonify(site=site, version=app.config["VERSION"], departments=site["departments"])

    @app.get("/api/complaints")
    def get_complaints():
        with closing(connect()) as db:
            rows = db.execute("SELECT * FROM complaints ORDER BY id DESC").fetchall()
        return jsonify([public_complaint(row, site) for row in rows])

    @app.post("/api/complaints")
    def create_complaint():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error="Send a JSON object."), 400
        limits = {"title": 100, "location": 100, "description": 500}
        cleaned = {}
        for field, limit in limits.items():
            value = data.get(field)
            if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
                return jsonify(error=f"{field} must contain 1–{limit} characters."), 400
            cleaned[field] = value.strip()
        category, priority = data.get("category"), data.get("priority")
        if category not in site["categories"]:
            return jsonify(error="Choose a valid category."), 400
        if priority not in priority_names(site):
            return jsonify(error="Choose a valid priority."), 400
        with closing(connect()) as db, db:
            cursor = db.execute("""
                INSERT INTO complaints (title, category, priority, location, description, department)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (cleaned["title"], category, priority,
                  cleaned["location"], cleaned["description"],
                  (site["department_routes"].get(category) or site["fallback_department"]) if site["department_assignment"] else "Unassigned"))
            row = db.execute("SELECT * FROM complaints WHERE id = ?", (cursor.lastrowid,)).fetchone()
            updates = automation_updates(effective_record(row, site), site)
            write_updates(db, row["id"], updates)
            row = db.execute("SELECT * FROM complaints WHERE id = ?", (row["id"],)).fetchone()
        return jsonify(public_complaint(row, site)), 201

    @app.patch("/api/complaints/<int:complaint_id>")
    def update_status(complaint_id):
        data = request.get_json(silent=True)
        allowed = {"status": site["workflow"], "priority": priority_names(site), "category": site["categories"]}
        if site["department_assignment"]:
            allowed["department"] = site["departments"]
        if site["resolution_notes"]:
            allowed["resolution_notes"] = None
        allowed["custom_values"] = None
        allowed["review_flag"] = None
        if not isinstance(data, dict) or not data or not set(data).issubset(allowed):
            return jsonify(error="Invalid or disabled complaint update."), 400
        for field, value in data.items():
            if field == "resolution_notes":
                if not isinstance(value, str) or len(value) > 1000 or "\x00" in value:
                    return jsonify(error="Resolution notes must be at most 1000 characters."), 400
                data[field] = value.strip()
            elif field == "custom_values":
                if not isinstance(value, dict):
                    return jsonify(error="Custom values must be an object."), 400
            elif field == "review_flag":
                if type(value) is not bool:
                    return jsonify(error="Review flag must be true or false."), 400
            elif value not in allowed[field]:
                return jsonify(error=f"Choose a valid {field}."), 400
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT * FROM complaints WHERE id = ?", (complaint_id,)).fetchone()
            if previous is None:
                return jsonify(error="Complaint not found."), 404
            prior = effective_record(previous, site)
            manual_fields = set(data)
            if "status" in data and not valid_transition(site["workflow"], prior["status"], data["status"]):
                return jsonify(error="Move to the adjacent workflow stage; skipping stages is not allowed."), 400
            if (site["department_assignment"] and "category" in data and
                    data["category"] != prior["category"] and "department" not in data):
                data["department"] = (site["department_routes"].get(data["category"]) or site["fallback_department"])
            candidate = {**prior, **data}
            if "custom_values" in data:
                try:
                    values = merge_custom_values(prior, candidate, data["custom_values"], site)
                except ValueError as error:
                    return jsonify(error=str(error)), 400
                data["custom_values"] = json.dumps(values, ensure_ascii=False)
                candidate["custom_values"] = data["custom_values"]
            # Rules run on operational edits to open complaints, never on resolution itself.
            automated = automation_updates(candidate, site)
            # Explicit department/priority/review changes take precedence for this operation.
            automated = {k: v for k, v in automated.items() if k not in manual_fields}
            candidate.update(automated)
            if candidate["status"] == "Resolved" and prior["status"] != "Resolved":
                blockers = resolution_blockers(candidate, site)
                if blockers:
                    return jsonify(error="Cannot resolve: " + "; ".join(blockers)), 400
            write_updates(db, complaint_id, {**data, **automated})
            row = db.execute("SELECT * FROM complaints WHERE id = ?", (complaint_id,)).fetchone()
        return jsonify(public_complaint(row, site))

    @app.get("/api/complaints/export")
    def export_complaints():
        if not site["csv_export"]:
            return jsonify(error="CSV export is disabled."), 403
        fields = ("id", "title", "category", "location", "priority", "status",
                  "department", "description", "resolution_notes", "created_at", "is_demo")
        with closing(connect()) as db:
            rows = db.execute("SELECT * FROM complaints ORDER BY id DESC").fetchall()
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        configured = site["custom_fields"]
        writer.writerow([*fields, "deadline_at", "review_flag", *[csv_cell(f["label"]) for f in configured], "archived_custom_values"])
        for row in rows:
            record = public_complaint(row, site)
            values = record["custom_values"]
            active_ids = {f["id"] for f in configured}
            archived = {k: v for k, v in values.items() if k not in active_ids}
            writer.writerow([csv_cell(record[field]) for field in fields] + [
                record["deadline_at"], record["review_flag"],
                *[csv_cell(values.get(f["id"], "")) for f in configured],
                csv_cell(json.dumps(archived, ensure_ascii=False))])
        return Response(output.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="campusfix-complaints.csv"'})

    @app.post("/api/deploy/preview")
    def preview_release():
        data = request.get_json(silent=True)
        try:
            with closing(connect()) as db:
                proposed, impact = prepare_release(site, data, db.execute("SELECT * FROM complaints").fetchall())
            return jsonify(impact)
        except (ValueError, TypeError, KeyError) as error:
            return jsonify(error=str(error) if isinstance(error, ValueError) else "Invalid configuration."), 400

    @app.post("/api/automation/run")
    def run_automation():
        changed = 0
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute("SELECT * FROM complaints").fetchall():
                record = effective_record(row, site)
                updates = automation_updates(record, site)
                updates = {k: v for k, v in updates.items() if record[k] != v}
                if updates:
                    write_updates(db, row["id"], updates)
                    changed += 1
        return jsonify(updated=changed)

    @app.post("/api/deploy")
    def deploy():
        # Only this admin endpoint can request a source-code configuration commit.
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error="Send a JSON object."), 400
        key = read_secret("admin-key.txt")
        token = read_secret("github-token.txt")
        if not key or not token:
            return jsonify(error="Deployment secrets are not configured in the running container."), 503
        supplied = data.get("admin_key")
        if not valid_key(supplied, key):
            return jsonify(error="Incorrect administrator deployment key."), 401

        # Serialize changes within the one-worker runtime. GitHub's file SHA
        # additionally prevents overwrites if other writers update the file.
        if not DEPLOY_LOCK.acquire(blocking=False):
            return jsonify(error="A deployment request is already being processed."), 409
        try:
            with closing(connect()) as db:
                proposed, impact = prepare_release(site, data, db.execute("SELECT * FROM complaints").fetchall())
            if impact["invalid_custom_values"]:
                return jsonify(error="Correct incompatible stored custom values before deploying."), 400
            # Require a valid preview of the exact proposed configuration.
            if data.get("preview_hash") != impact["hash"]:
                return jsonify(error="Preview the current configuration changes before deployment."), 409
            remote = github_request("GET", token)
            if not isinstance(remote, dict) or remote.get("encoding") != "base64":
                return jsonify(error="Unexpected GitHub file encoding."), 502
            html = base64.b64decode(remote["content"]).decode("utf-8")
            remote_site = read_site_config(html)
            if remote_site != site:
                return jsonify(error="A different configuration is already committed. "
                                     "Wait for Jenkins to deploy it, then refresh this page."), 409
            if proposed == site:
                return jsonify(status="unchanged", message="No changes to deploy."), 200

            new_html = replace_site_config(html, proposed)
            result = github_request("PUT", token, {
                "message": "CampusFix: update dashboard features from administrator panel",
                "content": base64.b64encode(new_html.encode("utf-8")).decode("ascii"),
                "sha": remote["sha"],
                "branch": "main",
            })
            commit = result["commit"]["sha"]
            if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-fA-F]{40}", commit):
                raise ValueError("Unexpected GitHub commit response.")
            return jsonify(
                status="committed",
                commit=commit,
                message="Configuration committed to GitHub. Jenkins will detect it during SCM polling.",
            ), 202
        except HTTPError as error:
            if error.code == 401:
                message = "GitHub rejected the token (HTTP 401). Check the saved GitHub token."
            elif error.code == 403:
                message = "GitHub denied access (HTTP 403). Check repository Contents write permission."
            elif error.code == 409:
                message = "GitHub file changed during the request. Refresh and retry when deployed."
            else:
                message = f"GitHub rejected the request (HTTP {error.code})."
            return jsonify(error=message), 409 if error.code == 409 else 502
        except (URLError, TimeoutError):
            return jsonify(error="Cannot reach GitHub. Check the network and repository history before retrying."), 502
        except (ValueError, KeyError, TypeError, UnicodeError, binascii.Error) as error:
            # Return validation errors only; no credential or remote response is logged.
            if isinstance(error, (KeyError, TypeError, UnicodeError, binascii.Error)):
                return jsonify(error="Invalid repository configuration or response."), 502
            # Do not return raw decoder errors or remote content.
            if isinstance(error, json.JSONDecodeError):
                return jsonify(error="Invalid repository configuration or response."), 502
            return jsonify(error=str(error)), 400
        finally:
            DEPLOY_LOCK.release()

    @app.errorhandler(413)
    def too_large(_error):
        return jsonify(error="Request is too large."), 413

    @app.after_request
    def response_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        if request.path == "/" or request.path.startswith("/api/") or request.path == "/health":
            response.headers["Cache-Control"] = "no-store"
        return response

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5000, debug=False)
