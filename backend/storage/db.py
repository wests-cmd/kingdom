import os
import sqlite3
import json
import threading
import time
from pathlib import Path

DEFAULT_DB_PATH = Path("data/kingdom.db")

class ClosingConnection(sqlite3.Connection):
    """Connection with optional close-on-context-exit for transient leases."""

    def __enter__(self):
        self._kingdom_context_depth += 1
        return super().__enter__()

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self._kingdom_context_depth = max(0, self._kingdom_context_depth - 1)
            if self._kingdom_close_on_exit and self._kingdom_context_depth == 0:
                self.close()


class Database:
    """SQLite access with one idle connection per Database instance/thread.

    Repository calls are synchronous and use a context-managed connection.
    Reuse removes repeated sqlite3.connect/PRAGMA setup while keeping
    connections thread-confined. Nested use and manually-open transactions
    receive a transient connection so they cannot finish their caller's
    transaction. Connections are reopened after a process fork.
    """

    def __init__(self, db_path=DEFAULT_DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        try:
            self.init_db()
        finally:
            # Do not retain the import-time schema/migration connection. Runtime
            # work opens its own thread-local connection on first use.
            self.close()

    def _open_connection(self, *, close_on_exit):
        conn = sqlite3.connect(self.db_path, timeout=5.0, factory=ClosingConnection)
        try:
            # Preserve the existing crash-durability policy. FULL is connection
            # local, so it is configured once for each newly opened connection.
            conn.execute("PRAGMA synchronous=FULL")
            conn.row_factory = sqlite3.Row
            conn._kingdom_context_depth = 0
            conn._kingdom_close_on_exit = close_on_exit
            return conn
        except Exception:
            conn.close()
            raise

    def get_connection(self):
        pid = os.getpid()
        conn = getattr(self._local, "connection", None)
        conn_pid = getattr(self._local, "pid", None)

        if conn is not None and conn_pid != pid:
            # A connection inherited over fork must never be reused in a child.
            try:
                conn.close()
            except sqlite3.Error:
                pass
            conn = None
            self._local.connection = None

        if conn is not None:
            try:
                context_depth = conn._kingdom_context_depth
                in_transaction = conn.in_transaction
            except sqlite3.Error:
                # A caller explicitly closed the cached connection.
                conn = None
                self._local.connection = None
            else:
                if context_depth > 0 or in_transaction:
                    # Do not hand an active transaction to a nested operation.
                    return self._open_connection(close_on_exit=True)
                return conn

        conn = self._open_connection(close_on_exit=False)
        self._local.connection = conn
        self._local.pid = pid
        return conn

    def close(self):
        """Close the current thread's idle connection, if one exists."""
        conn = getattr(self._local, "connection", None)
        self._local.connection = None
        self._local.pid = None
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass

    def init_db(self):
        with self.get_connection() as conn:
            # WAL keeps readers from blocking durable authority writes.
            mode = conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]
            if mode.lower() != "wal":
                raise RuntimeError("Kingdom requires a local SQLite database with WAL support")
            cursor = conn.cursor()

            # Tasks table
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                type TEXT NOT NULL,
                status TEXT NOT NULL,
                input_json TEXT,
                assigned_knight TEXT,
                result_json TEXT,
                error TEXT,
                cancellation_requested INTEGER DEFAULT 0,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)

            # Knights table
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS knights (
                id TEXT PRIMARY KEY,
                role TEXT NOT NULL,
                status TEXT NOT NULL,
                node_state TEXT DEFAULT 'CONNECTED',
                capabilities_json TEXT,
                granted_capabilities_json TEXT,
                current_task TEXT,
                health TEXT NOT NULL,
                is_local INTEGER DEFAULT 1,
                last_heartbeat REAL NOT NULL,
                public_identity_json TEXT,
                fingerprint TEXT,
                kingdom_id TEXT,
                connection_metadata_json TEXT,
                hardware_profile_json TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)

            # Schema migration check for tasks columns
            cursor.execute("PRAGMA table_info(tasks)")
            task_cols = [col[1] for col in cursor.fetchall()]
            for col_name, col_def in [
                ("execution_id", "TEXT"),
                ("prompt", "TEXT"),
                ("metadata_json", "TEXT"),
                ("attempt", "INTEGER DEFAULT 0"),
                ("max_attempts", "INTEGER DEFAULT 1"),
                ("started_at", "TEXT"),
                ("completed_at", "TEXT"),
                ("version", "INTEGER DEFAULT 1"),
                ("lease_id", "TEXT"),
                ("fencing_token", "INTEGER DEFAULT 0"),
                ("idempotency_key", "TEXT")
            ]:
                if col_name not in task_cols:
                    cursor.execute(f"ALTER TABLE tasks ADD COLUMN {col_name} {col_def}")

            # Schema migration check for knights columns
            cursor.execute("PRAGMA table_info(knights)")
            columns = [column[1] for column in cursor.fetchall()]
            if "node_state" not in columns:
                cursor.execute("ALTER TABLE knights ADD COLUMN node_state TEXT DEFAULT 'CONNECTED'")
            if "granted_capabilities_json" not in columns:
                cursor.execute("ALTER TABLE knights ADD COLUMN granted_capabilities_json TEXT")
            if "public_identity_json" not in columns:
                cursor.execute("ALTER TABLE knights ADD COLUMN public_identity_json TEXT")
            if "fingerprint" not in columns:
                cursor.execute("ALTER TABLE knights ADD COLUMN fingerprint TEXT")
            if "kingdom_id" not in columns:
                cursor.execute("ALTER TABLE knights ADD COLUMN kingdom_id TEXT")
            if "connection_metadata_json" not in columns:
                cursor.execute("ALTER TABLE knights ADD COLUMN connection_metadata_json TEXT")
            if "hardware_profile_json" not in columns:
                cursor.execute("ALTER TABLE knights ADD COLUMN hardware_profile_json TEXT")

            # Leases table
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS leases (
                lease_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                node_id TEXT NOT NULL,
                fencing_token INTEGER NOT NULL,
                capability_scope TEXT,
                issued_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                revoked INTEGER DEFAULT 0
            )
            """)

            # RPC Replay Protection table
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS rpc_replay (
                msg_id TEXT PRIMARY KEY,
                sender_id TEXT NOT NULL,
                timestamp REAL NOT NULL,
                expires_at REAL NOT NULL
            )
            """)

            # Events table
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS events (
                event_id TEXT PRIMARY KEY,
                event_type TEXT NOT NULL,
                timestamp REAL NOT NULL,
                source TEXT NOT NULL,
                task_id TEXT,
                payload_json TEXT
            )
            """)

            # Memory table
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS memory (
                id TEXT PRIMARY KEY,
                content TEXT NOT NULL,
                metadata_json TEXT,
                source TEXT,
                trust REAL DEFAULT 1.0,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """)

            # Runtime State table
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS runtime_state (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
            """)

            conn.commit()

# Global database instance
db = Database()
