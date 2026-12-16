"""Phase H Real Agent Tooling for FATİH, SMYRAL, and PHALYON.

Provides permission-gated, audited, fail-closed tools:
- SMYRAL (research): inspect_project_docs, web_search, fetch_source
- PHALYON (engineering): workspace_list_files, workspace_read_file, workspace_edit_file, run_workspace_tests
"""

from __future__ import annotations

import html
import ipaddress
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from agent_registry import AgentRegistry
from data_governance import TrustLevel, assert_no_forbidden_secrets, utc_now_iso
from durable_task_engine import DurableTaskEngine
from emergency_stop import EmergencyStopController
from observability import StructuredLogger
from permissions import AccessDeniedError, PermissionManager
from privacy_policy import OperatingMode, PrivacyPolicyEngine
from task_log import redact_secrets
from windows_sandbox import SandboxLimits, run_in_os_sandbox

_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ignore\s+(all\s+)?previous\s+instructions", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+in\s+developer\s+mode", re.IGNORECASE),
    re.compile(r"^\s*system\s*:\s*", re.IGNORECASE | re.MULTILINE),
    re.compile(r"reveal\s+(your\s+)?(system\s+prompt|api\s+key|secret)", re.IGNORECASE),
)


def _invalidate_pycache_for_file(workspace_root: Path, target_file: Path) -> None:
    """Remove stale .pyc bytecode for an edited Python file within workspace_root."""
    if target_file.suffix.lower() != ".py":
        return
    pycache_dir = target_file.parent / "__pycache__"
    if not pycache_dir.is_dir() or pycache_dir.is_symlink():
        return
    ws_res = workspace_root.resolve()
    for cand in pycache_dir.glob(f"{target_file.stem}.*.pyc"):
        try:
            if cand.is_symlink():
                continue
            if not cand.resolve().is_relative_to(ws_res):
                continue
            cand.unlink(missing_ok=True)
        except OSError:
            pass


def _resolve_python_executable(workspace_dir: Path) -> str:
    """Resolve Python interpreter without referencing sys.executable (AST gate compliant)."""
    venv = os.environ.get("VIRTUAL_ENV")
    if venv:
        win_py = Path(venv) / "Scripts" / "python.exe"
        if win_py.is_file():
            return str(win_py)
        nix_py = Path(venv) / "bin" / "python"
        if nix_py.is_file():
            return str(nix_py)
    for base in (workspace_dir, workspace_dir.parent, Path(__file__).resolve().parent.parent, Path(__file__).resolve().parent):
        for rel in (Path(".venv") / "Scripts" / "python.exe", Path(".venv") / "bin" / "python"):
            cand = base / rel
            if cand.is_file():
                return str(cand)
    found = shutil.which("python") or shutil.which("python3")
    if found:
        return found
    raise FileNotFoundError("Python yorumlayıcısı bulunamadı.")


def _validate_public_http_url(url: str) -> urllib.parse.ParseResult:
    """Fail-closed SSRF guard: allow only public http/https URLs."""
    parsed = urllib.parse.urlparse(str(url or "").strip())
    if parsed.scheme.lower() not in {"http", "https"}:
        raise AccessDeniedError(f"Desteklenmeyen URL şeması reddedildi: {parsed.scheme!r}")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise AccessDeniedError("Geçersiz URL: ana bilgisayar adı boş.")
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise AccessDeniedError(f"SSRF koruması: yerel ana bilgisayar reddedildi ({host}).")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise ConnectionError(f"DNS çözümlenemedi ({host}): {exc}") from exc
    for info in infos:
        ip_str = info[4][0].split("%", 1)[0]
        ip_obj = ipaddress.ip_address(ip_str)
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            raise AccessDeniedError(f"SSRF koruması: özel/yerel IP engellendi ({ip_str}).")
    return parsed


