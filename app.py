"""Flask routes and SQLite storage for the ticket triage workbench."""
import csv
import hmac
import io
import os
import secrets
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, jsonify, redirect, request, session
from pydantic import ValidationError
from werkzeug.exceptions import HTTPException

from triage import EngineError, MAX_BATCH, MAX_CSV_ROWS, ROUTES, Ticket, classify, demo_result, model_config

ROOT = Path(__file__).resolve().parent
app = Flask(__name__, static_folder="public/static", static_url_path="/static")
CSV_COLUMNS = {"id", "subject", "body"}
SAMPLE_TICKETS = (
    Ticket(id="SAMPLE-01", subject="Unrecognized wallet transfer",
           body="An unauthorized transfer just appeared in my wallet."),
    Ticket(id="SAMPLE-02", subject="Charged twice",
           body="I was charged twice for the same subscription and need help today."),
    Ticket(id="SAMPLE-03", subject="Missing item from delivery",
           body="My parcel arrived yesterday with one item missing. Could you check the order?"),
    Ticket(id="SAMPLE-04", subject="Weekend opening hours",
           body="What are your opening hours on Sundays?"),
    Ticket(id="SAMPLE-05", subject="Account hacked", body="My account was hacked and a payment was made without my consent."),
    Ticket(id="SAMPLE-06", subject="Login blocked", body="I am locked out and cannot sign in to see my appointment today."),
    Ticket(id="SAMPLE-07", subject="Incorrect invoice", body="The billing invoice has the wrong company name. Please correct it."),
    Ticket(id="SAMPLE-08", subject="App freezes", body="The app freezes when I open the booking page."),
    Ticket(id="SAMPLE-09", subject="Pricing question", body="What is the price of the monthly service plan?"),
    Ticket(id="SAMPLE-10", subject="Late delivery", body="I am disappointed that my delivery arrived late and the food was cold."),
    Ticket(id="SAMPLE-11", subject="Feature suggestion", body="Please consider a feature request to save my preferred settings."),
    Ticket(id="SAMPLE-12", subject="Excellent service", body="Thank you for your excellent help with my order!"),
    Ticket(id="SAMPLE-13", subject="Parcel due today", body="My parcel is still with the courier and I need it today."),
    Ticket(id="SAMPLE-14", subject="Refund request", body="I returned the item last week. Please check my refund."),
    Ticket(id="SAMPLE-15", subject="Service outage", body="All users are seeing an outage when opening the service."),
    Ticket(id="SAMPLE-16", subject="Product availability", body="Is this product available in a smaller size?"),
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS results (
    id INTEGER PRIMARY KEY,
    workspace TEXT NOT NULL,
    ticket_id TEXT NOT NULL,
    subject TEXT NOT NULL,
    category TEXT NOT NULL,
    priority TEXT NOT NULL,
    sentiment TEXT NOT NULL,
    team TEXT NOT NULL,
    reply TEXT NOT NULL,
    engine TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS results_workspace ON results(workspace, id DESC);
"""


def read_csv(upload):
    raw = upload.read(160_001)
    if len(raw) > 160_000:
        raise ValueError("CSV must be under 160 KB.")
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    headers = reader.fieldnames or []
    if len(headers) != len(CSV_COLUMNS) or set(headers) != CSV_COLUMNS:
        raise ValueError("CSV needs exactly these headers: id, subject, body.")

    valid, errors = [], []
    for count, row in enumerate(reader, 1):
        if count > MAX_CSV_ROWS:
            raise ValueError(f"Upload up to {MAX_CSV_ROWS} tickets at a time.")
        line = reader.line_num
        try:
            if None in row or any(value is None for value in row.values()):
                raise ValueError("Incorrect number of columns")
            valid.append({"row": line, "ticket": Ticket.model_validate(row).model_dump()})
        except (ValidationError, ValueError):
            errors.append({"row": line, "message": "Check the columns and lengths. Body is required."})
    if not valid and not errors:
        raise ValueError("The CSV contains no tickets.")
    return valid, errors


def create_app(test_config=None, *, application=None):
    load_dotenv(ROOT / ".env")
    app = application if application is not None else Flask(
        __name__, static_folder="public/static", static_url_path="/static"
    )
    access_code = os.environ.get("TRIAGE_ACCESS_CODE", "").strip()
    on_render = os.environ.get("RENDER", "").lower() == "true"
    on_vercel = os.environ.get("VERCEL") == "1"
    hosted = on_render or on_vercel
    database_dir = Path(tempfile.gettempdir()) / "ticket-triage" if on_vercel else ROOT / "instance"
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=hosted,
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=200_000,
        DATABASE=os.environ.get("DATABASE_PATH") or str(database_dir / "triage.sqlite3"),
        ACCESS_CODE=access_code,
        REQUIRE_PUBLIC_CODE=hosted,
        SEED_SAMPLE_TICKETS=True,
    )
    if test_config:
        app.config.update(test_config)
    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)

    def connect():
        db = sqlite3.connect(app.config["DATABASE"], timeout=8)
        db.row_factory = sqlite3.Row
        return db

    with closing(connect()) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)

    def workspace():
        if "workspace" not in session:
            session["workspace"] = secrets.token_urlsafe(24)
        return session["workspace"]

    def save_results(db, current_workspace, tickets, results, engine):
        db.executemany(
            """INSERT INTO results
               (workspace, ticket_id, subject, category, priority, sentiment, team, reply, engine)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [(current_workspace, ticket.id, ticket.subject, result.category, result.priority,
              result.sentiment, result.team, result.reply, engine)
             for ticket, result in zip(tickets, results, strict=True)],
        )

    @app.after_request
    def security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' https://cdn.jsdelivr.net; "
            "style-src 'self'; img-src 'self' data:; object-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(HTTPException)
    def handle_http_error(error):
        if request.path.startswith("/api/"):
            messages = {400: "Check the request format.", 413: "Upload is too large.",
                        415: "Send JSON with the correct content type."}
            return jsonify(error=messages.get(error.code, error.name)), error.code
        return error

    @app.get("/")
    def index():
        workspace()
        if on_vercel:
            return redirect("/static/index.html")
        return app.send_static_file("index.html")

    @app.get("/health")
    def health():
        return jsonify(status="ok")

    @app.get("/samples.csv")
    def samples():
        if on_vercel:
            return redirect("/static/samples.csv")
        return app.send_static_file("samples.csv")

    @app.get("/api/config")
    def config():
        workspace()
        key, model = model_config()
        return jsonify(
            engine=model if key else "demo", access_required=bool(key and app.config["ACCESS_CODE"]),
            categories=list(ROUTES), teams=sorted(set(ROUTES.values())), batch_size=MAX_BATCH,
        )

    @app.post("/api/csv")
    def csv_input():
        upload = request.files.get("file")
        if not upload:
            return jsonify(error="Choose a CSV file."), 400
        try:
            tickets, errors = read_csv(upload)
        except (UnicodeDecodeError, csv.Error):
            return jsonify(error="Use a UTF-8 CSV file with valid quoting."), 400
        except ValueError as error:
            return jsonify(error=str(error)), 400
        return jsonify(tickets=tickets, errors=errors)

    @app.post("/api/triage")
    def triage():
        key, _ = model_config()
        code = app.config["ACCESS_CODE"]
        if key and app.config["REQUIRE_PUBLIC_CODE"] and not code:
            return jsonify(error="The hosted Gemini demo needs an access code configured on the server."), 503
        if key and code and not hmac.compare_digest(
            request.headers.get("X-Triage-Code", "").encode(), code.encode()
        ):
            return jsonify(error="Enter the Gemini demo access code."), 403

        data = request.get_json()
        entries = data.get("tickets") if isinstance(data, dict) else None
        if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_BATCH:
            return jsonify(error=f"Submit between 1 and {MAX_BATCH} tickets."), 400
        try:
            tickets = [Ticket.model_validate(entry) for entry in entries]
        except ValidationError:
            return jsonify(error="Check ticket fields. Body must be 1–2,000 characters."), 400

        current_workspace = workspace()
        try:
            results, engine = classify(tickets)
        except EngineError as error:
            return jsonify(error=str(error)), error.status

        with closing(connect()) as db, db:
            save_results(db, current_workspace, tickets, results, engine)
        return jsonify(saved=len(results)), 201

    @app.get("/api/results")
    def results():
        current_workspace = workspace()
        query = """SELECT id, ticket_id, subject, category, priority, sentiment, team, reply,
                          engine, created_at
                   FROM results WHERE workspace = ? ORDER BY id DESC"""
        with closing(connect()) as db, db:
            rows = db.execute(query, (current_workspace,)).fetchall()
            if app.config["SEED_SAMPLE_TICKETS"]:
                # Check again under the write lock so parallel requests do not add duplicates.
                db.execute("BEGIN IMMEDIATE")
                rows = db.execute(query, (current_workspace,)).fetchall()
                existing = {row["ticket_id"] for row in rows if row["engine"] == "sample"}
                missing = [ticket for ticket in SAMPLE_TICKETS if ticket.id not in existing]
                if missing:
                    drafts = [demo_result(ticket) for ticket in missing]
                    save_results(db, current_workspace, missing, drafts, "sample")
                    rows = db.execute(query, (current_workspace,)).fetchall()
        return jsonify([dict(row) for row in rows])

    return app


create_app(application=app)

if __name__ == "__main__":
    app.run(port=8000)

