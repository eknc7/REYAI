"""MCP JSON-RPC 2.0 Bridge, Task-Scoped ToolRegistry, and ComputerUseController."""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

from data_governance import DataProvenance, SensitivityLevel, TrustLevel, UntrustedContent, utc_now_iso
from emergency_stop import EmergencyStopController
from permissions import AccessDeniedError, _is_reparse_point, _is_within, validate_safe_path_syntax
from task_log import redact_secrets
from windows_sandbox import SandboxLimits, run_in_os_sandbox

try:
    import psutil  # type: ignore[import-untyped]
except Exception:  # pragma: no cover
    psutil = None  # type: ignore[assignment]

_MAX_TOOL_OUTPUT_CHARS = 65_536


@dataclass(frozen=True)
class ToolDescriptor:
    tool_id: str
    description: str
    input_schema: dict[str, Any]
    required_permissions: frozenset[str]
    risk_tier: str = "R0"  # R0..R5
    timeout_sec: float = 30.0
    requires_approval: bool = False

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["required_permissions"] = sorted(self.required_permissions)
        return d


def _validate_arguments_against_schema(arguments: dict[str, Any], schema: dict[str, Any]) -> None:
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be a JSON object.")
    required = schema.get("required") or []
    for req_key in required:
        if req_key not in arguments or arguments[req_key] is None:
            raise ValueError(f"Missing required tool argument: {req_key!r}")
    props = schema.get("properties") or {}
    for k, val in arguments.items():
        if k in props and isinstance(props[k], dict):
            expected_type = props[k].get("type")
            if expected_type == "string" and not isinstance(val, str):
                raise ValueError(f"Tool argument {k!r} must be a string.")
            if expected_type == "integer" and (isinstance(val, bool) or not isinstance(val, int)):
                raise ValueError(f"Tool argument {k!r} must be an integer.")
            if expected_type == "boolean" and not isinstance(val, bool):
                raise ValueError(f"Tool argument {k!r} must be a boolean.")


