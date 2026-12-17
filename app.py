import os
import sqlite3
from pathlib import Path

from flask import Flask, jsonify, render_template, request

CATEGORIES = ("Wi-Fi", "Classroom", "Laboratory", "Electricity", "Sanitation", "Other")
PRIORITIES = ("Low", "Medium", "High")
STATUSES = ("Pending", "In progress", "Resolved")


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.update(
        DATABASE=os.environ.get("DATABASE_PATH", str(Path("data") / "campusfix.db")),
        VERSION=os.environ.get("APP_VERSION", "local-dev"),
        MAX_CONTENT_LENGTH=16 * 1024,
    )
    if test_config:
        app.config.update(test_config)
    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)

    def connect():
        db = sqlite3.connect(app.config["DATABASE"], timeout=5)
        db.row_factory = sqlite3.Row
        return db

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

    @app.get("/")
    def home():
        return render_template("index.html", version=app.config["VERSION"],
                               categories=CATEGORIES, priorities=PRIORITIES, statuses=STATUSES)

    @app.get("/health")
    def health():
        try:
            with connect() as db:
                db.execute("SELECT id FROM complaints LIMIT 1").fetchone()
            return jsonify(status="ok", version=app.config["VERSION"])
        except sqlite3.Error:
            return jsonify(status="error"), 503

    @app.get("/api/complaints")
    def get_complaints():
        with connect() as db:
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
        if category not in CATEGORIES:
            return jsonify(error="Choose a valid category."), 400
        if priority not in PRIORITIES:
            return jsonify(error="Choose a valid priority."), 400
        with connect() as db:
            cursor = db.execute("""
                INSERT INTO complaints (title, category, priority, location, description)
                VALUES (?, ?, ?, ?, ?)
            """, (cleaned["title"], category, priority,
                  cleaned["location"], cleaned["description"]))
            new_id = cursor.lastrowid
            row = db.execute("SELECT * FROM complaints WHERE id = ?", (new_id,)).fetchone()
        return jsonify(dict(row)), 201

    @app.patch("/api/complaints/<int:complaint_id>")
    def update_status(complaint_id):
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or data.get("status") not in STATUSES:
            return jsonify(error="Choose a valid status."), 400
        with connect() as db:
            cursor = db.execute("UPDATE complaints SET status = ? WHERE id = ?",
                                (data["status"], complaint_id))
            if cursor.rowcount == 0:
                return jsonify(error="Complaint not found."), 404
            row = db.execute("SELECT * FROM complaints WHERE id = ?", (complaint_id,)).fetchone()
        return jsonify(dict(row))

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
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
        )
        return response

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5000, debug=False)
