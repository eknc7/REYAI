# PHASE 21 — USER DECISIONS & PHASE 22 IMPLEMENTATION BLUEPRINT

- **Date:** `2026-12-03`
- **Repository:** `M:\LocalAI\agent_system` (`phase17.1-job-object` @ `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`)
- **Governance Rule:** **Zero** decisions in this blueprint (`D1`–`D7`) were implemented in Phase 21. Every locked file (`approval_gate.py`, `windows_job.py`, `file_ops.py`, `production_gate.py`, `main.py`, `runtime_staging.py`, `code_validator.py`) remains completely unmodified by Phase 21.

---

## 1. Decision Matrix (`D2`–`D7` & `D1` — Section 11)

| ID | Decision & Status | Security Benefit | Compatibility Impact | Implementation Complexity | Test Burden | Rollback Complexity | Primary Failure Mode | Recommended Choice |
|---|---|---|---|---|---|---|---|---|
| **D3** | `ValidationProof` Monotonic TTL + `VULN-P21-01` `repr` Fix — **UNRESOLVED** | **High:** Closes unbounded RAM proof window + closes `VULN-P21-01` raw `proof_token` exposure in `repr`/`str`/`asdict` & bare-token redaction | **Low:** Default `600.0s` preserves all normal flows; `test_matrix_17` comment/check stays valid (`expires_at` still absent, uses `created_monotonic`) | **Low** (~55 lines in `approval_gate.py`, ~5 lines in `task_log.py`/`data_governance.py`) | **Medium** (20 deterministic fake-clock & concurrency tests) | **Trivial** (revert 1 module) | Clock misconfiguration or short TTL expiring legitimate slow diff review (mitigated: `600.0s` default + explicit re-validate message) | **APPROVE MODIFIED OPTION D** (strictly positive finite `float` TTL — reject `None`/NaN/Inf/<=0/bool + fail-closed clock rollback + fix `VULN-P21-01`) |
| **D4-A** | `windows_job.py` `_close_handle_safe` Warning Log + `CreateProcessW` `last_error` Capture — **UNRESOLVED** | **Medium-Low:** Surfaces silent Win32 handle-close errors without masking primary exceptions + prevents `CreateProcessW` `winerr` clobbering (`VULN-P21-04`) | **None** (100% backward compatible) | **Very Low** (~18 lines in `windows_job.py`) | **Low** (4 mock tests) | **Trivial** | Broken logger handler masking primary exception (mitigated: inner `try/except Exception: pass` around `_LOGGER.warning`) | **APPROVE D4-A** |
| **D4-B** | `windows_job.py` `JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION` (`0x00000400`) — **UNRESOLVED** | **Medium:** Prevents Windows Error Reporting (WER) dialogs from hanging crashed sandbox child processes until timeout | **None** on Windows 2000–11 (verified live on Win11 `10.0.26300` AMD64: `0x00002708`, `ok=True`) | **Very Low** (~3 lines in `windows_job.py`) | **Low** (1 mock + 1 real Win11 test) | **Trivial** | Unexpected crash exit code changes in tests expecting WER pause (none exist in repo) | **APPROVE D4-B** |
| **D4-C** | `FileOperations.create_governed` + AST Static Production Rule — **UNRESOLVED** | **Medium:** Eliminates accidental private `EmergencyStopController` domains in future production callers | **None** (`FileOperations(pm)` kept for 49 legacy test sites; `main.py:179` migrated to `create_governed`) | **Low-Medium** (~20 lines in `file_ops.py`, ~5 lines in `main.py`, ~45 lines in `production_gate.py`) | **Low-Medium** (5 unit + AST negative/alias tests) | **Trivial** | AST false negative via dynamic reflection (explicitly documented; mitigated by runtime `isinstance` check) | **APPROVE D4-C** |
| **D2** | `AUDIT-04b` Direct REPL `write`/`replace` (`from_router=False`) — **UNRESOLVED** | **High:** Blocks direct REPL writes to `.pth`, `sitecustomize.py`, `conftest.py`, `pytest.ini`, executable scripts; binds RAM `ApprovalGate` | **Low-Medium** (plain `.txt`/`.md`/valid `.py` work; banned injection filenames blocked) | **Medium** (`main.py`, `code_validator.py`) | **Medium** (6–8 REPL tests) | **Low** | Policy drift between direct REPL and router (mitigated by sharing central `code_validator` denylist + migrating to Model 2 post-PG) | **KEEP UNRESOLVED -> RECOMMEND HARDENED MODEL 3** (until PG `15/15`, then evaluate Model 2) |
| **D5** | `apply_plans_batch` Mid-Stop Partial State (`BatchEmergencyStopError`) — **UNRESOLVED** | **Medium:** Fixes `VULN-P21-02` exception inconsistency (`L738` vs `L740`), prevents futile rollback attempts during kill-switch, gives exact `applied_targets` & `undo_count` | **Low** (`BatchEmergencyStopError` subclasses `EmergencyStopError` -> existing `except EmergencyStopError:` handlers keep working!) | **Low** (~35 lines in `file_ops.py`) | **Low-Medium** (4 deterministic 2-thread tests) | **Trivial** | Callers failing to check `applied_targets` (safe: exception still aborts operation loudly) | **KEEP UNRESOLVED -> RECOMMEND `BatchEmergencyStopError(EmergencyStopError)`** |
| **D1** | Production Gate Official 7 CPython 3.13.15 + Wheel Artifacts & 8 SHA-256 Pins — **UNRESOLVED (CRITICAL BLOCKER)** | **CRITICAL:** Unlocks real isolated CPython 3.13.15 AppContainer execution (`PG-01..PG-15` `0/15 -> 15/15`) | **None** (enables 11 currently `SKIPPED` tests) | **Medium** (offline verification + SHA-256/manifest pinning in `runtime_staging.py`) | **High** (11 live CPython isolation tests + PG-15 audit) | **Low** (revert spec hashes) | Supply-chain tampering if GPG/Sigstore/SHA-256 verification skipped (strictly forbidden by PG-02) | **HIGHEST-PRIORITY USER DECISION** |
| **D6** | Git Commit Timing for Existing 23 Modified + Untracked Files — **UNRESOLVED** | Operational hygiene & bisectability | None | Trivial (user/approved commit) | None | Standard Git | Committing untracked scratch/report mix accidentally | **USER-CONTROLLED CHECKPOINT COMMIT** after reviewing Phase 21 reports |
| **D7** | Post-PG Live Research Domain Allowlist & First Read-Only Integration — **UNRESOLVED** | Controlled egress & scoped R0 integrations | None until Phase 26/30 | High | High | Medium | Prompt injection / data exfiltration if enabled before PG `15/15` | **DEFER UNTIL PG `15/15` (`PRODUCTION READY`)** |

