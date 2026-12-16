# PHASE 22 — NEXT-PHASE DEPENDENCY ROADMAP & BLUEPRINTS (PHASE 22B, 22C, 23, AUDIT-04b, D1)

- **Date:** `2026-12-03`
- **Governance Notice:** **BLUEPRINT / PREPARATION ONLY.** Zero source files were modified for Phase 22B (`windows_job.py`), Phase 22C (`FileOperations.create_governed`), Phase 23 (`BatchEmergencyStopError`), `AUDIT-04b` (`D2`), or `Production Gate` (`D1`). Implementation starts **only** after explicit user authorization for each phase.

---

## 1. PHASE 22B — WINDOWS JOB OBJECT HARDENING BLUEPRINT (Section 9 — NO CODE WRITTEN)

**Target Files (Locked Until Approval):** `windows_job.py`, `tests/test_phase17_1_job_object.py` (or new `tests/test_phase22b_windows_job_hardening.py`).

### 1.1 Ten-Area Forensic Assessment (`windows_job.py:1-1923`)

1. **`CreateProcessW` Error Code Timing (`L964-990`):** `ok_proc = api.CreateProcessW(...)` is followed by 5 `_close_handle_safe` calls (`L977-986`) before reading `ctypes.get_last_error()` at `L989`. Safe today only when all 5 `CloseHandle` calls succeed (`winerr=2` verified on Win11), but fails to preserve the true error if any `CloseHandle` fails or calls Win32 logging APIs.
2. **`GetLastError()` Clobbering Risk:** Because `_get_kernel32()` uses `ctypes.WinDLL("kernel32", use_last_error=True)`, ctypes refreshes its thread-local error slot after every failing `kernel32` call. Every failure path must capture `ctypes.get_last_error()` on the immediately succeeding line before any cleanup or logging call.
3. **`CloseHandle` Controlled Error Handling (`L599-604`):** `_close_handle_safe` ignores return value `0` and swallows exceptions silently (`except Exception: pass`). Must capture `winerr = ctypes.get_last_error()` immediately when `not ok`, emit `_LOGGER.warning("CloseHandle başarısız: handle=0x%X winerr=%s", ...)` inside an inner `try/except Exception: pass` so logger errors never mask primary exceptions, and return `bool`.
4. **Handle Ownership & Lifecycle:** `h_job` ownership is nulled before transfer (`L1063, L1068, L1076, L1091, L1102, L1115`) — zero double-close. `h_out_write`/`h_err_write`/`h_nul`/`h_in_read`/`h_in_write` are closed & nulled immediately after `CreateProcessW`. `h_process` is retained **only** on `JobTerminationUncertainError` in AppContainer mode and closed later by `reconcile_quarantined_executions()` (`L1735-1737`).
5. **Reader Thread Timeout Behavior (`L1117-1118, L1157-1159`):** `t_out.join(timeout=2.0)` and `t_err.join(timeout=2.0)` bound host blocking.
6. **`ReadFile` Active-Handle Close Hazard (`L1157-1164`):** If a hung child survives termination (`JobTerminationUncertainError`) and `t_out`/`t_err` stays alive after `join(2.0)`, closing `h_out_read`/`h_err_read` while a daemon thread is still inside synchronous `ReadFile` risks Win32 handle-value reuse hazard. Blueprint mitigation: call `CancelIoEx(h_read, None)` (if available on Vista+/Win11) before closing when `reader_thread.is_alive()`, wait a short bounded post-cancel join (`0.5s`), and log warning if reader still refuses to exit (never closing a handle still actively referenced by an uncancelled synchronous `ReadFile`, or quarantining the handle with the uncertain execution record).
7. **Child Process Lifecycle:** `CREATE_SUSPENDED -> AssignProcessToJobObject -> ResumeThread` eliminates pre-assignment escape races; on `ResumeThread` failure (`L1038-1050`), avoid redundant double `TerminateJobObject` and verify `WaitForSingleObject` / `ActiveProcesses == 0` consistently.
8. **Job Object Cleanup:** `KILL_ON_JOB_CLOSE` tears down surviving descendants when `h_job` closes; `QueryInformationJobObject(ActiveProcesses == 0)` verifies synchronous teardown before AppContainer ACL revocation.
9. **`JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION` (`0x00000400`):** Verified live on `Windows-11-10.0.26300-SP0` (`AMD64`) in Phase 21: combines cleanly with existing `0x00002308` -> `0x00002708`, 144-byte `JOBOBJECT_EXTENDED_LIMIT_INFORMATION`, `SetInformationJobObject` + `QueryInformationJobObject` roundtrip `ok=True, winerr=0`. Prevents WER crash dialogs from hanging sandboxed children until Job timeout.
10. **Real Windows 11 Test Requirements:** Mock tests prove ctypes marshaling and error propagation ONLY; real Windows 11 tests (`@pytest.mark.skipif(os.name != "nt")`) are mandatory to prove live kernel enforcement of `0x00000400` via `QueryInformationJobObject` and non-hanging termination of an intentionally faulting child process.

