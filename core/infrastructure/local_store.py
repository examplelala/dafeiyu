"""Small SQLite adapter for standalone use; the hosted app supplies its existing Store."""
from contextlib import contextmanager, closing
from pathlib import Path
import sqlite3
from .schema import initialize


class LocalStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            initialize(db)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            with db:
                yield db
