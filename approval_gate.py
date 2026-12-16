"""Süreç içi RAM tabanlı tek kullanımlık onay (ApprovalGate) ve güvenlik doğrulama (ValidationGate) kapıları.

Önemli güvenlik garantileri:
- Ne ApprovalGate._process_secret / ticket_id ne de ValidationGate._process_secret /
  proof_token hiçbir zaman AgentState, Command(resume=...), checkpoints.sqlite veya
  task_plans.sqlite içine yazılmaz.
- ApprovalGate (kullanıcı iradesi) ve ValidationGate (otomatik güvenlik doğrulama
  kanıtı) kesin olarak ayrık iki RAM kapısıdır; biri diğerinin yerine geçemez.
- Yalnızca REPL katmanında confirm_with_user() == True döndüğünde ApprovalGate.grant_for_plan()
  çağrılabilir; yalnızca ok=True doğrulama sonucu için ValidationGate.record_validated_plan()
  çağrılabilir.
- apply_write_node / _prompt_and_apply diske yazmadan hemen önce planın kanonik
  alanlarından parmak izini yeniden hesaplayıp her iki kapıdan tek kullanımlık
  olarak tüketir.
- Program yeniden başlatıldığında her iki RAM tablosu da boş olduğu için eski
  doğrulama ve onaylar geçersizdir.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import secrets
import threading
import time
import uuid
import weakref
from collections import OrderedDict
from dataclasses import InitVar, dataclass, field
from pathlib import Path
from typing import Any, Callable


def _resolve_real(path: str | Path) -> Path:
    return Path(os.path.realpath(os.fspath(path)))


def compute_plan_fingerprint(
    operation: str,
    target: str | Path,
    existed: bool,
    base_sha256: str | None,
    new_content: str,
    diff_text: str,
) -> str:
    """Yazma planının kanonik alanlarından deterministik SHA-256 parmak izi hesaplar."""
    norm_target = os.path.normcase(str(_resolve_real(target)))
    new_sha256 = hashlib.sha256(new_content.encode("utf-8")).hexdigest()
    diff_sha256 = hashlib.sha256(diff_text.encode("utf-8")).hexdigest()
    canonical = json.dumps(
        {
            "op": operation,
            "target": norm_target,
            "existed": bool(existed),
            "base_sha256": base_sha256,
            "new_sha256": new_sha256,
            "diff_sha256": diff_sha256,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class WritePlan:
    """Uygulanmadan önce kullanıcı onayına sunulan değişiklik planı."""

    operation: str
    target: Path
    existed: bool
    old_content: str
    new_content: str
    diff_text: str
    base_sha256: str | None = None

    def canonical_fingerprint(self) -> str:
        """Plan alanlarından kanonik parmak izini her çağrıda yeniden hesaplar."""
        return compute_plan_fingerprint(
            operation=self.operation,
            target=self.target,
            existed=self.existed,
            base_sha256=self.base_sha256,
            new_content=self.new_content,
            diff_text=self.diff_text,
        )


def compute_directory_plan_fingerprint(plan: "DirectoryPlan") -> str:
    """Dizin oluşturma planının kanonik alanlarından deterministik SHA-256 parmak izi hesaplar."""
    norm_target = os.path.normcase(str(_resolve_real(plan.target)))
    norm_parent = os.path.normcase(str(_resolve_real(plan.parent)))
    norm_ancestors = [os.path.normcase(str(p)) for p in plan.planned_ancestors]
    canonical = json.dumps(
        {
            "plan_kind": "directory",
            "op": plan.operation,
            "target": norm_target,
            "parent": norm_parent,
            "existed": bool(plan.existed),
            "allow_existing": bool(plan.allow_existing),
            "planned_ancestors": norm_ancestors,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class DirectoryPlan:
    """Uygulanmadan önce ValidationGate ve ApprovalGate'e sunulan tek-düzey dizin planı."""

    target: Path
    parent: Path
    existed: bool
    allow_existing: bool = False
    planned_ancestors: tuple[str, ...] = ()
    operation: str = "mkdir"
    plan_kind: str = "directory"
    plan_id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def __post_init__(self) -> None:
        if self.operation != "mkdir":
            raise ValueError(f"DirectoryPlan.operation yalnızca 'mkdir' olabilir: {self.operation!r}")
        if self.plan_kind != "directory":
            raise ValueError(f"DirectoryPlan.plan_kind yalnızca 'directory' olabilir: {self.plan_kind!r}")
        if not isinstance(self.target, Path) or not isinstance(self.parent, Path):
            raise TypeError("DirectoryPlan.target ve parent Path olmalıdır.")


