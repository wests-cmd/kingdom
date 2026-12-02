import sqlite3
import json
import time
from pathlib import Path
from uuid import uuid4

DEFAULT_DB_PATH = Path("data/kingdom.db")

class ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


class Database:

    def __init__(self, db_path=DEFAULT_DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    def get_connection(self):
        conn = sqlite3.connect(self.db_path, timeout=5.0, factory=ClosingConnection)
        try:
            conn.execute("PRAGMA synchronous=FULL")
            conn.row_factory = sqlite3.Row
            return conn
        except Exception:
            conn.close()
            raise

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

            # One durable controller-wide heavy slot shared by local and remote claims.
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS resource_admissions (
                resource_class TEXT PRIMARY KEY,
                task_id TEXT,
                node_id TEXT,
                holder_token TEXT,
                fencing_token INTEGER NOT NULL DEFAULT 0,
                state TEXT NOT NULL DEFAULT 'FREE',
                acquired_at REAL,
                updated_at REAL NOT NULL,
                release_evidence_sha256 TEXT,
                release_reason TEXT
            )
            """)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS resource_admission_events (
                event_id TEXT PRIMARY KEY,
                resource_class TEXT NOT NULL,
                task_id TEXT NOT NULL,
                node_id TEXT,
                holder_token TEXT,
                fencing_token INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                reason TEXT,
                evidence_sha256 TEXT,
                created_at REAL NOT NULL
            )
            """)
            cursor.execute(
                "INSERT OR IGNORE INTO resource_admissions "
                "(resource_class, state, fencing_token, updated_at) VALUES ('heavy', 'FREE', 0, ?)",
                (time.time(),),
            )

            # A schema upgrade must not free-run alongside legacy heavy work.
            # Conservatively adopt any pre-existing active heavy tasks into a
            # recovery hold before the scheduler can claim new work.
            from backend.storage.resource_admission import task_requires_heavy
            active_rows = cursor.execute(
                """SELECT id, assigned_knight, execution_id, metadata_json, status
                   FROM tasks WHERE lower(status) IN ('running','leased','verifying','recovery_required')"""
            ).fetchall()
            active_heavy = []
            for active in active_rows:
                try:
                    metadata = json.loads(active["metadata_json"] or "{}")
                    heavy = task_requires_heavy(metadata)
                except (TypeError, ValueError, json.JSONDecodeError):
                    heavy = True
                if heavy:
                    active_heavy.append(active)
            slot = cursor.execute(
                "SELECT * FROM resource_admissions WHERE resource_class='heavy'"
            ).fetchone()
            if active_heavy and slot and slot["state"] == "FREE":
                if len(active_heavy) == 1:
                    active = active_heavy[0]
                    holder = active["execution_id"] or ("legacy:" + active["id"])
                    hold_task_id = active["id"]
                    hold_node = active["assigned_knight"] or "legacy-controller"
                    detail = "legacy_active_heavy_task_requires_owner_recovery"
                else:
                    # One slot cannot represent several already-running jobs.
                    # Keep a synthetic recovery hold until the owner accounts
                    # for every listed task; never silently pick one to release.
                    hold_task_id = "legacy-active-heavy-set"
                    holder = "legacy-active-heavy-set"
                    hold_node = "legacy-controller"
                    detail = json.dumps([
                        {"task_id": row["id"], "status": row["status"],
                         "node_id": row["assigned_knight"], "execution_id": row["execution_id"]}
                        for row in active_heavy
                    ], sort_keys=True, separators=(",", ":"))
                token = int(slot["fencing_token"]) + 1
                now = time.time()
                cursor.execute(
                    """UPDATE resource_admissions SET task_id=?,node_id=?,holder_token=?,
                       fencing_token=?,state='RECOVERY_REQUIRED',acquired_at=?,updated_at=?,
                       release_reason=? WHERE resource_class='heavy' AND state='FREE'""",
                    (hold_task_id, hold_node, holder, token, now, now, detail[:300]),
                )
                cursor.execute(
                    """INSERT INTO resource_admission_events
                       (event_id,resource_class,task_id,node_id,holder_token,fencing_token,
                        event_type,reason,evidence_sha256,created_at)
                       VALUES (?,?,?,?,?,?,?,?,NULL,?)""",
                    (uuid4().hex, "heavy", hold_task_id, hold_node, holder, token,
                     "LEGACY_RECOVERY_HOLD", detail[:300], now),
                )
            elif active_heavy and slot and slot["state"] in ("HELD", "WAITING_APPROVAL", "RECOVERY_REQUIRED"):
                if any(row["id"] != slot["task_id"] for row in active_heavy):
                    details = json.dumps([
                        {"task_id": row["id"], "status": row["status"],
                         "node_id": row["assigned_knight"], "execution_id": row["execution_id"]}
                        for row in active_heavy
                    ], sort_keys=True, separators=(",", ":"))
                    cursor.execute(
                        """UPDATE resource_admissions SET state='RECOVERY_REQUIRED',updated_at=?,
                           release_reason=? WHERE resource_class='heavy'""",
                        (time.time(), ("legacy_active_heavy_conflict:" + details)[:300]),
                    )
                    cursor.execute(
                        """INSERT INTO resource_admission_events
                           (event_id,resource_class,task_id,node_id,holder_token,fencing_token,
                            event_type,reason,evidence_sha256,created_at)
                           VALUES (?,?,?,?,?,?,?,?,NULL,?)""",
                        (uuid4().hex, "heavy", slot["task_id"], slot["node_id"], slot["holder_token"],
                         slot["fencing_token"], "LEGACY_RECOVERY_CONFLICT",
                         ("legacy_active_heavy_conflict:" + details)[:300], time.time()),
                    )

            conn.commit()

# Global database instance
db = Database()
