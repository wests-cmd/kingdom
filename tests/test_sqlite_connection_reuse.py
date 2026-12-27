"""Regression tests for thread-confined SQLite connection reuse."""
from concurrent.futures import ThreadPoolExecutor
import sqlite3
import threading

import pytest

from backend.storage.db import Database


def test_idle_connection_is_reused_and_durability_pragmas_are_preserved(tmp_path):
    database = Database(tmp_path / "reuse.sqlite")
    try:
        with database.get_connection() as first:
            first_id = id(first)
            assert first.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
            assert first.execute("PRAGMA synchronous").fetchone()[0] == 2
        with database.get_connection() as second:
            assert id(second) == first_id
            assert second.execute("SELECT 1").fetchone()[0] == 1
    finally:
        database.close()


def test_connections_are_not_shared_between_threads(tmp_path):
    database = Database(tmp_path / "threads.sqlite")
    barrier = threading.Barrier(2)
    try:
        def acquire_in_thread():
            with database.get_connection() as connection:
                barrier.wait(timeout=5)
                return id(connection)

        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(acquire_in_thread)
            second = executor.submit(acquire_in_thread)
            assert first.result(timeout=7) != second.result(timeout=7)
    finally:
        database.close()


def test_nested_connection_gets_a_transient_handle_and_preserves_outer_transaction(tmp_path):
    database = Database(tmp_path / "nested.sqlite")
    try:
        with database.get_connection() as outer:
            outer.execute("BEGIN")
            outer.execute("SELECT 1").fetchone()
            with database.get_connection() as inner:
                assert inner is not outer
                assert inner.execute("SELECT 1").fetchone()[0] == 1
            with pytest.raises(sqlite3.ProgrammingError):
                inner.execute("SELECT 1")
            assert outer.in_transaction, "Nested access must not finish the outer transaction"
            outer.rollback()
        with database.get_connection() as reused:
            assert reused is outer
    finally:
        database.close()


def test_exception_rolls_back_and_leaves_pooled_connection_reusable(tmp_path):
    database = Database(tmp_path / "rollback.sqlite")
    connection_id = None
    try:
        with pytest.raises(RuntimeError, match="test rollback"):
            with database.get_connection() as connection:
                connection_id = id(connection)
                connection.execute(
                    "INSERT INTO runtime_state(key,value_json,updated_at) VALUES(?,?,?)",
                    ("rollback-test", '{"state":"uncommitted"}', 1.0),
                )
                raise RuntimeError("test rollback")

        with database.get_connection() as connection:
            assert id(connection) == connection_id
            assert connection.execute(
                "SELECT 1 FROM runtime_state WHERE key=?", ("rollback-test",)
            ).fetchone() is None
    finally:
        database.close()


def test_explicit_close_discards_only_the_calling_threads_connection(tmp_path):
    database = Database(tmp_path / "close.sqlite")
    with database.get_connection() as first:
        first_id = id(first)
    database.close()
    with pytest.raises(sqlite3.ProgrammingError):
        first.execute("SELECT 1")
    with database.get_connection() as reopened:
        assert id(reopened) != first_id
    database.close()
