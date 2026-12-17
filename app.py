
import os
import sqlite3
import base64
import json
import re
import secrets
import threading

from pathlib import Path
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError

from flask import Flask, jsonify, render_template, request


CATEGORIES = (
    "Wi-Fi",
    "Classroom",
    "Laboratory",
    "Electricity",
    "Sanitation",
    "Other"
)

PRIORITIES = ("Low", "Medium", "High")

STATUSES = ("Pending", "In progress", "Resolved")


# GitHub configuration

GITHUB_URL = (
    "https://api.github.com/repos/"
    "Bhoomika023/campusfix/contents/templates/index.html"
)

SECRET_DIR = Path("/run/campusfix-secrets")

DEFAULT_SITE = {
    "name": "CampusFix",
    "theme": "blue",
    "announcement": (
        "Report campus issues and follow "
        "their progress in one place."
    )
}

CONFIG_MARKER = re.compile(
    r"(?m)^<!-- CAMPUSFIX_CONFIG: ([A-Za-z0-9+/=]+) -->\r?$"
)

DEPLOY_LOCK = threading.Lock()


# Validate website configuration

def validate_site(data):

    if not isinstance(data, dict):
        raise ValueError("Invalid configuration")

    if set(data) != {"name", "theme", "announcement"}:
        raise ValueError("Invalid configuration fields")

    result = {}

    for field, limit in (
        ("name", 48),
        ("announcement", 240)
    ):

        value = data.get(field)

        if not isinstance(value, str):
            raise ValueError("Invalid " + field)

        value = value.strip()

        if not value or len(value) > limit:
            raise ValueError("Invalid " + field)

        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("Use a single line of text")

        result[field] = value

    if data.get("theme") not in ("blue", "green", "purple"):
        raise ValueError("Invalid theme")

    result["theme"] = data["theme"]

    return result


# Read website configuration from HTML template

def read_site_config(html):

    matches = CONFIG_MARKER.findall(html)

    if len(matches) != 1:
        raise ValueError(
            "Missing or duplicate configuration marker"
        )

    if matches[0] == "DEFAULT":
        return DEFAULT_SITE.copy()

    decoded = base64.b64decode(
        matches[0],
        validate=True
    ).decode("utf-8")

    return validate_site(json.loads(decoded))


# Read credentials securely

def read_secret(filename):

    try:
        return (SECRET_DIR / filename).read_text(
            encoding="utf-8-sig"
        ).strip()

    except (OSError, UnicodeError):
        return ""


# Prevent redirects when sending GitHub credentials

class NoRedirect(HTTPRedirectHandler):

    def redirect_request(
        self,
        req,
        fp,
        code,
        msg,
        headers,
        newurl
    ):
        return None


# GitHub REST API request

def github_request(method, token, payload=None):

    url = GITHUB_URL

    if method == "GET":
        url += "?ref=main"

    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "CampusFix-WebDeploy"
    }

    body = (
        json.dumps(payload).encode("utf-8")
        if payload is not None else None
    )

    req = Request(
        url,
        data=body,
        headers=headers,
        method=method
    )

    with build_opener(NoRedirect()).open(
        req,
        timeout=15
    ) as response:

        return json.loads(response.read())


# Flask application

