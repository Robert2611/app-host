"""Tiny app for the integration tests of app-host.

GET  /health  200 when the database can be opened
POST /write   adds a row, to change the database
GET  /count   number of rows
GET  /        page with the app-host warning (example for apps)
GET  /app-host-status     the status file as app_host_client reads it
GET  /app-host-warning.js the warning component of app_host_client
"""

import json
import os
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from app_host_client import read_status, warning_js

DATABASE = os.environ.get("TEST_APP_DATABASE", "/data/test.sqlite3")
STATUS_DIR = Path("/app-host-status")
INDEX = Path(__file__).with_name("index.html")


def connect() -> sqlite3.Connection:
    connection = sqlite3.connect(DATABASE)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("CREATE TABLE IF NOT EXISTS entries (id INTEGER PRIMARY KEY, text TEXT)")
    return connection


class Handler(BaseHTTPRequestHandler):
    def _answer(self, status: int, body: str | bytes, content_type: str = "text/plain; charset=utf-8") -> None:
        data = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/":
            self._answer(200, INDEX.read_bytes(), "text/html; charset=utf-8")
            return
        if self.path == "/app-host-status":
            self._answer(200, json.dumps(read_status(STATUS_DIR).to_dict()), "application/json")
            return
        if self.path == "/app-host-warning.js":
            self._answer(200, warning_js(), "text/javascript; charset=utf-8")
            return
        with connect() as connection:
            if self.path == "/health":
                self._answer(200, "ok")
            elif self.path == "/count":
                self._answer(200, str(connection.execute("SELECT count(*) FROM entries").fetchone()[0]))
            else:
                self._answer(404, "not found")

    def do_POST(self):
        if self.path != "/write":
            self._answer(404, "not found")
            return
        with connect() as connection:
            connection.execute("INSERT INTO entries (text) VALUES ('entry')")
        self._answer(200, "written")

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    connect().close()
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
