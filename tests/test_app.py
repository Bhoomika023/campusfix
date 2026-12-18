import base64
import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import (
    BASE_CATEGORIES, DEFAULT_SITE, FEATURES, DEPARTMENTS, create_app, read_site_config,
    replace_site_config, validate_site, complaint_deadline, valid_transition, prepare_release, automation_updates,
)

ADMIN_KEY = "unit-test-admin-key-12345"
FAKE_TOKEN = "unit-test-token-not-a-real-credential"
FAKE_COMMIT = "a" * 40


class CampusFixTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.secrets_patch = patch("app.read_secret", side_effect=lambda filename: {
            "admin-key.txt": ADMIN_KEY,
            "github-token.txt": FAKE_TOKEN,
        }.get(filename, ""))
        self.secrets_patch.start()
        self.addCleanup(self.secrets_patch.stop)
        with patch("app.read_site_config", return_value=copy.deepcopy(DEFAULT_SITE)):
            self.app = create_app({
                "TESTING": True,
                "DATABASE": str(Path(self.temp.name) / "test.db"),
                "VERSION": "test",
            })
        self.client = self.app.test_client()
        self.login(self.client)
        self.valid = {
            "title": "Broken projector",
            "location": "Room 302",
            "description": "Projector does not start",
            "category": "Classroom",
            "priority": "High",
        }

    def login(self, client):
        self.assertEqual(client.get("/").status_code, 200)
        with client.session_transaction() as session:
            csrf = session["csrf"]
        response = client.post("/login", data={
            "admin_key": ADMIN_KEY,
            "csrf_token": csrf,
        })
        self.assertEqual(response.status_code, 303)

    def headers(self, client=None):
        client = client or self.client
        with client.session_transaction() as session:
            return {"X-CSRF-Token": session["csrf"]}

    def raw_post(self, url, data):
        return self.client.post(url, json=data, headers=self.headers())

    def post(self, url, data):
        if url == "/api/deploy" and data.get("admin_key") == ADMIN_KEY:
            preview = self.raw_post("/api/deploy/preview", data)
            if preview.status_code == 200:
                data = {**data, "preview_hash": preview.json["hash"]}
        return self.raw_post(url, data)

    def patch_status(self, complaint_id, status):
        return self.client.patch(
            f"/api/complaints/{complaint_id}",
            json={"status": status}, headers=self.headers(),
        )

    def site(self):
        return self.client.get("/api/site").json["site"]

    def deploy_payload(self):
        current = self.site()
        return {
            "admin_key": ADMIN_KEY,
            "name": current["name"],
            "theme": current["theme"],
            "announcement": current["announcement"],
            "new_category": "",
            **{field: current[field] for field in FEATURES},
            "overdue_hours": current["overdue_hours"],
            **{field: copy.deepcopy(current[field]) for field in
               ("workflow", "priority_levels", "departments", "department_routes", "fallback_department",
                "custom_fields", "automation_rules", "resolution_policies")},
        }

    def remote_file(self, site=None):
        html = (Path(self.app.root_path) / "templates" / "index.html").read_text(encoding="utf-8")
        html = replace_site_config(html, self.site() if site is None else site)
        return {
            "encoding": "base64",
            "content": base64.b64encode(html.encode("utf-8")).decode("ascii"),
            "sha": "b" * 40,
        }

    def test_home(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"CampusFix", response.data)
        self.assertIn(b"Deploy dashboard improvements", response.data)

    def test_health_public_for_jenkins(self):
        response = self.app.test_client().get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"status": "ok", "version": "test"})

    def test_login_page_without_session(self):
        response = self.app.test_client().get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"CampusFix Admin", response.data)
        self.assertNotIn(b"deployment-form", response.data)

    def test_unauthenticated_api_is_blocked(self):
        client = self.app.test_client()
        self.assertEqual(client.get("/api/complaints").status_code, 401)
        self.assertEqual(client.get("/api/site").status_code, 401)
        self.assertEqual(client.post("/api/complaints", json=self.valid).status_code, 401)
        self.assertEqual(client.post("/api/deploy", json={}).status_code, 401)

    def test_wrong_login_key(self):
        client = self.app.test_client()
        client.get("/")
        with client.session_transaction() as session:
            csrf = session["csrf"]
        response = client.post("/login", data={"admin_key": "incorrect", "csrf_token": csrf})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(client.get("/api/complaints").status_code, 401)

    def test_mutations_require_csrf(self):
        self.assertEqual(self.client.post("/api/complaints", json=self.valid).status_code, 403)
        self.assertEqual(self.client.post("/api/deploy", json={}).status_code, 403)

    def test_logout(self):
        with self.client.session_transaction() as session:
            csrf = session["csrf"]
        response = self.client.post("/logout", data={"csrf_token": csrf})
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self.client.get("/api/complaints").status_code, 401)

    def test_create_and_list(self):
        response = self.post("/api/complaints", self.valid)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["status"], "Pending")
        self.assertEqual(len(self.client.get("/api/complaints").json), 1)

    def test_invalid_category(self):
        response = self.post("/api/complaints", {**self.valid, "category": "x" * 41})
        self.assertEqual(response.status_code, 400)

    def test_empty_title(self):
        response = self.post("/api/complaints", {**self.valid, "title": " "})
        self.assertEqual(response.status_code, 400)

    def test_admin_dashboard_has_no_registration_form(self):
        response = self.client.get("/")
        self.assertNotIn(b'id="complaint-form"', response.data)
        self.assertIn(b"Deployment centre", response.data)

    def test_update_priority_category_department_and_notes(self):
        config = copy.deepcopy(DEFAULT_SITE)
        config["categories"].append("Water Supply")
        with patch("app.read_site_config", return_value=config):
            app = create_app({"TESTING": True, "DATABASE": self.app.config["DATABASE"]})
        client = app.test_client()
        self.login(client)
        row = client.post("/api/complaints", json=self.valid, headers=self.headers(client)).json
        response = client.patch(f"/api/complaints/{row['id']}", json={
            "priority": "Low", "category": "Water Supply", "department": "Water Maintenance",
            "resolution_notes": "Inspection booked.", "status": "In progress",
        }, headers=self.headers(client))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["priority"], "Low")
        self.assertEqual(response.json["category"], "Water Supply")
        self.assertEqual(response.json["department"], "Water Maintenance")
        self.assertEqual(response.json["resolution_notes"], "Inspection booked.")
        self.assertEqual(response.json["status"], "In progress")
        invalid = client.patch(f"/api/complaints/{row['id']}", json={"department": "Invalid"},
                               headers=self.headers(client))
        self.assertEqual(invalid.status_code, 400)

    def test_demo_seed_once_and_preserves_existing_records(self):
        self.post("/api/complaints", self.valid)
        settings = {"TESTING": True, "DATABASE": self.app.config["DATABASE"], "SEED_DEMO_DATA": True}
        for _ in range(2):
            app = create_app(settings)
            client = app.test_client()
            self.login(client)
            rows = client.get("/api/complaints").json
            self.assertEqual(len(rows), 31)
            self.assertEqual(sum(r["is_demo"] for r in rows), 30)
            self.assertIn("Broken projector", {r["title"] for r in rows})

    def test_migrate_legacy_database(self):
        legacy = str(Path(self.temp.name) / "legacy.db")
        with sqlite3.connect(legacy) as db:
            db.execute("""CREATE TABLE complaints (
                id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
                category TEXT NOT NULL, priority TEXT NOT NULL, location TEXT NOT NULL,
                description TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Pending',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
            db.execute("INSERT INTO complaints(title,category,priority,location,description) VALUES (?,?,?,?,?)",
                       ("Existing issue", "Other", "Low", "Block A", "Existing record"))
        app = create_app({"TESTING": True, "DATABASE": legacy, "SEED_DEMO_DATA": True})
        client = app.test_client()
        self.login(client)
        rows = client.get("/api/complaints").json
        existing = next(r for r in rows if r["title"] == "Existing issue")
        self.assertEqual(len(rows), 31)
        self.assertEqual(existing["is_demo"], 0)
        self.assertEqual(existing["department"], "Unassigned")

    def test_csv_export_authentication_and_formula_sanitizing(self):
        config = copy.deepcopy(DEFAULT_SITE)
        with patch("app.read_site_config", return_value=config):
            app = create_app({"TESTING": True, "DATABASE": self.app.config["DATABASE"]})
        self.assertEqual(app.test_client().get("/api/complaints/export").status_code, 401)
        client = app.test_client()
        self.login(client)
        client.post("/api/complaints", json={**self.valid, "title": "=1+1"}, headers=self.headers(client))
        response = client.get("/api/complaints/export")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"resolution_notes", response.data)
        self.assertIn(b"'=1+1", response.data)

    def test_disabled_features_cannot_be_modified(self):
        config = copy.deepcopy(DEFAULT_SITE)
        config.update(department_assignment=False, resolution_notes=False, csv_export=False)
        with patch("app.read_site_config", return_value=config):
            app = create_app({"TESTING": True, "DATABASE": self.app.config["DATABASE"]})
        client = app.test_client()
        self.login(client)
        row = client.post("/api/complaints", json=self.valid, headers=self.headers(client)).json
        for data in ({"department": "IT Support"}, {"resolution_notes": "Note"}):
            response = client.patch(f"/api/complaints/{row['id']}", json=data, headers=self.headers(client))
            self.assertEqual(response.status_code, 400)
        self.assertEqual(client.get("/api/complaints/export").status_code, 403)

    def test_sla_validation(self):
        config = copy.deepcopy(DEFAULT_SITE)
        for value in (0, 721, True, "72"):
            with self.assertRaises(ValueError):
                validate_site({**config, "overdue_hours": value})

    def test_update_status(self):
        complaint_id = self.post("/api/complaints", self.valid).json["id"]
        for stage in self.site()["workflow"][1:]:
            response = self.patch_status(complaint_id, stage)
            self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["status"], "Resolved")

    def test_invalid_status(self):
        complaint_id = self.post("/api/complaints", self.valid).json["id"]
        self.assertEqual(self.patch_status(complaint_id, "Invalid").status_code, 400)

    def test_missing_complaint(self):
        self.assertEqual(self.patch_status(999, "Resolved").status_code, 404)

    def test_data_persists_after_new_release(self):
        self.post("/api/complaints", self.valid)
        new_app = create_app({"TESTING": True, "DATABASE": self.app.config["DATABASE"]})
        new_client = new_app.test_client()
        self.login(new_client)
        self.assertEqual(len(new_client.get("/api/complaints").json), 1)

    def test_legacy_marker_migrates(self):
        old = {key: DEFAULT_SITE[key] for key in ("name", "theme", "announcement")}
        marker = base64.b64encode(json.dumps(old).encode()).decode()
        site = read_site_config(f"<!-- CAMPUSFIX_CONFIG: {marker} -->")
        self.assertEqual(site["categories"], list(BASE_CATEGORIES))
        self.assertFalse(site["show_analytics"])

    def test_marker_roundtrip(self):
        site = copy.deepcopy(DEFAULT_SITE)
        site["categories"].append("Water Supply")
        site["show_analytics"] = True
        html = replace_site_config("<!-- CAMPUSFIX_CONFIG: DEFAULT -->\n<html></html>", site)
        self.assertEqual(read_site_config(html), validate_site(site))
        self.assertIn("<html></html>", html)

    def test_duplicate_category_is_rejected(self):
        site = copy.deepcopy(DEFAULT_SITE)
        site["categories"].append("wi-fi")
        with self.assertRaises(ValueError):
            validate_site(site)

    def test_new_category_works_in_a_deployed_configuration(self):
        config = copy.deepcopy(DEFAULT_SITE)
        config["categories"].append("Water Supply")
        config["show_analytics"] = True
        config["highlight_high_priority"] = True
        with patch("app.read_site_config", return_value=config):
            new_app = create_app({
                "TESTING": True,
                "DATABASE": self.app.config["DATABASE"],
                "VERSION": "new-release",
            })
        new_client = new_app.test_client()
        self.login(new_client)
        html = new_client.get("/").data
        self.assertIn(b"Water Supply", html)
        self.assertIn(b"Category analytics", html)
        self.assertIn(b"highlight-high", html)
        result = new_client.post(
            "/api/complaints", json={**self.valid, "category": "Water Supply"},
            headers=self.headers(new_client),
        )
        self.assertEqual(result.status_code, 201)

    @patch("app.github_request")
    def test_normal_complaints_never_trigger_pipeline(self, github):
        response = self.post("/api/complaints", self.valid)
        self.assertEqual(response.status_code, 201)
        self.patch_status(response.json["id"], "Resolved")
        github.assert_not_called()

    @patch("app.github_request")
    def test_deploy_requires_key_confirmation(self, github):
        payload = self.deploy_payload()
        payload["admin_key"] = "wrong"
        self.assertEqual(self.post("/api/deploy", payload).status_code, 401)
        github.assert_not_called()

    @patch("app.github_request")
    def test_deploy_commits_new_configuration_only(self, github):
        current = self.site()
        payload = self.deploy_payload()
        payload["show_analytics"] = not current["show_analytics"]
        payload["department_performance"] = not current["department_performance"]
        payload["overdue_hours"] = 48 if current["overdue_hours"] != 48 else 72
        payload["highlight_high_priority"] = not current["highlight_high_priority"]
        # The test also works after multiple administrator-triggered releases.
        new_category = next(
            "Test category " + str(i) for i in range(100)
            if "test category " + str(i) not in {c.casefold() for c in current["categories"]}
        )
        if len(current["categories"]) < 24:
            payload["new_category"] = new_category
            payload["department_routes"][new_category] = "Unassigned"
        remote = self.remote_file()
        github.side_effect = [remote, {"commit": {"sha": FAKE_COMMIT}}]
        response = self.post("/api/deploy", payload)
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json["commit"], FAKE_COMMIT)
        method, token, body = github.call_args.args
        self.assertEqual(method, "PUT")
        self.assertEqual(body["branch"], "main")
        self.assertEqual(body["sha"], remote["sha"])
        updated_html = base64.b64decode(body["content"]).decode()
        deployed = read_site_config(updated_html)
        self.assertEqual(deployed["show_analytics"], payload["show_analytics"])
        self.assertEqual(deployed["department_performance"], payload["department_performance"])
        self.assertEqual(deployed["overdue_hours"], payload["overdue_hours"])
        self.assertEqual(deployed["highlight_high_priority"], payload["highlight_high_priority"])
        if payload["new_category"]:
            self.assertIn(new_category, deployed["categories"])
        self.assertNotIn(ADMIN_KEY, updated_html)
        self.assertNotIn(FAKE_TOKEN, updated_html)
        # The live container keeps its previous version until Jenkins deploys.
        self.assertEqual(self.site(), current)

    @patch("app.github_request")
    def test_unchanged_configuration_does_not_commit(self, github):
        github.return_value = self.remote_file()
        response = self.post("/api/deploy", self.deploy_payload())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["status"], "unchanged")
        self.assertEqual(github.call_count, 1)

    def advanced_config(self):
        config = copy.deepcopy(DEFAULT_SITE)
        config["workflow"] = ["Pending", "Under review", "In progress", "Verification", "Resolved"]
        config["priority_levels"] = [
            {"name": "Low", "hours": 96}, {"name": "Medium", "hours": 48},
            {"name": "High", "hours": 24}, {"name": "Critical", "hours": 4},
        ]
        config["departments"].append("Network Operations")
        config["department_routes"]["Wi-Fi"] = "Network Operations"
        return validate_site(config)

    def advanced_client(self):
        with patch("app.read_site_config", return_value=self.advanced_config()):
            app = create_app({"TESTING": True, "DATABASE": self.app.config["DATABASE"]})
        client = app.test_client()
        self.login(client)
        return client

    def test_custom_workflow_enforces_adjacent_stages(self):
        client = self.advanced_client()
        row = client.post("/api/complaints", json=self.valid, headers=self.headers(client)).json
        url = f"/api/complaints/{row['id']}"
        def change(stage):
            return client.patch(url, json={"status": stage}, headers=self.headers(client))
        self.assertEqual(change("Resolved").status_code, 400)
        self.assertEqual(change("Under review").status_code, 200)
        self.assertEqual(change("Pending").status_code, 200)
        for stage in ("Under review", "In progress", "Verification", "Resolved"):
            self.assertEqual(change(stage).status_code, 200)

    def test_priority_deadline_and_routing(self):
        from datetime import datetime, timedelta
        client = self.advanced_client()
        row = client.post("/api/complaints", json={**self.valid, "priority": "Critical",
                          "category": "Wi-Fi"}, headers=self.headers(client)).json
        self.assertEqual(row["department"], "Network Operations")
        def delta(record):
            return (datetime.fromisoformat(record["deadline_at"]).replace(tzinfo=None)
                    - datetime.fromisoformat(record["created_at"]))
        self.assertEqual(delta(row), timedelta(hours=4))
        result = client.patch(f"/api/complaints/{row['id']}", json={"priority": "Low", "category": "Classroom"},
                              headers=self.headers(client))
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json["department"], "Infrastructure")
        self.assertEqual(delta(result.json), timedelta(hours=96))
        override = client.patch(f"/api/complaints/{row['id']}", json={"department": "Campus Administration"},
                                headers=self.headers(client))
        self.assertEqual(override.json["department"], "Campus Administration")

    def test_legacy_deadline_preserved(self):
        legacy = {key: DEFAULT_SITE[key] for key in ("name", "theme", "announcement")}
        legacy["overdue_hours"] = 48
        config = validate_site(legacy)
        self.assertEqual([tier["hours"] for tier in config["priority_levels"]], [48, 48, 48])

    def test_invalid_rules_rejected(self):
        config = self.advanced_config()
        for change in (
            {"workflow": ["Resolved", "In progress", "Pending"]},
            {"priority_levels": [{"name": "Low", "hours": 1}, {"name": "Medium", "hours": 48}, {"name": "High", "hours": 4}]},
            {"department_routes": {"Wi-Fi": "Unknown department"}},
        ):
            with self.assertRaises(ValueError):
                validate_site({**config, **change})

    @patch("app.github_request")
    def test_deploy_advanced_rules(self, github):
        payload = self.deploy_payload()
        if len(payload["workflow"]) < 12:
            name = next(f"Test stage {i}" for i in range(100) if f"test stage {i}" not in {x.casefold() for x in payload["workflow"]})
            payload["workflow"].insert(-1, name)
        if len(payload["priority_levels"]) < 10:
            name = next(f"Test priority {i}" for i in range(100) if f"test priority {i}" not in {x["name"].casefold() for x in payload["priority_levels"]})
            payload["priority_levels"].append({"name": name, "hours": 1})
        if len(payload["departments"]) < 24:
            name = next(f"Test department {i}" for i in range(100) if f"test department {i}" not in {x.casefold() for x in payload["departments"]})
            payload["departments"].append(name)
        payload["department_routes"]["Wi-Fi"] = next(x for x in payload["departments"] if x != payload["department_routes"]["Wi-Fi"])
        github.side_effect = [self.remote_file(), {"commit": {"sha": FAKE_COMMIT}}]
        response = self.post("/api/deploy", payload)
        self.assertEqual(response.status_code, 202)
        deployed = read_site_config(base64.b64decode(github.call_args.args[2]["content"]).decode())
        for field in ("workflow", "priority_levels", "departments", "department_routes"):
            self.assertEqual(deployed[field], payload[field])

    @patch("app.github_request")
    def test_pending_configuration_does_not_get_overwritten(self, github):
        remote = self.site()
        remote["show_analytics"] = not remote["show_analytics"]
        github.return_value = self.remote_file(remote)
        response = self.post("/api/deploy", self.deploy_payload())
        self.assertEqual(response.status_code, 409)
        self.assertEqual(github.call_count, 1)


    def test_preview_requires_auth_and_csrf(self):
        self.assertEqual(self.app.test_client().post("/api/deploy/preview", json={}).status_code, 401)
        self.assertEqual(self.client.post("/api/deploy/preview", json={}).status_code, 403)

    @patch("app.github_request")
    def test_preview_migration_and_release_non_destructive(self, github):
        row = self.post("/api/complaints", self.valid).json
        payload = self.deploy_payload()
        payload["workflow"] = ["Pending", "Inspection", "Resolved"]
        payload["priority_levels"] = [{"name": "Low", "hours": 96}, {"name": "Urgent", "hours": 12}]
        payload["departments"].remove("Infrastructure")
        payload["department_routes"]["Classroom"] = "Campus Administration"
        payload["replacements"] = {"status": {"In progress": "Inspection"},
                                   "priority": {"Medium": "Low", "High": "Urgent"},
                                   "department": {"Infrastructure": "Campus Administration"}}
        preview = self.post("/api/deploy/preview", payload)
        self.assertEqual(preview.status_code, 200, preview.json)
        self.assertEqual(preview.json["affected_complaints"], 1)
        self.assertEqual(preview.json["deadline_changes"], 1)
        self.assertEqual(self.client.get("/api/complaints").json[0]["priority"], "High")
        github.assert_not_called()
        github.side_effect = [self.remote_file(), {"commit": {"sha": FAKE_COMMIT}}]
        response = self.post("/api/deploy", payload)
        self.assertEqual(response.status_code, 202, response.json)
        config = read_site_config(base64.b64decode(github.call_args.args[2]["content"]).decode())
        self.assertEqual(config["aliases"]["priority"]["High"], "Urgent")
        with patch("app.read_site_config", return_value=config):
            app = create_app({"TESTING": True, "DATABASE": self.app.config["DATABASE"]})
        client = app.test_client()
        self.login(client)
        migrated = client.get("/api/complaints").json[0]
        self.assertEqual(migrated["id"], row["id"])
        self.assertEqual(migrated["priority"], "Urgent")
        self.assertEqual(migrated["department"], "Campus Administration")
        with sqlite3.connect(self.app.config["DATABASE"]) as db:
            self.assertEqual(db.execute("SELECT priority, department FROM complaints").fetchone(), ("High", "Infrastructure"))

    def test_missing_replacement_and_protected_stages(self):
        payload = self.deploy_payload()
        payload["workflow"] = ["Pending", "Resolved"]
        self.assertEqual(self.post("/api/deploy/preview", payload).status_code, 400)
        payload["replacements"] = {"status": {"In progress": "Resolved"}}
        self.assertEqual(self.post("/api/deploy/preview", payload).status_code, 400)
        payload["replacements"] = {"status": {"In progress": "Pending"}}
        self.assertEqual(self.post("/api/deploy/preview", payload).status_code, 200)
        payload["workflow"] = ["Resolved"]
        self.assertEqual(self.post("/api/deploy/preview", payload).status_code, 400)

    @patch("app.github_request")
    def test_unpreviewed_and_stale_config_cannot_deploy(self, github):
        payload = self.deploy_payload()
        raw = self.raw_post("/api/deploy", payload)
        self.assertEqual(raw.status_code, 409)
        payload["preview_hash"] = self.post("/api/deploy/preview", payload).json["hash"]
        payload["announcement"] = "Changed after preview"
        self.assertEqual(self.raw_post("/api/deploy", payload).status_code, 409)
        github.assert_not_called()

    def enterprise_site(self):
        config = copy.deepcopy(DEFAULT_SITE)
        config["priority_levels"] = [{"name": "Low", "hours": 96}, {"name": "Medium", "hours": 48},
                                     {"name": "High", "hours": 24}, {"name": "Critical", "hours": 4}]
        config["automation_rules"] = [{"name": "Electrical priority", "field": "category", "operator": "equals",
                                       "value": "Electricity", "action": "priority", "target": "Critical", "enabled": True}]
        config["custom_fields"] = [
            {"id": "f_0000000000000001", "label": "Safety checked", "type": "checkbox",
             "category": "Electricity", "options": [], "required": False},
            {"id": "f_0000000000000002", "label": "Repair cost", "type": "number",
             "category": "", "options": [], "required": True},
        ]
        config["resolution_policies"] = [
            {"name": "Safety inspection required", "scope": "category", "value": "Electricity",
             "requirement": "field_checked", "field_id": "f_0000000000000001"},
            {"name": "Notes required", "scope": "all", "value": "", "requirement": "notes", "field_id": ""}
        ]
        return validate_site(config)

    def client_for(self, config):
        with patch("app.read_site_config", return_value=config):
            app = create_app({"TESTING": True, "DATABASE": self.app.config["DATABASE"]})
        client = app.test_client()
        self.login(client)
        return client

    def test_automation_and_resolution_policy(self):
        client = self.client_for(self.enterprise_site())
        headers = self.headers(client)
        row = client.post("/api/complaints", json={**self.valid, "category": "Electricity"}, headers=headers).json
        self.assertEqual(row["priority"], "Critical")
        url = f"/api/complaints/{row['id']}"
        self.assertEqual(client.patch(url, json={"status": "Resolved"}, headers=headers).status_code, 400)
        self.assertEqual(client.patch(url, json={"custom_values": {"f_0000000000000002": "not a number"}}, headers=headers).status_code, 400)
        self.assertEqual(client.patch(url, json={"custom_values": {"f_0000000000000002": 200, "f_0000000000000001": False}, "resolution_notes": "Fixed"}, headers=headers).status_code, 200)
        self.assertEqual(client.patch(url, json={"status": "Resolved"}, headers=headers).status_code, 400)
        self.assertEqual(client.patch(url, json={"custom_values": {"f_0000000000000001": True}}, headers=headers).status_code, 200)
        self.assertEqual(client.patch(url, json={"status": "Resolved"}, headers=headers).status_code, 200)
        self.assertIn(b"Repair cost", client.get("/api/complaints/export").data)

    def test_bulk_automation_first_match(self):
        row = self.post("/api/complaints", {**self.valid, "category": "Electricity"}).json
        config = self.enterprise_site()
        config["automation_rules"].append({**config["automation_rules"][0], "name": "Later rule", "target": "Low"})
        client = self.client_for(config)
        result = client.post("/api/automation/run", json={}, headers=self.headers(client))
        self.assertEqual(result.json["updated"], 1)
        self.assertEqual(client.get("/api/complaints").json[0]["priority"], "Critical")
        self.assertEqual(client.post("/api/automation/run", json={}, headers=self.headers(client)).json["updated"], 0)

    def test_custom_field_archive_and_retained_values(self):
        config = self.enterprise_site()
        client = self.client_for(config)
        row = client.post("/api/complaints", json=self.valid, headers=self.headers(client)).json
        url = f"/api/complaints/{row['id']}"
        self.assertEqual(client.patch(url, json={"custom_values": {"f_0000000000000002": 300}}, headers=self.headers(client)).status_code, 200)
        retired = config["custom_fields"].pop()
        config["archived_fields"].append(retired)
        client = self.client_for(config)
        item = client.get("/api/complaints").json[0]
        self.assertEqual(item["custom_values"][retired["id"]], 300)
        self.assertEqual(client.patch(url, json={"custom_values": {retired["id"]: 500}}, headers=self.headers(client)).status_code, 400)
        self.assertIn(b"archived_custom_values", client.get("/api/complaints/export").data)

    def test_incompatible_field_change_preview(self):
        config = self.enterprise_site()
        client = self.client_for(config)
        row = client.post("/api/complaints", json=self.valid, headers=self.headers(client)).json
        client.patch(f"/api/complaints/{row['id']}", json={"custom_values": {"f_0000000000000002": 300}}, headers=self.headers(client))
        payload = self.deploy_payload()
        for name in ("workflow","priority_levels","departments","department_routes","fallback_department","custom_fields","automation_rules","resolution_policies"):
            payload[name] = copy.deepcopy(config[name])
        payload["custom_fields"][1]["type"] = "date"
        preview = client.post("/api/deploy/preview", json=payload, headers=self.headers(client))
        self.assertEqual(preview.status_code, 200, preview.json)
        self.assertEqual(preview.json["invalid_custom_values"], 1)

    def test_rule_and_policy_dangling_references_rejected(self):
        config = self.enterprise_site()
        config["automation_rules"][0]["target"] = "Nonexistent"
        with self.assertRaises(ValueError):
            validate_site(config)
        config = self.enterprise_site()
        config["custom_fields"].pop(0)
        with self.assertRaises(ValueError):
            validate_site(config)

    def test_cumulative_aliases(self):
        current = validate_site(copy.deepcopy(DEFAULT_SITE))
        payload = self.deploy_payload()
        payload["priority_levels"][-1]["name"] = "Urgent"
        payload["replacements"] = {"priority": {"High": "Urgent"}}
        first, _ = prepare_release(current, payload, [])
        payload["priority_levels"][-1]["name"] = "Critical"
        payload["replacements"] = {"priority": {"Urgent": "Critical"}}
        second, _ = prepare_release(first, payload, [])
        self.assertEqual(second["aliases"]["priority"], {"High": "Critical", "Urgent": "Critical"})

    def test_overdue_rule_does_not_reduce_priority(self):
        config = self.enterprise_site()
        config["automation_rules"] = [{"name": "Escalate overdue", "field": "overdue_hours",
            "operator": "at_least", "value": 1, "action": "priority", "target": "High", "enabled": True}]
        from datetime import datetime, timezone
        today = datetime(2026, 12, 17, tzinfo=timezone.utc)
        row = {"status": "Pending", "priority": "Critical", "created_at": "2026-12-01 00:00:00"}
        self.assertEqual(automation_updates(row, config, today), {})
        row["priority"] = "Low"
        self.assertEqual(automation_updates(row, config, today), {"priority": "High"})

    def test_fallback_route(self):
        config = copy.deepcopy(DEFAULT_SITE)
        config["department_routes"]["Classroom"] = None
        config["fallback_department"] = "Campus Administration"
        client = self.client_for(config)
        row = client.post("/api/complaints", json=self.valid, headers=self.headers(client)).json
        self.assertEqual(row["department"], "Campus Administration")


if __name__ == "__main__":
    unittest.main()