---

## 2. D3 Exact Technical Specification — `ValidationProof` Monotonic TTL & `VULN-P21-01` Fix

**Blueprint Assessment:** Phase 20 Option D is **NOT safe as literally written** (`proof_ttl_seconds: float | None = 600.0` allows unlimited lifetime via `None`, lacks clock-rollback fail-closed handling, and misses `VULN-P21-01` `ValidationProof.__repr__()` secret leakage). Below is the hardened specification.

### 2.1 Exact API & Data Model (`approval_gate.py`)

```python
DEFAULT_PROOF_TTL_SECONDS: float = 600.0
_VALIDATION_PROOF_PREFIX = "vproof_"
_APPROVAL_TICKET_PREFIX = "atkt_"

@dataclass(frozen=True)
class ValidationProof:
    fingerprint: str
    language: str
    appcontainer_enforced: bool
    job_object_enforced: bool
    executed_tests: bool
    proof_token: str = field(repr=False)
    created_monotonic: float = 0.0

    def __repr__(self) -> str:
        return (
            f"ValidationProof(fingerprint={self.fingerprint[:12]!r}, "
            f"language={self.language!r}, appcontainer_enforced={self.appcontainer_enforced!r}, "
            f"job_object_enforced={self.job_object_enforced!r}, executed_tests={self.executed_tests!r})"
        )

    def __str__(self) -> str:
        return self.__repr__()

    def __getstate__(self) -> Any:
        raise TypeError("ValidationProof yalnızca süreç RAM'inde yaşar; serileştirilemez.")

    def __reduce__(self) -> Any:
        raise TypeError("ValidationProof yalnızca süreç RAM'inde yaşar; serileştirilemez.")
```

