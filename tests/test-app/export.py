"""Export command of the test app: all data as JSON on stdout."""

import json
import sqlite3

from app import DATABASE

with sqlite3.connect(DATABASE) as connection:
    rows = connection.execute("SELECT id, text FROM entries ORDER BY id").fetchall()
print(json.dumps({"entries": [{"id": i, "text": t} for i, t in rows]}))