class ToolRegistry:
    """Task-scoped, permission-enforced tool registry (file:read != file:delete)."""

    def __init__(self, *, emergency_stop: EmergencyStopController) -> None:
        self.emergency_stop = emergency_stop
        self._lock = threading.RLock()
        self._tools: dict[str, tuple[ToolDescriptor, Callable[[dict[str, Any]], Any]]] = {}

    def register(self, descriptor: ToolDescriptor, handler: Callable[[dict[str, Any]], Any]) -> None:
        self.emergency_stop.assert_tool_allowed(f"tool_register:{descriptor.tool_id}", is_mutating=True)
        with self._lock:
            self._tools[descriptor.tool_id] = (descriptor, handler)

    def list_tools(self) -> list[dict[str, Any]]:
        with self._lock:
            return [desc.to_dict() for desc, _ in self._tools.values()]

    def invoke(
        self,
        tool_id: str,
        *,
        arguments: dict[str, Any],
        granted_permissions: frozenset[str],
        user_approved: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> UntrustedContent:
        with self._lock:
            if tool_id not in self._tools:
                raise KeyError(f"Unknown tool: {tool_id!r}")
            desc, handler = self._tools[tool_id]

        is_mutating = desc.risk_tier not in {"R0", "R1"}
        self.emergency_stop.assert_tool_allowed(f"tool:{tool_id}", is_mutating=is_mutating)

        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError(f"Tool '{tool_id}' cancelled before execution.")

        if not desc.required_permissions.issubset(granted_permissions):
            missing = sorted(desc.required_permissions - granted_permissions)
            raise AccessDeniedError(f"Tool '{tool_id}' denied; missing permissions: {missing}")

        if desc.requires_approval and not user_approved:
            raise AccessDeniedError(f"Tool '{tool_id}' ({desc.risk_tier}) requires explicit user approval.")

        _validate_arguments_against_schema(arguments, desc.input_schema)

        with ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(handler, arguments)
            try:
                raw = fut.result(timeout=max(0.1, float(desc.timeout_sec)))
            except FuturesTimeoutError as exc:
                raise TimeoutError(f"Tool '{tool_id}' timed out after {desc.timeout_sec}s.") from exc

        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError(f"Tool '{tool_id}' cancelled during execution.")

        text = redact_secrets(str(raw))
        if len(text) > _MAX_TOOL_OUTPUT_CHARS:
            text = text[:_MAX_TOOL_OUTPUT_CHARS] + "\n...[OUTPUT_TRUNCATED]"
        return UntrustedContent(
            content_kind="tool_output",
            payload=text,
            provenance=DataProvenance(
                source=f"tool:{tool_id}",
                created_at=utc_now_iso(),
                trust_level=TrustLevel.TOOL_OUTPUT,
                sensitivity=SensitivityLevel.INTERNAL,
            ),
        )


class MCPBridge:
    """JSON-RPC 2.0 Model Context Protocol bridge over ToolRegistry."""

    def __init__(self, registry: ToolRegistry) -> None:
        self.registry = registry
        self._resources: dict[str, Callable[[], str]] = {}

    def register_resource(self, uri: str, reader: Callable[[], str]) -> None:
        self.registry.emergency_stop.assert_tool_allowed(f"mcp_register_resource:{uri}", is_mutating=True)
        self._resources[uri] = reader

    def handle_request(
        self,
        rpc_req: Any,
        *,
        granted_permissions: frozenset[str] = frozenset(),
        user_approved: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        if not isinstance(rpc_req, dict):
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request: expected JSON object."}}
        req_id = rpc_req.get("id")
        if rpc_req.get("jsonrpc") != "2.0":
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32600, "message": "Invalid Request: jsonrpc must be '2.0'."}}
        method = rpc_req.get("method")
        if not isinstance(method, str) or not method.strip():
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32600, "message": "Invalid Request: missing method."}}
        params = rpc_req.get("params")
        if params is None:
            params = {}
        elif not isinstance(params, dict):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid params: expected object."}}

        try:
            self.registry.emergency_stop.assert_tool_allowed(f"mcp:{method}", is_mutating=False)
            if method == "tools/list":
                return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": self.registry.list_tools()}}
            if method == "tools/call":
                name = params.get("name")
                if not isinstance(name, str) or not name.strip():
                    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid params: 'name' required."}}
                args = params.get("arguments") or {}
                if not isinstance(args, dict):
                    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid params: 'arguments' must be object."}}
                out = self.registry.invoke(
                    name,
                    arguments=args,
                    granted_permissions=granted_permissions,
                    user_approved=user_approved,
                    cancel_event=cancel_event,
                )
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": out.payload}],
                        "trust_boundary": out.trust_boundary,
                        "prompt_injection_signals": list(out.prompt_injection_signals),
                    },
                }
            if method == "resources/list":
                return {"jsonrpc": "2.0", "id": req_id, "result": {"resources": [{"uri": u} for u in sorted(self._resources)]}}
            if method == "resources/read":
                if "resource:read" not in granted_permissions:
                    raise AccessDeniedError("MCP 'resources/read' denied; missing 'resource:read' permission.")
                uri = str(params.get("uri") or "")
                if uri not in self._resources:
                    raise KeyError(f"Unknown MCP resource: {uri!r}")
                raw = redact_secrets(str(self._resources[uri]()))[:_MAX_TOOL_OUTPUT_CHARS]
                wrapped = UntrustedContent(
                    content_kind="tool_output",
                    payload=raw,
                    provenance=DataProvenance(
                        source=f"mcp_resource:{uri}",
                        created_at=utc_now_iso(),
                        trust_level=TrustLevel.TOOL_OUTPUT,
                        sensitivity=SensitivityLevel.INTERNAL,
                    ),
                )
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "contents": [{"uri": uri, "text": wrapped.payload}],
                        "trust_boundary": wrapped.trust_boundary,
                        "prompt_injection_signals": list(wrapped.prompt_injection_signals),
                    },
                }
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
        except Exception as exc:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": redact_secrets(str(exc))}}