### 1.2 D4-A & D4-B Specification Summary

| Item | Current Behavior | Security Risk | Expected Behavior | Files | Required Tests | Win11 Verification | Acceptance Criteria |
|---|---|---|---|---|---|---|---|
| **D4-A** (`_close_handle_safe` + `CreateProcessW` `last_error` + `CancelIoEx` hung-reader guard) | Silent `except: pass`, ignores `CloseHandle == 0`; `L989` reads `last_error` after 5 closes | Masks handle-table bugs; clobbers `CreateProcessW` `winerr` if close fails; synchronous `ReadFile` close hazard on hung child | Capture `create_err` at `L976`; log `CloseHandle == 0` / exception with inner logger guard; `CancelIoEx` before close if reader alive | `windows_job.py`, `tests/test_phase22b_windows_job_hardening.py` | `test_mock_close_handle_safe_logs_warning_without_masking_primary_exception`, `test_mock_close_handle_safe_logger_error_never_masks_primary`, `test_mock_create_process_failure_preserves_winerr_when_close_fails`, `test_mock_hung_reader_cancels_io_before_close` | Live Win11 handle count leak check (`test_win_real_no_handle_or_resource_leaks`) | Zero primary exception masking; exact `CreateProcessW` `winerr` preserved; zero handle leak |
| **D4-B** (`JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION`) | `LimitFlags = 0x00002308` (`0x00000400` omitted) | Native crash in sandboxed child can stall in WER dialog until Job timeout | `LimitFlags \|= 0x00000400` (`0x00002708` when `kill_on_close=True`), preserving all 4 existing flags | `windows_job.py`, `tests/test_phase22b_windows_job_hardening.py` | `test_mock_configure_job_object_sets_die_on_unhandled_exception`, `test_win_real_job_object_die_on_unhandled_exception_flag_enforced` | **Required on real Win11:** live `QueryInformationJobObject` check + real crashing child exits fast without timeout | Mock + live Win11 tests `PASS`; existing 10 real Win11 Job tests `0 failed` |

---

## 2. PHASE 22C — `FileOperations.create_governed` BLUEPRINT (Section 10 — NO CODE WRITTEN)

**Target Files (Locked Until Approval):** `file_ops.py`, `main.py`, `production_gate.py`, `tests/test_phase22c_governed_factory.py`.

### 2.1 Current Architecture vs Target Architecture
- **Current (`file_ops.py:147-168`):** `FileOperations(permissions, ..., emergency_stop: EmergencyStopController | None = None)`. When `emergency_stop=None`, silently constructs a private `EmergencyStopController()` (`L167`). All 5 mutating methods enforce `_assert_mutation_allowed` under `_mutation_lock` (`RLock`), checking BOTH `self.emergency_stop` and optional call-level `emergency_stop`.
- **Constructor / Factory Call Map (AST-Verified Across Entire Repo):**
  - **Production (`1` site):** `main.py:179` (`AssistantREPL.__init__`) — passes shared `emergency_stop=self.emergency_stop` (also shared with `AgentWorkflow`, `EngineeringTaskRunner`, `GovernedMemoryStore`, `ReadOnlyPCHealthMonitor`).
  - **Tests (`55` sites across `17` files including Phase 21 & 22A):** `6` pass explicit `emergency_stop=` (including 1 negative invalid-type test); `49` legacy test calls omit `emergency_stop` and rely on backward-compatible private default.
