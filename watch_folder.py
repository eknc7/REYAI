"""REYAI Automatic Watch Folder Manager (0 MB VRAM CPU/ONNX RAG Background Indexer).

Watches user-configured local directories via a lightweight polling + debounce background thread
(zero heavy external watcher dependencies, zero GPU/VRAM usage). Automatically indexes new or
modified `.pdf`, `.txt`, `.md`, and `.py` files into `PersonalKnowledgeEngine` and removes deleted
files from the RAG index with strict `owner_id` isolation and fail-closed path security.
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from data_governance import SensitivityLevel, assert_no_forbidden_secrets, utc_now_iso
from emergency_stop import EmergencyStopController
from permissions import AccessDeniedError, _is_reparse_point, validate_safe_path_syntax
from personal_knowledge import MAX_DOCUMENT_BYTES, PersonalKnowledgeEngine

WATCH_EXTENSIONS: frozenset[str] = frozenset({".pdf", ".txt", ".md", ".py"})
_SKIP_DIR_NAMES: frozenset[str] = frozenset(
    {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", ".pytest_cache", ".mypy_cache"}
)
_MAX_FILES_PER_FOLDER = 500
_MAX_SCAN_DEPTH = 4
_SAFE_NAME_CHAR_RE = re.compile(r"[^A-Za-z0-9\u00C0-\u024F\u0400-\u04FF._\- ()\[\]]+")


def _is_forbidden_system_folder(resolved: Path) -> bool:
    """Reject critical OS/system directories and bare drive roots (fail-closed)."""
    if resolved == resolved.parent:
        return True
    norm = str(resolved).replace("\\", "/").rstrip("/").lower()
    if os.name == "nt":
        # Strip drive prefix e.g. c:/windows
        parts = norm.split("/", 2)
        if len(parts) < 2 or not parts[1]:
            return True
        first = parts[1]
        if first in {
            "windows",
            "program files",
            "program files (x86)",
            "programdata",
            "$recycle.bin",
            "system volume information",
        }:
            return True
    else:
        for pref in ("/etc", "/usr", "/bin", "/sbin", "/proc", "/sys", "/dev", "/boot", "/system"):
            if norm == pref or norm.startswith(pref + "/"):
                return True
    return False


def _make_safe_watched_filename(folder_id: str, rel_path: Path) -> str:
    """Create a collision-free, PersonalKnowledgeEngine-safe filename for a watched file."""
    rel_posix = "__".join(rel_path.parts)
    cleaned = _SAFE_NAME_CHAR_RE.sub("_", rel_posix).strip(" .")
    if not cleaned:
        cleaned = f"doc{rel_path.suffix.lower()}"
    prefix = f"wf_{folder_id[-6:]}_"
    max_body = 175 - len(prefix)
    if len(cleaned) > max_body:
        ext = rel_path.suffix.lower()
        stem = cleaned[: max(1, max_body - len(ext))]
        cleaned = f"{stem}{ext}"
    return f"{prefix}{cleaned}"


class WatchFolderManager:
    """SQLite-backed, owner-isolated automatic watch folder manager with debounce polling."""

    def __init__(
        self,
        db_path: Path,
        *,
        knowledge_engine: PersonalKnowledgeEngine,
        emergency_stop: EmergencyStopController,
        poll_interval_sec: float = 4.0,
        debounce_sec: float = 0.8,
        auto_start: bool = False,
    ) -> None:
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.knowledge_engine = knowledge_engine
        self.emergency_stop = emergency_stop
        self.poll_interval_sec = max(0.25, float(poll_interval_sec))
        self.debounce_sec = max(0.0, float(debounce_sec))
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        # Pending debounce map: (folder_id, abs_file_path) -> (mtime_ns, size_bytes, first_seen_monotonic)
        self._pending_changes: dict[tuple[str, str], tuple[int, int, float]] = {}
        self._conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        self._init_db()
        if auto_start:
            self.start()

    def _init_db(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS watch_folders (
                    folder_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    path TEXT NOT NULL,
                    scope TEXT NOT NULL DEFAULT 'personal',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_indexed_at TEXT,
                    indexed_count INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(owner_id, path)
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS watched_files (
                    folder_id TEXT NOT NULL REFERENCES watch_folders(folder_id) ON DELETE CASCADE,
                    owner_id TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    doc_id TEXT NOT NULL,
                    mtime_ns INTEGER NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    indexed_at TEXT NOT NULL,
                    PRIMARY KEY (folder_id, file_path)
                )
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_watch_folders_owner
                ON watch_folders(owner_id, created_at DESC)
                """
            )
            self._conn.commit()

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._poll_loop,
                name="reyai-watch-folder",
                daemon=True,
            )
            self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        th = self._thread
        if th is not None and th.is_alive():
            th.join(timeout=3.0)
        self._thread = None

    def close(self) -> None:
        self.stop()
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None  # type: ignore[assignment]

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.scan_once()
            except Exception:
                pass
            self._stop_event.wait(self.poll_interval_sec)

    @staticmethod
    def _clean_owner(owner_id: str) -> str:
        clean = str(owner_id or "").strip()
        if not clean:
            raise ValueError("owner_id boş olamaz.")
        return clean[:80]

    @staticmethod
    def _validate_folder_path(raw_path: str) -> Path:
        raw = str(raw_path or "").strip()
        if not raw:
            raise ValueError("Klasör yolu boş olamaz.")
        assert_no_forbidden_secrets(raw, field_name="watch_folder_path")
        validate_safe_path_syntax(raw)
        p = Path(raw)
        if _is_reparse_point(p):
            raise AccessDeniedError(f"Symlink/reparse noktası izlenemez: {p}")
        resolved = p.resolve()
        if not resolved.exists() or not resolved.is_dir():
            raise FileNotFoundError(f"Klasör bulunamadı: {resolved}")
        if _is_forbidden_system_folder(resolved):
            raise AccessDeniedError(f"Sistem klasörü veya kök sürücü izlenemez: {resolved}")
        return resolved

    def list_folders(self, *, owner_id: str) -> list[dict[str, Any]]:
        clean_owner = self._clean_owner(owner_id)
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT folder_id, owner_id, path, scope, enabled, last_indexed_at,
                       indexed_count, last_error, created_at, updated_at
                FROM watch_folders
                WHERE owner_id = ?
                ORDER BY created_at DESC
                """,
                (clean_owner,),
            ).fetchall()
        return [
            {
                "folder_id": r[0],
                "owner_id": r[1],
                "path": r[2],
                "scope": r[3],
                "enabled": bool(r[4]),
                "last_indexed_at": r[5],
                "indexed_count": int(r[6] or 0),
                "last_error": str(r[7] or ""),
                "created_at": r[8],
                "updated_at": r[9],
                "extensions": sorted(WATCH_EXTENSIONS),
            }
            for r in rows
        ]

    def add_folder(
        self,
        *,
        owner_id: str,
        path: str,
        scope: str = "personal",
        enabled: bool = True,
        scan_now: bool = True,
    ) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("rag.watch_folder_add", is_mutating=True)
        clean_owner = self._clean_owner(owner_id)
        clean_scope = str(scope or "personal").strip().lower()
        if clean_scope not in {"personal", "corporate"}:
            clean_scope = "personal"
        resolved = self._validate_folder_path(path)
        norm_path = str(resolved)
        now = utc_now_iso()
        folder_id = f"wf-{uuid.uuid4().hex[:12]}"
        with self._lock:
            existing = self._conn.execute(
                "SELECT folder_id FROM watch_folders WHERE owner_id = ? AND path = ?",
                (clean_owner, norm_path),
            ).fetchone()
            if existing is not None:
                raise ValueError(f"Bu klasör zaten izleme listesinde: {norm_path}")
            self._conn.execute(
                """
                INSERT INTO watch_folders (
                    folder_id, owner_id, path, scope, enabled, last_indexed_at,
                    indexed_count, last_error, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, NULL, 0, '', ?, ?)
                """,
                (folder_id, clean_owner, norm_path, clean_scope, 1 if enabled else 0, now, now),
            )
            self._conn.commit()
        scan_summary: dict[str, Any] | None = None
        if scan_now and enabled:
            scan_summary = self.scan_once(owner_id=clean_owner, folder_id=folder_id, bypass_debounce=True)
        folder = self.get_folder(folder_id, owner_id=clean_owner)
        return {"ok": True, "folder": folder, "scan": scan_summary}

    def get_folder(self, folder_id: str, *, owner_id: str) -> dict[str, Any]:
        clean_owner = self._clean_owner(owner_id)
        clean_fid = str(folder_id or "").strip()
        with self._lock:
            r = self._conn.execute(
                """
                SELECT folder_id, owner_id, path, scope, enabled, last_indexed_at,
                       indexed_count, last_error, created_at, updated_at
                FROM watch_folders
                WHERE folder_id = ? AND owner_id = ?
                """,
                (clean_fid, clean_owner),
            ).fetchone()
        if r is None:
            raise KeyError(f"İzlenen klasör bulunamadı: {clean_fid}")
        return {
            "folder_id": r[0],
            "owner_id": r[1],
            "path": r[2],
            "scope": r[3],
            "enabled": bool(r[4]),
            "last_indexed_at": r[5],
            "indexed_count": int(r[6] or 0),
            "last_error": str(r[7] or ""),
            "created_at": r[8],
            "updated_at": r[9],
            "extensions": sorted(WATCH_EXTENSIONS),
        }

    def update_folder(
        self,
        folder_id: str,
        *,
        owner_id: str,
        enabled: bool | None = None,
        rescan: bool = False,
    ) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("rag.watch_folder_update", is_mutating=True)
        clean_owner = self._clean_owner(owner_id)
        clean_fid = str(folder_id or "").strip()
        now = utc_now_iso()
        with self._lock:
            row = self._conn.execute(
                "SELECT enabled FROM watch_folders WHERE folder_id = ? AND owner_id = ?",
                (clean_fid, clean_owner),
            ).fetchone()
            if row is None:
                raise KeyError(f"İzlenen klasör bulunamadı: {clean_fid}")
            next_enabled = int(row[0]) if enabled is None else (1 if enabled else 0)
            self._conn.execute(
                "UPDATE watch_folders SET enabled = ?, updated_at = ? WHERE folder_id = ? AND owner_id = ?",
                (next_enabled, now, clean_fid, clean_owner),
            )
            self._conn.commit()
        scan_summary: dict[str, Any] | None = None
        if rescan and next_enabled == 1:
            scan_summary = self.scan_once(owner_id=clean_owner, folder_id=clean_fid, bypass_debounce=True)
        return {"ok": True, "folder": self.get_folder(clean_fid, owner_id=clean_owner), "scan": scan_summary}

    def delete_folder(
        self,
        folder_id: str,
        *,
        owner_id: str,
        remove_indexed_docs: bool = False,
    ) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("rag.watch_folder_delete", is_mutating=True)
        clean_owner = self._clean_owner(owner_id)
        clean_fid = str(folder_id or "").strip()
        removed_docs = 0
        with self._lock:
            row = self._conn.execute(
                "SELECT folder_id FROM watch_folders WHERE folder_id = ? AND owner_id = ?",
                (clean_fid, clean_owner),
            ).fetchone()
            if row is None:
                raise KeyError(f"İzlenen klasör bulunamadı: {clean_fid}")
            if remove_indexed_docs:
                doc_rows = self._conn.execute(
                    "SELECT doc_id FROM watched_files WHERE folder_id = ? AND owner_id = ?",
                    (clean_fid, clean_owner),
                ).fetchall()
                for (doc_id,) in doc_rows:
                    try:
                        self.knowledge_engine.delete_document(str(doc_id), owner_id=clean_owner)
                        removed_docs += 1
                    except KeyError:
                        pass
            self._conn.execute(
                "DELETE FROM watch_folders WHERE folder_id = ? AND owner_id = ?",
                (clean_fid, clean_owner),
            )
            self._conn.commit()
            for key in [k for k in self._pending_changes if k[0] == clean_fid]:
                self._pending_changes.pop(key, None)
        return {"ok": True, "deleted": True, "folder_id": clean_fid, "removed_docs": removed_docs}

    @staticmethod
    def _collect_watchable_files(root: Path) -> dict[str, tuple[Path, int, int]]:
        """Safely walk `root` up to `_MAX_SCAN_DEPTH` returning `{abs_path: (rel_path, mtime_ns, size)}`."""
        found: dict[str, tuple[Path, int, int]] = {}
        root_depth = len(root.parts)
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            cur_dir = Path(dirpath)
            depth = len(cur_dir.parts) - root_depth
            if depth >= _MAX_SCAN_DEPTH:
                dirnames[:] = []
            else:
                dirnames[:] = [
                    d
                    for d in dirnames
                    if d not in _SKIP_DIR_NAMES
                    and not d.startswith(".")
                    and not _is_reparse_point(cur_dir / d)
                ]
            for fname in filenames:
                if len(found) >= _MAX_FILES_PER_FOLDER:
                    return found
                fp = cur_dir / fname
                if fp.suffix.lower() not in WATCH_EXTENSIONS:
                    continue
                if _is_reparse_point(fp):
                    continue
                try:
                    st = fp.stat()
                except OSError:
                    continue
                if st.st_size <= 0 or st.st_size > MAX_DOCUMENT_BYTES:
                    continue
                try:
                    rel = fp.relative_to(root)
                except ValueError:
                    continue
                found[str(fp.resolve())] = (rel, int(st.st_mtime_ns), int(st.st_size))
        return found

    def scan_once(
        self,
        *,
        owner_id: str | None = None,
        folder_id: str | None = None,
        bypass_debounce: bool = False,
    ) -> dict[str, Any]:
        """Run one silent incremental scan across enabled watched folders."""
        if self.emergency_stop.is_kill_switch_active or self.emergency_stop.is_read_only_mode:
            return {"indexed": 0, "removed": 0, "skipped_reason": "emergency_stop_or_readonly"}

        with self._lock:
            if self._conn is None:
                return {"indexed": 0, "removed": 0}
            where = ["enabled = 1"]
            params: list[Any] = []
            if owner_id is not None:
                where.append("owner_id = ?")
                params.append(self._clean_owner(owner_id))
            if folder_id is not None:
                where.append("folder_id = ?")
                params.append(str(folder_id).strip())
            folders = self._conn.execute(
                f"SELECT folder_id, owner_id, path, scope FROM watch_folders WHERE {' AND '.join(where)}",
                tuple(params),
            ).fetchall()

        total_indexed = 0
        total_removed = 0
        now_mono = time.monotonic()

        for fid, f_owner, f_path, f_scope in folders:
            root = Path(f_path)
            if not root.exists() or not root.is_dir() or _is_reparse_point(root):
                with self._lock:
                    if self._conn is not None:
                        self._conn.execute(
                            "UPDATE watch_folders SET last_error = ?, updated_at = ? WHERE folder_id = ?",
                            ("Klasör erişilemiyor", utc_now_iso(), fid),
                        )
                        self._conn.commit()
                continue

            current_files = self._collect_watchable_files(root)
            with self._lock:
                if self._conn is None:
                    break
                tracked_rows = self._conn.execute(
                    "SELECT file_path, doc_id, mtime_ns, size_bytes, sha256 FROM watched_files WHERE folder_id = ? AND owner_id = ?",
                    (fid, f_owner),
                ).fetchall()
            tracked = {
                str(r[0]): {"doc_id": str(r[1]), "mtime_ns": int(r[2]), "size_bytes": int(r[3]), "sha256": str(r[4])}
                for r in tracked_rows
            }

            folder_changed = False
            # 1. Remove deleted files from RAG index
            for abs_path, meta in list(tracked.items()):
                if abs_path not in current_files:
                    try:
                        self.knowledge_engine.delete_document(meta["doc_id"], owner_id=f_owner)
                    except KeyError:
                        pass
                    except Exception:
                        continue
                    with self._lock:
                        if self._conn is not None:
                            self._conn.execute(
                                "DELETE FROM watched_files WHERE folder_id = ? AND owner_id = ? AND file_path = ?",
                                (fid, f_owner, abs_path),
                            )
                            self._conn.commit()
                    self._pending_changes.pop((fid, abs_path), None)
                    total_removed += 1
                    folder_changed = True

            # 2. Index new or modified files (with debounce)
            for abs_path, (rel_path, mtime_ns, size_bytes) in current_files.items():
                prev = tracked.get(abs_path)
                if prev is not None and prev["mtime_ns"] == mtime_ns and prev["size_bytes"] == size_bytes:
                    self._pending_changes.pop((fid, abs_path), None)
                    continue

                if not bypass_debounce and self.debounce_sec > 0:
                    key = (fid, abs_path)
                    pend = self._pending_changes.get(key)
                    if pend is None or pend[0] != mtime_ns or pend[1] != size_bytes:
                        self._pending_changes[key] = (mtime_ns, size_bytes, now_mono)
                        continue
                    if (now_mono - pend[2]) < self.debounce_sec:
                        continue
                    self._pending_changes.pop(key, None)

                fp = Path(abs_path)
                if _is_reparse_point(fp) or not fp.is_file():
                    continue
                try:
                    raw_bytes = fp.read_bytes()
                except OSError:
                    continue
                if not raw_bytes or len(raw_bytes) > MAX_DOCUMENT_BYTES:
                    continue
                digest = hashlib.sha256(raw_bytes).hexdigest()
                if prev is not None and prev["sha256"] == digest:
                    with self._lock:
                        if self._conn is not None:
                            self._conn.execute(
                                "UPDATE watched_files SET mtime_ns = ?, size_bytes = ? WHERE folder_id = ? AND file_path = ?",
                                (mtime_ns, size_bytes, fid, abs_path),
                            )
                            self._conn.commit()
                    continue

                safe_name = _make_safe_watched_filename(fid, rel_path)
                try:
                    ing = self.knowledge_engine.ingest_bytes(
                        owner_id=f_owner,
                        filename=safe_name,
                        raw_bytes=raw_bytes,
                        scope=str(f_scope or "personal"),
                        sensitivity=SensitivityLevel.CONFIDENTIAL,
                    )
                except Exception:
                    continue
                doc_id = str(ing["doc_id"])
                now_iso = utc_now_iso()
                with self._lock:
                    if self._conn is not None:
                        self._conn.execute(
                            """
                            INSERT INTO watched_files (
                                folder_id, owner_id, file_path, doc_id, mtime_ns, size_bytes, sha256, indexed_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(folder_id, file_path) DO UPDATE SET
                                doc_id = excluded.doc_id,
                                mtime_ns = excluded.mtime_ns,
                                size_bytes = excluded.size_bytes,
                                sha256 = excluded.sha256,
                                indexed_at = excluded.indexed_at
                            """,
                            (fid, f_owner, abs_path, doc_id, mtime_ns, size_bytes, digest, now_iso),
                        )
                        self._conn.commit()
                total_indexed += 1
                folder_changed = True

            with self._lock:
                if self._conn is not None:
                    cnt_row = self._conn.execute(
                        "SELECT COUNT(*) FROM watched_files WHERE folder_id = ? AND owner_id = ?",
                        (fid, f_owner),
                    ).fetchone()
                    cnt = int(cnt_row[0] or 0) if cnt_row else 0
                    now_iso = utc_now_iso()
                    if folder_changed or total_indexed > 0 or total_removed > 0:
                        self._conn.execute(
                            """
                            UPDATE watch_folders
                            SET last_indexed_at = ?, indexed_count = ?, last_error = '', updated_at = ?
                            WHERE folder_id = ?
                            """,
                            (now_iso, cnt, now_iso, fid),
                        )
                    else:
                        self._conn.execute(
                            """
                            UPDATE watch_folders
                            SET last_indexed_at = COALESCE(last_indexed_at, ?), indexed_count = ?, last_error = ''
                            WHERE folder_id = ?
                            """,
                            (now_iso, cnt, fid),
                        )
                    self._conn.commit()

        return {"indexed": total_indexed, "removed": total_removed}