def create_app(test_config=None):

    app = Flask(__name__)

    app.config.update(
        DATABASE=os.environ.get(
            "DATABASE_PATH",
            str(Path("data") / "campusfix.db")
        ),

        VERSION=os.environ.get(
            "APP_VERSION",
            "local-dev"
        ),

        MAX_CONTENT_LENGTH=16 * 1024,
    )

    if test_config:
        app.config.update(test_config)

    Path(app.config["DATABASE"]).parent.mkdir(
        parents=True,
        exist_ok=True
    )


    # SQLite database connection

    def connect():

        db = sqlite3.connect(
            app.config["DATABASE"],
            timeout=5
        )

        db.row_factory = sqlite3.Row

        return db


    # Create complaints table

    with connect() as db:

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


    # Load website configuration

    template_path = (
        Path(__file__).resolve().parent
        / "templates"
        / "index.html"
    )

    site = read_site_config(
        template_path.read_text(encoding="utf-8")
    )


    # Home page

    @app.get("/")
    def home():

        return render_template(
            "index.html",
            version=app.config["VERSION"],
            categories=CATEGORIES,
            priorities=PRIORITIES,
            statuses=STATUSES,
            site=site
        )


    # Website-triggered CI/CD deployment

    @app.post("/api/admin/deploy")
    def deploy_website():

        admin_key = read_secret("admin-key.txt")
        github_token = read_secret("github-token.txt")

        if not admin_key or not github_token:

            return jsonify(
                error="Deployment credentials are not configured"
            ), 503

        supplied_key = request.headers.get(
            "X-Deployment-Key",
            ""
        )

        if not secrets.compare_digest(
            supplied_key.encode("utf-8"),
            admin_key.encode("utf-8")
        ):

            return jsonify(
                error="Incorrect administrator deployment key"
            ), 401

        if not request.is_json:

            return jsonify(
                error="JSON request required"
            ), 415


        # Validate submitted settings

        try:

            candidate = validate_site(
                request.get_json(silent=True)
            )

        except ValueError as exc:

            return jsonify(
                error=str(exc)
            ), 400


        # Automatically create GitHub commit

        try:

            with DEPLOY_LOCK:

                current = github_request(
                    "GET",
                    github_token
                )

                if (
                    not isinstance(current, dict)
                    or current.get("type") != "file"
                    or current.get("encoding") != "base64"
                ):
                    return jsonify(
                        error="Invalid GitHub file response"
                    ), 502

                html = base64.b64decode(
                    current["content"]
                ).decode("utf-8")

                remote_site = read_site_config(html)


                # Prevent unnecessary builds

                if candidate == remote_site:

                    return jsonify(
                        error=(
                            "Change at least one setting "
                            "before deploying"
                        )
                    ), 409


                # Prevent conflicting deployment requests

                if remote_site != site:

                    return jsonify(
                        error=(
                            "A newer configuration is already "
                            "awaiting deployment"
                        )
                    ), 409


                # Encode validated configuration

                encoded_config = base64.b64encode(
                    json.dumps(candidate).encode("utf-8")
                ).decode("ascii")


                # Update only the configuration marker

                updated_html = CONFIG_MARKER.sub(
                    "<!-- CAMPUSFIX_CONFIG: "
                    + encoded_config
                    + " -->",
                    html
                )


                # Prepare GitHub commit

                payload = {
                    "message": (
                        "Update CampusFix settings from website"
                    ),

                    "content": base64.b64encode(
                        updated_html.encode("utf-8")
                    ).decode("ascii"),

                    "sha": current["sha"],
                    "branch": "main"
                }


                # Commit configuration changes to GitHub

                result = github_request(
                    "PUT",
                    github_token,
                    payload
                )

                commit = result["commit"]["sha"]

                if (
                    not isinstance(commit, str)
                    or not re.fullmatch(
                        r"[0-9a-f]{40}",
                        commit
                    )
                ):

                    return jsonify(
                        error="Check GitHub for the new commit"
                    ), 502


                # Return target deployment version

                return jsonify(
                    status="committed",

                    version=commit[:12],

                    message=(
                        "GitHub commit created. "
                        "Waiting for Jenkins."
                    )

                ), 202


        except HTTPError as exc:

            return jsonify(
                error=(
                    "GitHub rejected the request "
                    f"(HTTP {exc.code})"
                )
            ), 502

        except (
            URLError,
            OSError,
            ValueError,
            KeyError,
            TypeError
        ):

            return jsonify(
                error=(
                    "Unable to confirm the commit. "
                    "Check GitHub before retrying."
                )
            ), 502


    # Application health check

    @app.get("/health")
    def health():

        try:

            with connect() as db:

                db.execute(
                    "SELECT id FROM complaints LIMIT 1"
                ).fetchone()

            return jsonify(
                status="ok",
                version=app.config["VERSION"]
            )

        except sqlite3.Error:

            return jsonify(
                status="error"
            ), 503


    # Retrieve all complaints

    @app.get("/api/complaints")
    def get_complaints():

        with connect() as db:

            rows = db.execute(
                "SELECT * FROM complaints ORDER BY id DESC"
            ).fetchall()

        return jsonify(
            [dict(row) for row in rows]
        )


    # Register a new complaint

    @app.post("/api/complaints")
    def create_complaint():

        data = request.get_json(silent=True)

        if not isinstance(data, dict):

            return jsonify(
                error="Send a JSON object."
            ), 400

        limits = {
            "title": 100,
            "location": 100,
            "description": 500
        }

        cleaned = {}

        for field, limit in limits.items():

            value = data.get(field)

            if (
                not isinstance(value, str)
                or not value.strip()
                or len(value.strip()) > limit
            ):

                return jsonify(
                    error=(
                        f"{field} must contain "
                        f"1–{limit} characters."
                    )
                ), 400

            cleaned[field] = value.strip()

        category = data.get("category")
        priority = data.get("priority")

        if category not in CATEGORIES:

            return jsonify(
                error="Choose a valid category."
            ), 400

        if priority not in PRIORITIES:

            return jsonify(
                error="Choose a valid priority."
            ), 400

        with connect() as db:

            cursor = db.execute("""
                INSERT INTO complaints
                (
                    title,
                    category,
                    priority,
                    location,
                    description
                )
                VALUES (?, ?, ?, ?, ?)
            """, (
                cleaned["title"],
                category,
                priority,
                cleaned["location"],
                cleaned["description"]
            ))

            new_id = cursor.lastrowid

            row = db.execute(
                "SELECT * FROM complaints WHERE id = ?",
                (new_id,)
            ).fetchone()

        return jsonify(dict(row)), 201


    # Update complaint status

    @app.patch("/api/complaints/<int:complaint_id>")
    def update_status(complaint_id):

        data = request.get_json(silent=True)

        if (
            not isinstance(data, dict)
            or data.get("status") not in STATUSES
        ):

            return jsonify(
                error="Choose a valid status."
            ), 400

        with connect() as db:

            cursor = db.execute(
                "UPDATE complaints SET status = ? WHERE id = ?",
                (
                    data["status"],
                    complaint_id
                )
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


    # Handle oversized requests

    @app.errorhandler(413)
    def too_large(_error):

        return jsonify(
            error="Request is too large."
        ), 413


    # Security headers

    @app.after_request
    def response_headers(response):

        response.headers[
            "X-Content-Type-Options"
        ] = "nosniff"

        response.headers[
            "X-Frame-Options"
        ] = "DENY"

        response.headers[
            "Referrer-Policy"
        ] = "no-referrer"

        response.headers[
            "Content-Security-Policy"
        ] = (
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self'; "
            "object-src 'none'; "
            "base-uri 'none'; "
            "frame-ancestors 'none'"
        )

        if request.path in (
            "/health",
            "/api/admin/deploy"
        ):
            response.headers["Cache-Control"] = "no-store"

        return response

    return app


# Run application locally

if __name__ == "__main__":

    create_app().run(
        host="127.0.0.1",
        port=5000,
        debug=False
    )