- **Target Architecture (`FileOperations.create_governed`):**
  - Add `@classmethod FileOperations.create_governed(cls, permissions: PermissionManager, *, emergency_stop: EmergencyStopController, backups_dir=None, logs_dir=None, state_dir=None) -> FileOperations`.
  - Reject missing/`None`/non-`EmergencyStopController` with `EmergencyStopError` (and validate `isinstance(permissions, PermissionManager)`).
  - Never instantiates a private `EmergencyStopController()`.
  - Migrate `main.py:179` to `FileOperations.create_governed(...)`.
  - Keep `FileOperations.__init__` backward-compatible for all 49 legacy test fixtures (zero unnecessary test breakage).
  - Note on `ValidationGate` / `ApprovalGate`: Keep gate enforcement at orchestration layer (`main.py`, `graph/nodes.py`, `engineering_runner.py`, `project_pipeline.py`) rather than coupling `FileOperations` directly to `ValidationGate`, preserving clean single-responsibility layering while preventing `EmergencyStop` domain splits.

### 2.2 Bypass Risks & AST Enforcement Analysis (`production_gate.py:audit_static_production_invariants`)
- **Production Bypass Risk:** A future production module calling `FileOperations(pm)` directly creates an isolated `EmergencyStopController` domain invisible to the user's global `stop`/`kill-switch on`.
- **AST Rule Design:** Scan all non-`tests/` `.py` files (excluding `file_ops.py` itself):
  - Track `ImportFrom`/`Import` aliases (`from file_ops import FileOperations as FO`, `import file_ops as fo_mod`) and simple local assignments (`cls = FileOperations`).
  - Reject direct `FileOperations(...)` / `FO(...)` / `fo_mod.FileOperations(...)` calls in production code.
  - Reject `create_governed(...)` calls omitting `emergency_stop` or passing literal `None`.
  - Flag production subclasses inheriting from `FileOperations`.
  - Ignore type annotations (`fo: FileOperations`).
  - Explicitly document limitation: pure AST cannot block arbitrary dynamic `importlib.import_module` / `getattr` reflection — runtime `isinstance` validation in `create_governed` and code review remain essential defense-in-depth.
- **`AUDIT-04b` Boundary Note:** Direct REPL `write`/`replace` (`main.py:1217-1253`, `from_router=False`) already shares `self.file_ops` and `self.emergency_stop` (`main.py:179`), so Phase 22C fixes controller-binding governance without altering `AUDIT-04b` (which remains strictly locked under D2).

### 2.3 Migration, Test & Acceptance Plan (Phase 22C)
- **Migration Steps:** (1) Add `FileOperations.create_governed` in `file_ops.py`; (2) Migrate `main.py:179`; (3) Add AST rule #4 in `production_gate.py:audit_static_production_invariants`; (4) Audit `project_pipeline.py:98` default `emergency_stop` (recommend passing `file_ops.emergency_stop` when omitted so pipeline & `file_ops` share the same domain!).
- **Tests:** `test_file_ops_create_governed_rejects_missing_none_or_invalid_controller`, `test_file_ops_create_governed_shares_controller_domain`, `test_static_audit_rejects_direct_aliased_and_unbound_file_ops_in_production`, `test_static_audit_allows_create_governed_and_type_annotations`.
- **Acceptance Criteria:** `python -m production_gate` reports `static_no_host_fallback_ok == True` & `static_violations == []`; `main.py` passes AST rule; all 49 legacy test fixtures remain `0 failed`.

---

## 3. PHASE 23 — BATCH MUTATION & RECOVERY BLUEPRINT (Section 11 — NO CODE WRITTEN)

**Target Files (Locked Until Approval):** `file_ops.py`, `tests/test_phase23_batch_recovery.py`.
**Target Vulnerabilities:** `VULN-P21-02` (`LOW-MEDIUM`) & `VULN-P21-05` (`LOW`).