- **`ValidationGate.__init__(self, *, proof_ttl_seconds: float = 600.0, clock: Callable[[], float] = time.monotonic)`:**
  - Reject `proof_ttl_seconds is None`, `isinstance(proof_ttl_seconds, bool)`, non-`(int, float)`, `not math.isfinite(ttl)`, or `ttl <= 0.0` with `ValueError` (fail-closed: unlimited/zero/negative/NaN/Inf TTL forbidden).
  - Validate `callable(clock)` else `TypeError`.
  - Internal storage: `self._proofs: dict[tuple[str, str], tuple[ValidationProof, float]] = {}` (authoritative `created_monotonic` stored alongside proof so even `object.__setattr__` on a returned `ValidationProof` cannot tamper with expiry!).
- **Recording (`record_validated_plan`):**
  - Read `now = self._read_clock_strict()` (must return finite `int`/`float`, not `bool`; if `clock()` raises or returns NaN/Inf, raise `RuntimeError`/`ValueError` without recording).
  - Generate `proof_token = f"{_VALIDATION_PROOF_PREFIX}{secrets.token_urlsafe(32)}"` (prefix enables bare-token redaction in `task_log.py` and `data_governance.py`!).
- **Expiry & Eviction Under Lock (`_is_expired_or_invalid(created_mono, now)`):**
  - Inside `with self._lock:`:
    1. Look up entry `(proof, created_mono) = self._proofs.get(key)`. If absent -> `False` / `None`.
    2. Read `now = self._read_clock_strict()` (if clock raises or returns non-finite value -> **fail closed**: evict entry and return `False` / `None` or propagate safely without granting access!).
    3. Compute `elapsed = now - created_mono`.
    4. If `elapsed < 0.0` (monotonic clock rollback/corruption) **or** `elapsed > self._proof_ttl_seconds` (expired): `self._proofs.pop(key, None)` (evict!) and return `False` (`has_validated_plan`) / `None` (`consume_validated_plan`).
    5. In `consume_validated_plan`, atomically `self._proofs.pop(key, None)` and return `proof` (single winner!).
- **Explicit Expired-Proof UX Message (Callers: `main.py`, `graph/nodes.py`, `engineering_runner.py`, `project_pipeline.py`):**
  - Track optional non-secret `last_rejection_reason(thread_id, plan) -> str | None` (e.g., `"expired"` vs `"missing"`, RAM-only, no tokens) so callers can display `"Güvenlik doğrulama kanıtının süresi doldu (TTL); yeniden doğrulama gerekiyor."` without ever exposing tokens or falling back to `ApprovalGate`.
- **Bare-Token Redaction (`task_log.py` & `data_governance.py`):**
  - Add regex `\b(?:vproof|atkt)_[A-Za-z0-9_-]{20,}\b` to both `task_log.redact_secrets()` and `data_governance._FORBIDDEN_SECRET_PATTERNS` so even a bare leaked token without `"proof_token="` is blocked/redacted.

### 2.2 Required Files (D3)

- `approval_gate.py`
- `task_log.py` (bare `vproof_`/`atkt_` redaction)
- `data_governance.py` (bare `vproof_`/`atkt_` `SecretLeakError`)
- `main.py`, `graph/nodes.py`, `engineering_runner.py`, `project_pipeline.py` (expired-proof clear error messaging only)
- `tests/test_phase22_validation_proof_ttl.py` (new)

### 2.3 Required Tests (D3 — All 20 Section 3.5 Adversarial Tests)