def compute_pc_action_fingerprint(plan: "PCActionPlan") -> str:
    """R2/R3 bilgisayar kullanımı (PC Use) eylem planının kanonik alanlarından SHA-256 parmak izi hesaplar."""
    canonical = json.dumps(
        {
            "plan_kind": "pc_action",
            "op": plan.operation,
            "tool_name": plan.tool_name,
            "risk_tier": plan.risk_tier,
            "target": plan.target,
            "command_preview": plan.command_preview,
            "arguments_json": plan.arguments_json,
            "owner_id": plan.owner_id,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class PCActionPlan:
    """R2/R3 PC mutasyon/komut işlemi için ApprovalGate tek kullanımlık onay planı."""

    tool_name: str
    risk_tier: str
    target: str
    command_preview: str
    arguments_json: str
    owner_id: str
    operation: str = "pc_action"
    plan_kind: str = "pc_action"
    plan_id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def __post_init__(self) -> None:
        if self.plan_kind != "pc_action":
            raise ValueError(f"PCActionPlan.plan_kind yalnızca 'pc_action' olabilir: {self.plan_kind!r}")
        if self.risk_tier not in {"R2", "R3"}:
            raise ValueError(f"PCActionPlan.risk_tier yalnızca R2 veya R3 olabilir: {self.risk_tier!r}")
        if not self.tool_name.strip() or not self.owner_id.strip():
            raise ValueError("PCActionPlan için tool_name ve owner_id zorunludur.")


def _compute_any_plan_fingerprint(plan: WritePlan | DirectoryPlan | PCActionPlan) -> tuple[str, str]:
    """WritePlan, DirectoryPlan veya PCActionPlan için ayrık (plan_kind, fingerprint) çifti döndürür."""
    if isinstance(plan, WritePlan):
        fp = compute_plan_fingerprint(
            operation=plan.operation,
            target=plan.target,
            existed=plan.existed,
            base_sha256=plan.base_sha256,
            new_content=plan.new_content,
            diff_text=plan.diff_text,
        )
        return "file", fp
    if isinstance(plan, DirectoryPlan):
        return "directory", compute_directory_plan_fingerprint(plan)
    if isinstance(plan, PCActionPlan):
        return "pc_action", compute_pc_action_fingerprint(plan)
    raise TypeError("Yalnızca WritePlan, DirectoryPlan veya PCActionPlan desteklenir.")

DEFAULT_VALIDATION_PROOF_TTL_SECONDS: float = 600.0
MAX_VALIDATION_PROOF_TTL_SECONDS: float = 86_400.0
_NS_PER_SECOND: int = 1_000_000_000
_MAX_VALIDATION_PROOF_TTL_NS: int = int(MAX_VALIDATION_PROOF_TTL_SECONDS) * _NS_PER_SECOND
_VALIDATION_PROOF_PREFIX: str = "vproof_"
_APPROVAL_TICKET_PREFIX: str = "atkt_"
_MAX_EPHEMERAL_REDACT_TOKENS: int = 128
_MIN_REDACT_TOKEN_LEN: int = 8

_TOKEN_STORE_LOCK = threading.Lock()
_LIVE_PROOF_TOKENS: dict[int, tuple[weakref.ref[Any], str]] = {}
_EPHEMERAL_REDACT_RING: OrderedDict[str, int] = OrderedDict()


def _prune_ephemeral_tokens_locked(now_ns: int) -> None:
    expired = [tok for tok, exp_ns in _EPHEMERAL_REDACT_RING.items() if now_ns >= exp_ns]
    for tok in expired:
        _EPHEMERAL_REDACT_RING.pop(tok, None)
    while len(_EPHEMERAL_REDACT_RING) > _MAX_EPHEMERAL_REDACT_TOKENS:
        _EPHEMERAL_REDACT_RING.popitem(last=False)


def _register_ephemeral_token(token: str, *, ttl_ns: int | None = None) -> None:
    """Sınırlı ömürlü, sabit kapasiteli ve yalnız RAM içi redaction kaydı ekler."""
    if not isinstance(token, str) or len(token) < _MIN_REDACT_TOKEN_LEN:
        return
    eff_ttl_ns = (
        ttl_ns
        if isinstance(ttl_ns, int) and not isinstance(ttl_ns, bool) and 0 < ttl_ns <= _MAX_VALIDATION_PROOF_TTL_NS
        else int(DEFAULT_VALIDATION_PROOF_TTL_SECONDS) * _NS_PER_SECOND
    )
    now_ns = time.monotonic_ns()
    with _TOKEN_STORE_LOCK:
        _prune_ephemeral_tokens_locked(now_ns)
        _EPHEMERAL_REDACT_RING[token] = now_ns + eff_ttl_ns
        _EPHEMERAL_REDACT_RING.move_to_end(token)
        while len(_EPHEMERAL_REDACT_RING) > _MAX_EPHEMERAL_REDACT_TOKENS:
            _EPHEMERAL_REDACT_RING.popitem(last=False)


def _register_live_proof_token(proof: "ValidationProof", token: str, *, ttl_ns: int | None = None) -> None:
    obj_id = id(proof)

    def _on_proof_gc(_ref: weakref.ref[Any], key: int = obj_id) -> None:
        with _TOKEN_STORE_LOCK:
            entry = _LIVE_PROOF_TOKENS.get(key)
            if entry is not None and entry[0] is _ref:
                _LIVE_PROOF_TOKENS.pop(key, None)

    ref = weakref.ref(proof, _on_proof_gc)
    with _TOKEN_STORE_LOCK:
        _LIVE_PROOF_TOKENS[obj_id] = (ref, token)
    _register_ephemeral_token(token, ttl_ns=ttl_ns)


def _iter_active_ram_tokens() -> tuple[str, ...]:
    """Redaction/governance sınırları için aktif RAM token'larının kilit dışı salt-okunur anlık kopyasını döner."""
    now_ns = time.monotonic_ns()
    tokens: set[str] = set()
    with _TOKEN_STORE_LOCK:
        _prune_ephemeral_tokens_locked(now_ns)
        dead_keys: list[int] = []
        for key, (ref, tok) in _LIVE_PROOF_TOKENS.items():
            if ref() is None:
                dead_keys.append(key)
            elif len(tok) >= _MIN_REDACT_TOKEN_LEN:
                tokens.add(tok)
        for key in dead_keys:
            _LIVE_PROOF_TOKENS.pop(key, None)
        for tok in _EPHEMERAL_REDACT_RING:
            if len(tok) >= _MIN_REDACT_TOKEN_LEN:
                tokens.add(tok)
    return tuple(sorted(tokens, key=len, reverse=True))


def _validate_ttl_seconds_to_ns(ttl_seconds: Any) -> int:
    """TTL değerini deterministik ve fail-closed biçimde pozitif sonlu nanosaniyeye dönüştürür."""
    if ttl_seconds is None or isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, (int, float)):
        raise ValueError("ValidationGate proof_ttl_seconds geçerli pozitif sonlu bir sayı olmalıdır.")
    try:
        fval = float(ttl_seconds)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("ValidationGate proof_ttl_seconds sayıya dönüştürülemedi (overflow/geçersiz değer).") from exc
    if not math.isfinite(fval) or fval <= 0.0:
        raise ValueError("ValidationGate proof_ttl_seconds pozitif ve sonlu olmalıdır.")
    if fval > MAX_VALIDATION_PROOF_TTL_SECONDS:
        raise ValueError(
            f"ValidationGate proof_ttl_seconds üst sınırı ({MAX_VALIDATION_PROOF_TTL_SECONDS}s) aşamaz."
        )
    ttl_ns = int(round(fval * _NS_PER_SECOND))
    if ttl_ns <= 0 or ttl_ns > _MAX_VALIDATION_PROOF_TTL_NS:
        raise ValueError("ValidationGate proof_ttl_seconds geçerli nanosaniye aralığında olmalıdır.")
    return ttl_ns


def _read_clock_ns_strict(clock_fn: Callable[[], Any], *, is_ns: bool) -> int:
    """Monotonik saat kaynağından sıkı doğrulanmış negatif olmayan tam sayı nanosaniye okur."""
    try:
        raw = clock_fn()
    except Exception as exc:
        raise ValueError(f"Monotonik saat okunamadı ({type(exc).__name__}).") from exc
    if is_ns:
        if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
            raise ValueError("Monotonik nanosaniye saati negatif olmayan tam sayı döndürmelidir.")
        return raw
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError("Monotonik saat geçerli sonlu sayı döndürmelidir.")
    try:
        fval = float(raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Monotonik saat değeri dönüştürülemedi.") from exc
    if not math.isfinite(fval) or fval < 0.0:
        raise ValueError("Monotonik saat negatif olmayan sonlu sayı döndürmelidir.")
    return int(round(fval * _NS_PER_SECOND))


class ApprovalGate:
    """Yalnızca mevcut süreç RAM'inde tek kullanımlık onay fişleri tutar (opsiyonel TTL & ajan bağlamı)."""

    def __init__(self, *, grant_ttl_seconds: float | None = None) -> None:
        self._process_secret: bytes = secrets.token_bytes(32)
        self._lock = threading.Lock()
        self._grant_ttl_ns: int | None = (
            _validate_ttl_seconds_to_ns(grant_ttl_seconds) if grant_ttl_seconds is not None else None
        )
        # (thread_id, f"{plan_kind}:{fingerprint}", agent_id or "") -> ticket_id
        self._grants: dict[tuple[str, str, str], str] = {}
        self._grant_expiries: dict[tuple[str, str, str], int] = {}

    def __repr__(self) -> str:
        with self._lock:
            count = len(self._grants)
        return f"ApprovalGate(pending_grants={count})"

    def __getstate__(self) -> Any:
        raise TypeError("ApprovalGate yalnızca süreç RAM'inde yaşar; serileştirilemez.")

    def __reduce__(self) -> Any:
        raise TypeError("ApprovalGate yalnızca süreç RAM'inde yaşar; serileştirilemez.")

    @staticmethod
    def _validate_thread_id(thread_id: str) -> str:
        if not isinstance(thread_id, str) or not thread_id.strip():
            raise ValueError("Geçerli bir thread_id gerekir.")
        return thread_id

    @staticmethod
    def _norm_agent_id(agent_id: str | None) -> str:
        return str(agent_id).strip() if agent_id is not None else ""

    def grant_for_plan(
        self,
        thread_id: str,
        plan: WritePlan | DirectoryPlan | PCActionPlan,
        *,
        agent_id: str | None = None,
        ttl_seconds: float | None = None,
    ) -> None:
        """Doğrulanmış WritePlan, DirectoryPlan veya PCActionPlan için süreç RAM'ine tek kullanımlık onay fişi kaydeder."""
        tid = self._validate_thread_id(thread_id)
        plan_kind, fingerprint = _compute_any_plan_fingerprint(plan)
        ticket_id = f"{_APPROVAL_TICKET_PREFIX}{secrets.token_urlsafe(32)}"
        eff_ttl_ns = (
            _validate_ttl_seconds_to_ns(ttl_seconds) if ttl_seconds is not None else self._grant_ttl_ns
        )
        _register_ephemeral_token(ticket_id, ttl_ns=eff_ttl_ns)
        expires_ns = (time.monotonic_ns() + eff_ttl_ns) if eff_ttl_ns is not None else None
        key = (tid, f"{plan_kind}:{fingerprint}", self._norm_agent_id(agent_id))
        with self._lock:
            self._grants[key] = ticket_id
            if expires_ns is not None:
                self._grant_expiries[key] = expires_ns
            else:
                self._grant_expiries.pop(key, None)

    def consume_for_plan(
        self,
        thread_id: str,
        plan: WritePlan | DirectoryPlan | PCActionPlan,
        *,
        agent_id: str | None = None,
    ) -> bool:
        """Planın kanonik parmak izini ve plan türünü yeniden hesaplar; RAM'de fiş varsa ve süresi dolmadıysa tüketir."""
        if not isinstance(thread_id, str) or not thread_id.strip():
            return False
        try:
            plan_kind, fingerprint = _compute_any_plan_fingerprint(plan)
        except TypeError:
            return False
        key = (thread_id, f"{plan_kind}:{fingerprint}", self._norm_agent_id(agent_id))
        now_ns = time.monotonic_ns()
        with self._lock:
            ticket_id = self._grants.pop(key, None)
            expires_ns = self._grant_expiries.pop(key, None)
        if ticket_id is None:
            return False
        if expires_ns is not None and now_ns >= expires_ns:
            return False
        return True

    def has_grant(
        self,
        thread_id: str,
        plan: WritePlan | DirectoryPlan | PCActionPlan,
        *,
        agent_id: str | None = None,
    ) -> bool:
        """Salt-okunur kontrol (tüketmez; süresi dolmuşsa silip False döndürür)."""
        if not isinstance(thread_id, str) or not thread_id.strip():
            return False
        try:
            plan_kind, fingerprint = _compute_any_plan_fingerprint(plan)
        except TypeError:
            return False
        key = (thread_id, f"{plan_kind}:{fingerprint}", self._norm_agent_id(agent_id))
        now_ns = time.monotonic_ns()
        with self._lock:
            if key not in self._grants:
                return False
            expires_ns = self._grant_expiries.get(key)
            if expires_ns is not None and now_ns >= expires_ns:
                self._grants.pop(key, None)
                self._grant_expiries.pop(key, None)
                return False
            return True

    def revoke_thread(self, thread_id: str) -> int:
        """Belirtilen thread_id için RAM'de bekleyen tüm onay fişlerini iptal eder."""
        if not isinstance(thread_id, str) or not thread_id.strip():
            return 0
        with self._lock:
            keys = [k for k in self._grants if k[0] == thread_id]
            for k in keys:
                del self._grants[k]
                self._grant_expiries.pop(k, None)
            return len(keys)

    def revoke_all(self) -> int:
        """Acil durdurma / salt-okunur modda RAM'deki tüm onay fişlerini toplu iptal eder."""
        with self._lock:
            count = len(self._grants)
            self._grants.clear()
            self._grant_expiries.clear()
            return count


@dataclass(frozen=True, eq=False)
class ValidationProof:
    """Güvenlik doğrulamasından geçmiş bir WritePlan için RAM içi kanıt kaydı.

    Güvenlik izolasyonu (Phase 22A):
    - `proof_token` dataclass alanı (field) değildir (`InitVar` ile alınıp weakref-temizlemeli
      süreç içi özel depoda saklanır); böylece `repr()`, `str()`, `dataclasses.asdict()`,
      `dataclasses.astuple()`, `vars()` ve JSON serileştirmelerinde ham token asla görünmez.
    - Pickle, copy ve deepcopy `__getstate__`/`__reduce__` üzerinden fail-closed reddedilir.
    """

    fingerprint: str
    language: str
    appcontainer_enforced: bool
    job_object_enforced: bool
    executed_tests: bool
    proof_token: InitVar[str]
    created_monotonic_ns: int = 0

    def __post_init__(self, proof_token: str) -> None:
        if not isinstance(proof_token, str) or not proof_token.strip():
            raise ValueError("ValidationProof için geçerli boş olmayan proof_token gerekir.")
        if (
            isinstance(self.created_monotonic_ns, bool)
            or not isinstance(self.created_monotonic_ns, int)
            or self.created_monotonic_ns < 0
        ):
            raise ValueError("ValidationProof.created_monotonic_ns negatif olmayan tam sayı olmalıdır.")
        _register_live_proof_token(self, proof_token)

    @property
    def proof_token(self) -> str:
        """Yalnızca yetkili süreç içi doğrulama erişimi için salt-okunur token özelliği."""
        with _TOKEN_STORE_LOCK:
            entry = _LIVE_PROOF_TOKENS.get(id(self))
            if entry is not None and entry[0]() is self:
                return entry[1]
        raise RuntimeError("ValidationProof token deposu kullanılamıyor.")

    def to_audit_dict(self) -> dict[str, Any]:
        """Ham token içermeyen, yalnızca izinli metaveriyi döndüren güvenli denetim DTO'su."""
        return {
            "fingerprint": self.fingerprint,
            "language": self.language,
            "appcontainer_enforced": bool(self.appcontainer_enforced),
            "job_object_enforced": bool(self.job_object_enforced),
            "executed_tests": bool(self.executed_tests),
            "created_monotonic_ns": int(self.created_monotonic_ns),
        }

    def __repr__(self) -> str:
        return (
            f"ValidationProof(fingerprint={self.fingerprint[:12]!r}, "
            f"language={self.language!r}, "
            f"appcontainer_enforced={self.appcontainer_enforced!r}, "
            f"job_object_enforced={self.job_object_enforced!r}, "
            f"executed_tests={self.executed_tests!r}, "
            f"created_monotonic_ns={self.created_monotonic_ns!r})"
        )

    def __str__(self) -> str:
        return self.__repr__()

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ValidationProof):
            return NotImplemented
        return (
            self.fingerprint == other.fingerprint
            and self.language == other.language
            and self.appcontainer_enforced == other.appcontainer_enforced
            and self.job_object_enforced == other.job_object_enforced
            and self.executed_tests == other.executed_tests
            and self.created_monotonic_ns == other.created_monotonic_ns
            and hmac.compare_digest(self.proof_token, other.proof_token)
        )

    def __hash__(self) -> int:
        return hash(
            (
                self.fingerprint,
                self.language,
                self.appcontainer_enforced,
                self.job_object_enforced,
                self.executed_tests,
                self.created_monotonic_ns,
            )
        )

    def __getstate__(self) -> Any:
        raise TypeError("ValidationProof yalnızca süreç RAM'inde yaşar; serileştirilemez.")

    def __reduce__(self) -> Any:
        raise TypeError("ValidationProof yalnızca süreç RAM'inde yaşar; serileştirilemez.")


class ValidationGate:
    """Yalnızca süreç RAM'inde tek kullanımlık ve monotonik TTL korumalı güvenlik doğrulama kanıtları tutar.

    ApprovalGate'ten tamamen ayrıktır; kullanıcı onayı hiçbir koşulda bu kapıya
    kanıt yazamaz, başarısız (ok=False) doğrulama sonuçları reddedilir ve süresi dolan
    veya monotonik saat anomalisi görülen kanıtlar fail-closed olarak silinip reddedilir.
    """

    def __init__(
        self,
        *,
        proof_ttl_seconds: float = DEFAULT_VALIDATION_PROOF_TTL_SECONDS,
        clock_ns: Callable[[], int] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if clock_ns is not None and clock is not None:
            raise ValueError("ValidationGate için aynı anda hem clock_ns hem clock verilemez.")
        ttl_ns = _validate_ttl_seconds_to_ns(proof_ttl_seconds)
        if clock_ns is not None:
            if not callable(clock_ns):
                raise ValueError("clock_ns çağrılabilir bir fonksiyon olmalıdır.")
            self._clock_fn: Callable[[], Any] = clock_ns
            self._clock_is_ns = True
        elif clock is not None:
            if not callable(clock):
                raise ValueError("clock çağrılabilir bir fonksiyon olmalıdır.")
            self._clock_fn = clock
            self._clock_is_ns = False
        else:
            self._clock_fn = time.monotonic_ns
            self._clock_is_ns = True

        self._proof_ttl_seconds: float = float(proof_ttl_seconds)
        self._proof_ttl_ns: int = ttl_ns
        self._process_secret: bytes = secrets.token_bytes(32)
        self._lock = threading.Lock()
        self._last_observed_ns: int | None = None
        self._last_rejection_reason: str | None = None
        # (thread_id, fingerprint) -> (proof, created_ns, expires_ns, binding_mac)
        self._proofs: dict[tuple[str, str], tuple[ValidationProof, int, int, str]] = {}

    @property
    def proof_ttl_seconds(self) -> float:
        """Salt-okunur monotonik TTL süresi (saniye)."""
        return self._proof_ttl_seconds

    @property
    def last_rejection_reason(self) -> str | None:
        """Son ret nedeninin sırsız sabit etiketi ('expired', 'clock_rollback', 'clock_error', 'tampered', 'missing')."""
        with self._lock:
            return self._last_rejection_reason

    def __repr__(self) -> str:
        with self._lock:
            count = len(self._proofs)
        return f"ValidationGate(validated_plans={count})"

    def __getstate__(self) -> Any:
        raise TypeError("ValidationGate yalnızca süreç RAM'inde yaşar; serileştirilemez.")

    def __reduce__(self) -> Any:
        raise TypeError("ValidationGate yalnızca süreç RAM'inde yaşar; serileştirilemez.")

    @staticmethod
    def _validate_thread_id(thread_id: str) -> str:
        if not isinstance(thread_id, str) or not thread_id.strip():
            raise ValueError("Geçerli bir thread_id gerekir.")
        return thread_id

    @staticmethod
    def _plan_fingerprint(plan: WritePlan | DirectoryPlan) -> str:
        _, fp = _compute_any_plan_fingerprint(plan)
        return fp

    def _compute_binding_mac(
        self,
        thread_id: str,
        fingerprint: str,
        created_ns: int,
        expires_ns: int,
        token: str,
        plan_kind: str = "file",
    ) -> str:
        payload = f"{thread_id}:{plan_kind}:{fingerprint}:{created_ns}:{expires_ns}:{token}".encode("utf-8")
        return hmac.new(self._process_secret, payload, hashlib.sha256).hexdigest()

    def _validate_runtime_ttl_ns(self) -> int | None:
        ttl_ns = self._proof_ttl_ns
        if (
            isinstance(ttl_ns, bool)
            or not isinstance(ttl_ns, int)
            or ttl_ns <= 0
            or ttl_ns > _MAX_VALIDATION_PROOF_TTL_NS
        ):
            return None
        return ttl_ns

    def record_validated_plan(
        self,
        thread_id: str,
        plan: WritePlan | DirectoryPlan,
        result: Any,
    ) -> ValidationProof:
        """Yalnızca ok=True doğrulama sonucu için kanonik parmak izine ve monotonik saate bağlı RAM kanıtı kaydeder."""
        tid = self._validate_thread_id(thread_id)
        if not isinstance(plan, (WritePlan, DirectoryPlan)):
            raise TypeError("ValidationGate yalnızca WritePlan veya DirectoryPlan kabul eder.")
        if not bool(getattr(result, "ok", False)):
            raise ValueError("Başarısız doğrulama sonucu için ValidationGate kanıtı oluşturulamaz.")

        ttl_ns = self._validate_runtime_ttl_ns()
        if ttl_ns is None:
            raise ValueError("ValidationGate TTL yapılandırması geçersiz (fail-closed).")

        plan_kind, fingerprint = _compute_any_plan_fingerprint(plan)
        now_ns = _read_clock_ns_strict(self._clock_fn, is_ns=self._clock_is_ns)
        raw_token = f"{_VALIDATION_PROOF_PREFIX}{secrets.token_urlsafe(32)}"

        with self._lock:
            if self._last_observed_ns is not None and now_ns < self._last_observed_ns:
                self._last_rejection_reason = "clock_rollback"
                raise ValueError("Monotonik saat geriye gitti; doğrulama kanıtı oluşturulamaz (fail-closed).")
            self._last_observed_ns = now_ns
            expires_ns = now_ns + ttl_ns
            proof = ValidationProof(
                fingerprint=fingerprint,
                language=str(getattr(result, "language", "unknown")),
                appcontainer_enforced=bool(getattr(result, "appcontainer_enforced", False)),
                job_object_enforced=bool(getattr(result, "job_object_enforced", False)),
                executed_tests=bool(getattr(result, "executed_tests", False)),
                proof_token=raw_token,
                created_monotonic_ns=now_ns,
            )
            binding_mac = self._compute_binding_mac(
                tid, fingerprint, now_ns, expires_ns, raw_token, plan_kind=plan_kind
            )
            self._proofs[(tid, f"{plan_kind}:{fingerprint}")] = (proof, now_ns, expires_ns, binding_mac)
            self._last_rejection_reason = None
        return proof

    def _lookup_or_consume(
        self,
        thread_id: str,
        plan: WritePlan | DirectoryPlan,
        *,
        consume: bool,
    ) -> ValidationProof | None:
        if not isinstance(thread_id, str) or not thread_id.strip():
            return None
        if not isinstance(plan, (WritePlan, DirectoryPlan)):
            return None
        plan_kind, fingerprint = _compute_any_plan_fingerprint(plan)
        key = (thread_id, f"{plan_kind}:{fingerprint}")
        with self._lock:
            entry = self._proofs.get(key)
            if entry is None:
                self._last_rejection_reason = "missing"
                return None

            proof, created_ns, expires_ns, expected_mac = entry
            ttl_ns = self._validate_runtime_ttl_ns()
            if ttl_ns is None:
                self._proofs.pop(key, None)
                self._last_rejection_reason = "tampered"
                return None

            try:
                now_ns = _read_clock_ns_strict(self._clock_fn, is_ns=self._clock_is_ns)
            except ValueError:
                self._proofs.pop(key, None)
                self._last_rejection_reason = "clock_error"
                return None

            if now_ns < created_ns or (self._last_observed_ns is not None and now_ns < self._last_observed_ns):
                self._proofs.pop(key, None)
                self._last_rejection_reason = "clock_rollback"
                return None

            self._last_observed_ns = now_ns
            elapsed_ns = now_ns - created_ns
            if now_ns >= expires_ns or elapsed_ns >= ttl_ns:
                self._proofs.pop(key, None)
                self._last_rejection_reason = "expired"
                return None

            try:
                actual_mac = self._compute_binding_mac(
                    thread_id, fingerprint, created_ns, expires_ns, proof.proof_token, plan_kind=plan_kind
                )
            except Exception:
                self._proofs.pop(key, None)
                self._last_rejection_reason = "tampered"
                return None

            if not hmac.compare_digest(actual_mac, expected_mac):
                self._proofs.pop(key, None)
                self._last_rejection_reason = "tampered"
                return None

            self._last_rejection_reason = None
            if consume:
                self._proofs.pop(key, None)
            return proof

    def has_validated_plan(self, thread_id: str, plan: WritePlan | DirectoryPlan) -> bool:
        """Salt-okunur doğrulama kanıtı kontrolü (tüketmez; süresi dolmuş/geçersiz kaydı siler)."""
        return self._lookup_or_consume(thread_id, plan, consume=False) is not None

    def consume_validated_plan(self, thread_id: str, plan: WritePlan | DirectoryPlan) -> ValidationProof | None:
        """Kanonik parmak izini ve monotonik TTL'yi doğrular; geçerliyse tek kullanımlık tüketir."""
        return self._lookup_or_consume(thread_id, plan, consume=True)

    def revoke_thread(self, thread_id: str) -> int:
        """Belirtilen thread_id için RAM'de tutulan tüm doğrulama kanıtlarını iptal eder."""
        if not isinstance(thread_id, str) or not thread_id.strip():
            return 0
        with self._lock:
            keys = [k for k in self._proofs if k[0] == thread_id]
            for k in keys:
                del self._proofs[k]
            return len(keys)

    def revoke_all(self) -> int:
        """Acil durdurma / salt-okunur modda RAM'deki tüm doğrulama kanıtlarını toplu iptal eder."""
        with self._lock:
            count = len(self._proofs)
            self._proofs.clear()
            return count
