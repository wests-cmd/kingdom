"""Compare per-operation SQLite connection setup with Database connection reuse.

Run with:
    python scripts/benchmark_sqlite_connections.py --iterations 2000 --repeats 5

Both paths use WAL and synchronous=FULL. This isolates connection construction
and per-connection PRAGMA overhead; it does not claim to measure application
request latency or justify a durability-policy change.
"""
from __future__ import annotations

import argparse
import itertools
import json
import sqlite3
import statistics
import tempfile
import time
from pathlib import Path

from backend.storage.db import Database


def measure(operation, iterations: int, repeats: int) -> list[float]:
    samples = []
    for _ in range(repeats):
        started = time.perf_counter()
        operation(iterations)
        samples.append(time.perf_counter() - started)
    return samples


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=2000)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    if not 10 <= args.iterations <= 1_000_000:
        parser.error("--iterations must be between 10 and 1,000,000")
    if not 1 <= args.repeats <= 20:
        parser.error("--repeats must be between 1 and 20")

    with tempfile.TemporaryDirectory(prefix="kingdom-sqlite-bench-") as directory:
        database = Database(Path(directory) / "benchmark.sqlite")
        path = database.db_path
        with database.get_connection() as connection:
            connection.execute(
                "CREATE TABLE benchmark_writes (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)"
            )

        def pooled_reads(count: int) -> None:
            for _ in range(count):
                with database.get_connection() as connection:
                    connection.execute("SELECT 1").fetchone()

        def fresh_reads(count: int) -> None:
            for _ in range(count):
                connection = sqlite3.connect(path, timeout=5.0)
                try:
                    connection.execute("PRAGMA synchronous=FULL")
                    with connection:
                        connection.execute("SELECT 1").fetchone()
                finally:
                    connection.close()

        write_ids = itertools.count(1)

        def pooled_writes(count: int) -> None:
            for _ in range(count):
                index = next(write_ids)
                with database.get_connection() as connection:
                    connection.execute(
                        "INSERT INTO benchmark_writes(id,payload) VALUES(?,?)",
                        (index, "kingdom-benchmark"),
                    )

        def fresh_writes(count: int) -> None:
            for _ in range(count):
                index = next(write_ids)
                connection = sqlite3.connect(path, timeout=5.0)
                try:
                    connection.execute("PRAGMA synchronous=FULL")
                    with connection:
                        connection.execute(
                            "INSERT INTO benchmark_writes(id,payload) VALUES(?,?)",
                            (index, "kingdom-benchmark"),
                        )
                finally:
                    connection.close()

        try:
            # Warm each path before collecting comparable samples.
            pooled_reads(50)
            fresh_reads(50)
            read_pooled = measure(pooled_reads, args.iterations, args.repeats)
            read_fresh = measure(fresh_reads, args.iterations, args.repeats)
            write_pooled = measure(pooled_writes, args.iterations, args.repeats)
            write_fresh = measure(fresh_writes, args.iterations, args.repeats)

            with database.get_connection() as connection:
                integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
                journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
                synchronous = connection.execute("PRAGMA synchronous").fetchone()[0]
                row_count = connection.execute(
                    "SELECT COUNT(*) FROM benchmark_writes"
                ).fetchone()[0]
            if integrity != "ok" or journal_mode.lower() != "wal" or synchronous != 2:
                raise RuntimeError("SQLite integrity or durability configuration changed")

            summary = {
                "iterations_per_sample": args.iterations,
                "repeats": args.repeats,
                "read_seconds_median": {
                    "fresh_connection": statistics.median(read_fresh),
                    "thread_local_reuse": statistics.median(read_pooled),
                },
                "write_seconds_median": {
                    "fresh_connection": statistics.median(write_fresh),
                    "thread_local_reuse": statistics.median(write_pooled),
                },
                "speedup_ratio": {
                    "reads": statistics.median(read_fresh) / statistics.median(read_pooled),
                    "writes": statistics.median(write_fresh) / statistics.median(write_pooled),
                },
                "sqlite": {
                    "integrity_check": integrity,
                    "journal_mode": journal_mode,
                    "synchronous": synchronous,
                    "rows_written": row_count,
                },
                "scope": "Microbenchmark of connect/PRAGMA overhead; not end-to-end API latency.",
            }
            print(json.dumps(summary, indent=2, sort_keys=True))
        finally:
            database.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