| # | Proposed Test Name | Setup | Action | Expected Result | Security Invariant |
|---|---|---|---|---|---|
| 1 | `test_validation_proof_monotonic_ttl_expires_and_evicts` | `ValidationGate(proof_ttl_seconds=600.0, clock=fake_clock)` at `t=100.0`, record proof | Advance fake clock to `t=700.01`, call `has_validated_plan` and `consume_validated_plan` | Both return `False`/`None`; internal `_proofs` count drops to `0` (evicted) | Monotonic TTL expiry & RAM eviction |
| 2 | `test_validation_proof_immune_to_wall_clock_rollback` | Record proof at `mono=100.0`; monkeypatch `time.time` backward by 2 hours | Keep `mono=150.0` (valid) then advance `mono=701.0` (expired) | Valid at `mono=150.0`, expired at `mono=701.0` regardless of `time.time` rollback | Wall-clock rollback immunity |
| 3 | `test_validation_proof_concurrent_consume_at_ttl_boundary_single_winner` | `ValidationGate(proof_ttl_seconds=10.0, clock=...)`, 8 threads at `threading.Barrier(8)` at `t=9.999` | All 8 threads call `consume_validated_plan` simultaneously | Exactly `1` thread receives `ValidationProof`, `7` receive `None` | Atomic single-winner consumption |
| 4 | `test_validation_proof_ttl_never_leaks_secret_or_allows_pickle` | Record proof | Check `repr(proof)`, `str(proof)`, `repr(vgate)`, `pickle.dumps`, `copy.deepcopy`, `redact_secrets(proof.proof_token)`, `assert_no_forbidden_secrets(proof.proof_token)` | `proof_token` absent from `repr`/`str`; `pickle`/`deepcopy` raise `TypeError`; bare token redacted & blocked | RAM-only & `VULN-P21-01` closure |
| 5 | `test_validation_gate_rejects_negative_ttl` | `proof_ttl_seconds=-1.0` | Instantiate `ValidationGate` | Raises `ValueError` | Fail-closed config validation |
| 6 | `test_validation_gate_rejects_zero_ttl` | `proof_ttl_seconds=0.0` | Instantiate `ValidationGate` | Raises `ValueError` | Fail-closed config validation |
| 7 | `test_validation_gate_rejects_nan_ttl` | `proof_ttl_seconds=float("nan")` | Instantiate `ValidationGate` | Raises `ValueError` | Prevents NaN infinite-TTL bypass |
| 8 | `test_validation_gate_rejects_infinite_and_none_and_bool_ttl` | `inf`, `-inf`, `None`, `True`, `False` | Instantiate `ValidationGate` | Raises `ValueError` for all | Prevents unbounded lifetime bypass |
| 9 | `test_validation_proof_clock_exception_fails_closed` | Valid proof recorded; injected clock raises `RuntimeError` on lookup/consume | Call `has_validated_plan` & `consume_validated_plan` | Fails closed (`False`/`None`), never grants consumption | Clock error fail-closed |
| 10 | `test_validation_proof_monotonic_clock_rollback_evicts_and_rejects` | Recorded at `t=500.0`; injected clock moves backward to `t=499.0` | Call `consume_validated_plan` | Evicts entry and returns `None` (cannot revive even if clock returns to `500.5`) | Non-monotonic anomaly fail-closed |
| 11 | `test_validation_proof_forward_clock_jump_suspend_resume_expires` | Recorded at `t=100.0`; simulate 3-hour sleep (`t=10900.0`) | Call `has_validated_plan` & `consume_validated_plan` | Evicted, returns `False`/`None` | Suspend/resume stale proof prevention |
| 12 | `test_validation_proof_repeated_consumption_blocked` | Valid unexpired proof | Call `consume_validated_plan` twice | 1st returns proof, 2nd returns `None` | Single-use replay protection |
| 13 | `test_validation_proof_concurrent_consume_expired_zero_winners` | Proof expired (`t=701.0`), 8 threads at `Barrier(8)` | Concurrent `consume_validated_plan` | `0` winners (`8` receive `None`) | Concurrent expired boundary safety |
| 14 | `test_validation_proof_revocation_before_expiration` | Valid unexpired proof (`t=105.0`) | `revoke_thread` / `revoke_all` then consume | Returns `None` | Revocation independence |
| 15 | `test_validation_proof_expiration_before_consumption_no_approval_fallback` | Record validation + grant approval; advance clock past TTL | Run `SecureProjectDeliveryPipeline.apply_validated_and_approved_plan` | Raises `PipelineSecurityError`, disk untouched even with valid `ApprovalGate` | ApprovalGate never replaces expired ValidationGate |
| 16 | `test_validation_proof_plan_content_mutation_rejected` | Record proof for `plan_a` (`VAL=1`) | Consume with `plan_b` (`VAL=2`, same target, unexpired) | Returns `None` | Canonical content hash binding |
| 17 | `test_validation_proof_target_mutation_rejected` | Record proof for `a.py` | Consume with `b.py` (identical content, unexpired) | Returns `None` | Canonical target path binding |
| 18 | `test_validation_proof_emergency_stop_activation_revokes_unexpired` | Record unexpired proof | `es.activate_kill_switch(..., validation_gate=vgate)` | Proof evicted; reset does NOT revive it | Emergency Stop immediate invalidation |
| 19 | `test_validation_proof_invalidated_after_failed_revalidation` | Record valid proof on thread `t1`; next validation fails (`ok=False`) | Central validation revokes thread `t1` | Prior proof gone; `record_validated_plan(ok=False)` raises `ValueError` | Failed validation never retains old proof |
| 20 | `test_validation_proof_process_restart_starts_empty` | Record proof in `vgate1` | Create fresh `vgate2 = ValidationGate()` | `has_validated_plan` -> `False`, `consume_validated_plan` -> `None` | RAM-only restart boundary |