### 3.1 `BatchEmergencyStopError` Data Model (Secret-Free)
```python
class BatchEmergencyStopError(EmergencyStopError):
    """Emergency Stop / Read-Only nedeniyle yarıda kesilen batch mutasyonun güvenli kısmi durum kaydı."""
    # Attributes (immutable tuples, zero secrets/tokens/credentials):
    # - stop_phase: Literal["pre_batch", "between_steps", "in_step_pre_write"]
    # - failed_target: str
    # - applied_targets: tuple[str, ...]
    # - unapplied_targets: tuple[str, ...]
    # - rollback_eligible_targets: tuple[str, ...]   # = applied_targets (reset sonrası undo_last ile)
    # - non_rollbackable_targets: tuple[str, ...]    # ör. backup bozuksa; normalde ()
    # - stopped_targets: tuple[str, ...]             # emergency stop ile engellenen hedefler
    # - undo_ready: bool                             # bool(applied_targets)
    # - undo_count: int                              # len(applied_targets)
    # - recovery_records: tuple[dict[str, object], ...]  # yalnızca target/backup_file/backup_sha256/existed (0 sır!)
```
- Preserves `isinstance(exc, EmergencyStopError)` AND `isinstance(exc, AccessDeniedError)`.
- If triggered by `ReadOnlyModeError`, raise `BatchReadOnlyModeError(ReadOnlyModeError, BatchEmergencyStopError)` so callers catching `except ReadOnlyModeError:` ALSO match cleanly!
- **Invariant:** `assert_no_forbidden_secrets` check on error message & `recovery_records` ensures zero `proof_token`/`ticket_id`/`_process_secret`/credentials ever enter the exception.

### 3.2 Error Classification Matrix

| Failure Cause During `apply_plans_batch` | Stage | Undo Attempted Immediately? | Exception Raised | Inherits `EmergencyStopError`? | Partial State Preserved? |
|---|---|---|---|---|---|
| Kill-switch ON before batch starts (`L721`/`L723`) | `pre_batch` | **NO** | `BatchEmergencyStopError` (`applied=()`) | **YES** | Yes (0 applied) |
| Kill-switch activates between step $k$ and $k+1$ (`L738`) | `between_steps` | **NO** (forbidden while stopped!) | `BatchEmergencyStopError` (`applied=1..k`, `undo_count=k`) | **YES** | **YES** (fixes Phase 20 gap) |
| Kill-switch activates inside step $k+1$ `apply_plan` (`L740`) | `in_step_pre_write` | **NO** (forbidden while stopped — skips futile rollback loop!) | `BatchEmergencyStopError` (`applied=1..k`, `undo_count=k`) | **YES** | **YES** (closes `VULN-P21-02`!) |
| Read-Only activates mid-batch (`L738` or `L740`) | `between_steps` / `in_step_pre_write` | **NO** (forbidden in read-only!) | `BatchReadOnlyModeError` (`applied=1..k`, `undo_count=k`) | **YES** (`ReadOnlyModeError`) | **YES** |
| Non-EmergencyStop failure (e.g. `TOCTOUError`, `OSError`) at step $k+1$ | `in_step_apply` | **YES** (reverse `undo_last` under `_mutation_lock`) | `BatchApplyError` (`applied`, `rolled_back`, `rollback_failures`) | **NO** (`RuntimeError`) | **YES** |
| Kill-switch activates *during* compensating rollback of non-ES error | `in_rollback` | Stops immediately on `EmergencyStopError` | `BatchEmergencyStopError` (recording already-rolled-back vs remaining `undo_count`) | **YES** | **YES** |

### 3.3 Batch Execution & Recovery State Transition Diagram

