import concurrent.futures
import shelve
from types import SimpleNamespace

import pytest

from errbot.storage import StoreMixin
from errbot.storage.memory import MemoryStoragePlugin
from errbot.storage.shelf import ShelfStorage, ShelfStoragePlugin


def test_simple_store_retreive():
    sm = StoreMixin()
    sm.open_storage(MemoryStoragePlugin(None), "ns")
    sm["toto"] = "titui"
    assert sm["toto"] == "titui"


def test_mutable():
    sm = StoreMixin()
    sm.open_storage(MemoryStoragePlugin(None), "ns")
    sm["toto"] = [1, 3]

    with sm.mutable("toto") as titi:
        titi[1] = 5

    assert sm["toto"] == [1, 5]


def test_shelf_storage_cross_thread_access(tmp_path):
    """ShelfStorage opened on the main thread must work safely from worker threads."""
    plugin = ShelfStoragePlugin(SimpleNamespace(BOT_DATA_DIR=str(tmp_path)))
    sm = StoreMixin()
    sm.open_storage(plugin, "threaded_ns")
    sm["init"] = {"ready": True}

    def worker(idx: int):
        assert sm["init"] == {"ready": True}
        key = f"k-{idx}"
        sm[key] = {"worker": idx}
        assert sm[key] == {"worker": idx}
        assert key in list(sm.keys())
        del sm[key]
        with pytest.raises(KeyError):
            _ = sm[key]
        return idx

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(worker, range(40)))
        assert results == list(range(40))
        assert sm.keys() == ["init"]
        assert len(sm) == 1
    finally:
        sm.close_storage()


def test_shelf_storage_compatible_with_stdlib_shelve(tmp_path):
    """Files created by stdlib shelve can be read/updated by ShelfStorage and vice versa."""
    db_path = str(tmp_path / "compat.db")
    with shelve.DbfilenameShelf(db_path, protocol=2) as raw:
        raw["from_stdlib"] = [1, 2, 3]

    storage = ShelfStorage(db_path)
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            assert pool.submit(storage.get, "from_stdlib").result() == [1, 2, 3]
            pool.submit(storage.set, "from_errbot", {"ok": True}).result()
            assert sorted(pool.submit(storage.keys).result()) == ["from_errbot", "from_stdlib"]
            assert pool.submit(storage.len).result() == 2
    finally:
        storage.close()

    with shelve.DbfilenameShelf(db_path, protocol=2) as raw:
        assert raw["from_stdlib"] == [1, 2, 3]
        assert raw["from_errbot"] == {"ok": True}


def test_shelf_storage_access_after_close_raises_value_error(tmp_path):
    """Operations on a closed ShelfStorage raise ValueError (matching stdlib shelve)."""
    storage = ShelfStorage(str(tmp_path / "closed.db"))
    storage.set("k", "v")
    storage.close()
    storage.close()  # idempotent

    with pytest.raises(ValueError, match="closed shelf"):
        storage.get("k")
    with pytest.raises(ValueError, match="closed shelf"):
        storage.set("k", "v2")
    with pytest.raises(ValueError, match="closed shelf"):
        storage.remove("k")
    with pytest.raises(ValueError, match="closed shelf"):
        storage.keys()
    with pytest.raises(ValueError, match="closed shelf"):
        storage.len()