---

## 3. D4-A Exact Technical Specification — `_close_handle_safe` & `CreateProcessW` `last_error`

### 3.1 Exact Specification (`windows_job.py`)

1. **`_close_handle_safe(api: _Win32API, handle: int | None) -> bool` (`windows_job.py:599-604`):**
   ```python
   def _close_handle_safe(api: _Win32API, handle: int | None) -> bool:
       if not handle or handle == INVALID_HANDLE_VALUE:
           return True
       try:
           ok = bool(api.CloseHandle(handle))
       except Exception as exc:
           try:
               _LOGGER.warning(
                   "CloseHandle istisnası (ana hata gizlenmedi): handle=0x%X exc=%s",
                   int(handle),
                   type(exc).__name__,
               )
           except Exception:
               pass
           return False
       if not ok:
           winerr = ctypes.get_last_error()
           try:
               _LOGGER.warning(
                   "CloseHandle başarısız: handle=0x%X winerr=%s",
                   int(handle),
                   winerr,
               )
           except Exception:
               pass
           return False
       return True
   ```
2. **Capture `CreateProcessW` error BEFORE handle cleanup (`windows_job.py:975-990`, fixing `VULN-P21-04`):**
   ```python
   ok_proc = api.CreateProcessW(...)
   create_err = 0 if ok_proc else ctypes.get_last_error()
   # ... 5 _close_handle_safe calls ...
   if not ok_proc:
       raise JobObjectError(f"CreateProcessW başarısız (winerr={create_err}).")
   ```

### 3.2 Required Files & Tests (D4-A)
- **Files:** `windows_job.py`, `tests/test_phase17_1_job_object.py` (or new `tests/test_phase22_job_and_factory_hardening.py`).
- **Tests:** `test_mock_close_handle_safe_logs_warning_without_masking_primary_exception`, `test_mock_close_handle_safe_survives_logger_failure`, `test_mock_close_handle_safe_noop_on_invalid_handles`, `test_mock_create_process_failure_preserves_winerr_when_close_handle_fails`.

---

## 4. D4-B Exact Technical Specification — `DIE_ON_UNHANDLED_EXCEPTION`

### 4.1 Exact Specification (`windows_job.py`)

- Add constant at `windows_job.py:215`:
  `JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400`
- Update `_configure_job_object` (`windows_job.py:609-612`):
  ```python
  flags = (
      JOB_OBJECT_LIMIT_ACTIVE_PROCESS
      | JOB_OBJECT_LIMIT_PROCESS_MEMORY
      | JOB_OBJECT_LIMIT_JOB_MEMORY
      | JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION
  )
  if limits.kill_on_close:
      flags |= JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
  ```
- Verified live on `Windows-11-10.0.26300-SP0` AMD64: `LimitFlags = 0x00002708`, `SetInformationJobObject` + `QueryInformationJobObject` return `ok=True, winerr=0, ret_len=144`.

### 4.2 Required Files & Tests (D4-B)
- **Files:** `windows_job.py`, `tests/test_phase17_1_job_object.py` (or new test file).
- **Tests:**
  - `test_mock_configure_job_object_sets_die_on_unhandled_exception_and_preserves_existing_flags` (mock ABI check for `0x00002708`).
  - `test_win_real_job_object_die_on_unhandled_exception_flag_enforced` (`@pytest.mark.skipif(os.name != "nt", ...)`: verifies live `QueryInformationJobObject` returns `0x00000400` set AND a synthetic child triggering an unhandled exception exits rapidly without WER hang/timeout!).

---

## 5. D4-C Exact Technical Specification — `FileOperations.create_governed` & Static AST Rule

### 5.1 Exact Specification (`file_ops.py`, `main.py`, `production_gate.py`)

