"""Tiny app for the integration tests of app-host.

GET  /health  200 when the database can be opened
POST /write   adds a row, to change the database
GET  /count   number of rows
"""

import os
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DATABASE = os.environ.get("TEST_APP_DATABASE", "/data/test.sqlite3")


def connect() -> sqlite3.Connection:
    connection = sqlite3.connect(DATABASE)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("CREATE TABLE IF NOT EXISTS entries (id INTEGER PRIMARY KEY, text TEXT)")
    return connection


class Handler(BaseHTTPRequestHandler):
    def _answer(self, status: int, body: str) -> None:
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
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
