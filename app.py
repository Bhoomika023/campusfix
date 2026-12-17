import base64
import binascii
import copy
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import unicodedata
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler

from flask import Flask, jsonify, redirect, render_template, request, session, url_for

BASE_CATEGORIES = ("Wi-Fi", "Classroom", "Laboratory", "Electricity", "Sanitation", "Other")
CATEGORIES = BASE_CATEGORIES  # Compatibility for existing imports.
PRIORITIES = ("Low", "Medium", "High")
STATUSES = ("Pending", "In progress", "Resolved")
GITHUB_URL = "https://api.github.com/repos/Bhoomika023/campusfix/contents/templates/index.html"
SECRET_DIR = Path("/run/campusfix-secrets")
CONFIG_MARKER = re.compile(r"(?m)^<!-- CAMPUSFIX_CONFIG: ([A-Za-z0-9+/=]+) -->\r?$")
DEPLOY_LOCK = threading.Lock()

DEFAULT_SITE = {
    "name": "CampusFix",
    "theme": "blue",
    "announcement": "Report campus issues and follow their progress in one place.",
    "categories": list(BASE_CATEGORIES),
    "highlight_high_priority": False,
    "show_analytics": False,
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
    if not isinstance(data, dict) or set(data) not in (LEGACY_FIELDS, SITE_FIELDS):
        raise ValueError("Invalid site configuration fields.")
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
    for field in ("highlight_high_priority", "show_analytics"):
        if type(data[field]) is not bool:
            raise ValueError(f"{field} must be true or false.")
        result[field] = data[field]
    return result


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


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.update(
        DATABASE=os.environ.get("DATABASE_PATH", str(Path("data") / "campusfix.db")),
        VERSION=os.environ.get("APP_VERSION", "local-dev"),
        MAX_CONTENT_LENGTH=16 * 1024,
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
    site = read_site_config(template_path.read_text(encoding="utf-8"))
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
            categories=site["categories"], priorities=PRIORITIES,
            statuses=STATUSES, site=site, authenticated=authenticated(),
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
        return jsonify(site=site, version=app.config["VERSION"])

    @app.get("/api/complaints")
    def get_complaints():
        with closing(connect()) as db:
            rows = db.execute("SELECT * FROM complaints ORDER BY id DESC").fetchall()
        return jsonify([dict(row) for row in rows])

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
        if priority not in PRIORITIES:
            return jsonify(error="Choose a valid priority."), 400
        with closing(connect()) as db, db:
            cursor = db.execute("""
                INSERT INTO complaints (title, category, priority, location, description)
                VALUES (?, ?, ?, ?, ?)
            """, (cleaned["title"], category, priority,
                  cleaned["location"], cleaned["description"]))
            row = db.execute("SELECT * FROM complaints WHERE id = ?", (cursor.lastrowid,)).fetchone()
        return jsonify(dict(row)), 201

    @app.patch("/api/complaints/<int:complaint_id>")
    def update_status(complaint_id):
        data = request.get_json(silent=True)

        allowed = {
            "status": STATUSES,
            "priority": PRIORITIES,
            "category": site["categories"],
        }

        if (
            not isinstance(data, dict)
            or not data
            or not set(data).issubset(allowed)
        ):
            return jsonify(error="Invalid update."), 400

        for field, value in data.items():
            if value not in allowed[field]:
                return jsonify(
                    error=f"Choose a valid {field}."
                ), 400

        assignments = ", ".join(
            f"{field} = ?" for field in data
        )

        values = list(data.values()) + [complaint_id]

        with closing(connect()) as db, db:
            cursor = db.execute(
                f"UPDATE complaints SET {assignments} WHERE id = ?",
                values
            )

            if cursor.rowcount == 0:
                return jsonify(
                    error="Complaint not found."
                ), 404

            row = db.execute(
                "SELECT * FROM complaints WHERE id = ?",
                (complaint_id,)
            ).fetchone()

        return jsonify(dict(row))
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
            required = {"admin_key", "name", "theme", "announcement",
                        "new_category", "highlight_high_priority", "show_analytics"}
            if set(data) != required:
                return jsonify(error="Invalid deployment request fields."), 400

            categories = list(site["categories"])
            new_category = data["new_category"]
            if not isinstance(new_category, str):
                raise ValueError("Invalid new category.")
            if new_category.strip():
                new_category = clean_text(new_category, "New category", 40)
                if new_category.casefold() in {item.casefold() for item in categories}:
                    raise ValueError("This category already exists.")
                categories.append(new_category)

            proposed = validate_site({
                "name": data["name"],
                "theme": data["theme"],
                "announcement": data["announcement"],
                "categories": categories,
                "highlight_high_priority": data["highlight_high_priority"],
                "show_analytics": data["show_analytics"],
            })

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