1. **`file_ops.py`:** Add `@classmethod def create_governed(cls, permissions: PermissionManager, *, emergency_stop: EmergencyStopController, backups_dir: Path | None = None, logs_dir: Path | None = None, state_dir: Path | None = None) -> FileOperations`:
   - Strictly validate `isinstance(emergency_stop, EmergencyStopController)` (reject `None`, wrong type, missing kwarg with `EmergencyStopError` / `TypeError`).
   - Delegate to `cls(permissions, backups_dir=backups_dir, logs_dir=logs_dir, state_dir=state_dir, emergency_stop=emergency_stop)`.
   - Keep `FileOperations.__init__` signature unchanged for 49 legacy test call sites.
2. **`main.py:179`:** Migrate sole production caller to `FileOperations.create_governed(self.permissions, emergency_stop=self.emergency_stop, backups_dir=..., logs_dir=..., state_dir=...)`.
3. **`production_gate.py:audit_static_production_invariants`:**
   - Add AST Rule #4 for all non-`tests/` files except `file_ops.py`:
     - Track imports (`from file_ops import FileOperations [as alias]`, `import file_ops [as mod_alias]`) and simple local assignments (`x = FileOperations`).
     - Flag any direct `ast.Call` invoking `FileOperations(...)` / `<alias>(...)` / `<mod>.FileOperations(...)` instead of `.create_governed(...)`.
     - Flag `create_governed(...)` calls with missing `emergency_stop` keyword or literal `emergency_stop=None`.
     - Flag `ClassDef` subclasses of `FileOperations` in production code.
     - Explicitly document in docstring that AST checking is static defense-in-depth (not a proof against arbitrary dynamic `importlib`/`getattr` reflection).

### 5.2 Required Files & Tests (D4-C)
- **Files:** `file_ops.py`, `main.py`, `production_gate.py`, `tests/test_production_gate_security_matrix.py` (or new test file).
- **Tests:**
  - `test_file_ops_create_governed_rejects_missing_or_invalid_controller`
  - `test_file_ops_create_governed_binds_shared_controller_without_creating_second`
  - `test_static_audit_rejects_unbound_file_ops_in_production_code` (direct call, aliased import `as FO`, `file_ops.FileOperations(pm)`, `create_governed(..., emergency_stop=None)`, while allowing `create_governed(..., emergency_stop=es)` and ignoring type annotations).

---

## 6. Emergency Stop Atomicity Recommendation & Batch Mutation Future Design (D5)

### 6.1 Emergency Stop Atomicity Recommendation: **Model D**
- Keep separate locks (`FileOperations._mutation_lock` -> `EmergencyStopController._lock`, zero deadlock, zero Emergency Stop latency behind disk I/O).
- Preserve all multi-point pre-write checks (`L379,382,397,468,527,529,573,577,611,613,623,657,659,690,721,723,738`).
- Document the OS single-syscall boundary honestly (`Checked before mutation but not atomically coupled`).

### 6.2 D5 Batch Mutation Partial-Result Design (`file_ops.py` — Pending Approval)
- Add `BatchEmergencyStopError(EmergencyStopError)` carrying:
  - `failed_target: str`
  - `applied_targets: tuple[str, ...]`
  - `remaining_targets: tuple[str, ...]`
  - `undo_ready: bool` (`bool(applied_targets)`)
  - `undo_count: int` (`len(applied_targets)`)
  - `recovery_records: tuple[dict[str, object], ...]`
- In `apply_plans_batch` (`file_ops.py:737-763`):
  - Wrap **both** `L738` (`_assert_mutation_allowed`) and `L740` (`apply_plan`) in `try: ... except EmergencyStopError as es_exc:` **before** `except Exception as exc:`.
  - When `EmergencyStopError` fires (whether at `L738` or inside `L740`):
    - **NEVER** call `undo_last` while Emergency Stop / Read-Only is active (zero extra mutation attempts, zero polluted `rollback_failures`).
    - Raise `BatchEmergencyStopError(...) from es_exc` carrying exact `applied_targets`, `remaining_targets`, `undo_ready`, `undo_count`, and `recovery_records` (or preserve `ReadOnlyModeError` via a matching `BatchReadOnlyModeError(ReadOnlyModeError, BatchEmergencyStopError)` if `isinstance(es_exc, ReadOnlyModeError)` so `except ReadOnlyModeError:` also keeps working!).
  - Non-EmergencyStop failures continue using `BatchApplyError` with compensating reverse `undo_last` rollback.