```mermaid
stateDiagram-v2
    [*] --> PreValidate : "apply_plans_batch(plans)"
    PreValidate --> AbortedStopped : "EmergencyStop / ReadOnly (0 applied)"
    PreValidate --> RejectedInvalid : "Path/Size/Type Invalid (0 applied)"
    PreValidate --> StepLoop : "All targets validated"
    StepLoop --> CheckStop : "Next plan k"
    CheckStop --> PartialStopped : "EmergencyStop / ReadOnly -> BatchEmergencyStopError (NO undo while stopped)"
    CheckStop --> ApplyStep : "Allowed"
    ApplyStep --> StepLoop : "Step k committed + undo_stack updated"
    ApplyStep --> PartialStopped : "EmergencyStop inside apply_plan -> BatchEmergencyStopError (NO undo)"
    ApplyStep --> CompensatingRollback : "TOCTOUError / OSError -> reverse undo_last"
    CompensatingRollback --> PartialStopped : "EmergencyStop during rollback"
    CompensatingRollback --> BatchFailed : "Raise BatchApplyError (rolled_back + rollback_failures)"
    StepLoop --> AllApplied : "All N steps succeeded"
    PartialStopped --> UserReset : "confirm_user=True reset_kill_switch"
    UserReset --> ManualUndo : "Caller runs undo_last() exactly undo_count times"
    AllApplied --> [*]
    BatchFailed --> [*]
    AbortedStopped --> [*]
    RejectedInvalid --> [*]
    ManualUndo --> [*]
```

### 3.4 `VULN-P21-05` Recovery & Metadata Durability Fixes (Included in Phase 23)
1. **Atomic Metadata Writes (`undo_stack.json` `L365`, `quarantine_index.json` `L598`):** Write to sibling temp file (`<name>.tmp.<pid>.<uuid>`), `flush()` + `os.fsync(fd)`, close, then `os.replace(tmp_path, target_path)` so a crash mid-write never corrupts JSON metadata.
2. **`undo_last` (`L574`) Durability:** Open target with `"r+b"` / `"wb"`, write `restored_bytes`, `flush()`, `os.fsync(fd)` (matching `apply_plan` durability).
3. **`restore_quarantined_file` (`L692-701`):** Wrap `os.open(..., O_CREAT|O_EXCL)` `FileExistsError` -> `TOCTOUError` (matching `apply_plan:401-404`), and wrap partial-file `dest.unlink(missing_ok=True)` in `CLEANUP_FAILED` exception note + `RuntimeError` (matching `apply_plan:417-427`) so cleanup failures are never silently swallowed.

### 3.5 Phase 23 Test Plan
- `test_batch_mid_stop_between_steps_raises_batch_emergency_stop_error_with_exact_targets`
- `test_batch_mid_stop_inside_apply_plan_preserves_emergency_stop_hierarchy_and_skips_undo` (`VULN-P21-02`)
- `test_batch_mid_readonly_raises_batch_readonly_mode_error`
- `test_batch_emergency_stop_error_never_contains_secrets_or_tokens`
- `test_batch_partial_recovery_exact_undo_count_restores_all_without_over_undo`
- `test_restore_quarantined_file_race_raises_toctou_and_surfaces_cleanup_failed` (`VULN-P21-05`)
- `test_atomic_undo_stack_and_quarantine_index_write_survives_interrupted_temp_write` (`VULN-P21-05`)

---

## 4. SUBSEQUENT PHASES — `AUDIT-04b` & PRODUCTION GATE (`D1`) DEPENDENCY ANALYSIS (Section 12 — NO SELECTION / NO IMPLEMENTATION)

**Dependency Gate:** Neither `AUDIT-04b` nor `D1` is executed until Phases 22A, 22B, 22C, and 23 are complete (or explicitly prioritized by the user).

### 4.1 `AUDIT-04b` — Direct REPL `write`/`replace` (`from_router=False`) 7-Axis Analysis