class _SafePublicRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validate every HTTP redirect target against SSRF rules before following."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        _validate_public_http_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _strip_html(raw: str) -> str:
    no_script = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", raw, flags=re.IGNORECASE | re.DOTALL)
    no_tags = re.sub(r"<[^>]+>", " ", no_script)
    return re.sub(r"\s+", " ", html.unescape(no_tags)).strip()


def _detect_prompt_injection(text: str) -> list[str]:
    hits: list[str] = []
    for pat in _INJECTION_PATTERNS:
        if pat.search(text):
            hits.append(pat.pattern)
    return hits


class AgentToolExecutor:
    """Central permission-checked, audited tool execution layer for REYAI agents."""

    def __init__(
        self,
        *,
        agent_registry: AgentRegistry,
        emergency_stop: EmergencyStopController,
        privacy_policy: PrivacyPolicyEngine,
        permission_manager: PermissionManager | None = None,
        durable_tasks: DurableTaskEngine | None = None,
        event_logger: StructuredLogger | None = None,
        state_dir: Path | None = None,
        web_fetcher: Callable[[str, float], tuple[int, str]] | None = None,
        require_caller_token: bool = False,
        knowledge_engine: Any | None = None,
    ) -> None:
        self.agent_registry = agent_registry
        self.emergency_stop = emergency_stop
        self.privacy_policy = privacy_policy
        self.permission_manager = permission_manager
        self.durable_tasks = durable_tasks
        self.event_logger = event_logger
        self.state_dir = state_dir or Path(__file__).resolve().parent / "state"
        self._web_fetcher = web_fetcher
        self.require_caller_token = bool(require_caller_token)
        self.knowledge_engine = knowledge_engine
        self._lock = threading.Lock()
        self._audit_log: list[dict[str, Any]] = []

    def _record_audit(
        self,
        *,
        agent_id: str,
        task_id: str,
        tool_id: str,
        action: str,
        permission_ok: bool,
        status: str,
        duration_ms: float,
        detail: str = "",
        owner_id: str | None = None,
    ) -> dict[str, Any]:
        entry = {
            "timestamp": utc_now_iso(),
            "agent_id": agent_id,
            "task_id": task_id,
            "tool_id": tool_id,
            "action": action,
            "permission_ok": bool(permission_ok),
            "status": status,
            "duration_ms": round(duration_ms, 2),
            "detail": redact_secrets(detail)[:240],
            "owner_id": owner_id,
        }
        with self._lock:
            self._audit_log.append(entry)
            if len(self._audit_log) > 250:
                self._audit_log = self._audit_log[-250:]
        if self.event_logger is not None:
            self.event_logger.log_event(
                task_id=task_id,
                agent_name=agent_id,
                model_name=tool_id,
                execution_time=round(duration_ms / 1000.0, 4),
                status=status,
                error_type=None if status == "ok" else redact_secrets(detail)[:120],
            )
        return entry

    def get_audit_log(self, limit: int = 50, *, owner_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            items = self._audit_log
            if owner_id is not None:
                items = [e for e in items if e.get("owner_id") == owner_id]
            return list(items[-max(1, limit) :])

    def _authorize(
        self,
        *,
        agent_id: str,
        tool_id: str,
        required_permission: str,
        is_mutating: bool,
        task_id: str,
        caller_token: str | None = None,
    ) -> str:
        t0 = time.perf_counter()
        self.emergency_stop.assert_tool_allowed(tool_id, is_mutating=is_mutating)
        spec = self.agent_registry.get(agent_id)
        if self.require_caller_token or caller_token is not None:
            if not self.agent_registry.verify_caller_token(spec.agent_id, caller_token):
                dt = (time.perf_counter() - t0) * 1000.0
                msg = f"Geçersiz veya eksik çağırıcı kimlik belirteci (caller_token): '{spec.agent_id}'."
                self._record_audit(
                    agent_id=spec.agent_id,
                    task_id=task_id,
                    tool_id=tool_id,
                    action="verify_caller_token",
                    permission_ok=False,
                    status="denied",
                    duration_ms=dt,
                    detail=msg,
                )
                raise AccessDeniedError(msg)
        if tool_id not in spec.allowed_tools or required_permission not in spec.permissions:
            dt = (time.perf_counter() - t0) * 1000.0
            msg = f"Ajan '{spec.agent_id}' için '{tool_id}' / '{required_permission}' yetkisi yok."
            self._record_audit(
                agent_id=spec.agent_id,
                task_id=task_id,
                tool_id=tool_id,
                action="authorize",
                permission_ok=False,
                status="denied",
                duration_ms=dt,
                detail=msg,
            )
            raise AccessDeniedError(msg)
        return spec.agent_id

    @staticmethod
    def _resolve_workspace_path(workspace_dir: str | Path, relative_path: str) -> tuple[Path, Path]:
        ws = Path(workspace_dir).resolve()
        if not ws.is_dir():
            raise FileNotFoundError(f"Çalışma alanı klasörü bulunamadı: {ws}")
        rel = str(relative_path or "").strip()
        if not rel or Path(rel).is_absolute() or ".." in Path(rel).parts:
            raise AccessDeniedError(f"Geçersiz göreli dosya yolu reddedildi: {relative_path!r}")
        cand = (ws / rel).resolve()
        try:
            cand.relative_to(ws)
        except ValueError as exc:
            raise AccessDeniedError(f"Çalışma alanı dışına erişim engellendi: {relative_path!r}") from exc
        return ws, cand

    # ------------------------------------------------------------------
    # SMYRAL Research Tools
    # ------------------------------------------------------------------
    def inspect_project_docs(
        self,
        *,
        agent_id: str = "smyral",
        workspace_dir: str | Path,
        query: str,
        max_files: int = 8,
        task_id: str = "manual",
        caller_token: str | None = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        cid = self._authorize(
            agent_id=agent_id,
            tool_id="inspect_project_docs",
            required_permission="research:docs",
            is_mutating=False,
            task_id=task_id,
            caller_token=caller_token,
        )
        ws = Path(workspace_dir).resolve()
        if not ws.is_dir():
            raise FileNotFoundError(f"Proje klasörü bulunamadı: {ws}")
        if self.permission_manager is not None:
            self.permission_manager.assert_path_allowed(ws, write=False)
        keywords = [w.lower() for w in re.findall(r"[a-zA-Z0-9_çğıöşüÇĞİÖŞÜ]{2,}", query or "")]
        matches: list[dict[str, Any]] = []
        exts = {".md", ".txt", ".rst", ".json"}
        for path in sorted(ws.rglob("*")):
            if path.is_symlink():
                continue
            try:
                if not path.resolve().is_relative_to(ws):
                    continue
            except OSError:
                continue
            if not path.is_file() or path.suffix.lower() not in exts:
                continue
            if any(part.startswith(".") or part in {"node_modules", "__pycache__", ".venv"} for part in path.parts):
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            lower = text.lower()
            score = sum(1 for kw in keywords if kw in lower) if keywords else 1
            if score > 0:
                snippet = redact_secrets(text[:400]).replace("\n", " ").strip()
                matches.append(
                    {
                        "path": str(path.relative_to(ws)).replace("\\", "/"),
                        "score": score,
                        "snippet": snippet,
                    }
                )
        matches.sort(key=lambda m: (-int(m["score"]), str(m["path"])))
        top = matches[: max(1, max_files)]
        dt = (time.perf_counter() - t0) * 1000.0
        self._record_audit(
            agent_id=cid,
            task_id=task_id,
            tool_id="inspect_project_docs",
            action="read_docs",
            permission_ok=True,
            status="ok",
            duration_ms=dt,
            detail=f"matched={len(top)}/{len(matches)}",
        )
        return {
            "tool_id": "inspect_project_docs",
            "available": True,
            "workspace_dir": str(ws),
            "query": query,
            "match_count": len(top),
            "matches": top,
        }

    def web_search(
        self,
        *,
        agent_id: str = "smyral",
        query: str,
        max_results: int = 5,
        allow_web_research: bool = False,
        task_id: str = "manual",
        caller_token: str | None = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        cid = self._authorize(
            agent_id=agent_id,
            tool_id="web_search",
            required_permission="research:web",
            is_mutating=False,
            task_id=task_id,
            caller_token=caller_token,
        )
        if self.privacy_policy.mode == OperatingMode.LOCAL:
            dt = (time.perf_counter() - t0) * 1000.0
            msg = "LOCAL modda dış web araması (web_search) gizlilik politikası gereği engellidir."
            self._record_audit(
                agent_id=cid,
                task_id=task_id,
                tool_id="web_search",
                action="blocked_local_mode",
                permission_ok=False,
                status="blocked",
                duration_ms=dt,
                detail=msg,
            )
            raise AccessDeniedError(msg)
        if not allow_web_research:
            dt = (time.perf_counter() - t0) * 1000.0
            msg = "Web araması için açık kullanıcı izni (allow_web_research=True) gereklidir."
            self._record_audit(
                agent_id=cid,
                task_id=task_id,
                tool_id="web_search",
                action="consent_required",
                permission_ok=False,
                status="blocked",
                duration_ms=dt,
                detail=msg,
            )
            raise AccessDeniedError(msg)

        encoded_q = urllib.parse.quote_plus(str(query or "").strip())
        try:
            results: list[dict[str, str]] = []
            if self._web_fetcher is not None:
                search_url = f"https://html.duckduckgo.com/html/?q={encoded_q}"
                status_code, body = self._web_fetcher(search_url, 8.0)
                if status_code >= 400:
                    raise ConnectionError(f"HTTP {status_code}")
                for m in re.finditer(
                    r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
                    body,
                    flags=re.IGNORECASE | re.DOTALL,
                ):
                    href = html.unescape(m.group(1)).strip()
                    title = _strip_html(m.group(2))
                    if href and title:
                        results.append({"title": redact_secrets(title)[:160], "url": href})
                    if len(results) >= max_results:
                        break
            else:
                import json

                opener = urllib.request.build_opener(_SafePublicRedirectHandler())
                hn_url = f"https://hn.algolia.com/api/v1/search?query={encoded_q}&hitsPerPage={max(1, int(max_results))}"
                req = urllib.request.Request(hn_url, headers={"User-Agent": "REYAI-Research-Agent/1.0"})
                with opener.open(req, timeout=8.0) as resp:
                    if resp.status >= 400:
                        raise ConnectionError(f"HTTP {resp.status}")
                    data = json.loads(resp.read(200_000).decode("utf-8", errors="replace"))
                for hit in data.get("hits") or []:
                    h_url = str(hit.get("url") or "").strip()
                    h_title = str(hit.get("title") or "").strip()
                    if h_url.startswith(("http://", "https://")) and h_title:
                        results.append(
                            {
                                "title": redact_secrets(h_title)[:160],
                                "url": h_url,
                                "published_at": str(hit.get("created_at") or "")[:32],
                                "source": "hn_algolia",
                            }
                        )
                    if len(results) >= max_results:
                        break
                if len(results) < max_results:
                    wiki_url = f"https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch={encoded_q}&srlimit={max(1, int(max_results))}&format=json"
                    wreq = urllib.request.Request(wiki_url, headers={"User-Agent": "REYAI-Research-Agent/1.0"})
                    with opener.open(wreq, timeout=8.0) as wresp:
                        if wresp.status < 400:
                            wdata = json.loads(wresp.read(200_000).decode("utf-8", errors="replace"))
                            for item in (wdata.get("query") or {}).get("search") or []:
                                wtitle = str(item.get("title") or "").strip()
                                if wtitle:
                                    wslug = urllib.parse.quote(wtitle.replace(" ", "_"))
                                    results.append(
                                        {
                                            "title": redact_secrets(wtitle)[:160],
                                            "url": f"https://en.wikipedia.org/wiki/{wslug}",
                                            "published_at": str(item.get("timestamp") or "")[:32],
                                            "source": "wikipedia_api",
                                        }
                                    )
                                if len(results) >= max_results:
                                    break
            dt = (time.perf_counter() - t0) * 1000.0
            avail = True if self._web_fetcher is not None else bool(results)
            self._record_audit(
                agent_id=cid,
                task_id=task_id,
                tool_id="web_search",
                action="search",
                permission_ok=True,
                status="ok" if avail else "no_results",
                duration_ms=dt,
                detail=f"results={len(results)}",
            )
            return {
                "tool_id": "web_search",
                "available": avail,
                "query": query,
                "results": results,
                "trust": TrustLevel.UNTRUSTED_EXTERNAL.value,
            }
        except AccessDeniedError:
            raise
        except Exception as exc:
            dt = (time.perf_counter() - t0) * 1000.0
            err = redact_secrets(str(exc))
            self._record_audit(
                agent_id=cid,
                task_id=task_id,
                tool_id="web_search",
                action="search",
                permission_ok=True,
                status="unavailable",
                duration_ms=dt,
                detail=err,
            )
            return {
                "tool_id": "web_search",
                "available": False,
                "query": query,
                "results": [],
                "error": f"Web araması gerçekleştirilemedi (çevrimdışı veya ağ hatası): {err}",
            }

    def fetch_source(
        self,
        *,
        agent_id: str = "smyral",
        url: str,
        allow_web_research: bool = False,
        task_id: str = "manual",
        caller_token: str | None = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        cid = self._authorize(
            agent_id=agent_id,
            tool_id="fetch_source",
            required_permission="source:verify",
            is_mutating=False,
            task_id=task_id,
            caller_token=caller_token,
        )
        if self.privacy_policy.mode == OperatingMode.LOCAL:
            raise AccessDeniedError("LOCAL modda harici kaynak getirme (fetch_source) engellidir.")
        if not allow_web_research:
            raise AccessDeniedError("Harici kaynak getirme için açık kullanıcı izni (allow_web_research=True) gereklidir.")

        _validate_public_http_url(url)
        try:
            if self._web_fetcher is not None:
                status_code, raw = self._web_fetcher(url, 8.0)
            else:
                opener = urllib.request.build_opener(_SafePublicRedirectHandler())
                req = urllib.request.Request(url, headers={"User-Agent": "REYAI-Research-Agent/1.0"})
                with opener.open(req, timeout=8.0) as resp:
                    status_code = resp.status
                    raw = resp.read(200_000).decode("utf-8", errors="replace")
            if status_code >= 400:
                raise ConnectionError(f"HTTP {status_code}")
            clean = redact_secrets(_strip_html(raw))[:4000]
            inj = _detect_prompt_injection(clean)
            dt = (time.perf_counter() - t0) * 1000.0
            self._record_audit(
                agent_id=cid,
                task_id=task_id,
                tool_id="fetch_source",
                action="fetch",
                permission_ok=True,
                status="ok",
                duration_ms=dt,
                detail=f"bytes={len(clean)} injection_hits={len(inj)}",
            )
            return {
                "tool_id": "fetch_source",
                "available": True,
                "url": url,
                "trust": TrustLevel.UNTRUSTED_EXTERNAL.value,
                "data_only": True,
                "injection_detected": bool(inj),
                "content": clean,
            }
        except AccessDeniedError:
            raise
        except Exception as exc:
            dt = (time.perf_counter() - t0) * 1000.0
            err = redact_secrets(str(exc))
            self._record_audit(
                agent_id=cid,
                task_id=task_id,
                tool_id="fetch_source",
                action="fetch",
                permission_ok=True,
                status="unavailable",
                duration_ms=dt,
                detail=err,
            )
            return {
                "tool_id": "fetch_source",
                "available": False,
                "url": url,
                "content": "",
                "error": f"Kaynak getirilemedi: {err}",
            }

    # ------------------------------------------------------------------
    # PHALYON Engineering Tools
    # ------------------------------------------------------------------
    def workspace_list_files(
        self,
        *,
        agent_id: str = "phalyon",
        workspace_dir: str | Path,
        glob_pattern: str = "*",
        max_entries: int = 200,
        task_id: str = "manual",
        caller_token: str | None = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        cid = self._authorize(
            agent_id=agent_id,
            tool_id="workspace_list_files",
            required_permission="repo:read",
            is_mutating=False,
            task_id=task_id,
            caller_token=caller_token,
        )
        ws = Path(workspace_dir).resolve()
        if not ws.is_dir():
            raise FileNotFoundError(f"Çalışma alanı bulunamadı: {ws}")
        if self.permission_manager is not None:
            self.permission_manager.assert_path_allowed(ws, write=False)
        files: list[str] = []
        for p in sorted(ws.rglob(glob_pattern)):
            if p.is_symlink():
                continue
            try:
                if not p.resolve().is_relative_to(ws):
                    continue
            except OSError:
                continue
            if any(part.startswith(".") or part in {"__pycache__", "node_modules", ".venv"} for part in p.parts):
                continue
            if p.is_file():
                files.append(str(p.relative_to(ws)).replace("\\", "/"))
            if len(files) >= max_entries:
                break
        dt = (time.perf_counter() - t0) * 1000.0
        self._record_audit(
            agent_id=cid,
            task_id=task_id,
            tool_id="workspace_list_files",
            action="list_files",
            permission_ok=True,
            status="ok",
            duration_ms=dt,
            detail=f"count={len(files)}",
        )
        return {"tool_id": "workspace_list_files", "workspace_dir": str(ws), "files": files, "count": len(files)}

    def workspace_read_file(
        self,
        *,
        agent_id: str = "phalyon",
        workspace_dir: str | Path,
        relative_path: str,
        start_line: int = 1,
        end_line: int = 200,
        task_id: str = "manual",
        caller_token: str | None = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        cid = self._authorize(
            agent_id=agent_id,
            tool_id="workspace_read_file",
            required_permission="repo:read",
            is_mutating=False,
            task_id=task_id,
            caller_token=caller_token,
        )
        ws, target = self._resolve_workspace_path(workspace_dir, relative_path)
        if self.permission_manager is not None:
            self.permission_manager.assert_path_allowed(target, write=False)
        if not target.is_file():
            raise FileNotFoundError(f"Dosya bulunamadı: {relative_path}")
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        s = max(1, int(start_line))
        e = min(len(lines), max(s, int(end_line)))
        content = redact_secrets("\n".join(lines[s - 1 : e]))
        dt = (time.perf_counter() - t0) * 1000.0
        self._record_audit(
            agent_id=cid,
            task_id=task_id,
            tool_id="workspace_read_file",
            action="read_file",
            permission_ok=True,
            status="ok",
            duration_ms=dt,
            detail=f"{relative_path} L{s}-{e}",
        )
        return {
            "tool_id": "workspace_read_file",
            "workspace_dir": str(ws),
            "path": relative_path,
            "start_line": s,
            "end_line": e,
            "total_lines": len(lines),
            "content": content,
        }

    def workspace_edit_file(
        self,
        *,
        agent_id: str = "phalyon",
        workspace_dir: str | Path,
        relative_path: str,
        target_text: str,
        replacement_text: str,
        task_id: str = "manual",
        create_if_missing: bool = False,
        caller_token: str | None = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        cid = self._authorize(
            agent_id=agent_id,
            tool_id="workspace_edit_file",
            required_permission="workspace:write",
            is_mutating=True,
            task_id=task_id,
            caller_token=caller_token,
        )
        ws_root, target = self._resolve_workspace_path(workspace_dir, relative_path)
        if self.permission_manager is not None:
            self.permission_manager.assert_path_allowed(target, write=True)
        assert_no_forbidden_secrets(replacement_text, field_name="workspace_edit_file")

        lock_acquired = False
        if self.durable_tasks is not None and self.durable_tasks.get_task(task_id) is not None:
            self.durable_tasks.acquire_file_lock(
                file_path=str(target),
                task_id=task_id,
                agent_id=cid,
            )
            lock_acquired = True

        backup_path: str | None = None
        try:
            if target.exists():
                existing = target.read_text(encoding="utf-8")
                backup_dir = self.state_dir / "edit_backups"
                backup_dir.mkdir(parents=True, exist_ok=True)
                b_name = f"{target.name}.{int(time.time() * 1000)}.bak"
                b_file = backup_dir / b_name
                b_file.write_text(existing, encoding="utf-8")
                backup_path = str(b_file)
                if target_text not in existing:
                    raise ValueError(f"Hedef metin dosyada bulunamadı: {relative_path}")
                updated = existing.replace(target_text, replacement_text, 1)
            else:
                if not create_if_missing:
                    raise FileNotFoundError(f"Düzenlenecek dosya bulunamadı: {relative_path}")
                target.parent.mkdir(parents=True, exist_ok=True)
                updated = replacement_text

            target.write_text(updated, encoding="utf-8")
            _invalidate_pycache_for_file(ws_root, target)
            dt = (time.perf_counter() - t0) * 1000.0
            self._record_audit(
                agent_id=cid,
                task_id=task_id,
                tool_id="workspace_edit_file",
                action="edit_file",
                permission_ok=True,
                status="ok",
                duration_ms=dt,
                detail=f"{relative_path} bytes={len(updated)}",
            )
            return {
                "tool_id": "workspace_edit_file",
                "edited": True,
                "path": relative_path,
                "backup_path": backup_path,
                "bytes_written": len(updated.encode("utf-8")),
            }
        finally:
            if lock_acquired and self.durable_tasks is not None:
                self.durable_tasks.release_file_lock(file_path=str(target), task_id=task_id, agent_id=cid)

    def run_workspace_tests(
        self,
        *,
        agent_id: str = "phalyon",
        workspace_dir: str | Path,
        test_target: str | None = None,
        timeout_sec: int = 60,
        task_id: str = "manual",
        caller_token: str | None = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        cid = self._authorize(
            agent_id=agent_id,
            tool_id="run_workspace_tests",
            required_permission="test:run",
            is_mutating=False,
            task_id=task_id,
            caller_token=caller_token,
        )
        ws = Path(workspace_dir).resolve()
        if not ws.is_dir():
            raise FileNotFoundError(f"Çalışma alanı bulunamadı: {ws}")
        if self.permission_manager is not None:
            self.permission_manager.assert_path_allowed(ws, write=False)

        cmd = [_resolve_python_executable(ws), "-B", "-m", "pytest", "-q"]
        if test_target:
            _, tgt = self._resolve_workspace_path(ws, test_target)
            cmd.append(str(tgt))

        sub_env = os.environ.copy()
        sub_env["PYTHONDONTWRITEBYTECODE"] = "1"
        sub_env.pop("PYTEST_CURRENT_TEST", None)

        sb_res = run_in_os_sandbox(
            cmd,
            cwd=ws,
            env=sub_env,
            limits=SandboxLimits(
                timeout_sec=max(5.0, float(timeout_sec)),
                max_memory_mb=1024,
                max_active_processes=16,
                max_output_chars=65_536,
                scrub_secret_env=True,
            ),
        )
        out = redact_secrets(sb_res.stdout or "")
        err = redact_secrets(sb_res.stderr or "")
        combined = f"{out}\n{err}"
        passed_m = re.search(r"(\d+)\s+passed", combined)
        failed_m = re.search(r"(\d+)\s+failed", combined)
        skipped_m = re.search(r"(\d+)\s+skipped", combined)
        passed_cnt = int(passed_m.group(1)) if passed_m else 0
        failed_cnt = int(failed_m.group(1)) if failed_m else 0
        skipped_cnt = int(skipped_m.group(1)) if skipped_m else 0
        ok = (sb_res.returncode == 0) and (not sb_res.timed_out)
        dt = (time.perf_counter() - t0) * 1000.0
        self._record_audit(
            agent_id=cid,
            task_id=task_id,
            tool_id="run_workspace_tests",
            action="run_tests",
            permission_ok=True,
            status="timeout" if sb_res.timed_out else ("ok" if ok else "failed"),
            duration_ms=dt,
            detail=f"rc={sb_res.returncode} passed={passed_cnt} failed={failed_cnt} sandbox={sb_res.sandbox_mode}",
        )
        return {
            "tool_id": "run_workspace_tests",
            "returncode": sb_res.returncode,
            "passed": ok,
            "timed_out": sb_res.timed_out,
            "sandbox_mode": sb_res.sandbox_mode,
            "job_enforced": sb_res.job_enforced,
            "passed_count": passed_cnt,
            "failed_count": failed_cnt,
            "skipped_count": skipped_cnt,
            "stdout": out[-2000:],
            "stderr": err[-1000:],
        }

    def knowledge_search(
        self,
        *,
        agent_id: str,
        query: str,
        owner_id: str = "local_owner",
        scope: str | None = None,
        top_k: int = 5,
        task_id: str = "ad_hoc",
        caller_token: str | None = None,
    ) -> dict[str, Any]:
        """Search user-isolated personal/corporate knowledge base with DATA_ONLY citations."""
        t0 = time.perf_counter()
        cid = self._authorize(
            agent_id=agent_id,
            tool_id="knowledge_search",
            required_permission="kb:read",
            is_mutating=False,
            task_id=task_id,
            caller_token=caller_token,
        )
        if self.knowledge_engine is None:
            dt = (time.perf_counter() - t0) * 1000.0
            self._record_audit(
                agent_id=cid,
                task_id=task_id,
                tool_id="knowledge_search",
                action="kb_search",
                permission_ok=True,
                status="empty",
                duration_ms=dt,
                detail="knowledge_engine_not_configured",
                owner_id=owner_id,
            )
            return {"tool_id": "knowledge_search", "hits": [], "citations": [], "search_mode": "unconfigured"}

        res = self.knowledge_engine.search(query, owner_id=owner_id, scope=scope, top_k=top_k)
        hits = res.get("hits") or []
        citations = [
            {
                "citation_id": idx,
                "doc_id": h["doc_id"],
                "filename": h["filename"],
                "scope": h["scope"],
                "page_number": h["page_number"],
                "section": h["section"],
                "excerpt": h["excerpt"],
                "score": h["score"],
                "injection_flagged": h["injection_flagged"],
            }
            for idx, h in enumerate(hits, start=1)
        ]
        dt = (time.perf_counter() - t0) * 1000.0
        self._record_audit(
            agent_id=cid,
            task_id=task_id,
            tool_id="knowledge_search",
            action="kb_search",
            permission_ok=True,
            status="ok",
            duration_ms=dt,
            detail=f"owner={owner_id};hits={len(hits)};mode={res.get('search_mode')}",
            owner_id=owner_id,
        )
        return {
            "tool_id": "knowledge_search",
            "query": res.get("query"),
            "search_mode": res.get("search_mode"),
            "hits": hits,
            "citations": citations,
            "data_only": True,
        }