- **Required D5 Tests:**
  - `test_batch_mid_stop_between_steps_raises_batch_emergency_stop_error_with_applied_targets`
  - `test_batch_mid_stop_inside_apply_plan_preserves_emergency_stop_error_hierarchy_and_skips_undo` (`VULN-P21-02` regression!)
  - `test_batch_mid_readonly_preserves_readonly_mode_error_hierarchy`
  - `test_batch_mid_stop_exact_undo_count_prevents_over_undo_after_reset`

---

## 7. Acceptance Criteria & Rollback Considerations

### Acceptance Criteria for Authorized Implementation Phase (Next Phase)
1. Every approved decision (`D3`, `D4-A`, `D4-B`, `D4-C`, and/or `D2`/`D5`) follows strict TDD (Red -> Minimal Green -> Regression).
2. `pytest -p no:cacheprovider -m "not live" -rs -q`: `0 failed`, `0 errors`, zero new skips.
3. `python -m production_gate`: `static_no_host_fallback_ok == True`, `static_violations == []`, no weakening of `PG-01..PG-15`.
4. `git diff --check` exits `0`; `0` secrets/tokens in logs, SQLite, or `repr()`.

### Rollback Considerations
- Each decision (`D3`, `D4-A`, `D4-B`, `D4-C`, `D5`, `D2`) touches an isolated module slice with zero schema migrations in SQLite or `config.json`.
- If a regression appears after implementing any single decision, reverting only that decision's isolated diff leaves all other subsystems and user data 100% intact.
- **Recommended pre-implementation safeguard:** Authorize `D6` (a clean Git baseline commit of existing verified work) *before* applying D3/D4/D2 changes so every subsequent phase has a one-step `git revert` checkpoint.

---

## 8. Phase 22–32 Roadmap (Dependency-Ordered)

| Phase | Scope | Prerequisite Decisions | Exit Gate |
|---|---|---|---|
| **Phase 22A** | Implement approved `D3` (TTL + `VULN-P21-01`), `D4-A/B/C` (Job Object + `create_governed` + AST), and `D2` (`AUDIT-04b` Hardened Model 3) | Explicit user approval for D3, D4, D2 (and optionally D6 baseline commit) | All new TDD tests + full offline regression `0 failed`, independent audit `GO` |
| **Phase 22B** | Production Gate Artifact Acquisition & Pinning (`PG-01..PG-05`) | Explicit user approval for **D1** (7 official CPython 3.13.15 + wheel files + GPG/Sigstore/SHA-256 + canonical manifest pin) | `verify_offline_artifacts_and_manifest(strict_manifest_schema=True).ok == True` |
| **Phase 23** | Real CPython 3.13.15 + AppContainer + Job Object Live Verification (`PG-06..PG-14`) | Phase 22B | All **11 currently `SKIPPED`** live isolation tests `PASSED`, `0 skipped`, `0 failed` |
| **Phase 24** | Independent Final Production Security Audit (`PG-15`) | Phase 23 | `python -m production_gate` exits `0` (**`15/15 PRODUCTION READY`**) + Independent `GO` |
| **Phase 25** | Local Operational UX & D5 Batch Recovery (`quarantine`, `restore`, `batch`, `reconcile`, `summary` REPL commands + atomic `undo_stack.json` + `VULN-P21-05`) | D5 approval (+ Phase 22A) | End-to-end local recovery UX verified with `0 failed` |
| **Phase 26** | Governed Read-Only Research Agent (`NetworkToolPolicyGate` allowlist + contradiction analysis) | Phase 24 (`15/15`) + **D7** allowlist approval | 10 adversarial injection/egress/contradiction tests `PASSED`, zero mutating egress |
| **Phase 27** | End-to-End Idea -> PRD -> Verified Code -> Local Delivery Pipeline in REPL | Phase 24 (`15/15`) + Phase 25 | `SecureProjectDeliveryPipeline` wired to REPL with real CPython AppContainer validation |
| **Phase 28** | Governed Memory Context Injection (explicit recall consent, TTL/sensitivity filter, `DATA_ONLY`) | Phase 25 | Context injection never leaks restricted/expired/secret records or obeys injected text |
| **Phase 29** | PC Health Historical Trend Reporting (`R0` read-only) | Phase 25 | `action_executed=False` enforced across all snapshots/trends |
| **Phase 30** | Scoped Read-Only External Integrations (`R0` Gmail / Calendar / GitHub + Vault) | Phase 24 (`15/15`) + **D7** OAuth scope approval | Zero plaintext tokens on disk; incoming data strictly `DATA_ONLY`; instant revoke |
| **Phase 31** | Approved External Mutations (`R4` drafts/PRs with diff, SHA-256 attachment check, single-use approval) | Phase 30 + explicit R4 user authorization | No-approval-no-action + idempotency + Emergency Stop verified |
| **Phase 32** | Bounded Risk-Tiered Autonomy (`G0–G4`, `R0–R3` budgets via live `autonomy_policy.py`) | Phases 24–31 + explicit autonomy approval | Strict budget ceilings, R2+ mandatory human approval, ValidationGate never bypassed |