class ComputerUseController:
    """Permission-, Scope-, & EmergencyStop-gated Computer Use runtime (fail-closed dry_run=True by default)."""

    _ACTION_PERMISSIONS: dict[str, tuple[str, bool, bool]] = {
        # action -> (required_permission, requires_user_approval, requires_double_confirm)
        "observe_screen": ("computer:observe", False, False),
        "screenshot": ("computer:observe", False, False),
        "click": ("computer:control", True, False),
        "type_text": ("computer:control", True, False),
        "hotkey": ("computer:control", True, False),
        "scroll": ("computer:control", True, False),
        "drag": ("computer:control", True, False),
        "window_focus": ("computer:control", True, False),
        "window_close": ("computer:control", True, False),
        "open_app": ("computer:control", True, False),
        "file_op": ("file:write", True, False),
        "file_delete": ("file:delete", True, True),
        "terminal_exec": ("terminal:exec", True, True),
        "account_change": ("account:admin", True, True),
    }

    def __init__(
        self,
        *,
        emergency_stop: EmergencyStopController,
        dry_run: bool = True,
        allowed_apps: frozenset[str] | None = None,
        allowed_windows: frozenset[str] | None = None,
    ) -> None:
        self.emergency_stop = emergency_stop
        self._dry_run = bool(dry_run)
        self.allowed_apps = frozenset(a.lower() for a in allowed_apps) if allowed_apps is not None else None
        self.allowed_windows = frozenset(w.lower() for w in allowed_windows) if allowed_windows is not None else None
        self._lock = threading.RLock()
        self._history: list[dict[str, Any]] = []

    @property
    def dry_run(self) -> bool:
        with self._lock:
            return self._dry_run

    def set_dry_run(self, enabled: bool, *, confirm_user: bool = False) -> bool:
        self.emergency_stop.assert_tool_allowed("computer_use.set_dry_run", is_mutating=True)
        if not enabled and not confirm_user:
            raise AccessDeniedError("Disabling ComputerUse dry_run requires explicit user approval (confirm_user=True).")
        with self._lock:
            self._dry_run = bool(enabled)
            return self._dry_run

    def execute_action(
        self,
        *,
        action: str,
        target: str = "",
        text: str = "",
        app: str = "",
        window: str = "",
        granted_permissions: frozenset[str] = frozenset(),
        user_approved: bool = False,
        double_confirmed: bool = False,
    ) -> dict[str, Any]:
        if action not in self._ACTION_PERMISSIONS:
            raise AccessDeniedError(f"Unknown or forbidden Computer Use action: {action!r}")

        req_perm, needs_approval, needs_double = self._ACTION_PERMISSIONS[action]
        is_mutating = action not in {"observe_screen", "screenshot"}
        self.emergency_stop.assert_tool_allowed(f"computer_use:{action}", is_mutating=is_mutating)

        if req_perm not in granted_permissions:
            raise AccessDeniedError(f"Computer Use '{action}' requires permission '{req_perm}'.")

        if self.allowed_apps is not None and app and app.strip().lower() not in self.allowed_apps:
            raise AccessDeniedError(f"Computer Use app '{app}' is outside allowed_apps scope.")
        if self.allowed_windows is not None and window and window.strip().lower() not in self.allowed_windows:
            raise AccessDeniedError(f"Computer Use window '{window}' is outside allowed_windows scope.")

        if needs_approval and not user_approved:
            raise AccessDeniedError(f"Computer Use '{action}' requires explicit user approval.")
        if needs_double and not double_confirmed:
            raise AccessDeniedError(f"Irreversible Computer Use '{action}' requires double_confirmed=True.")

        record = {
            "timestamp": utc_now_iso(),
            "action": action,
            "target": redact_secrets(target),
            "app": app,
            "window": window,
            "dry_run": self.dry_run,
            "status": "simulated_dry_run" if self.dry_run else "executed",
        }
        with self._lock:
            self._history.append(record)
        return record

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "dry_run": self._dry_run,
                "action_count": len(self._history),
                "recent_actions": list(self._history[-10:]),
            }


# ==============================================================================
# Controlled PC Use Security Guards & Executors (R0/R1 Read + R2/R3 Gated)
# ==============================================================================

PC_CONTROL_MODES: frozenset[str] = frozenset({"off", "read_only", "approved_full"})
DEFAULT_PC_CONTROL_MODE = "approved_full"

_FORBIDDEN_SYSTEM_DIR_MARKERS: tuple[str, ...] = (
    "c:\\windows",
    "c:\\program files",
    "c:\\program files (x86)",
    "c:\\programdata",
    "c:\\system volume information",
    "c:\\$recycle.bin",
    "c:\\recovery",
    "c:\\boot",
    "c:\\efi",
    "/etc",
    "/sys",
    "/proc",
    "/boot",
    "/usr",
    "/sbin",
    "/bin",
)

_FORBIDDEN_PATH_SEGMENTS: frozenset[str] = frozenset(
    {
        ".ssh",
        ".aws",
        ".azure",
        ".kube",
        ".gnupg",
        "credentials",
        "system32",
        "syswow64",
    }
)

_FORBIDDEN_FILENAMES: frozenset[str] = frozenset(
    {
        ".env",
        "id_rsa",
        "id_ed25519",
        "id_ecdsa",
        "id_dsa",
        "credentials",
        "credentials.json",
        "secrets.json",
        "secret.json",
        "shadow",
        "passwd",
        "sam",
        "ntds.dit",
        ".netrc",
        ".npmrc",
        ".pypirc",
    }
)

