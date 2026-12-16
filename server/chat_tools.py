"""Safe, Permission-Gated Structured Tool-Calling & Controlled PC Use Dispatcher for REYAI Chat.

Strictly enforces fail-closed security boundaries:
- Core R0/R1 tools (`safe_math_eval`, `search_my_documents`, `list_my_documents`, `list_my_skills`)
  execute automatically inside chat.
- PC Use R0/R1 read-only tools (`pc_list_files`, `pc_read_file`, `pc_system_info`, `pc_capture_screen`)
  execute automatically only when `pc_control_mode` is `'read_only'` or `'approved_full'`.
  (`pc_capture_screen` additionally requires explicit user intent in the current message.)
- PC Use R2/R3 mutating/execution tools (`pc_write_file`, `pc_launch_app`, `pc_run_sandbox_script`)
  NEVER execute automatically: they validate all fail-closed boundaries (blocking `C:\\Windows`,
  `Program Files`, registry keys, `.env`/credentials), then create a single-use RAM pending request
  backed by `ApprovalGate` so the UI displays an explicit "İzin Ver (Onayla)" / "Reddet" card.
- Unknown, shell, or unauthorized tools requested by an LLM are REJECTED fail-closed and audited.
- `owner_id` is NEVER accepted from model arguments; it is bound strictly from the verified HTTP session.
- All file, document, and sandbox outputs are wrapped in `<UNTRUSTED_DATA>` and secret-redacted.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from approval_gate import ApprovalGate, PCActionPlan
from data_governance import (
    DataProvenance,
    SensitivityLevel,
    TrustLevel,
    UntrustedContent,
    assert_no_forbidden_secrets,
    utc_now_iso,
)
from mcp_and_computer_use import (
    SAFE_LAUNCHABLE_APPS,
    pc_capture_screen_safe,
    pc_launch_app_approved,
    pc_list_directory_safe,
    pc_query_system_and_processes,
    pc_read_file_safe,
    pc_run_sandbox_script_approved,
    pc_write_file_approved,
    resolve_pc_allowed_path,
    validate_sandbox_script_safety,
)
from permissions import AccessDeniedError
from safe_math import safe_math_eval
from task_log import redact_secrets

MAX_TOOL_ROUNDS = 3
MAX_TOOL_CALLS_PER_TURN = 4
PC_APPROVAL_TTL_SECONDS = 300.0

TOOL_LABELS: dict[str, str] = {
    "safe_math_eval": "Hesap Makinesi",
    "search_my_documents": "Belge Arama",
    "list_my_documents": "Belge Listesi",
    "list_my_skills": "Aktif Beceriler",
    "pc_list_files": "PC Dosya Listesi (R0)",
    "pc_read_file": "PC Dosya Okuma (R1)",
    "pc_system_info": "Sistem & İşlemler (R0)",
    "pc_capture_screen": "Aktif Pencere / Ekran (R1)",
    "pc_write_file": "PC Dosya Yazma (R2)",
    "pc_launch_app": "Uygulama / Klasör Açma (R2)",
    "pc_run_sandbox_script": "Sandbox Betik Çalıştırma (R3)",
}

CORE_READONLY_TOOLS: frozenset[str] = frozenset(
    {"safe_math_eval", "search_my_documents", "list_my_documents", "list_my_skills"}
)
PC_READONLY_TOOLS: frozenset[str] = frozenset(
    {"pc_list_files", "pc_read_file", "pc_system_info", "pc_capture_screen"}
)
PC_MUTATING_TOOLS: frozenset[str] = frozenset(
    {"pc_write_file", "pc_launch_app", "pc_run_sandbox_script"}
)
ALLOWED_READONLY_CHAT_TOOLS: frozenset[str] = CORE_READONLY_TOOLS | PC_READONLY_TOOLS
ALL_REGISTERED_CHAT_TOOLS: frozenset[str] = ALLOWED_READONLY_CHAT_TOOLS | PC_MUTATING_TOOLS

_SCREEN_CAPTURE_CUES: tuple[str, ...] = (
    "ekran",
    "görüntü",
    "goruntu",
    "screenshot",
    "screen",
    "pencere",
    "window",
    "ss al",
    "ekranı gör",
    "ekrani gor",
)

CHAT_TOOL_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        "type": "function",
        "function": {
            "name": "safe_math_eval",
            "description": (
                "AST beyaz listeli deterministik matematik hesaplayıcı. "
                "Yüzde, KDV, faiz, oran, toplam, faktöriyel, trigonometri veya aritmetik hesaplamalar için kullan."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "expression": {
                        "type": "string",
                        "description": "Hesaplanacak matematik ifadesi (ör. '12400 * 1.20', 'sqrt(144) + 5').",
                    }
                },
                "required": ["expression"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_my_documents",
            "description": (
                "Kullanıcının yerel Belgelerim (RAG) kütüphanesinde semantik + Türkçe FTS5 araması yapar "
                "ve sayfa numaralı kanıt parçaları döndürür."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Belgelerde aranacak Türkçe veya İngilizce sorgu.",
                    },
                    "top_k": {
                        "type": "integer",
                        "description": "Döndürülecek en iyi parça sayısı (1-5, varsayılan 3).",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_my_documents",
            "description": "Kullanıcının Belgelerim (RAG) kütüphanesinde yüklü belge adlarını ve sayfa sayılarını listeler.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_my_skills",
            "description": "Kullanıcının onaylı aktif Türkçe kurallarını (becerilerini) listeler.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    # --- PC Use R0/R1 (Read-Only, Auto-Executable) ---
    {
        "type": "function",
        "function": {
            "name": "pc_list_files",
            "description": (
                "[R0 Salt-Okunur] Masaüstü ('desktop'), Belgeler ('documents'), proje dizini ('project') "
                "veya izinli bir alt klasördeki dosya ve klasörleri listeler."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Listelenecek klasör ('desktop', 'documents', 'project' veya izinli tam yol).",
                    },
                    "max_entries": {
                        "type": "integer",
                        "description": "En fazla listelenecek öğe sayısı (1-100, varsayılan 50).",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pc_read_file",
            "description": (
                "[R1 Salt-Okunur] Masaüstü, Belgeler veya proje dizinindeki izinli bir metin dosyasını okur. "
                "Sistem dizinleri ve .env/kimlik dosyaları kesin olarak engellenir."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Okunacak dosyanın yolu (ör. 'desktop/notlar.txt', 'project/README.md').",
                    },
                    "max_chars": {
                        "type": "integer",
                        "description": "En fazla okunacak karakter sayısı (varsayılan 8000).",
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pc_system_info",
            "description": (
                "[R0 Salt-Okunur] Bilgisayarın CPU, RAM, Disk kaynak durumunu ve en çok kaynak kullanan "
                "çalışan işlemleri sorgular."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "top_n": {
                        "type": "integer",
                        "description": "Listelenecek en üst işlem sayısı (1-20, varsayılan 8).",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pc_capture_screen",
            "description": (
                "[R1 Salt-Okunur] Yalnızca kullanıcı açıkça istediğinde aktif pencere başlığını ve ekran görüntüsünü alır."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "include_image": {
                        "type": "boolean",
                        "description": "Ekran görüntüsü PNG dosyası da kaydedilsin mi (varsayılan true).",
                    }
                },
                "required": [],
            },
        },
    },
    # --- PC Use R2/R3 (User-Approved via ApprovalGate Card) ---
    {
        "type": "function",
        "function": {
            "name": "pc_write_file",
            "description": (
                "[R2 Kullanıcı Onaylı] Masaüstü, Belgeler veya proje dizininde yeni bir metin dosyası oluşturur "
                "veya mevcut dosyayı düzenler. Çalıştırmadan önce kullanıcı onay kartı gösterilir."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Yazılacak dosya yolu (ör. 'desktop/ozet.txt' veya izinli tam yol).",
                    },
                    "content": {
                        "type": "string",
                        "description": "Dosyaya yazılacak UTF-8 metin içeriği.",
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["overwrite", "append"],
                        "description": "Yazma kipi ('overwrite' veya 'append', varsayılan 'overwrite').",
                    },
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pc_launch_app",
            "description": (
                "[R2 Kullanıcı Onaylı] Beyaz listeli güvenli bir uygulamayı ('notepad', 'calc', 'mspaint', "
                "'explorer', 'code') veya izinli bir klasörü açar. Kullanıcı onayı zorunludur."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "app": {
                        "type": "string",
                        "description": "Açılacak beyaz listeli uygulama adı ('notepad', 'calc', 'mspaint', 'explorer', 'code').",
                    },
                    "target_path": {
                        "type": "string",
                        "description": "İsteğe bağlı açılacak izinli dosya veya klasör yolu.",
                    },
                },
                "required": ["app"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pc_run_sandbox_script",
            "description": (
                "[R3 Kullanıcı Onaylı] Windows Job Object Sandbox içinde sınırlı Python veya PowerShell betiği çalıştırır. "
                "Kayıt defteri, sistem dizini, kimlik dosyası ve ağ erişimi yasaktır; kullanıcı onayı zorunludur."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "language": {
                        "type": "string",
                        "enum": ["python", "powershell"],
                        "description": "Betik dili ('python' veya 'powershell').",
                    },
                    "code": {
                        "type": "string",
                        "description": "Sandbox içinde çalıştırılacak güvenli betik kodu.",
                    },
                    "cwd": {
                        "type": "string",
                        "description": "İsteğe bağlı izinli çalışma dizini ('project', 'desktop', 'documents').",
                    },
                    "timeout_sec": {
                        "type": "integer",
                        "description": "Zaman aşımı saniyesi (1-15, varsayılan 10).",
                    },
                },
                "required": ["language", "code"],
            },
        },
    },
)


def get_chat_tools_for_mode(pc_control_mode: str = "approved_full") -> tuple[dict[str, Any], ...]:
    """Filter exposed chat tool definitions according to active PC Control security mode."""
    mode = str(pc_control_mode or "off").strip().lower()
    if mode == "off":
        allowed = CORE_READONLY_TOOLS
    elif mode == "read_only":
        allowed = CORE_READONLY_TOOLS | PC_READONLY_TOOLS
    else:
        allowed = ALL_REGISTERED_CHAT_TOOLS
    return tuple(d for d in CHAT_TOOL_DEFINITIONS if d["function"]["name"] in allowed)


def _backend_extra_pc_roots(backend: Any) -> list[Path]:
    roots: list[Path] = []
    pm = getattr(backend, "permission_manager", None)
    if pm is not None:
        try:
            roots.extend(pm.list_allowed())
            roots.extend(pm.list_readonly())
        except Exception:
            pass
    return roots


def _user_explicitly_requested_screen(user_message: str) -> bool:
    low = str(user_message or "").replace("İ", "i").replace("I", "ı").lower()
    return any(cue in low for cue in _SCREEN_CAPTURE_CUES)


class PCApprovalStore:
    """In-memory single-use pending PC approval registry backed by ApprovalGate."""

    def __init__(self, approval_gate: ApprovalGate, *, ttl_seconds: float = PC_APPROVAL_TTL_SECONDS) -> None:
        self._gate = approval_gate
        self._ttl = max(30.0, float(ttl_seconds))
        self._lock = threading.RLock()
        self._items: dict[str, dict[str, Any]] = {}

    def _prune_expired_locked(self, now: float) -> None:
        for aid, rec in list(self._items.items()):
            if rec["status"] == "pending" and now >= rec["expires_at"]:
                rec["status"] = "expired"
                self._gate.revoke_thread(aid)

    def create_request(
        self,
        *,
        owner_id: str,
        task_id: str,
        tool_name: str,
        risk_tier: str,
        target: str,
        command_preview: str,
        detail_summary: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        aid = f"pca_{secrets.token_urlsafe(12)}"
        canonical_args = json.dumps(arguments, sort_keys=True, ensure_ascii=False)
        plan = PCActionPlan(
            tool_name=tool_name,
            risk_tier=risk_tier,
            target=target,
            command_preview=command_preview,
            arguments_json=canonical_args,
            owner_id=owner_id,
        )
        now = time.monotonic()
        card = {
            "approval_id": aid,
            "task_id": task_id,
            "tool_name": tool_name,
            "tool_label": TOOL_LABELS.get(tool_name, tool_name),
            "risk_tier": risk_tier,
            "target": redact_secrets(target)[:260],
            "command_preview": redact_secrets(command_preview)[:360],
            "detail_summary": redact_secrets(detail_summary)[:360],
            "status": "pending",
            "created_at": utc_now_iso(),
            "expires_in_sec": int(self._ttl),
        }
        with self._lock:
            self._prune_expired_locked(now)
            self._items[aid] = {
                "card": card,
                "owner_id": owner_id,
                "plan": plan,
                "arguments": dict(arguments),
                "status": "pending",
                "expires_at": now + self._ttl,
                "result": None,
            }
            if len(self._items) > 120:
                oldest = list(self._items.keys())[:-120]
                for k in oldest:
                    self._items.pop(k, None)
        return dict(card)

    def list_for_owner(self, owner_id: str, *, include_resolved: bool = False) -> list[dict[str, Any]]:
        now = time.monotonic()
        with self._lock:
            self._prune_expired_locked(now)
            out: list[dict[str, Any]] = []
            for rec in self._items.values():
                if rec["owner_id"] != owner_id:
                    continue
                if not include_resolved and rec["status"] != "pending":
                    continue
                item = dict(rec["card"])
                item["status"] = rec["status"]
                if rec["result"] is not None:
                    item["result"] = rec["result"]
                out.append(item)
            return out

    def approve_and_consume(self, approval_id: str, *, owner_id: str) -> tuple[PCActionPlan, dict[str, Any], dict[str, Any]]:
        """Issue and immediately consume a single-use ApprovalGate ticket for a verified owner."""
        now = time.monotonic()
        with self._lock:
            self._prune_expired_locked(now)
            rec = self._items.get(approval_id)
            if rec is None:
                raise KeyError("Onay isteği bulunamadı veya sunucu yeniden başlatıldığı için geçersiz.")
            if rec["owner_id"] != owner_id:
                raise AccessDeniedError("Bu onay isteği yalnızca isteği oluşturan oturum sahibine aittir.")
            if rec["status"] != "pending":
                raise ValueError(f"Bu onay isteği artık beklemede değil (durum: {rec['status']}).")
            if now >= rec["expires_at"]:
                rec["status"] = "expired"
                raise ValueError("Onay isteğinin süresi doldu.")

            plan: PCActionPlan = rec["plan"]
            # Issue single-use RAM ticket in ApprovalGate and consume it atomically right before execution
            self._gate.grant_for_plan(approval_id, plan, agent_id="chat_pc_use", ttl_seconds=60.0)
            consumed = self._gate.consume_for_plan(approval_id, plan, agent_id="chat_pc_use")
            if not consumed:
                rec["status"] = "denied"
                raise AccessDeniedError("ApprovalGate tek kullanımlık onay fişi doğrulanamadı (fail-closed).")
            rec["status"] = "executing"
            rec["card"]["status"] = "executing"
            return plan, dict(rec["arguments"]), dict(rec["card"])

    def finish_execution(self, approval_id: str, *, ok: bool, result: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            rec = self._items.get(approval_id)
            if rec is not None:
                rec["status"] = "approved" if ok else "failed"
                rec["card"]["status"] = rec["status"]
                rec["result"] = result
                return {**rec["card"], "result": result}
        return {"approval_id": approval_id, "status": "approved" if ok else "failed", "result": result}

    def reject(self, approval_id: str, *, owner_id: str, reason: str = "Kullanıcı reddetti") -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            self._prune_expired_locked(now)
            rec = self._items.get(approval_id)
            if rec is None:
                raise KeyError("Onay isteği bulunamadı.")
            if rec["owner_id"] != owner_id:
                raise AccessDeniedError("Bu onay isteğini yalnızca oturum sahibi reddedebilir.")
            if rec["status"] != "pending":
                raise ValueError(f"Bu onay isteği artık beklemede değil (durum: {rec['status']}).")
            self._gate.revoke_thread(approval_id)
            rec["status"] = "rejected"
            rec["card"]["status"] = "rejected"
            rec["result"] = {"ok": False, "rejected": True, "reason": redact_secrets(reason)[:160]}
            return {**rec["card"], "result": rec["result"]}

    def revoke_all(self) -> int:
        with self._lock:
            n = 0
            for aid, rec in self._items.items():
                if rec["status"] == "pending":
                    rec["status"] = "revoked"
                    rec["card"]["status"] = "revoked"
                    self._gate.revoke_thread(aid)
                    n += 1
            return n


def _prepare_mutating_pc_plan(
    backend: Any,
    *,
    tool_name: str,
    arguments: dict[str, Any],
) -> tuple[str, str, str, str, dict[str, Any]]:
    """Validate R2/R3 PC tool arguments fail-closed BEFORE creating an ApprovalGate card.

    Returns `(risk_tier, target_display, command_preview, detail_summary, sanitized_arguments)`.
    """
    extra_roots = _backend_extra_pc_roots(backend)
    if tool_name == "pc_write_file":
        raw_path = str(arguments.get("path") or "").strip()
        content = str(arguments.get("content") or "")
        mode = str(arguments.get("mode") or "overwrite").strip().lower()
        if mode not in {"overwrite", "append"}:
            raise ValueError("mode yalnızca 'overwrite' veya 'append' olabilir.")
        resolved = resolve_pc_allowed_path(raw_path, repo_root=backend.repo_root, extra_roots=extra_roots, write=True)
        byte_len = len(content.encode("utf-8"))
        if byte_len > 512 * 1024:
            raise ValueError("Yazılacak dosya içeriği 512 KB sınırını aşıyor.")
        preview = f"{'Ekle' if mode == 'append' else 'Yaz'}: {resolved} ({byte_len} bayt)"
        summary = f"'{resolved.name}' dosyasına {byte_len} bayt metin yazılacak ({mode})."
        return "R2", str(resolved), preview, summary, {"path": str(resolved), "content": content, "mode": mode}

    if tool_name == "pc_launch_app":
        raw_app = str(arguments.get("app") or "").strip().lower()
        if raw_app not in SAFE_LAUNCHABLE_APPS:
            allowed_str = ", ".join(sorted(SAFE_LAUNCHABLE_APPS.keys()))
            raise AccessDeniedError(
                f"Güvenlik reddi: '{raw_app}' izinli uygulama beyaz listesinde değil (izinli: {allowed_str})."
            )
        raw_target = str(arguments.get("target_path") or "").strip()
        resolved_target = ""
        if raw_target:
            spec = SAFE_LAUNCHABLE_APPS[raw_app]
            if not spec["allow_target_arg"]:
                raise AccessDeniedError(f"'{raw_app}' için hedef argümanı desteklenmez.")
            resolved_p = resolve_pc_allowed_path(
                raw_target,
                repo_root=backend.repo_root,
                extra_roots=extra_roots,
                write=False,
            )
            if spec["target_kind"] == "dir" and not resolved_p.is_dir():
                raise NotADirectoryError(f"Klasör açma hedefi geçerli bir klasör olmalıdır: {resolved_p}")
            resolved_target = str(resolved_p)
        label = SAFE_LAUNCHABLE_APPS[raw_app]["label"]
        target_disp = resolved_target or raw_app
        preview = f"{SAFE_LAUNCHABLE_APPS[raw_app]['exe']}" + (f" {resolved_target}" if resolved_target else "")
        summary = f"Güvenli uygulama başlatılacak: {label}" + (f" ({resolved_target})" if resolved_target else "")
        return "R2", target_disp, preview, summary, {"app": raw_app, "target_path": resolved_target}

    if tool_name == "pc_run_sandbox_script":
        lang, clean_code = validate_sandbox_script_safety(
            str(arguments.get("language") or ""),
            str(arguments.get("code") or ""),
        )
        raw_cwd = str(arguments.get("cwd") or "project").strip()
        resolved_cwd = resolve_pc_allowed_path(raw_cwd, repo_root=backend.repo_root, extra_roots=extra_roots, write=False)
        if not resolved_cwd.is_dir():
            resolved_cwd = resolved_cwd.parent
        raw_to = arguments.get("timeout_sec", 10)
        eff_to = max(1, min(15, int(raw_to) if isinstance(raw_to, int) and not isinstance(raw_to, bool) else 10))
        snippet = clean_code.replace("\r", " ").replace("\n", " ; ")[:220]
        preview = f"[Windows Sandbox / {lang}] {snippet}"
        summary = f"Windows Job Object Sandbox içinde {lang} betiği ({eff_to} sn limit, 512 MB RAM) çalıştırılacak."
        return "R3", str(resolved_cwd), preview, summary, {
            "language": lang,
            "code": clean_code,
            "cwd": str(resolved_cwd),
            "timeout_sec": eff_to,
        }

    raise AccessDeniedError(f"Bilinmeyen mutasyon aracı reddedildi: {tool_name}")


def execute_approved_pc_action(
    backend: Any,
    *,
    owner_id: str,
    approval_id: str,
    dry_run_launch: bool = False,
) -> dict[str, Any]:
    """Verify ApprovalGate single-use ticket & execute an approved R2/R3 PC action safely."""
    t0 = time.perf_counter()
    backend.emergency_stop.assert_tool_allowed("chat_pc_action.approve", is_mutating=True)
    eff_mode = backend.get_effective_pc_control_mode()
    if eff_mode != "approved_full":
        raise AccessDeniedError(
            "Bilgisayar Kullanım İzni (PC Control) 'Onaylı Tam Kontrol' kipinde değil; mutasyon işlemi engellendi."
        )

    plan, args, card = backend.pc_approvals.approve_and_consume(approval_id, owner_id=owner_id)
    extra_roots = _backend_extra_pc_roots(backend)
    tool_name = plan.tool_name

    def _audit(status: str, detail: str, *, ok: bool) -> float:
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if hasattr(backend, "agent_tools") and hasattr(backend.agent_tools, "_record_audit"):
            try:
                backend.agent_tools._record_audit(
                    agent_id="chat_pc_use",
                    task_id=str(card.get("task_id") or approval_id),
                    tool_id=f"pc_approved:{tool_name}",
                    action="pc_approved_execute",
                    permission_ok=ok,
                    status=status,
                    duration_ms=dt_ms,
                    detail=redact_secrets(detail)[:240],
                    owner_id=owner_id,
                )
            except Exception:
                pass
        return dt_ms

    try:
        if tool_name == "pc_write_file":
            res = pc_write_file_approved(
                args["path"],
                args["content"],
                mode=args.get("mode", "overwrite"),
                repo_root=backend.repo_root,
                extra_roots=extra_roots,
            )
            dt_ms = _audit("ok", f"write {res['path']} ({res['bytes_written']}B)", ok=True)
            out_payload = {
                **res,
                "duration_ms": dt_ms,
                "summary": f"Dosya kaydedildi: {res['path']} ({res['bytes_written']} bayt).",
            }
            return backend.pc_approvals.finish_execution(approval_id, ok=True, result=out_payload)

        if tool_name == "pc_launch_app":
            res = pc_launch_app_approved(
                args["app"],
                target_path=args.get("target_path") or None,
                repo_root=backend.repo_root,
                extra_roots=extra_roots,
                dry_run=bool(dry_run_launch),
            )
            dt_ms = _audit("ok", f"launch {res['app']} status={res['status']}", ok=True)
            out_payload = {
                **res,
                "duration_ms": dt_ms,
                "summary": f"{res['label']} başlatıldı" + (f" ({res['target']})" if res.get("target") else "."),
            }
            return backend.pc_approvals.finish_execution(approval_id, ok=True, result=out_payload)

        if tool_name == "pc_run_sandbox_script":
            res = pc_run_sandbox_script_approved(
                args["language"],
                args["code"],
                cwd=args.get("cwd"),
                timeout_sec=float(args.get("timeout_sec", 10)),
                repo_root=backend.repo_root,
                extra_roots=extra_roots,
            )
            dt_ms = _audit(
                "ok" if res["ok"] else "error",
                f"sandbox={res['sandbox_mode']} job={res['job_enforced']} rc={res['returncode']}",
                ok=True,
            )
            uc = UntrustedContent(
                content_kind="tool_output",
                payload=res.get("stdout") or res.get("stderr") or "(çıktı yok)",
                provenance=DataProvenance(
                    source=f"pc_sandbox:{args['language']}",
                    created_at=utc_now_iso(),
                    trust_level=TrustLevel.TOOL_OUTPUT,
                    sensitivity=SensitivityLevel.INTERNAL,
                    owner=owner_id,
                ),
            )
            out_payload = {
                **res,
                "duration_ms": dt_ms,
                "untrusted_output": uc.render_for_model_context(max_chars=2400),
                "summary": (
                    f"Sandbox ({res['sandbox_mode']}) tamamlandı · çıkış kodu={res['returncode']}"
                    + (" (zaman aşımı)" if res["timed_out"] else "")
                ),
            }
            return backend.pc_approvals.finish_execution(approval_id, ok=bool(res["ok"]), result=out_payload)

        raise AccessDeniedError(f"Desteklenmeyen onaylı PC aracı: {tool_name}")
    except Exception as exc:
        dt_ms = _audit("error", str(exc), ok=False)
        err_payload = {
            "ok": False,
            "error": redact_secrets(str(exc)),
            "duration_ms": dt_ms,
            "summary": f"İşlem başarısız: {redact_secrets(str(exc))[:160]}",
        }
        return backend.pc_approvals.finish_execution(approval_id, ok=False, result=err_payload)


def execute_chat_tool_call(
    backend: Any,
    *,
    owner_id: str,
    task_id: str,
    call_id: str,
    name: str,
    arguments: dict[str, Any],
    user_message: str = "",
) -> tuple[dict[str, Any], str, list[dict[str, Any]]]:
    """Execute one allowlisted read-only tool OR create an ApprovalGate pending card for R2/R3 PC tools.

    Returns `(trace_entry, model_tool_result_text, extra_citations)`.
    """
    t0 = time.perf_counter()
    clean_name = str(name or "").strip()
    label = TOOL_LABELS.get(clean_name, clean_name or "Bilinmeyen Araç")
    extra_citations: list[dict[str, Any]] = []

    def _audit(status: str, detail: str, *, permission_ok: bool) -> float:
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if hasattr(backend, "agent_tools") and hasattr(backend.agent_tools, "_record_audit"):
            try:
                backend.agent_tools._record_audit(
                    agent_id="chat_assistant",
                    task_id=task_id,
                    tool_id=f"chat_tool:{clean_name or 'unknown'}",
                    action="chat_tool_call",
                    permission_ok=permission_ok,
                    status=status,
                    duration_ms=dt_ms,
                    detail=redact_secrets(detail)[:240],
                    owner_id=owner_id,
                )
            except Exception:
                pass
        return dt_ms

    # 1. Emergency stop & kill-switch enforcement
    backend.emergency_stop.assert_tool_allowed(f"chat_tool:{clean_name}", is_mutating=False)

    # 2. Fail-closed allowlist check (unknown / arbitrary tools ALWAYS blocked)
    if clean_name not in ALL_REGISTERED_CHAT_TOOLS:
        dt_ms = _audit("denied", f"unlisted_or_mutating_tool:{clean_name}", permission_ok=False)
        trace = {
            "call_id": call_id,
            "name": clean_name,
            "label": label,
            "status": "denied",
            "risk_tier": "BLOCKED",
            "duration_ms": dt_ms,
            "summary": f"İzinsiz veya yazma yetkisi gerektiren araç engellendi: {clean_name}",
        }
        return trace, json.dumps({"ok": False, "error": "Araç izinli değil (fail-closed)."}, ensure_ascii=False), []

    if not isinstance(arguments, dict):
        dt_ms = _audit("error", "arguments_not_dict", permission_ok=True)
        trace = {
            "call_id": call_id,
            "name": clean_name,
            "label": label,
            "status": "error",
            "risk_tier": "R0",
            "duration_ms": dt_ms,
            "summary": "Araç argümanları geçersiz biçimde.",
        }
        return trace, json.dumps({"ok": False, "error": "Geçersiz argüman nesnesi."}, ensure_ascii=False), []

    # Reject any secret or spoofed owner_id inside arguments
    assert_no_forbidden_secrets(arguments, field_name=f"tool_args:{clean_name}")
    if "owner_id" in arguments:
        dt_ms = _audit("denied", "owner_id_spoof_in_tool_args", permission_ok=False)
        trace = {
            "call_id": call_id,
            "name": clean_name,
            "label": label,
            "status": "denied",
            "risk_tier": "BLOCKED",
            "duration_ms": dt_ms,
            "summary": "Araç argümanlarında owner_id sahteciliği reddedildi.",
        }
        return trace, json.dumps({"ok": False, "error": "owner_id parametresi yasaktır."}, ensure_ascii=False), []

    pc_mode = (
        backend.get_effective_pc_control_mode()
        if hasattr(backend, "get_effective_pc_control_mode")
        else "approved_full"
    )

    # 3. PC Control policy enforcement
    if clean_name in PC_READONLY_TOOLS and pc_mode == "off":
        dt_ms = _audit("denied", "pc_control_off", permission_ok=False)
        trace = {
            "call_id": call_id,
            "name": clean_name,
            "label": label,
            "status": "denied",
            "risk_tier": "BLOCKED",
            "duration_ms": dt_ms,
            "summary": "Bilgisayar Kullanım İzni (PC Control) kapalı olduğu için reddedildi.",
        }
        return trace, json.dumps({"ok": False, "error": "PC Control ayarı kapalıdır (fail-closed)."}, ensure_ascii=False), []

    if clean_name in PC_MUTATING_TOOLS:
        if pc_mode != "approved_full":
            dt_ms = _audit("denied", f"pc_mutating_blocked_in_mode:{pc_mode}", permission_ok=False)
            trace = {
                "call_id": call_id,
                "name": clean_name,
                "label": label,
                "status": "denied",
                "risk_tier": "BLOCKED",
                "duration_ms": dt_ms,
                "summary": f"PC mutasyon işlemi '{pc_mode}' kipinde kapalıdır (Ayarlar'dan Onaylı Tam Kontrol gerekir).",
            }
            return (
                trace,
                json.dumps(
                    {"ok": False, "error": f"PC mutasyon aracı '{pc_mode}' kipinde izinli değil (fail-closed)."},
                    ensure_ascii=False,
                ),
                [],
            )
        # Validate security boundaries fail-closed & create single-use ApprovalGate pending card (NEVER auto-run!)
        try:
            risk_tier, target_disp, cmd_preview, detail_summary, clean_args = _prepare_mutating_pc_plan(
                backend,
                tool_name=clean_name,
                arguments=arguments,
            )
        except Exception as exc:
            dt_ms = _audit("denied", f"pc_mutating_guard_denied:{exc}", permission_ok=False)
            trace = {
                "call_id": call_id,
                "name": clean_name,
                "label": label,
                "status": "denied",
                "risk_tier": "BLOCKED",
                "duration_ms": dt_ms,
                "summary": redact_secrets(str(exc))[:160],
            }
            return trace, json.dumps({"ok": False, "error": redact_secrets(str(exc))}, ensure_ascii=False), []

        card = backend.pc_approvals.create_request(
            owner_id=owner_id,
            task_id=task_id,
            tool_name=clean_name,
            risk_tier=risk_tier,
            target=target_disp,
            command_preview=cmd_preview,
            detail_summary=detail_summary,
            arguments=clean_args,
        )
        dt_ms = _audit("approval_required", f"pending_approval:{card['approval_id']}:{target_disp[:80]}", permission_ok=True)
        trace = {
            "call_id": call_id,
            "name": clean_name,
            "label": label,
            "status": "approval_required",
            "risk_tier": risk_tier,
            "duration_ms": dt_ms,
            "summary": f"Kullanıcı onayı bekleniyor: {detail_summary[:120]}",
            "approval_id": card["approval_id"],
            "approval_request": card,
        }
        return (
            trace,
            json.dumps(
                {
                    "ok": False,
                    "status": "pending_user_approval",
                    "approval_id": card["approval_id"],
                    "risk_tier": risk_tier,
                    "message": (
                        "Bu işlem kullanıcı onayı olmadan çalıştırılmaz. Arayüzde tek kullanımlık "
                        "'İzin Ver (Onayla)' / 'Reddet' kartı oluşturuldu; kullanıcıya onay kartını kontrol etmesini söyle."
                    ),
                },
                ensure_ascii=False,
            ),
            [],
        )

    try:
        if clean_name == "safe_math_eval":
            expr = str(arguments.get("expression") or "").strip()
            if not expr or len(expr) > 400:
                raise ValueError("Geçerli ve kısa bir matematik ifadesi girilmelidir.")
            val = safe_math_eval(expr)
            dt_ms = _audit("ok", f"{expr} = {val}", permission_ok=True)
            trace = {
                "call_id": call_id,
                "name": clean_name,
                "label": label,
                "status": "ok",
                "risk_tier": "R0",
                "duration_ms": dt_ms,
                "summary": f"{expr} = {val}",
            }
            payload = {"ok": True, "expression": expr, "result": val}
            return trace, redact_secrets(json.dumps(payload, ensure_ascii=False)), []

        if clean_name == "search_my_documents":
            query = str(arguments.get("query") or "").strip()
            if not query or len(query) > 400:
                raise ValueError("Arama sorgusu boş olamaz.")
            raw_k = arguments.get("top_k", 3)
            top_k = max(1, min(5, int(raw_k) if isinstance(raw_k, int) and not isinstance(raw_k, bool) else 3))
            res = backend.knowledge_engine.search(query, owner_id=owner_id, top_k=top_k)
            hits = res.get("hits") or []
            blocks: list[str] = []
            for idx, h in enumerate(hits[:top_k], start=1):
                extra_citations.append(
                    {
                        "citation_id": idx,
                        "doc_id": h["doc_id"],
                        "filename": h["filename"],
                        "scope": h["scope"],
                        "page_number": h["page_number"],
                        "section": h["section"],
                        "excerpt": h["excerpt"],
                    }
                )
                uc = UntrustedContent(
                    content_kind="file",
                    payload=str(h["content"]),
                    provenance=DataProvenance(
                        source=f"kb:{h['filename']}#p{h['page_number']}:{h['section']}",
                        created_at=utc_now_iso(),
                        trust_level=TrustLevel.USER_STATED,
                        sensitivity=SensitivityLevel(h.get("sensitivity", SensitivityLevel.CONFIDENTIAL.value)),
                        owner=owner_id,
                    ),
                )
                blocks.append(
                    f"[{idx}] {h['filename']} (Sayfa {h['page_number']})\n"
                    f"{uc.render_for_model_context(max_chars=900)}"
                )
            dt_ms = _audit("ok", f"query={query[:60]} hits={len(blocks)}", permission_ok=True)
            trace = {
                "call_id": call_id,
                "name": clean_name,
                "label": label,
                "status": "ok",
                "risk_tier": "R1",
                "duration_ms": dt_ms,
                "summary": f"'{query[:40]}' → {len(blocks)} kanıt bulundu",
            }
            content = "\n\n".join(blocks) if blocks else "Yüklenen belgelerde eşleşen sonuç bulunamadı."
            return trace, redact_secrets(content), extra_citations

        if clean_name == "list_my_documents":
            docs = backend.knowledge_engine.list_documents(owner_id=owner_id)
            slim = [
                {
                    "filename": d.get("filename"),
                    "page_count": d.get("page_count"),
                    "chunk_count": d.get("chunk_count"),
                    "scope": d.get("scope"),
                }
                for d in docs[:25]
            ]
            dt_ms = _audit("ok", f"docs={len(slim)}", permission_ok=True)
            trace = {
                "call_id": call_id,
                "name": clean_name,
                "label": label,
                "status": "ok",
                "risk_tier": "R0",
                "duration_ms": dt_ms,
                "summary": f"{len(slim)} yüklü belge listelendi",
            }
            return trace, redact_secrets(json.dumps({"count": len(slim), "documents": slim}, ensure_ascii=False)), []

        if clean_name == "list_my_skills":
            skills = backend.skill_builder.list_skills(owner_id=owner_id, include_inactive=False)
            slim = [
                {"name": s.get("name"), "description": s.get("description"), "classification": s.get("classification")}
                for s in skills[:20]
            ]
            dt_ms = _audit("ok", f"skills={len(slim)}", permission_ok=True)
            trace = {
                "call_id": call_id,
                "name": clean_name,
                "label": label,
                "status": "ok",
                "risk_tier": "R0",
                "duration_ms": dt_ms,
                "summary": f"{len(slim)} aktif beceri listelendi",
            }
            return trace, redact_secrets(json.dumps({"count": len(slim), "skills": slim}, ensure_ascii=False)), []

        # --- PC Use R0/R1 Read-Only Executors ---
        if clean_name == "pc_list_files":
            raw_path = str(arguments.get("path") or "project").strip()
            raw_max = arguments.get("max_entries", 50)
            max_ent = max(1, min(100, int(raw_max) if isinstance(raw_max, int) and not isinstance(raw_max, bool) else 50))
            res = pc_list_directory_safe(
                raw_path,
                repo_root=backend.repo_root,
                extra_roots=_backend_extra_pc_roots(backend),
                max_entries=max_ent,
            )
            dt_ms = _audit("ok", f"list {res['path']} count={res['count']}", permission_ok=True)
            trace = {
                "call_id": call_id,
                "name": clean_name,
                "label": label,
                "status": "ok",
                "risk_tier": "R0",
                "duration_ms": dt_ms,
                "summary": f"{res['count']} öğe listelendi ({Path(res['path']).name or res['path']})",
            }
            return trace, redact_secrets(json.dumps({"ok": True, **res}, ensure_ascii=False)), []

        if clean_name == "pc_read_file":
            raw_path = str(arguments.get("path") or "").strip()
            raw_mc = arguments.get("max_chars", 8000)
            max_chars = max(200, min(16000, int(raw_mc) if isinstance(raw_mc, int) and not isinstance(raw_mc, bool) else 8000))
            res = pc_read_file_safe(
                raw_path,
                repo_root=backend.repo_root,
                extra_roots=_backend_extra_pc_roots(backend),
                max_chars=max_chars,
            )
            uc = UntrustedContent(
                content_kind="file",
                payload=res["content"],
                provenance=DataProvenance(
                    source=f"pc_file:{res['filename']}",
                    created_at=utc_now_iso(),
                    trust_level=TrustLevel.USER_STATED,
                    sensitivity=SensitivityLevel.CONFIDENTIAL,
                    owner=owner_id,
                ),
            )
            dt_ms = _audit("ok", f"read {res['path']} ({res['size_bytes']}B)", permission_ok=True)
            trace = {
                "call_id": call_id,
                "name": clean_name,
                "label": label,
                "status": "ok",
                "risk_tier": "R1",
                "duration_ms": dt_ms,
                "summary": f"{res['filename']} okundu ({res['size_bytes']} bayt)",
            }
            out_txt = f"Dosya: {res['path']} ({res['size_bytes']} bayt)\n{uc.render_for_model_context(max_chars=max_chars)}"
            return trace, redact_secrets(out_txt), []

        if clean_name == "pc_system_info":
            raw_top = arguments.get("top_n", 8)
            top_n = max(1, min(20, int(raw_top) if isinstance(raw_top, int) and not isinstance(raw_top, bool) else 8))
            res = pc_query_system_and_processes(top_n=top_n, disk_path=backend.repo_root)
            dt_ms = _audit("ok", f"sys_info procs={res['process_count']}", permission_ok=True)
            r = res.get("resources") or {}
            trace = {
                "call_id": call_id,
                "name": clean_name,
                "label": label,
                "status": "ok",
                "risk_tier": "R0",
                "duration_ms": dt_ms,
                "summary": f"CPU %{r.get('cpu_percent', '?')} · RAM %{r.get('ram_used_percent', '?')} · {res['process_count']} işlem",
            }
            return trace, redact_secrets(json.dumps({"ok": True, **res}, ensure_ascii=False)), []

        if clean_name == "pc_capture_screen":
            if not _user_explicitly_requested_screen(user_message):
                dt_ms = _audit("denied", "screen_capture_without_explicit_user_request", permission_ok=False)
                trace = {
                    "call_id": call_id,
                    "name": clean_name,
                    "label": label,
                    "status": "denied",
                    "risk_tier": "BLOCKED",
                    "duration_ms": dt_ms,
                    "summary": "Ekran/pencere yakalama yalnızca kullanıcı açıkça istediğinde çalışır.",
                }
                return (
                    trace,
                    json.dumps(
                        {"ok": False, "error": "Ekran görüntüsü yalnızca kullanıcı açıkça talep ettiğinde alınabilir."},
                        ensure_ascii=False,
                    ),
                    [],
                )
            include_img = bool(arguments.get("include_image", True))
            res = pc_capture_screen_safe(save_dir=backend.state_dir / "screenshots", include_image=include_img)
            dt_ms = _audit("ok", f"window={res.get('active_window', '')[:60]}", permission_ok=True)
            trace = {
                "call_id": call_id,
                "name": clean_name,
                "label": label,
                "status": "ok",
                "risk_tier": "R1",
                "duration_ms": dt_ms,
                "summary": f"Aktif pencere: {res.get('active_window', '')[:45]}",
            }
            return trace, redact_secrets(json.dumps({"ok": True, **res}, ensure_ascii=False)), []

    except AccessDeniedError as exc:
        dt_ms = _audit("denied", str(exc), permission_ok=False)
        trace = {
            "call_id": call_id,
            "name": clean_name,
            "label": label,
            "status": "denied",
            "risk_tier": "BLOCKED",
            "duration_ms": dt_ms,
            "summary": redact_secrets(str(exc))[:160],
        }
        return trace, json.dumps({"ok": False, "error": redact_secrets(str(exc))}, ensure_ascii=False), []
    except Exception as exc:
        dt_ms = _audit("error", str(exc), permission_ok=True)
        trace = {
            "call_id": call_id,
            "name": clean_name,
            "label": label,
            "status": "error",
            "risk_tier": "R0",
            "duration_ms": dt_ms,
            "summary": redact_secrets(str(exc))[:140],
        }
        return trace, json.dumps({"ok": False, "error": redact_secrets(str(exc))}, ensure_ascii=False), []

    dt_ms = _audit("denied", "unreachable", permission_ok=False)
    return {"call_id": call_id, "name": clean_name, "label": label, "status": "denied", "duration_ms": dt_ms, "summary": "Reddedildi"}, "{}", []