---

## 9. Exact User Authorization Texts Required to Unlock Pending Implementations

Copy/send any of the exact authorization lines below to unlock the corresponding locked scope:

- **D6 (Recommended First — Clean Git Checkpoint Commit):**
  > `D6 ONAY: Mevcut doğrulanmış çalışma ağacını phase17.1-job-object dalında güvenli bir checkpoint commit olarak kaydet (push yapma).`
- **D3 (`ValidationProof` Monotonic TTL + `VULN-P21-01` `repr` & Bare-Token Fix):**
  > `D3 ONAY: approval_gate.py, task_log.py ve data_governance.py üzerinde Değiştirilmiş Seçenek D'yi (600 sn zorunlu sonlu pozitif monotonik TTL, None/NaN/Inf/<=0/rollback fail-closed reddi, ValidationProof __repr__ gizleme ve vproof_/atkt_ redaction) TDD ile uygula.`
- **D4-A (`_close_handle_safe` Warning Log + `CreateProcessW` `last_error` Fix):**
  > `D4-A ONAY: windows_job.py içinde _close_handle_safe uyarı loglamasını (ana istisnayı asla gizlemeden) ve CreateProcessW get_last_error() sıralama düzeltmesini TDD ile uygula.`
- **D4-B (`JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION`):**
  > `D4-B ONAY: windows_job.py içinde JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION (0x00000400) bayrağını ekle ve hem mock hem gerçek Windows 11 testiyle doğrula.`
- **D4-C (`FileOperations.create_governed` + Production Gate AST Rule):**
  > `D4-C ONAY: file_ops.py içine FileOperations.create_governed fabrika metodunu ekle, main.py:179 çağrısını geçir ve production_gate.py AST denetimine üretim kontrol kuralı ekle.`
- **D2 (`AUDIT-04b` Direct REPL `write`/`replace` Policy):**
  > `D2 ONAY (Sertleştirilmiş Model 3): main.py doğrudan REPL write/replace yoluna RAM ApprovalGate + paylaşılan enjeksiyon hedefi kara listesi + nihai plan.new_content doğrulaması uygula.` *(Alternatif: `D2 ONAY (Model 1: mevcut davranışı resmi karar olarak onayla)` veya `D2 ONAY (Model 2: tam merkezi ValidationGate + ApprovalGate)`.)*
- **D5 (`apply_plans_batch` `BatchEmergencyStopError` — Fixes `VULN-P21-02`):**
  > `D5 ONAY: file_ops.py apply_plans_batch için BatchEmergencyStopError(EmergencyStopError) (applied_targets, remaining_targets, undo_ready, undo_count; kill-switch aktifken undo çağırmadan) tasarımını TDD ile uygula.`
- **D1 (Production Gate `PG-01..PG-05` — Unlocks `0/15 -> 15/15`):**
  > `D1 ONAY: Resmi CPython 3.13.15 embeddable (amd64) + 6 saf-Python wheel dosyasını doğrulanmış resmi kaynaklardan edinip GPG/Sigstore/SHA-256 doğrulamasıyla runtime_artifacts dizinine yerleştir ve runtime_staging.py içindeki 8 SHA-256 pinini gerçek değerlerle sabitle.`
- **D7 (Post-PG Live Research / Read-Only Integration — Defer Until `15/15`):**
  > `D7 ONAY (PG 15/15 sonrası): Salt-okunur araştırma için izinli domain listesi [...] ve ilk R0 salt-okunur entegrasyon olarak [GitHub/Takvim/E-posta] tasarımını başlat.`
