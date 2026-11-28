"""
JARVIS Document and Attachment Persistence Store (Phase 4 Task 2).

Manages persistent SQLite storage and filesystem caching for:
1. Documents (table `documents` + `document_chunks` with FTS5 lexical ranking).
2. Attachments (table `attachments` + filesystem image storage under data/attachments/<session>/).
3. Quota management: 25 MB per file limit, 100 MB total directory cap with LRU eviction.
"""

import base64
import logging
import os
import re
import sqlite3
import time
import uuid
from typing import Any, List, Optional

from app.memory.unified_memory import get_connection

logger = logging.getLogger("jarvis-document-store")

# ── Storage Configuration ─────────────────────────────────────
DEFAULT_ATTACHMENTS_BASE = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "data", "attachments")
)
ATTACHMENTS_DIR = os.getenv("JARVIS_ATTACHMENTS_DIR", DEFAULT_ATTACHMENTS_BASE)
MAX_FILE_BYTES = int(os.getenv("ATTACHMENT_MAX_FILE_BYTES", str(25 * 1024 * 1024)))    # 25 MB
MAX_TOTAL_BYTES = int(os.getenv("ATTACHMENT_MAX_TOTAL_BYTES", str(100 * 1024 * 1024))) # 100 MB


def get_attachments_dir() -> str:
    """Return effective attachments directory, ensuring it exists."""
    d = os.getenv("JARVIS_ATTACHMENTS_DIR", DEFAULT_ATTACHMENTS_BASE)
    os.makedirs(d, exist_ok=True)
    return d


def init_document_store_db(conn: Optional[sqlite3.Connection] = None) -> None:
    """Create documents, document_chunks, and attachments tables and indexes."""
    should_close = False
    if conn is None:
        conn = get_connection()
        should_close = True

    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS documents (
            id             TEXT PRIMARY KEY,
            session_id     TEXT NOT NULL,
            filename       TEXT NOT NULL,
            mime           TEXT,
            classification TEXT,
            text           TEXT,
            created_at     TEXT NOT NULL,
            size_bytes     INTEGER DEFAULT 0
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_documents_session ON documents(session_id)")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS document_chunks (
            id         TEXT PRIMARY KEY,
            doc_id     TEXT NOT NULL,
            idx        INTEGER NOT NULL,
            section    TEXT,
            text       TEXT
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_chunks_doc_id ON document_chunks(doc_id)")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS attachments (
            id          TEXT PRIMARY KEY,
            session_id  TEXT NOT NULL,
            kind        TEXT NOT NULL,
            filename    TEXT NOT NULL,
            path        TEXT NOT NULL,
            created_at  TEXT NOT NULL,
            size_bytes  INTEGER DEFAULT 0
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_attachments_session ON attachments(session_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_attachments_kind ON attachments(kind)")

    # FTS5 on document_chunks
    try:
        cursor.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS document_chunks_fts USING fts5(
                text,
                section,
                content='document_chunks',
                content_rowid='rowid'
            )
        """)
        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS doc_chunks_ai AFTER INSERT ON document_chunks BEGIN
                INSERT INTO document_chunks_fts(rowid, text, section) VALUES (new.rowid, new.text, coalesce(new.section, ''));
            END;
        """)
        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS doc_chunks_ad AFTER DELETE ON document_chunks BEGIN
                INSERT INTO document_chunks_fts(document_chunks_fts, rowid, text, section) VALUES('delete', old.rowid, old.text, coalesce(old.section, ''));
            END;
        """)
        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS doc_chunks_au AFTER UPDATE ON document_chunks BEGIN
                INSERT INTO document_chunks_fts(document_chunks_fts, rowid, text, section) VALUES('delete', old.rowid, old.text, coalesce(old.section, ''));
                INSERT INTO document_chunks_fts(rowid, text, section) VALUES (new.rowid, new.text, coalesce(new.section, ''));
            END;
        """)
    except Exception as e:
        logger.warning(f"[document_store] FTS5 not available for document_chunks: {e}")

    conn.commit()
    if should_close:
        conn.close()


def prune_attachment_storage(max_total_bytes: int = MAX_TOTAL_BYTES) -> None:
    """Enforce the directory storage quota by removing oldest attachment files if needed."""
    base_dir = get_attachments_dir()
    if not os.path.exists(base_dir):
        return

    file_entries = []
    total_size = 0
    for root, _, files in os.walk(base_dir):
        for f in files:
            fp = os.path.join(root, f)
            try:
                stat = os.stat(fp)
                total_size += stat.st_size
                file_entries.append((stat.st_mtime, stat.st_size, fp))
            except OSError:
                pass

    if total_size <= max_total_bytes:
        return

    # Sort oldest first
    file_entries.sort(key=lambda x: x[0])
    for mtime, size, fp in file_entries:
        try:
            os.remove(fp)
            total_size -= size
            logger.info(f"[document_store] Evicted old attachment: {fp} (freed {size} bytes)")
            if total_size <= max_total_bytes:
                break
        except OSError:
            pass