_FORBIDDEN_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".pem",
        ".key",
        ".pfx",
        ".p12",
        ".kdbx",
        ".ppk",
        ".jks",
        ".keystore",
    }
)

_FORBIDDEN_REGISTRY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:HKEY_LOCAL_MACHINE|HKEY_CURRENT_USER|HKEY_CLASSES_ROOT|HKEY_USERS|HKEY_CURRENT_CONFIG)\b", re.IGNORECASE),
    re.compile(r"\b(?:HKLM|HKCU|HKCR|HKU|HKCC)\s*[:\\]", re.IGNORECASE),
    re.compile(r"\\registry\\machine", re.IGNORECASE),
)

_FORBIDDEN_SCRIPT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("kayıt defteri erişimi", re.compile(r"\b(?:HKLM|HKCU|HKCR|HKU|HKEY_LOCAL_MACHINE|HKEY_CURRENT_USER|reg(?:\.exe)?\s+(?:add|delete|save|import|export|query)|Set-ItemProperty|Remove-ItemProperty|New-ItemProperty|winreg)\b", re.IGNORECASE)),
    ("sistem dizini erişimi", re.compile(r"(?:C:\\Windows|System32|SysWOW64|Program Files|\\Windows\\)", re.IGNORECASE)),
    ("kimlik/sır dosyası erişimi", re.compile(r"(?:\.env\b|\.ssh\b|id_rsa|id_ed25519|\.vault\.json|credentials\.json|secrets\.json|\.pem\b|\.pfx\b)", re.IGNORECASE)),
    ("yıkıcı sistem komutu", re.compile(r"\b(?:format(?:\.com)?|diskpart|bcdedit|vssadmin|shutdown|Stop-Computer|Restart-Computer|Remove-Item\s+.*-Recurse|rm\s+-rf\s+/|del\s+/[fqs]|rd\s+/[sq]|cipher\s+/w|takeown|icacls|net\s+user|net\s+localgroup)\b", re.IGNORECASE)),
    ("dış ağ / veri aktarımı", re.compile(r"\b(?:Invoke-WebRequest|Invoke-RestMethod|Start-BitsTransfer|curl(?:\.exe)?|wget(?:\.exe)?|urllib\.request|http\.client|requests\.(?:get|post|put)|socket\.create_connection)\b", re.IGNORECASE)),
)

_SHELL_META_RE = re.compile(r"[&|;<>`$\r\n\x00]")

SAFE_LAUNCHABLE_APPS: dict[str, dict[str, Any]] = {
    "notepad": {"label": "Not Defteri", "exe": "notepad.exe", "allow_target_arg": True, "target_kind": "file"},
    "calc": {"label": "Hesap Makinesi", "exe": "calc.exe", "allow_target_arg": False, "target_kind": None},
    "mspaint": {"label": "Paint", "exe": "mspaint.exe", "allow_target_arg": False, "target_kind": None},
    "explorer": {"label": "Dosya Gezgini", "exe": "explorer.exe", "allow_target_arg": True, "target_kind": "dir"},
    "code": {"label": "VS Code", "exe": "code", "allow_target_arg": True, "target_kind": "any"},
}


def resolve_user_pc_roots(
    *,
    repo_root: Path,
    extra_roots: Sequence[Path] = (),
) -> dict[str, Path]:
    """Return canonical allowed PC roots (Desktop, Documents, Project, plus optional test/permission roots)."""
    roots: dict[str, Path] = {}
    home = Path.home()
    candidates = {
        "desktop": [home / "Desktop", home / "OneDrive" / "Desktop", home / "OneDrive" / "Masaüstü"],
        "documents": [home / "Documents", home / "OneDrive" / "Documents", home / "OneDrive" / "Belgeler"],
    }
    for key, paths in candidates.items():
        for cand in paths:
            try:
                if cand.is_dir() and not _is_reparse_point(cand):
                    roots[key] = Path(os.path.realpath(str(cand)))
                    break
            except OSError:
                continue
    try:
        roots["project"] = Path(os.path.realpath(str(repo_root)))
    except OSError:
        roots["project"] = repo_root.resolve()

    for idx, extra in enumerate(extra_roots):
        try:
            real_ex = Path(os.path.realpath(str(extra)))
            if real_ex.is_dir() and not _is_reparse_point(real_ex):
                roots[f"allowed_{idx}"] = real_ex
        except OSError:
            continue
    return roots


