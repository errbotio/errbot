import dbm
import logging
import os
import shelve
import shutil
import sqlite3
import threading
from collections.abc import MutableMapping
from contextlib import closing, suppress
from typing import Any

from errbot.storage.base import StorageBase, StoragePluginBase

log = logging.getLogger("errbot.storage.shelf")

_SQLITE_BUILD_TABLE = (
    "CREATE TABLE IF NOT EXISTS Dict ("
    "key BLOB UNIQUE NOT NULL, "
    "value BLOB NOT NULL"
    ")"
)


def _uses_sqlite3_dbm() -> bool:
    """Return True when stdlib dbm defaults to dbm.sqlite3 (Python 3.13+)."""
    names = getattr(dbm, "_names", ())
    return bool(names) and names[0] == "dbm.sqlite3"


class _ThreadSafeSQLiteDBM(MutableMapping):
    """dbm.sqlite3-compatible mapping opened with check_same_thread=False.

    Python 3.13+ made ``dbm.sqlite3`` the default backend for ``shelve``, which
    opens SQLite with ``check_same_thread=True`` and raises
    ``sqlite3.ProgrammingError`` when Errbot accesses a shelf from background
    backend or ``BOT_ASYNC`` worker threads.
    """

    def __init__(self, path: str):
        self._cx = sqlite3.connect(
            os.fsdecode(path),
            isolation_level=None,
            check_same_thread=False,
        )
        with suppress(sqlite3.OperationalError):
            self._cx.execute("PRAGMA journal_mode = wal")
        self._cx.execute(_SQLITE_BUILD_TABLE)

    def __len__(self) -> int:
        with closing(self._cx.execute("SELECT COUNT (key) FROM Dict")) as cu:
            return cu.fetchone()[0]

    def __getitem__(self, key: bytes) -> bytes:
        with closing(
            self._cx.execute("SELECT value FROM Dict WHERE key = CAST(? AS BLOB)", (key,))
        ) as cu:
            row = cu.fetchone()
        if row is None:
            raise KeyError(key)
        return row[0]

    def __setitem__(self, key: bytes, value: bytes) -> None:
        self._cx.execute(
            "REPLACE INTO Dict (key, value) VALUES (CAST(? AS BLOB), CAST(? AS BLOB))",
            (key, value),
        )

    def __delitem__(self, key: bytes) -> None:
        with closing(
            self._cx.execute("DELETE FROM Dict WHERE key = CAST(? AS BLOB)", (key,))
        ) as cu:
            if not cu.rowcount:
                raise KeyError(key)

    def __iter__(self):
        with closing(self._cx.execute("SELECT key FROM Dict")) as cu:
            rows = cu.fetchall()
        for (key,) in rows:
            yield key

    def close(self) -> None:
        if self._cx is not None:
            self._cx.close()
            self._cx = None


def _open_shelf(path: str) -> shelve.Shelf:
    db_type = dbm.whichdb(path)
    if db_type == "dbm.sqlite3" or (db_type is None and _uses_sqlite3_dbm()):
        return shelve.Shelf(_ThreadSafeSQLiteDBM(path), protocol=2)
    return shelve.DbfilenameShelf(path, protocol=2)


class ShelfStorage(StorageBase):
    def __init__(self, path):
        log.debug("Open shelf storage %s", path)
        self._lock = threading.RLock()
        self.shelf = _open_shelf(path)

    def get(self, key: str) -> Any:
        with self._lock:
            return self.shelf[key]

    def remove(self, key: str):
        with self._lock:
            if key not in self.shelf:
                raise KeyError(f"{key} doesn't exist.")
            del self.shelf[key]

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self.shelf[key] = value

    def len(self):
        with self._lock:
            return len(self.shelf)

    def keys(self):
        with self._lock:
            return list(self.shelf.keys())

    def close(self) -> None:
        with self._lock:
            if self.shelf is not None:
                self.shelf.close()
                self.shelf = None


class ShelfStoragePlugin(StoragePluginBase):
    def __init__(self, bot_config):
        super().__init__(bot_config)
        if "basedir" not in self._storage_config:
            self._storage_config["basedir"] = bot_config.BOT_DATA_DIR

    def open(self, namespace: str) -> StorageBase:
        config = self._storage_config
        # Hack to port move old DBs to the new location.
        new_spot = os.path.join(config["basedir"], namespace + ".db")
        old_spot = os.path.join(config["basedir"], "plugins", namespace + ".db")
        if os.path.isfile(old_spot):
            if os.path.isfile(new_spot):
                log.warning(
                    "You have an old v3 DB at %s and a duplicate new one at %s.",
                    old_spot,
                    new_spot,
                )
                log.warning(
                    "You need to either remove the old one or move it in place of the new one manually."
                )
            else:
                log.info("Moving your old v3 DB from %s to %s.", old_spot, new_spot)
                shutil.move(old_spot, new_spot)

        return ShelfStorage(new_spot)
