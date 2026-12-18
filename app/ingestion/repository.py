"""Small SQLite persistence adapter for ingestion records and state."""
import json
import sqlite3
from pathlib import Path
from threading import RLock
from app.ingestion.schemas import DocumentRecord, DocumentFragment, IngestionState, IngestionEvent


class SQLiteIngestionRepository:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        with self._connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS ingestion_documents (document_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS ingestion_fragments (fragment_id TEXT PRIMARY KEY, document_id TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS idx_ingestion_fragments_document ON ingestion_fragments(document_id);
            CREATE TABLE IF NOT EXISTS ingestion_states (document_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS ingestion_events (event_id TEXT PRIMARY KEY, document_id TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS idx_ingestion_events_document ON ingestion_events(document_id);
            CREATE TABLE IF NOT EXISTS ingestion_artifacts (document_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
            """)
    def _connect(self):
        db = sqlite3.connect(self.db_path, timeout=15)
        db.row_factory = sqlite3.Row
        return db
    def save_document(self, item: DocumentRecord):
        with self._lock, self._connect() as db:
            db.execute("INSERT OR REPLACE INTO ingestion_documents VALUES (?,?)", (item.document_id, item.model_dump_json()))
    def get_document(self, document_id: str):
        with self._connect() as db:
            row = db.execute("SELECT payload FROM ingestion_documents WHERE document_id=?", (document_id,)).fetchone()
        return DocumentRecord.model_validate_json(row["payload"]) if row else None
    def list_documents(self):
        with self._connect() as db:
            rows = db.execute("SELECT payload FROM ingestion_documents ORDER BY rowid DESC").fetchall()
        return [DocumentRecord.model_validate_json(r["payload"]) for r in rows]
    def find_document_by_source(self, filename: str, sha256: str):
        """Find an already-ingested identical source to make repeated uploads idempotent."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT payload FROM ingestion_documents "
                "WHERE json_extract(payload, '$.filename')=? AND json_extract(payload, '$.sha256')=? "
                "ORDER BY rowid DESC LIMIT 1",
                (filename, sha256),
            ).fetchall()
        return DocumentRecord.model_validate_json(rows[0]["payload"]) if rows else None
    def save_fragments(self, fragments: list[DocumentFragment]):
        with self._lock, self._connect() as db:
            db.executemany("INSERT OR REPLACE INTO ingestion_fragments VALUES (?,?,?)",
                           [(x.fragment_id, x.document_id, x.model_dump_json()) for x in fragments])
    def replace_fragments(self, document_id: str, fragments: list[DocumentFragment]):
        with self._lock, self._connect() as db:
            db.execute("DELETE FROM ingestion_fragments WHERE document_id=?", (document_id,))
            db.executemany("INSERT INTO ingestion_fragments VALUES (?,?,?)",
                           [(x.fragment_id, x.document_id, x.model_dump_json()) for x in fragments])
    def get_fragments(self, document_id: str):
        with self._connect() as db:
            rows = db.execute("SELECT payload FROM ingestion_fragments WHERE document_id=? ORDER BY json_extract(payload,'$.order')", (document_id,)).fetchall()
        return [DocumentFragment.model_validate_json(r["payload"]) for r in rows]
    def save_state(self, state: IngestionState):
        with self._lock, self._connect() as db:
            db.execute("INSERT OR REPLACE INTO ingestion_states VALUES (?,?)", (state.document_id, state.model_dump_json()))
    def get_state(self, document_id: str):
        with self._connect() as db:
            row = db.execute("SELECT payload FROM ingestion_states WHERE document_id=?", (document_id,)).fetchone()
        return IngestionState.model_validate_json(row["payload"]) if row else None
    def add_event(self, event: IngestionEvent):
        with self._lock, self._connect() as db:
            db.execute("INSERT INTO ingestion_events VALUES (?,?,?)", (event.event_id, event.document_id, event.model_dump_json()))
    def get_events(self, document_id: str):
        with self._connect() as db:
            rows = db.execute("SELECT payload FROM ingestion_events WHERE document_id=? ORDER BY rowid", (document_id,)).fetchall()
        return [IngestionEvent.model_validate_json(r["payload"]) for r in rows]

    def save_artifacts(self, document_id: str, artifacts: dict):
        with self._lock, self._connect() as db:
            db.execute("INSERT OR REPLACE INTO ingestion_artifacts VALUES (?,?)",
                       (document_id, json.dumps(artifacts, ensure_ascii=False, default=str)))
    def get_artifacts(self, document_id: str):
        with self._connect() as db:
            row = db.execute("SELECT payload FROM ingestion_artifacts WHERE document_id=?", (document_id,)).fetchone()
        return json.loads(row["payload"]) if row else {}