def assert_pc_path_not_forbidden(raw_path: str | Path) -> None:
    """Fail-closed guard blocking system directories, registry paths, and `.env`/credential files."""
    text = str(raw_path or "").strip()
    if not text:
        raise AccessDeniedError("Dosya yolu boş olamaz.")
    for pat in _FORBIDDEN_REGISTRY_PATTERNS:
        if pat.search(text):
            raise AccessDeniedError("Güvenlik reddi: Windows kayıt defteri anahtarlarına erişim kesin olarak yasaktır.")

    validate_safe_path_syntax(text)
    expanded = os.path.expanduser(text)
    real_p = Path(os.path.realpath(expanded))
    norm_str = os.path.normcase(str(real_p))

    # System environment dirs (WINDIR, SystemRoot, ProgramFiles, ProgramFiles(x86), ProgramData)
    env_forbidden: list[str] = []
    for env_key in ("WINDIR", "SYSTEMROOT", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA"):
        val = os.environ.get(env_key, "").strip()
        if val:
            env_forbidden.append(os.path.normcase(os.path.realpath(val)))

    for marker in (*_FORBIDDEN_SYSTEM_DIR_MARKERS, *env_forbidden):
        m_norm = os.path.normcase(marker).rstrip("\\/")
        if not m_norm:
            continue
        if norm_str == m_norm or norm_str.startswith(m_norm + os.sep):
            raise AccessDeniedError(f"Güvenlik reddi: Kritik sistem dizinine erişim yasaktır ({text}).")

    # Sensitive path segments & credential files
    low_parts = [part.lower() for part in real_p.parts]
    for seg in low_parts:
        if seg in _FORBIDDEN_PATH_SEGMENTS:
            raise AccessDeniedError(f"Güvenlik reddi: Hassas sistem/kimlik dizinine erişim yasaktır ({seg}).")

    # Block Chrome/Edge/Firefox profile credential stores
    joined_low = norm_str.replace("/", "\\")
    if any(
        marker in joined_low
        for marker in (
            "\\microsoft\\credentials",
            "\\microsoft\\protect",
            "\\google\\chrome\\user data",
            "\\microsoft\\edge\\user data",
            "\\mozilla\\firefox\\profiles",
        )
    ):
        raise AccessDeniedError("Güvenlik reddi: Tarayıcı/sistem kimlik deposuna erişim yasaktır.")

    name_low = real_p.name.lower()
    if (
        name_low in _FORBIDDEN_FILENAMES
        or name_low.startswith(".env.")
        or name_low.endswith(".vault.json")
        or real_p.suffix.lower() in _FORBIDDEN_EXTENSIONS
    ):
        raise AccessDeniedError(f"Güvenlik reddi: .env veya kimlik/anahtar dosyasına erişim yasaktır ({real_p.name}).")


def resolve_pc_allowed_path(
    raw_path: str | None,
    *,
    repo_root: Path,
    extra_roots: Sequence[Path] = (),
    write: bool = False,
) -> Path:
    """Resolve and validate a user PC path strictly inside Desktop, Documents, Project, or allowed roots."""
    roots = resolve_user_pc_roots(repo_root=repo_root, extra_roots=extra_roots)
    raw = str(raw_path or "project").strip()
    low = raw.lower()

    # Friendly aliases: "desktop"/"masaüstü", "documents"/"belgeler", "project"/"proje"
    alias_map = {
        "desktop": "desktop",
        "masaüstü": "desktop",
        "masaustu": "desktop",
        "documents": "documents",
        "belgeler": "documents",
        "belgelerim": "documents",
        "project": "project",
        "proje": "project",
    }
    if low in alias_map:
        key = alias_map[low]
        if key not in roots:
            raise AccessDeniedError(f"'{raw}' klasörü bu sistemde bulunamadı.")
        candidate = roots[key]
    elif re.match(r"^(desktop|masaüstü|masaustu|documents|belgeler|project|proje)[\\/]", low):
        prefix, _, rest = raw.replace("/", "\\").partition("\\")
        key = alias_map[prefix.lower()]
        if key not in roots:
            raise AccessDeniedError(f"'{prefix}' klasörü bu sistemde bulunamadı.")
        candidate = roots[key] / rest
    else:
        p_in = Path(os.path.expanduser(raw))
        if not p_in.is_absolute():
            candidate = roots["project"] / p_in
        else:
            candidate = p_in

    assert_pc_path_not_forbidden(candidate)

    raw_abs = Path(os.path.abspath(str(candidate)))
    if _is_reparse_point(raw_abs):
        raise AccessDeniedError("Güvenlik reddi: Sembolik bağlantı (symlink/junction) hedefleri yasaktır.")
    real_target = Path(os.path.realpath(str(raw_abs)))
    assert_pc_path_not_forbidden(real_target)

    # Check symlink/reparse along chain under matched root
    matched_root: Path | None = None
    for root in roots.values():
        if _is_within(real_target, root):
            cur = raw_abs
            while True:
                if _is_reparse_point(cur):
                    raise AccessDeniedError("Güvenlik reddi: Yol üzerinde symlink/junction tespit edildi.")
                if os.path.normcase(str(cur)) == os.path.normcase(str(root)):
                    break
                parent = cur.parent
                if parent == cur:
                    break
                cur = parent
            matched_root = root
            break

    if matched_root is None:
        raise AccessDeniedError(
            f"Güvenlik reddi: '{raw}' izinli kullanıcı dizinleri (Masaüstü, Belgeler, Proje) dışındadır."
        )

    if write:
        # Never allow writing into .git, state SQLite files, or binary folder
        low_parts = [p.lower() for p in real_target.parts]
        if ".git" in low_parts:
            raise AccessDeniedError("Güvenlik reddi: .git klasörüne doğrudan yazma yasaktır.")
        if real_target.suffix.lower() in {".sqlite", ".sqlite3", ".db", ".exe", ".dll", ".sys", ".bat", ".cmd"}:
            raise AccessDeniedError(f"Güvenlik reddi: '{real_target.suffix}' uzantılı dosyaya doğrudan yazma yasaktır.")
        if "state" in low_parts and _is_within(real_target, roots["project"]):
            raise AccessDeniedError("Güvenlik reddi: REYAI dahili 'state' dizinine doğrudan yazma yasaktır.")

    return real_target


def validate_sandbox_script_safety(language: str, code: str) -> tuple[str, str]:
    """Fail-closed static validation for sandboxed Python/PowerShell scripts."""
    lang = str(language or "").strip().lower()
    if lang not in {"python", "powershell"}:
        raise AccessDeniedError("Yalnızca 'python' veya 'powershell' betik dilleri desteklenir.")
    src = str(code or "").strip()
    if not src:
        raise ValueError("Çalıştırılacak betik kodu boş olamaz.")
    if len(src) > 4000:
        raise ValueError("Betik boyutu en fazla 4000 karakter olabilir.")
    if "\x00" in src:
        raise AccessDeniedError("Betik içinde NUL baytı yasaktır.")

    for reason, pat in _FORBIDDEN_SCRIPT_PATTERNS:
        if pat.search(src):
            raise AccessDeniedError(f"Güvenlik reddi: Betik yasaklı işlem içeriyor ({reason}).")
    return lang, src


def pc_list_directory_safe(
    raw_path: str | None,
    *,
    repo_root: Path,
    extra_roots: Sequence[Path] = (),
    max_entries: int = 80,
) -> dict[str, Any]:
    """R0 read-only directory listing inside allowed user directories (omits forbidden files)."""
    target = resolve_pc_allowed_path(raw_path, repo_root=repo_root, extra_roots=extra_roots, write=False)
    if not target.exists():
        raise FileNotFoundError(f"Klasör bulunamadı: {target}")
    if not target.is_dir():
        raise NotADirectoryError(f"Hedef bir klasör değil: {target}")

    entries: list[dict[str, Any]] = []
    for item in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if len(entries) >= max(1, min(150, int(max_entries))):
            break
        try:
            if _is_reparse_point(item):
                continue
            assert_pc_path_not_forbidden(item)
            st = item.stat()
            entries.append(
                {
                    "name": item.name,
                    "kind": "dir" if item.is_dir() else "file",
                    "size_bytes": 0 if item.is_dir() else int(st.st_size),
                }
            )
        except (AccessDeniedError, OSError):
            continue
    return {"path": str(target), "count": len(entries), "entries": entries}


def pc_read_file_safe(
    raw_path: str,
    *,
    repo_root: Path,
    extra_roots: Sequence[Path] = (),
    max_chars: int = 12000,
) -> dict[str, Any]:
    """R1 read-only text file reader inside allowed user directories."""
    target = resolve_pc_allowed_path(raw_path, repo_root=repo_root, extra_roots=extra_roots, write=False)
    if not target.exists():
        raise FileNotFoundError(f"Dosya bulunamadı: {target}")
    if target.is_dir():
        raise IsADirectoryError(f"Hedef bir klasördür, dosya değil: {target}")
    size = target.stat().st_size
    if size > 1_000_000:
        raise ValueError(f"Dosya çok büyük ({size} bayt; üst sınır 1 MB).")
    raw_text = target.read_text(encoding="utf-8", errors="replace")
    lim = max(200, min(20000, int(max_chars)))
    truncated = len(raw_text) > lim
    return {
        "path": str(target),
        "filename": target.name,
        "size_bytes": int(size),
        "truncated": truncated,
        "content": redact_secrets(raw_text[:lim]),
    }


def pc_query_system_and_processes(*, top_n: int = 10, disk_path: Path | None = None) -> dict[str, Any]:
    """R0 read-only query of CPU, RAM, Disk, and top running processes."""
    lim = max(1, min(25, int(top_n)))
    resources: dict[str, Any] = {}
    processes: list[dict[str, Any]] = []
    if psutil is not None:
        try:
            resources["cpu_percent"] = round(float(psutil.cpu_percent(interval=0.05)), 1)
            vm = psutil.virtual_memory()
            resources["ram_used_percent"] = round(float(vm.percent), 1)
            resources["ram_total_gb"] = round(float(vm.total) / (1024.0 ** 3), 2)
            resources["ram_available_gb"] = round(float(vm.available) / (1024.0 ** 3), 2)
            du = psutil.disk_usage(str(disk_path or Path.cwd()))
            resources["disk_free_gb"] = round(float(du.free) / (1024.0 ** 3), 2)
            resources["disk_total_gb"] = round(float(du.total) / (1024.0 ** 3), 2)
            resources["disk_used_percent"] = round(float(du.percent), 1)
        except Exception:
            pass
        try:
            rows: list[dict[str, Any]] = []
            for p in psutil.process_iter(attrs=["pid", "name", "memory_info", "cpu_percent"]):
                info = p.info or {}
                mem_info = info.get("memory_info")
                mem_mb = round(float(mem_info.rss) / (1024.0 ** 2), 1) if mem_info else 0.0
                rows.append(
                    {
                        "pid": int(info.get("pid") or 0),
                        "name": str(info.get("name") or ""),
                        "memory_mb": mem_mb,
                        "cpu_percent": round(float(info.get("cpu_percent") or 0.0), 1),
                    }
                )
            rows.sort(key=lambda r: (r["memory_mb"], r["cpu_percent"]), reverse=True)
            processes = rows[:lim]
        except Exception:
            pass
    return {"resources": resources, "top_processes": processes, "process_count": len(processes)}


def pc_get_active_window_title() -> str:
    """R0 read-only active window title on Windows (returns empty string on non-Windows)."""
    if os.name != "nt":
        return ""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return redact_secrets(buf.value.strip())[:200]
    except Exception:
        return ""


def pc_capture_screen_safe(*, save_dir: Path, include_image: bool = True) -> dict[str, Any]:
    """R1 read-only active window + optional screenshot saved locally inside state/screenshots."""
    title = pc_get_active_window_title()
    result: dict[str, Any] = {
        "active_window": title or "(Algılanamadı)",
        "captured_at": utc_now_iso(),
        "screenshot_path": None,
        "resolution": None,
    }
    if not include_image:
        return result
    try:
        from PIL import ImageGrab  # type: ignore[import-untyped]

        img = ImageGrab.grab()
        save_dir.mkdir(parents=True, exist_ok=True)
        fname = f"screen_{int(time.time())}.png"
        out_path = (save_dir / fname).resolve()
        img.save(out_path, format="PNG")
        result["screenshot_path"] = str(out_path)
        result["resolution"] = f"{img.width}x{img.height}"
    except Exception as exc:
        result["capture_note"] = f"Ekran görüntüsü alınamadı: {redact_secrets(str(exc))[:140]}"
    return result


def pc_write_file_approved(
    raw_path: str,
    content: str,
    *,
    mode: str = "overwrite",
    repo_root: Path,
    extra_roots: Sequence[Path] = (),
) -> dict[str, Any]:
    """R2 approved file creation/edit strictly inside allowed writable directories."""
    target = resolve_pc_allowed_path(raw_path, repo_root=repo_root, extra_roots=extra_roots, write=True)
    write_mode = str(mode or "overwrite").strip().lower()
    if write_mode not in {"overwrite", "append"}:
        raise ValueError("mode yalnızca 'overwrite' veya 'append' olabilir.")
    text = str(content or "")
    if len(text.encode("utf-8")) > 512 * 1024:
        raise ValueError("Yazılacak dosya içeriği 512 KB sınırını aşıyor.")
    target.parent.mkdir(parents=True, exist_ok=True)
    if write_mode == "append" and target.exists():
        with target.open("a", encoding="utf-8") as fh:
            fh.write(text)
    else:
        tmp = target.with_name(target.name + ".reyai_tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(target)
    return {
        "ok": True,
        "path": str(target),
        "mode": write_mode,
        "bytes_written": len(text.encode("utf-8")),
    }


def pc_launch_app_approved(
    app_name: str,
    *,
    target_path: str | None = None,
    repo_root: Path,
    extra_roots: Sequence[Path] = (),
    dry_run: bool = False,
) -> dict[str, Any]:
    """R2 approved launch of an allowlisted safe desktop application or allowed folder (`shell=False`)."""
    clean_app = str(app_name or "").strip().lower()
    if clean_app not in SAFE_LAUNCHABLE_APPS:
        allowed_str = ", ".join(sorted(SAFE_LAUNCHABLE_APPS.keys()))
        raise AccessDeniedError(
            f"Güvenlik reddi: '{app_name}' beyaz listeli güvenli uygulamalar arasında değil (izinli: {allowed_str})."
        )
    spec = SAFE_LAUNCHABLE_APPS[clean_app]
    cmd: list[str] = [spec["exe"]]
    resolved_arg: str | None = None
    if target_path and str(target_path).strip():
        if not spec["allow_target_arg"]:
            raise AccessDeniedError(f"'{clean_app}' uygulaması için hedef argümanı desteklenmez.")
        if _SHELL_META_RE.search(str(target_path)):
            raise AccessDeniedError("Hedef yolunda kabuk metakarakterleri yasaktır.")
        resolved_p = resolve_pc_allowed_path(
            str(target_path),
            repo_root=repo_root,
            extra_roots=extra_roots,
            write=False,
        )
        if spec["target_kind"] == "dir" and not resolved_p.is_dir():
            raise NotADirectoryError(f"Dosya Gezgini yalnızca izinli bir klasörü açabilir: {resolved_p}")
        resolved_arg = str(resolved_p)
        cmd.append(resolved_arg)

    if dry_run:
        return {
            "ok": True,
            "app": clean_app,
            "label": spec["label"],
            "target": resolved_arg,
            "command": cmd,
            "status": "simulated_dry_run",
        }

    exe_path = shutil.which(spec["exe"]) or spec["exe"]
    cmd[0] = exe_path
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
    )
    return {
        "ok": True,
        "app": clean_app,
        "label": spec["label"],
        "target": resolved_arg,
        "pid": int(proc.pid),
        "status": "launched",
    }


def pc_run_sandbox_script_approved(
    language: str,
    code: str,
    *,
    cwd: str | None = None,
    timeout_sec: float = 10.0,
    repo_root: Path,
    extra_roots: Sequence[Path] = (),
) -> dict[str, Any]:
    """R3 approved script execution strictly inside Windows Job Object Sandbox (`windows_sandbox.py`)."""
    lang, clean_code = validate_sandbox_script_safety(language, code)
    eff_cwd = (
        resolve_pc_allowed_path(cwd, repo_root=repo_root, extra_roots=extra_roots, write=False)
        if cwd and str(cwd).strip()
        else resolve_pc_allowed_path("project", repo_root=repo_root, extra_roots=extra_roots, write=False)
    )
    if not eff_cwd.is_dir():
        eff_cwd = eff_cwd.parent
    eff_timeout = max(1.0, min(15.0, float(timeout_sec)))

    if lang == "python":
        cmd = [sys.executable, "-I", "-c", clean_code]
    else:
        ps_bin = shutil.which("powershell") or "powershell.exe"
        cmd = [ps_bin, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Restricted", "-Command", clean_code]

    res = run_in_os_sandbox(
        cmd,
        cwd=eff_cwd,
        limits=SandboxLimits(
            timeout_sec=eff_timeout,
            max_memory_mb=512,
            max_active_processes=8,
            max_output_chars=16_384,
            scrub_secret_env=True,
        ),
    )
    return {
        "ok": res.returncode == 0 and not res.timed_out,
        "language": lang,
        "cwd": str(eff_cwd),
        "returncode": res.returncode,
        "timed_out": res.timed_out,
        "stdout": redact_secrets(res.stdout),
        "stderr": redact_secrets(res.stderr),
        "duration_ms": res.duration_ms,
        "sandbox_mode": res.sandbox_mode,
        "job_enforced": res.job_enforced,
    }