| Analysis Axis | Model 1 (Keep Current `from_router=False`) | Model 2 (Uniform Full `ValidationGate` + `ApprovalGate`) | Hardened Model 3 (Dedicated Direct-REPL Policy + RAM `ApprovalGate`) |
|---|---|---|---|
| **Security Advantages** | Keeps Emergency Stop, Read-Only, Allowlist, Protected Paths, Reparse/ADS, Diff+Confirm, TOCTOU, Backup/Undo | Single uniform security chain across 100% of write routes; eliminates policy drift completely | Blocks high-risk injection targets (`.pth`, `._pth`, `sitecustomize.py`, `usercustomize.py`, `conftest.py`, `pytest.ini`, `pyproject.toml`, `setup.cfg`, `tox.ini`, `.bat`, `.cmd`, `.ps1`, `.exe`, `.dll` via NFKC+casefold), validates final `plan.new_content` (AST for `.py`, `json.loads` for `.json`), binds single-use RAM `ApprovalGate` |
| **Security Vulnerabilities** | **MEDIUM:** Direct REPL can write `.pth`/`sitecustomize.py`/`conftest.py`/`pytest.ini` to poison later sandbox runs; no RAM `ApprovalGate` ticket | None on bypass; strongest security posture | Minor: extensionless/custom config files rely on denylist completeness; dual-policy maintenance until PG `15/15` |
| **Backward Compatibility** | 100% | Low while PG=`0/15` (direct `.py` REPL writes fail closed due to missing CPython bundle; breaks direct REPL tests) | High (normal `.txt`/`.md`/valid `.py`/`.json` pass; only banned injection files rejected) |
| **UX Impact** | Fastest direct note/file edits | High friction for `.py` until PG `15/15` is closed | Low friction for daily text/code edits while blocking footguns |
| **Test Requirements** | Existing `test_p18_audit_04b_*` | Update direct REPL `.py` tests + require PG `15/15` | 6–8 negative tests (case/NFKC denylist, multi-step `replace` final content AST, RAM `ApprovalGate` single-use consumption) |
| **Bypass Risk** | High (workspace sandbox poisoning) | Lowest | Low (mitigated by sharing central `code_validator` denylist & validating final `plan.new_content`) |
| **Production Suitability** | Insufficient for untrusted-code production | **Ideal post-PG `15/15` target** | Strong interim model before PG `15/15` |

*Decision deferred strictly to user (`D2` remains unresolved).*

### 4.2 Production Gate (`D1`) Offline Runtime Artifact Process (`0/15 BLOCKED` Preserved)

Current status remains **`0/15 BLOCKED — PRODUCTION NOT READY`** (`PG_EXIT=2`, `11 skipped`). Zero downloads or external connections performed.

1. **Required Official Artifacts (`7` exact files in `AGENT_RUNTIME_ARTIFACTS_DIR` / `C:\Users\ekncj\AppData\Local\LocalAI\runtime_artifacts`):**
   - `python-3.13.15-embed-amd64.zip` (official `python.org` Windows embeddable AMD64)
   - `pytest-9.2.0-py3-none-any.whl`
   - `pygments-2.21.0-py3-none-any.whl`
   - `pluggy-1.7.0-py3-none-any.whl`
   - `packaging-26.4-py3-none-any.whl`
   - `iniconfig-2.3.1-py3-none-any.whl`
   - `colorama-0.4.6-py2.py3-none-any.whl`
2. **Provenance & Cryptographic Verification Workflow (User-Authorized Offline Acquisition):**
   - Verify `python-3.13.15-embed-amd64.zip` via official `python.org` Sigstore bundle / GPG release manager signature AND published SHA-256 (`PG-01`, `PG-02`, `PG-03`).
   - Verify all 6 pure-Python wheels (`py3-none-any` / `py2.py3-none-any`) against PyPI release attestations / SHA-256 digests (`PG-04`).
   - Pin all 7 real SHA-256 digests into `runtime_staging.py:PRODUCTION_RUNTIME_SPEC`, run offline `stage_runtime`, verify PE `MZ` header (`verify_staged_executable_integrity`), compute canonical `runtime_manifest.json` SHA-256, and pin `pinned_manifest_sha256` (`PG-05`).
   - Execute all 11 currently `SKIPPED` real CPython 3.13.15 + AppContainer + Job Object tests (`PG-06..PG-14`) offline with zero host `.venv` fallback, followed by Independent Final Production Audit (`PG-15`) -> `python -m production_gate` exit `0` (`15/15 PRODUCTION READY`).