def save_attachment_file(session_id: str, filename: str, contents: bytes, kind: str = "image") -> str:
    """
    Saves attachment bytes to disk under data/attachments/<session>/,
    enforces 25MB file limit and 100MB total directory quota, and records metadata in DB.
    Returns relative/absolute path to stored file.
    """
    if len(contents) > MAX_FILE_BYTES:
        raise ValueError(f"Attachment exceeds maximum allowed size of {MAX_FILE_BYTES} bytes.")

    prune_attachment_storage(MAX_TOTAL_BYTES - len(contents))

    base_dir = get_attachments_dir()
    clean_session = re.sub(r"[^\w\-]", "_", session_id)
    session_dir = os.path.join(base_dir, clean_session)
    os.makedirs(session_dir, exist_ok=True)

    clean_name = os.path.basename(filename.replace("\\", "/"))
    clean_name = re.sub(r"[^\w\.\-\s]", "_", clean_name) or f"attachment_{int(time.time())}"
    file_path = os.path.join(session_dir, clean_name)

    with open(file_path, "wb") as f:
        f.write(contents)

    # Record in database
    conn = get_connection()
    init_document_store_db(conn)
    cursor = conn.cursor()
    att_id = str(uuid.uuid4())
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    cursor.execute("""
        INSERT INTO attachments (id, session_id, kind, filename, path, created_at, size_bytes)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (att_id, session_id, kind, clean_name, file_path, now_iso, len(contents)))
    conn.commit()
    conn.close()

    return file_path


def save_document(
    session_id: str,
    filename: str,
    text: str,
    classification: str = "General Document",
    mime: Optional[str] = None,
    chunks: Optional[List[Any]] = None,
    size_bytes: int = 0,
) -> str:
    """Persist a document and its section chunks to SQLite."""
    conn = get_connection()
    init_document_store_db(conn)
    cursor = conn.cursor()

    doc_id = str(uuid.uuid4())
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    cursor.execute("""
        INSERT INTO documents (id, session_id, filename, mime, classification, text, created_at, size_bytes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (doc_id, session_id, filename, mime, classification, text, now_iso, size_bytes or len(text)))

    if not chunks and text:
        try:
            from app.tools.document_intelligence import chunk_document
            chunks = chunk_document(text)
        except Exception as e:
            logger.warning(f"[document_store] Auto-chunking failed: {e}")

    if chunks:
        chunk_rows = []
        for c in chunks:
            c_idx = getattr(c, "chunk_index", 0) if hasattr(c, "chunk_index") else c.get("chunk_index", 0)
            c_sec = getattr(c, "section_title", "General") if hasattr(c, "section_title") else c.get("section_title", "General")
            c_text = getattr(c, "text", "") if hasattr(c, "text") else c.get("text", "")
            chunk_rows.append((str(uuid.uuid4()), doc_id, c_idx, c_sec, c_text))
        cursor.executemany("""
            INSERT INTO document_chunks (id, doc_id, idx, section, text)
            VALUES (?, ?, ?, ?, ?)
        """, chunk_rows)

    conn.commit()
    conn.close()
    return doc_id


def get_latest_attachment(session_id: str, kind: str) -> Optional[dict]:
    """Retrieve the newest attachment of a given kind for the session."""
    conn = get_connection()
    init_document_store_db(conn)
    cursor = conn.cursor()

    if kind == "image":
        cursor.execute("""
            SELECT * FROM attachments
            WHERE session_id = ? AND kind = 'image'
            ORDER BY created_at DESC LIMIT 1
        """, (session_id,))
        row = cursor.fetchone()
        conn.close()
        if not row:
            return None

        file_path = row["path"]
        if not os.path.exists(file_path):
            return None

        try:
            with open(file_path, "rb") as f:
                b_data = f.read()
            b64 = base64.b64encode(b_data).decode("ascii")
            ext = os.path.splitext(row["filename"])[1].lower()
            mime = "image/png"
            if ext in (".jpg", ".jpeg"):
                mime = "image/jpeg"
            elif ext == ".webp":
                mime = "image/webp"

            return {
                "filename": row["filename"],
                "base64_data": b64,
                "media_type": mime,
                "stored_at": time.time(),
                "path": file_path,
            }
        except Exception as e:
            logger.error(f"[document_store] Error reading image attachment: {e}")
            return None

    elif kind == "document":
        cursor.execute("""
            SELECT * FROM documents
            WHERE session_id = ?
            ORDER BY created_at DESC LIMIT 1
        """, (session_id,))
        doc_row = cursor.fetchone()
        if not doc_row:
            conn.close()
            return None

        doc_id = doc_row["id"]
        cursor.execute("""
            SELECT * FROM document_chunks
            WHERE doc_id = ?
            ORDER BY idx ASC
        """, (doc_id,))
        chunk_rows = cursor.fetchall()
        conn.close()

        # Reconstruct chunks
        from app.tools.document_intelligence import DocumentChunk
        chunks = []
        for cr in chunk_rows:
            chunks.append(DocumentChunk(
                chunk_index=cr["idx"],
                section_title=cr["section"] or "General",
                page_number=None,
                text=cr["text"],
                char_start=0,
                char_end=len(cr["text"]),
            ))

        return {
            "id": doc_id,
            "filename": doc_row["filename"],
            "classification": doc_row["classification"],
            "text": doc_row["text"],
            "chunks": chunks,
            "stored_at": time.time(),
        }

    conn.close()
    return None


def get_documents_for_session(session_id: str, limit: int = 5) -> list[dict]:
    """Retrieve all persisted documents for the session, up to limit."""
    conn = get_connection()
    init_document_store_db(conn)
    cursor = conn.cursor()

    cursor.execute("""
        SELECT * FROM documents
        WHERE session_id = ?
        ORDER BY created_at DESC LIMIT ?
    """, (session_id, limit))
    doc_rows = cursor.fetchall()

    docs = []
    from app.tools.document_intelligence import DocumentChunk
    for dr in doc_rows:
        doc_id = dr["id"]
        cursor.execute("""
            SELECT * FROM document_chunks
            WHERE doc_id = ?
            ORDER BY idx ASC
        """, (doc_id,))
        chunk_rows = cursor.fetchall()
        chunks = [
            DocumentChunk(
                chunk_index=cr["idx"],
                section_title=cr["section"] or "General",
                page_number=None,
                text=cr["text"],
                char_start=0,
                char_end=len(cr["text"]),
            )
            for cr in chunk_rows
        ]
        docs.append({
            "id": doc_id,
            "filename": dr["filename"],
            "classification": dr["classification"],
            "text": dr["text"],
            "chunks": chunks,
            "stored_at": time.time(),
        })

    conn.close()
    return docs


def search_document_chunks_fts(
    doc_id: str,
    query: str,
    top_k: int = 4,
) -> list[Any]:
    """
    Search chunks for a given document using FTS5 BM25 ranking.
    Returns list of DocumentChunk instances.
    """
    stopwords = {
        "what", "is", "the", "in", "a", "an", "and", "or", "of", "to", "for",
        "on", "with", "at", "by", "from", "how", "why", "does", "do", "can",
        "this", "that", "these", "those", "tell", "me", "about", "explain",
    }
    raw_tokens = re.findall(r"\w+", query.lower())
    meaningful = [w for w in raw_tokens if w not in stopwords and len(w) > 2]
    tokens = meaningful if meaningful else raw_tokens

    from app.tools.document_intelligence import DocumentChunk

    conn = get_connection()
    cursor = conn.cursor()
    chunks = []

    if tokens:
        fts_expr = " OR ".join(f"{t}*" for t in tokens)
        try:
            sql = """
                SELECT c.*, bm25(document_chunks_fts) as rank
                FROM document_chunks c
                JOIN document_chunks_fts f ON c.rowid = f.rowid
                WHERE document_chunks_fts MATCH ? AND c.doc_id = ?
                ORDER BY rank ASC
                LIMIT ?
            """
            cursor.execute(sql, (fts_expr, doc_id, top_k))
            for cr in cursor.fetchall():
                chunks.append(DocumentChunk(
                    chunk_index=cr["idx"],
                    section_title=cr["section"] or "General",
                    page_number=None,
                    text=cr["text"],
                    char_start=0,
                    char_end=len(cr["text"]),
                ))
        except Exception as e:
            logger.warning(f"[document_store] FTS chunk search failed: {e}")
            chunks = []

    if not chunks:
        # Fallback to first top_k chunks
        cursor.execute("SELECT * FROM document_chunks WHERE doc_id = ? ORDER BY idx ASC LIMIT ?", (doc_id, top_k))
        for cr in cursor.fetchall():
            chunks.append(DocumentChunk(
                chunk_index=cr["idx"],
                section_title=cr["section"] or "General",
                page_number=None,
                text=cr["text"],
                char_start=0,
                char_end=len(cr["text"]),
            ))

    conn.close()
    return chunks
