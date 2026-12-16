# PHASE 21 — VALIDATION PROOF, WINDOWS JOB OBJECT & GOVERNANCE FORENSIC AUDIT

- **Date:** `2026-12-03` (`UTC 10:08Z` / `Local 13:08+03:00`)
- **Repository:** `M:\LocalAI\agent_system`
- **Branch / HEAD:** `phase17.1-job-object` / `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`
- **Host OS / Runtime:** `Windows-11-10.0.26300-SP0` (`AMD64`), `Python 3.13.15`, `pytest 9.2.0`
- **Focused Security Suite:** **`123 passed, 1 skipped, 0 failed, 0 errors`** (`6.92s`, exit `0`)
- **Full Offline Regression (`pytest -p no:cacheprovider -m "not live" -rs -q`):** **`381 passed, 11 skipped, 6 deselected, 0 failed, 0 errors`** (`74.37s`, exit `0`)
- **Production Gate (`python -m production_gate`):** **`0/15 BLOCKED — PRODUCTION NOT READY`** (`PG_EXIT=2`, `static_no_host_fallback_ok=true`)
- **Phase 21 Acceptance Verdict:** **`GO`** *(Phase 21 forensic verification and decision-preparation scope is complete; **NOT Production Ready** — Production Gate remains `0/15 BLOCKED`)*

---

## 1. Executive Summary

Phase 21 executed an independent, source-level forensic audit of `ValidationProof` / `ValidationGate`, `windows_job.py`, `file_ops.py`, `emergency_stop.py`, `production_gate.py`, and all file-mutation routes, while keeping **zero production code modified** and **all pending decisions (`D1`–`D7`) strictly unimplemented**.

### Key Verified Findings

1. **Zero Unauthorized Changes & Full Repository Integrity:** All 23 pre-existing modified tracked files (`+6456/-782`) and all 61 pre-existing untracked entries remain untouched; `0` staged files, `git diff --check = 0`, branch and HEAD unchanged. Only 1 non-policy-changing deterministic concurrency & serialization test file (`tests/test_phase21_forensic_concurrency_and_audit.py`, 11 tests covering all 12 Section 6.1 concurrency scenarios + Section 3.2 RAM-only checks) and the 3 new Phase 21 reports were added.
2. **Newly Discovered Vulnerabilities & Defects (0 Critical, 0 High, 1 Medium, 1 Low-Medium, 3 Low):**
   - **`VULN-P21-01` (`MEDIUM`) — `ValidationProof` Raw `proof_token` Exposure in `repr()` / `str()` / `asdict()` / `vars()`:** Unlike `ApprovalGate` and `ValidationGate` (which implement secret-hiding `__repr__`), `ValidationProof` (`approval_gate.py:118-134`) is a frozen dataclass with default `__repr__` and no `field(repr=False)`. Experimentally verified: `proof.proof_token in repr(proof) == True`, `proof.proof_token in str(proof) == True`, and `json.dumps(dataclasses.asdict(proof))` succeeds with plaintext `proof_token`. Additionally, a bare `proof_token` value without the `"proof_token="` label bypasses both `task_log.redact_secrets()` and `data_governance.assert_no_forbidden_secrets()`. No production caller currently formats `ValidationProof` directly, so active exposure is low today, but D3 **must** be amended to fix this before authorization.
   - **`VULN-P21-02` (`LOW-MEDIUM`) — Inconsistent Exception Class on Mid-Batch Emergency Stop:** In `file_ops.py:737-763` (`apply_plans_batch`), Emergency Stop triggered at `L738` (between steps) propagates raw `EmergencyStopError` (losing `applied_targets`), whereas Emergency Stop triggered microseconds later inside `L740` (`self.apply_plan`) is caught by `L743: except Exception as exc:`, runs futile `undo_last` loops (which fail with `EmergencyStopError` and pollute `rollback_failures`), and raises `BatchApplyError` (a `RuntimeError` subclass — **not** an `EmergencyStopError` / `AccessDeniedError`!). Callers catching `except EmergencyStopError:` miss this path. Incorporated into **D5**.
   - **`VULN-P21-03` (`LOW`) — Unused `_process_secret` & Unverified `proof_token`:** Both `ApprovalGate.__init__` (`L33`) and `ValidationGate.__init__` (`L144`) allocate `self._process_secret = secrets.token_bytes(32)`, which is never referenced again; lookups match purely on `(thread_id, fingerprint)` in the RAM dict.
   - **`VULN-P21-04` (`LOW`) — `windows_job.py` Win32 `GetLastError` Ordering & Daemon Reader Handle Close:** At `windows_job.py:964-990`, `ctypes.get_last_error()` is read at `L989` *after* five `_close_handle_safe` calls (`L977-986`). Live Windows 11 testing confirmed successful `CloseHandle` preserves `winerr=2`, but if any `CloseHandle` fails (or logs under D4-A), `CreateProcessW`'s true error is clobbered. Also at `L1157-1164`, if a hung child prevents `t_out`/`t_err` from exiting within `2.0s`, closing `h_out_read`/`h_err_read` while a thread blocks in synchronous `ReadFile` is a minor Win32 handle-reuse hazard.
   - **`VULN-P21-05` (`LOW`) — `restore_quarantined_file` Raw `FileExistsError` / Missing `CLEANUP_FAILED` & Non-Atomic JSON Metadata:** `file_ops.py:692` does not wrap `FileExistsError` into `TOCTOUError` (unlike `apply_plan:401-404`) and `L701` lacks `CLEANUP_FAILED` reporting; `undo_stack.json` (`L365`) and `quarantine_index.json` (`L598`) use non-atomic `write_text`.
3. **Phase 20 Claims Independently Re-Validated:** Core claims confirmed; minor documentation drift found in Phase 19/20 reports (`main.py` line offsets shifted by +28 lines after `_split_command` edits: `FileOperations(` is at `main.py:179`, `apply_plan` at `main.py:1124`, `undo_last` at `main.py:1268`; AST count of `FileOperations(` test sites is `53` across `15` files, `49` omitting `emergency_stop`).
4. **Live Windows 11 Verification of `DIE_ON_UNHANDLED_EXCEPTION`:** Verified live on `Windows-11-10.0.26300` AMD64 that `JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400` combines cleanly with existing flags (`0x00002708`, 144-byte `JOBOBJECT_EXTENDED_LIMIT_INFORMATION`, `SetInformationJobObject` + `QueryInformationJobObject` roundtrip `ok=True`, `winerr=0`). Not implemented in `windows_job.py` (locked under D4-B).
5. **Production Gate Unchanged:** `0/15 BLOCKED — PRODUCTION NOT READY` (`PG_EXIT=2`), 7/7 CPython 3.13.15 + wheel artifacts absent, 8/8 hashes `None`, 11 real-CPython isolation tests honestly `SKIPPED`.

---

## 2. Phase 20 Evidence Re-Validation

All five historical reports were read in full (`PHASE20_INITIAL_REPOSITORY_BASELINE.md`, `PHASE20_FORENSIC_SECURITY_AND_ARCHITECTURE_REPORT.md`, `PHASE20_USER_DECISIONS_AND_IMPLEMENTATION_BLUEPRINT.md`, `PHASE19_INDEPENDENT_ACCEPTANCE_AND_ROADMAP_REPORT.md`, `PHASE19_ARCHITECTURE_DECISIONS_PENDING.md`); none were missing.

| # | Phase 20 Claim | Source File & Function | Verified Code Range | Test Name | Reproduction Method | Actual Result | Remaining Limitation / Discrepancy Class |
|---|---|---|---|---|---|---|---|
| 1 | `_split_command` relative Windows path correction | `main.py:_looks_like_windows_path`, `_split_command` | `main.py:116-154` | `test_p20_split_command_edge_cases_relative_paths_research_and_replace`, `test_p19_split_command_*` | Pytest focused + full offline run | **VERIFIED (PASS):** `sub\notes.txt`, `research add local_doc "sub\notes.txt"` preserve literal `\n` in path | Only `idx==1` for `_PATH_FIRST_ARG_COMMANDS`, `--from-file`/`--save`, `idx==3` for `research add`, or prefix match; arbitrary command arg `sub\notes.txt` without `.\`/`..\` still expands `\n` (**Architectural Ambiguity / Known Limit**) |
| 2 | Handling of `.\` and `..\` | `main.py:_looks_like_windows_path` | `main.py:120` | `test_p20_split_command_edge_cases_*` (cases 1, 2, 3) | Pytest focused run | **VERIFIED (PASS):** `.\workspace\notes.txt` and `..\workspace\notes.txt` preserved in any arg position | Forward-slash `./` / `../` has no `\n` risk anyway; bare `\` root-relative paths like `\new_folder\x` are not matched (**Minor Edge Limit**) |
| 3 | Handling of quoted Windows paths | `main.py:_split_command` | `main.py:131-154` | `test_p19_split_command_*` (12 cases) + `test_p19_repl_write_and_read_windows_path_*` | Pytest focused run | **VERIFIED (PASS):** `C:\new_folder\project`, UNC `\\server\share\notes.txt`, spaces, Unicode preserved | `shlex.split(..., posix=False)` does not unescape `\"` inside double quotes (already documented) |
| 4 | Preservation of literal `\n` inside quoted content | `main.py:_split_command` | `main.py:151` | `test_p19_split_command_*`, `test_p20_split_command_*` | Pytest focused run | **VERIFIED (PASS):** Content args convert `\\n` to newline (`\n`) including Turkish UTF-8 | If a content argument happens to start with `C:\` or `.\`, `_looks_like_windows_path` keeps `\\n` literal (documented safe trade-off) |
| 5 | Direct REPL command parsing | `main.py:AssistantREPL.handle_line`, `_execute_tokens` | `main.py:1666-1826`, `1142-1664` | `test_p18_audit_04b_*`, `test_repl_local_interface.py` | Pytest focused run | **VERIFIED (PASS):** No unintended regressions introduced outside parser fix | `main.py` line offsets drifted +28 lines vs Phase 19/20 prose citations (`151->179`, `1095->1124`, `1239->1268`) (**Documentation Error**) |
| 6 | Emergency Stop mid-batch behavior | `file_ops.py:FileOperations.apply_plans_batch` | `file_ops.py:714-763` | `test_p18_e32_e34_*`, `test_p20_batch_*`, `test_p21_s05_s06_*` | Pytest focused + full run | **VERIFIED (PASS with Nuance):** Step 2 blocked, step 1 stays applied and undoable after reset | Newly discovered **`VULN-P21-02`**: `L738` raises `EmergencyStopError` whereas `L740` wraps `EmergencyStopError` in `BatchApplyError` (**Implementation Defect / D5 scope**) |
| 7 | Two-thread `Event`-synchronized test | `tests/test_phase20_forensic_verification.py` | `L81-153` | `test_p20_batch_mid_execution_two_thread_emergency_stop_preserves_undo_consistency` | Pytest focused + full run | **VERIFIED (PASS):** Real 2-thread `threading.Event` handshake, zero `time.sleep`, verifies `undo_stack.json` & post-reset `undo_last()` | Covered only batch mid-stop; Phase 21 expanded to all 12 Section 6.1 concurrency scenarios (**Test Coverage Gap — Closed in P21**) |
| 8 | `file_ops.py` final pre-write Emergency Stop checks | `file_ops.py:FileOperations` (`apply_plan`, `undo_last`, `quarantine_delete`, `restore_quarantined_file`, `apply_plans_batch`) | `L379,382,397,468,527,529,573,577,611,613,623,657,659,690,721,723,738` | `test_p18_a01_a05_*`, `test_p19_tur_c_*`, `test_p21_s01..s12_*` | Line-by-line inspection + pytest | **VERIFIED (PASS):** Every single line number matches Phase 20 report exactly | OS write syscall itself remains non-atomic once entered (correctly classified as Model D boundary) |
| 9 | `ValidationGate` and `ApprovalGate` separation | `approval_gate.py:ApprovalGate`, `ValidationGate`; `project_pipeline.py`; `graph/nodes.py`; `engineering_runner.py` | `approval_gate.py:29-237`; `graph/nodes.py:1891-1949`; `engineering_runner.py:1003-1143`; `project_pipeline.py:194-228` | `test_p18_cd17_29_*`, `test_matrix_17_*`, `test_matrix_19_*`, `test_p20_autonomy_policy_*` | Line-by-line inspection + pytest | **VERIFIED (PASS):** Two separate classes/tables; ApprovalGate can never satisfy ValidationGate | Direct REPL `from_router=False` skips `ValidationGate` and RAM `ApprovalGate` (`AUDIT-04b`, intentionally untouched under D2) |
| 10 | Phase 20 test coverage | `tests/test_phase20_forensic_verification.py` | `L1-225` (9 test cases: 7 parametrized + 2 funcs) | All 9 cases in `test_phase20_forensic_verification.py` | Pytest run | **VERIFIED (PASS):** All 9 pass, 0 skips, 0 sleeps | Phase 19/20 cited "49 test `FileOperations(` calls across 13 files"; AST scan shows `53` test calls across `15` files (`49` omit `emergency_stop`, `4` pass it) (**Documentation Error**) |
| 11 | Production Gate result | `production_gate.py:evaluate_production_gate` | `production_gate.py:470-808` | `python -m production_gate`, `test_production_gate*.py` | Live CLI execution | **VERIFIED (`PG_EXIT=2`):** `0/15 BLOCKED — PRODUCTION NOT READY`, `static_no_host_fallback_ok=true`, 7 missing files, 8 unpinned hashes | Remains blocked solely on D1 external artifacts & PG-06..PG-15 real CPython evidence |

**Unintended Side-Effect Check:** `git diff` on `main.py` outside Phase 20's 10-line `_looks_like_windows_path` / `_split_command` update shows zero unintended behavior changes.

---

## 3. `ValidationProof` Complete Security Lifecycle Audit

### 3.1 Actual Module Location & Complete Inventory

There is no separate `validation_gate.py`. Both `ApprovalGate` (`L29-116`), `ValidationProof` (`L118-134`), and `ValidationGate` (`L136-237`) reside in `approval_gate.py` (237 lines).

| Operation | File & Function | Exact Lines | Behavior |
|---|---|---|---|
| **Create proof** | `approval_gate.py:ValidationGate.record_validated_plan` | `L176-200` | Rejects blank `thread_id`, non-`WritePlan`, or `not bool(getattr(result, "ok", False))`; computes canonical SHA-256 fingerprint via `compute_plan_fingerprint`; stores frozen `ValidationProof` in RAM dict `self._proofs[(tid, fingerprint)]` under `self._lock`; returns `ValidationProof` |
| **Inspect (non-consuming)** | `approval_gate.py:ValidationGate.has_validated_plan` | `L202-210` | Recomputes canonical fingerprint from `plan`; checks `(thread_id, fingerprint) in self._proofs` under `self._lock` |
| **Consume (single-use)** | `approval_gate.py:ValidationGate.consume_validated_plan` | `L212-220` | Recomputes canonical fingerprint from `plan`; atomically `self._proofs.pop((thread_id, fingerprint), None)` under `self._lock` |
| **Revoke thread** | `approval_gate.py:ValidationGate.revoke_thread` | `L222-230` | Deletes all keys where `k[0] == thread_id` under `self._lock`; returns count |
| **Revoke all** | `approval_gate.py:ValidationGate.revoke_all` | `L232-237` | Clears `self._proofs` under `self._lock`; returns count |
| **Callers (Record)** | `main.py:_run_planned_change` (`L1083`), `graph/nodes.py:_validate_pending_write_central` (`L271`), `engineering_runner.py:run_engineering_task` (`L722`), `engineering_runner.py:resume_engineering_task` (`L944`) | — | All call `validate_pending_write` / `_run_tester` first; record only on `ok=True` |
| **Callers (Inspect/Consume)** | `main.py:_run_planned_change` (`L1112`), `graph/nodes.py:human_approval_node` (`L1775`), `graph/nodes.py:apply_write_node` (`L1891, L1930`), `graph/workflow.py:_reverify_and_prompt_approval` (`L334`), `engineering_runner.py:_prompt_and_apply` (`L1003, L1105, L1124`), `project_pipeline.py:apply_validated_and_approved_plan` (`L194, L222`) | — | Consume `ValidationGate` first, then `ApprovalGate`; reject if either returns `None`/`False` |
| **Callers (Revoke)** | `emergency_stop.py:_revoke_gates` (`L83-84`), `main.py` (`L1091, L1103, L1115`), `graph/nodes.py` (`_clear_pending_write`, `L189, L226, L257, L270, L285`), `engineering_runner.py` (`L703, L720, L919, L985, L1004, L1029, L1065, L1089, L1106, L1127, L1148`), `project_pipeline.py` (`L225`) | — | Cleared on cancel, validation failure, Emergency Stop, Read-Only activation, or consumption failure |

### 3.2 Complete 12-Stage Lifecycle

1. **Plan creation:** `file_ops.prepare_write` / `prepare_replace` builds frozen `WritePlan(operation, target, existed, old_content, new_content, diff_text, base_sha256)`.
2. **Validation request:** Governed caller constructs `pending_payload` (`main.py:1057`, `graph/nodes.py:1676`, `engineering_runner.py:678`).
3. **Validation execution:** `code_validator.validate_pending_write` / `_run_tester` enforces target policy (`validate_candidate_target_policy`) + static/sandbox validation.
4. **Proof creation:** Only when `result.ok` is truthy, `ValidationGate.record_validated_plan(tid, plan, result)` recomputes `compute_plan_fingerprint(...)` and creates frozen `ValidationProof` with `secrets.token_urlsafe(32)`.
5. **Proof storage:** Stored solely in process-RAM dict `self._proofs[(tid, fingerprint)]` protected by `threading.Lock()`. Never written to SQLite (`checkpoints.sqlite`, `task_plans.sqlite`, `governed_memory.sqlite`, `metrics.sqlite`), JSON, or `AgentState`.
6. **Proof lookup:** `has_validated_plan(tid, plan)` recomputes canonical fingerprint from all 6 plan fields (`operation`, real normalized `target`, `existed`, `base_sha256`, `sha256(new_content)`, `sha256(diff_text)`).
7. **Proof consumption:** `consume_validated_plan(tid, plan)` atomically `pop()`s the key under `self._lock` — single-use across threads.
8. **Proof revocation:** Explicit `revoke_thread(tid)` on failure/cancel/rejection; `revoke_all()` on `activate_kill_switch` and `enable_read_only_mode`.
9. **Emergency Stop interaction:** `EmergencyStopController.activate_kill_switch(..., validation_gate=...)` and `enable_read_only_mode(..., validation_gate=...)` invoke `validation_gate.revoke_all()`. Note: callers must pass `validation_gate` to `activate_kill_switch` (`main.py:1591, 1613, 1643` and `graph/workflow.py:646` do so; bare controller calls without `validation_gate` still block writes at `file_ops` but do not empty `ValidationGate` unless passed).
10. **Error handling:** Non-`WritePlan` raises `TypeError`; blank `thread_id` or `ok=False` raises `ValueError`; invalid `plan`/blank `tid` in `has_validated_plan`/`consume_validated_plan` fail closed (`False`/`None`).
11. **Process restart behavior:** Fresh `ValidationGate()` starts with empty `_proofs`; all prior proofs vanish; `graph/workflow.py:334` and `engineering_runner.py:918` detect missing proof and force full re-validation before prompting user.
12. **Memory cleanup:** Consumed or revoked entries are immediately removed from `_proofs`. **Limitation without D3 TTL:** If a thread validates a plan and is abandoned without cancel/revoke/restart, its entry stays in RAM `_proofs` indefinitely (until process exit or `revoke_all`).

### 3.3 Security Binding Matrix

| Property | Enforced Today? | Mechanism & Source | Residual Gap |
|---|---|---|---|
| **Single-use** | **YES** | `dict.pop()` under `self._lock` (`approval_gate.py:219-220`) | None (atomic under lock) |
| **Bound to plan** | **YES** | `compute_plan_fingerprint` hashes `op`, `target`, `existed`, `base_sha256`, `sha256(new_content)`, `sha256(diff_text)` (`file_ops.py:79-104`) | None |
| **Bound to target** | **YES** | `os.path.normcase(str(_resolve_real(target)))` included in fingerprint | Relies on pre-write reparse/TOCTOU checks in `file_ops.apply_plan` |
| **Bound to content hash** | **YES** | Both `base_sha256` (preimage) and `sha256(new_content)` (postimage) + `sha256(diff_text)` | None |
| **Bound to workspace** | **INDIRECT** | Bound via canonical real target path + `PermissionManager` allowlist at prepare/apply time; no separate `workspace_id` field | If a workspace root changes from RW to RO, `file_ops.apply_plan` catches it at `L384` |
| **Bound to security state** | **PARTIAL** | `appcontainer_enforced` / `job_object_enforced` / `executed_tests` stored as informational fields on `ValidationProof`, **not** re-asserted by consumers; Emergency Stop revokes via `revoke_all()` when wired | Unused `_process_secret` (`VULN-P21-03`); no monotonic expiry (`D3`) |

---

## 4. TTL Threat Model & Option D Specification Audit

### 4.1 Current Clock Implementation

`approval_gate.py` does **not** import `time` or `datetime`. There is **zero** clock source or TTL field (`"expires_at" not in ValidationProof.__dataclass_fields__`, verified in `test_matrix_17_*`). Invalidations rely solely on single-use `pop`, `revoke_thread`/`revoke_all`, TOCTOU hash mismatch, and process restart.

### 4.2 Time-Model Threat Table (Section 3.3)

| Scenario | Existing Behavior | Security Impact | Recommended Behavior (Option D — Pending D3) |
|---|---|---|---|
| **Wall-clock rollback** (NTP / admin sets clock backward) | No clock used -> immune, but proof also never expires | Stale approval prompts remain valid indefinitely if file is unchanged | Use `time.monotonic()` (completely immune to wall-clock rollback); reject wall-clock `time.time()` / `datetime.now()` |
| **Wall-clock forward jump** (NTP / DST / manual jump) | No clock used -> unaffected | None on proof validity | `time.monotonic()` is unaffected by wall-clock jumps; no false-expiry during normal NTP adjustment |
| **System clock correction** (NTP slewing) | Unaffected | None | `time.monotonic()` tracks monotonic OS tick counter (`QueryPerformanceCounter` / `GetTickCount64` on Windows) |
| **Suspend and resume** (laptop lid closed for hours) | Proof stays valid after resume | User returning hours later could approve stale validated plan from before sleep (mitigated only if file changed via TOCTOU) | On Windows, `time.monotonic()` (`GetTickCount64`) **advances** across suspend/resume -> `(now - created_monotonic) > ttl` fails closed and evicts stale proof! |
| **Hibernation** | Same as suspend if process resumes; cleared if process restarted | Same stale-window risk on resume | Same fail-closed expiry if monotonic counter advances past `600.0s`; empty on restart |
| **Process restart** | RAM `_proofs` empty -> all proofs invalidated | Safe (fail-closed) | Unchanged — RAM-only; `created_monotonic` is never persisted |
| **Concurrent proof consumption** | Atomic `pop()` under `self._lock` -> single winner | Safe today | Check expiry AND `pop()` inside the **same** `with self._lock:` critical section so two threads at TTL boundary yield at most 1 winner (or 0 if expired) |
| **Expiration during a long operation** | Cannot expire | None today; risk if TTL is too short for slow user review | Default `600.0s` (10 min) balances human diff review time vs stale exposure; on expiry, evict and show explicit "Doğrulama süresi doldu, yeniden doğrulama gerekiyor" message (never fall back to ApprovalGate!) |

### 4.3 Critical Evaluation of Option D Proposal (Section 3.4 — All 10 Questions)

Blueprint signature:
`ValidationGate.__init__(self, *, proof_ttl_seconds: float | None = 600.0, clock: Callable[[], float] = time.monotonic)`

**Verdict on Blueprint Proposal:** **REQUIRES MODIFICATIONS BEFORE APPROVAL** (unsafe edge cases identified below!):

1. **Whether `None` means unlimited lifetime:** As written, `float | None = 600.0` implies `None` disables TTL.
2. **Whether unlimited lifetime should be permitted at all:** **NO (Modification #1).** Permitting `proof_ttl_seconds=None` in production creates a trivial misconfiguration/downgrade path back to unbounded proof lifetimes. **Recommendation:** Reject `None` (`proof_ttl_seconds: float = 600.0` strictly finite positive `float`), or if a test-only escape hatch is ever desired, do NOT expose `None` — tests can pass a controllable `clock` or large finite TTL like `3600.0`.
3. **Whether zero or negative TTL must be rejected:** **YES (Mandatory).** `proof_ttl_seconds <= 0` or `isinstance(proof_ttl_seconds, bool)` must raise `ValueError` in `__init__` (fail-closed; note `isinstance(True, (int, float))` is `True` in Python!).
4. **Whether non-finite floats (`NaN`, `+inf`, `-inf`) must be rejected:** **YES (Mandatory).** `not math.isfinite(ttl)` must raise `ValueError`. Critically, in Python `(now - created) > float('nan')` evaluates to `False`, so `NaN` would silently create an **infinite** TTL!
5. **Whether the clock can return a lower value (clock rollback / buggy injected clock):** **MUST FAIL CLOSED (Modification #2).** If `now < proof.created_monotonic` (or `not math.isfinite(now)`), treat the proof as **invalid/expired**, evict it, and return `False`/`None`! Never allow negative elapsed time to extend lifetime. Similarly, if `self._clock()` raises an exception, fail closed (do not return `True` / do not consume; propagate or evict & reject).
6. **Whether proof timestamps can be modified:** `ValidationProof` is `@dataclass(frozen=True)` so normal attribute assignment raises `FrozenInstanceError`. In-process `object.__setattr__` is an in-process Python trust-boundary limit, mitigated by storing an immutable internal tuple `(proof, created_monotonic)` inside `ValidationGate._proofs` (so even mutating a returned `ValidationProof` reference via `object.__setattr__` cannot alter the gate's internal `created_monotonic`!). **Modification #3:** Store `created_monotonic` both on `ValidationProof` (read-only metadata) AND authoritatively in `ValidationGate._proofs` tuple or enforce `ValidationGate` reads its own stored timestamp.
7. **Whether two concurrent consumers can both succeed:** Under `with self._lock:`, check expiry, evict if expired, else `pop()` -> mathematically **at most 1 winner**.
8. **Whether an expired proof can be revived:** Once evicted under `self._lock`, it is deleted from `self._proofs`; even if a subsequent clock reading moved backward, the entry no longer exists -> impossible to revive.
9. **Whether a proof can be consumed after its plan changes:** `compute_plan_fingerprint` hashes all 6 canonical fields -> any content/op/base_sha256/diff change yields a different fingerprint -> lookup misses (`False`/`None`).
10. **Whether a proof can be reused against a different target:** Real normalized target path is part of the canonical fingerprint -> different target yields a different fingerprint -> lookup misses.
11. **Additional Mandatory Modification #4 (`VULN-P21-01`):** Hide `proof_token` in `ValidationProof` (`field(repr=False)` + custom `__repr__` & `__str__` that NEVER include `proof_token`).

**Semantic Distinction (Must Never Be Conflated):**
- **Expiration:** Time elapsed since `record_validated_plan` exceeds `proof_ttl_seconds` (or clock anomalous) -> entry evicted; caller must re-run validation.
- **Revocation:** Explicit invalidation via `revoke_thread` / `revoke_all` (user cancel, error, or security event) before consumption.
- **Consumption:** Normal single-use `pop()` right before `file_ops.apply_plan`.
- **Validation invalidation:** Underlying file/plan changed (fingerprint/TOCTOU mismatch) or validation returned `ok=False`.
- **Emergency Stop invalidation:** Global kill-switch or read-only mode activated -> `revoke_all()` clears both gates AND `EmergencyStopController` blocks all subsequent mutations even if a fresh proof were somehow attempted.

### 4.4 Section 3.5 Adversarial Test Plan (Proposed — NOT Implemented Without D3 Approval)

All 20 proposed tests are specified in full (Setup / Action / Expected Result / Security Invariant) in **Report 3 (`PHASE21_USER_DECISIONS_AND_PHASE22_IMPLEMENTATION_BLUEPRINT.md` §2.3)**, including the 4 named blueprint tests (`test_validation_proof_monotonic_ttl_expires_and_evicts`, `test_validation_proof_immune_to_wall_clock_rollback`, `test_validation_proof_concurrent_consume_at_ttl_boundary_single_winner`, `test_validation_proof_ttl_never_leaks_secret_or_allows_pickle`) plus all 16 additional adversarial cases (negative/zero/NaN/Inf/bool/`None` TTL, clock exception, clock rollback, clock jump, repeated/concurrent consumption, revocation before expiry, expiry before consumption, plan-content mutation, target mutation, Emergency Stop activation, invalidation after failed validation, process restart, and `repr(proof)` / `str(proof)` non-leakage).

---

## 5. RAM-Only Proof Security Audit (Section 3.2)

Reproducible probe executed on actual `approval_gate.py`, `task_log.py`, and `data_governance.py` (`2026-12-03`):

| Boundary / Surface | `ApprovalGate` | `ValidationGate` | `ValidationProof` | Verified Result & Risk |
|---|---|---|---|---|
| `repr(obj)` | `ApprovalGate(pending_grants=1)` (SAFE) | `ValidationGate(validated_plans=1)` (SAFE) | **EXPOSES `proof_token='<raw>'`** | **`VULN-P21-01` (`MEDIUM`)** — missing custom `__repr__` / `field(repr=False)` |
| `str(obj)` | Safe (inherits `__repr__`) | Safe (inherits `__repr__`) | **EXPOSES `proof_token='<raw>'`** | **`VULN-P21-01` (`MEDIUM`)** — f-strings / exception messages leak raw token |
| `pickle.dumps(obj)` | `TypeError` (BLOCKED) | `TypeError` (BLOCKED) | `TypeError` (BLOCKED) | **SAFE** (`__getstate__` + `__reduce__`) |
| `copy.copy(obj)` / `copy.deepcopy(obj)` | `TypeError` (BLOCKED) | `TypeError` (BLOCKED) | `TypeError` (BLOCKED) | **SAFE** (invokes `__reduce__`) |
| `json.dumps(obj)` | `TypeError` (BLOCKED) | `TypeError` (BLOCKED) | `TypeError` (BLOCKED) | **SAFE** (not JSON serializable directly) |
| `json.dumps(dataclasses.asdict(obj))` | N/A (`TypeError`, not dataclass) | N/A (`TypeError`, not dataclass) | **SUCCEEDS & LEAKS `proof_token`** | **`VULN-P21-01` (`MEDIUM`)** — dataclass `asdict` / `vars(proof)` yields plain dict |
| `data_governance.assert_no_forbidden_secrets` | `SecretLeakError` (BLOCKED) | `SecretLeakError` (BLOCKED) | `SecretLeakError` for `proof`, `asdict(proof)`, `repr(proof)`; **BYPASSED** for bare `proof.proof_token` string | Bare token has no fixed prefix -> cannot be pattern-matched without a token prefix (e.g., `vproof_`) |
| `task_log.redact_secrets` / `TaskLogger.log` | N/A | N/A | Redacts `repr(proof)` (`[REDACTED_RAM_PROOF]`); **DOES NOT redact bare `proof.proof_token`** | Adding a deterministic prefix like `vproof_` (and `atkt_` for `ticket_id`) + regex in `task_log.py` & `data_governance.py` closes bare-token leakage completely |
| SQLite (`checkpoints.sqlite`, `task_plans.sqlite`, `governed_memory.sqlite`, `metrics.sqlite`) | Never written | Never written | Never written (`GovernedMemoryStore` calls `assert_no_forbidden_secrets`) | **VERIFIED SAFE** (`test_p18_g43_g48_*`, `test_p21_ram_only_*`) |
| Task reports / Model prompts / Event history / `safety` command | `safety` calls `repr(approval_gate)` (SAFE) | `safety` calls `repr(validation_gate)` (SAFE) | Never passed to prompts, reports, or events in current production callers | Safe today; defensive fix required in D3 to protect future callers & pytest `--showlocals` tracebacks |

---

## 6. Windows Job Object Forensic Audit (`windows_job.py`)

### 6.1 Complete Handle & Resource Lifecycle Trace (Section 4.1)

Every Win32 handle / native allocation created in `windows_job.py` (`1923` lines):

| Resource | Created At | Ownership Transfer / Use | Normal Close Path | Error / `finally` Close Path | Leak / Double-Close / Masking Audit |
|---|---|---|---|---|---|
| `h_job` | `L846` (`CreateJobObjectW`) | Passed to `_configure_job_object`, `AssignProcessToJobObject`, `_terminate_and_verify_job_exit` | Transferred & cleared (`h_job = None`) at `L1063, L1068, L1076, L1091, L1102, L1115`; closed at `L794`, `L1090`, or `L1114` | `L1143-1149`: `TerminateJobObject` + `_close_handle_safe` + `h_job = None` | **No leak, no double-close.** Ownership cleared before every transfer. Note: `ResumeThread` fail (`L1041`) calls `TerminateJobObject` once and `finally:` (`L1145`) calls it a second time before closing `h_job` (benign on live handle, minor redundancy). |
| `h_out_read`, `h_out_write` | `L853` (`_create_inheritable_pipe`) | `h_out_write` inherited by child via `HANDLE_LIST`; `h_out_read` drained by `t_out` | `h_out_write` closed & nulled at `L977-978` immediately after `CreateProcessW`; `h_out_read` closed at `L1163` after `t_out.join(2.0)` | Pipe helper closes both on `SetHandleInformation` fail (`L663-664`); `finally:` closes both (`L1150, L1163`) | **No double-close.** Subtle edge (`VULN-P21-04`): if `t_out` is still blocked in `ReadFile` after `join(2.0)` during `JobTerminationUncertainError`, `L1163` closes `h_out_read` while reader thread is alive. |
| `h_err_read`, `h_err_write` | `L856` (`_create_inheritable_pipe`) | Same as stdout pipe | `h_err_write` closed & nulled at `L979-980`; `h_err_read` closed at `L1164` | Same as stdout pipe (`L1151, L1164`) | Same as stdout pipe. |
| `h_in_read`, `h_in_write` (AppContainer) | `L861` (`_create_inheritable_stdin_pipe`) | `h_in_read` inherited by child; parent closes both immediately after `CreateProcessW` so child gets instant stdin EOF | Closed & nulled at `L983-986` | Pipe helper closes both on `SetHandleInformation` fail (`L684-685`); `finally:` `L1153-1154` | **No leak, no double-close.** |
| `h_nul` (Non-AppContainer) | `L871` (`CreateFileW("NUL")`) | Inherited as child stdin via `HANDLE_LIST` | Closed & nulled at `L981-982` | `finally:` `L1152` | **No leak, no double-close.** |
| `attr_buf` (`PROC_THREAD_ATTRIBUTE_LIST`) | `L895-901` (`InitializeProcThreadAttributeList`) | Kept alive in local scope across `CreateProcessW` | `finally:` `L1138-1142` (`DeleteProcThreadAttributeList` only if `attr_list_initialized == True`) | Guarded by `attr_list_initialized` (`test_mock_initialize_attr_list_second_call_failure_does_not_delete` PASS) | **No double-delete, no leak, does not mask primary exception.** |
| `h_process`, `h_thread` | `L964, L992-993` (`CreateProcessW`) | `h_thread` resumed at `L1038`; `h_process` waited/queried; retained ONLY on `JobTerminationUncertainError` in AppContainer (`retain_process_handle = True`, `L1006, L1044, L1109`) | `finally:` `L1160` (`h_thread`), `L1161-1162` (`h_process` unless retained) | If retained, stored in quarantine record and closed by `reconcile_quarantined_executions` (`L1735-1737`) after 2-factor death proof | **No leak, no double-close, primary exception preserved.** |
| `p_ac_sid`, `p_pipe_sd` | `L1354, L1358` (`run_in_appcontainer_job`) | Passed to `_run_in_job_core` | `finally:` `L1431-1440` (`ac_api.LocalFree`) | Cleanup failures appended to `cleanup_errors`; attached via `main_exc.add_note(...)` if primary exception exists, else raises `JobObjectError` (`L1504-1511`) | **Primary exception preserved; zero silent swallowing.** |
| `profile_lease`, workspace ACL, runtime ACL | `L1307, L1347, L1372-1381` | Scoped to execution; deferred/quarantined on `JobTerminationUncertainError` | Released/revoked in `finally:` (`L1478-1502`) | Quarantined at `L1442-1476` for `reconcile_quarantined_executions()` | **Clean partial-init cleanup** (`_release_profile_lease(None)` is safe no-op at `windows_appcontainer.py:692`). |

**Win32 `GetLastError` Ordering Defect (`VULN-P21-04`):** At `windows_job.py:964-990`, `ok_proc = api.CreateProcessW(...)` is followed by 5 `_close_handle_safe` calls (`L977-986`) **before** `err = ctypes.get_last_error()` at `L989`. Although live Windows 11 testing confirmed successful `CloseHandle` leaves `winerr=2` intact, any failed `CloseHandle` (or logging side-effect under D4-A) will overwrite `CreateProcessW`'s real error code. Fix: capture `create_err = 0 if ok_proc else ctypes.get_last_error()` immediately on `L976` (part of D4-A spec).

### 6.2 Section 4.4 Job Object Security Boundaries

| Boundary | Enforcement in `windows_job.py` | OS Assumption / Limit |
|---|---|---|
| **Process escape / Breakaway** | `JOB_OBJECT_LIMIT_BREAKAWAY_OK` and `SILENT_BREAKAWAY_OK` are **never** set (`L609-611`). Child cannot use `CREATE_BREAKAWAY_FROM_JOB`. | OS-enforced by Windows kernel Job Object |
| **Child process inheritance** | All grandchildren spawned by the child automatically inherit Job membership and count toward `ActiveProcessLimit` and `JobMemoryLimit`. | Windows kernel guarantee (tested live in `test_win_real_process_tree_termination_parent_and_grandchild`) |
| **Nested jobs** | Windows 8+ / Windows 10 / Windows 11 support nested Job Objects (`is_current_process_in_job()` verified live on Win11 `10.0.26300`). | Fails closed on Windows 7 if parent is already in a job (fail-closed `AssignProcessToJobObject` -> `TerminateProcess`) |
| **Job handle inheritance** | `CreateJobObjectW(None, None)` creates non-inheritable handle; `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` strictly whitelists ONLY `[h_in_read/h_nul, h_out_write, h_err_write]`. | Verified live in `test_win_real_unlisted_inheritable_handle_blocked` & `test_win_real_direct_base_executable_file_and_socket_handle_controls` (both file `WINERR=6` and socket `WSAERR=10038` blocked!) |
| **Startup race condition** | `CREATE_SUSPENDED` -> `AssignProcessToJobObject` -> `ResumeThread`. On assign failure, `TerminateProcess` + exit check runs; `ResumeThread` is **never** called. | Verified in `test_mock_assign_process_failure_terminates_without_resume` |
| **Process termination & Timeout** | `WaitForSingleObject(h_process, timeout_ms)` -> `TerminateJobObject(h_job, 1)` + `QueryInformationJobObject(ActiveProcesses == 0)`. Uncertain termination raises `JobTerminationUncertainError` and quarantines ACL/profile cleanup. | `KILL_ON_JOB_CLOSE` kills job on host crash too (`PG-13` synthetic verified, real CPython `SKIPPED`) |
| **Resource limits** | `ActiveProcessLimit`, `ProcessMemoryLimit`, `JobMemoryLimit`, `CpuRateControl` hard cap (`_validate_staged_python_limits` enforces ceilings & `kill_on_close=True`). | **NOT a complete sandbox:** Job Object alone provides NO filesystem, registry, network, or token isolation — untrusted Python **must** run through `run_staged_python_in_appcontainer` (AppContainer `CapabilityCount=0`, Low IL, RX runtime ACL, RWX temp workspace ACL). |

---

## 7. `_close_handle_safe` Forensic Analysis (Section 4.2 — D4-A Locked)

Current code (`windows_job.py:599-604`):
```python
def _close_handle_safe(api: _Win32API, handle: int | None) -> None:
    if handle and handle != INVALID_HANDLE_VALUE:
        try:
            api.CloseHandle(handle)
        except Exception:
            pass
```

| Audit Question | Current Status | Analysis & Required D4-A Spec |
|---|---|---|
| **Does current helper satisfy D4-A?** | **NO** | Ignores `api.CloseHandle(handle) == 0` return value and silently swallows exceptions (`except Exception: pass`). |
| **Can logging itself raise?** | **YES** (if custom/closed handler or disk-full file handler throws) | D4-A **must** wrap `_LOGGER.warning(...)` in its own inner `try: ... except Exception: pass` so a logging failure can **never** mask a primary `JobObjectError` or `JobTerminationUncertainError`. |
| **Does logging expose sensitive information?** | **Low risk if scoped properly** | Win32 handle integers are opaque process-local kernel table indices (not secrets or file contents); log ONLY `handle=0x%X` (or `%s`) and `winerr=%s` / `exc_type=%s` — never log command args, env blocks, or paths. |
| **Is `GetLastError` read at the right time?** | **Critical nuance** | Inside `_close_handle_safe`, `winerr = ctypes.get_last_error()` must be captured **immediately** on the line after `ok = api.CloseHandle(handle)` (before formatting or logging). Furthermore, in `_run_in_job_core` (`L975`), `create_err = ctypes.get_last_error()` must be captured **before** calling `_close_handle_safe`! |
| **Is cleanup idempotent?** | **Caller-dependent** | `_close_handle_safe(api, None)` and `_close_handle_safe(api, 0)` and `_close_handle_safe(api, INVALID_HANDLE_VALUE)` are safe no-ops. Callers must continue setting handle locals to `None` immediately after closing to prevent Win32 double-close (which can close an unrelated handle reused by another thread or raise `STATUS_INVALID_HANDLE` under strict handle checks!). |
| **Ownership ambiguity on failed close?** | **Yes (diagnostic only)** | If `CloseHandle` returns `0` (`ERROR_INVALID_HANDLE=6`), the handle was already invalid/closed — retrying is dangerous; logging warning + returning `False` (optional bool return) is the correct safe behavior. |
| **Structured cleanup result?** | Optional | Returning `bool` (`True` if closed or no-op, `False` on failure) allows unit tests and future callers to inspect cleanup without breaking any existing caller that ignores the return value. |

**Proposed Test Matrix (D4-A):**
1. `test_mock_close_handle_safe_logs_warning_without_masking_primary_exception` (`CloseHandle` returns `0` during an active `JobObjectError` -> warning logged with `winerr`, original `JobObjectError` propagates intact).
2. `test_mock_close_handle_safe_handles_closehandle_exception_and_logger_exception` (both `CloseHandle` AND `_LOGGER.warning` raise -> primary exception still propagates unmasked).
3. `test_mock_close_handle_safe_noop_on_none_zero_and_invalid_handle` (no `CloseHandle` call, no warning).
4. `test_mock_create_process_failure_preserves_winerr_even_if_close_handle_fails` (`CreateProcessW` returns `0` with `winerr=2`, subsequent `CloseHandle` returns `0` with `winerr=6` -> `JobObjectError` still reports `winerr=2`).

---

## 8. `DIE_ON_UNHANDLED_EXCEPTION` Forensic Analysis (Section 4.3 — D4-B Locked)

| # | Verification Item | Verified Evidence |
|---|---|---|
| 1 | **Correct constant value** | `JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400` (Win32 SDK `winnt.h`). |
| 2 | **Correct `LimitFlags` field** | `JOBOBJECT_EXTENDED_LIMIT_INFORMATION.BasicLimitInformation.LimitFlags` (`wt.DWORD` at offset `16` bytes — verified via `ctypes`). |
| 3 | **Existing flags preserved** | Current flags (`windows_job.py:609-611`): `ACTIVE_PROCESS (0x00000008) \| PROCESS_MEMORY (0x00000100) \| JOB_MEMORY (0x00000200) \| KILL_ON_JOB_CLOSE (0x00002000) = 0x00002308`. Adding `0x00000400` via bitwise OR (`\|=`) yields `0x00002708`. |
| 4 | **No unintended flag overwrite** | Additive `\|=` preserves all 4 existing flags; verified `got_flags == 0x00002708`. |
| 5 | **API structure layout** | Verified on 64-bit Windows 11 (`AMD64`): `sizeof(JOBOBJECT_BASIC_LIMIT_INFORMATION) = 64`, `sizeof(IO_COUNTERS) = 48`, `sizeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION) = 144` (exact Win32 x64 ABI). |
| 6 | **Supported Windows versions** | Supported on Windows 2000, XP, Vista, 7, 8, 8.1, 10, 11 (Server 2003–2025). Compatible with nested jobs on Windows 8+. |
| 7 | **Mock API tests** | Mock `SetInformationJobObject` can inspect `JOBOBJECT_EXTENDED_LIMIT_INFORMATION.from_address(...)` to assert `(flags & 0x00000400) != 0` and `(flags & 0x00002308) == 0x00002308`. |
| 8 | **Real Windows behavior (VERIFIED LIVE)** | Executed live probe against `kernel32.dll` on `Windows-11-10.0.26300-SP0` (`AMD64`): `SetInformationJobObject(h_job, 9, 0x00002708)` returned `ok=True, winerr=0`; `QueryInformationJobObject(h_job, 9)` returned `ok=True, ret_len=144, got_flags=0x00002708, has_DIE=True, has_KILL_ON_CLOSE=True`. *(Note: NOT yet added to `windows_job.py` because D4-B is unapproved; real crashing-child behavior test `test_win_real_job_object_die_on_unhandled_exception_flag_enforced` is `NOT EXECUTED` until D4-B approval.)* |
| 9 | **Interaction with child process termination** | Forces `SEM_NOGPFAULTERRORBOX` on every process in the job so unhandled exceptions (e.g., native AV `0xC0000005` in C extensions) terminate immediately instead of hanging in Windows Error Reporting (WER) UI dialogs until Job timeout. |
| 10 | **Interaction with `KILL_ON_JOB_CLOSE`** | Fully orthogonal and complementary: `DIE_ON_UNHANDLED_EXCEPTION` prevents WER hangs on crashes during normal execution; `KILL_ON_JOB_CLOSE` tears down the entire process tree if the host closes `h_job` or crashes. |

---

## 9. `FileOperations` Governed Factory & Static Audit Analysis (Section 5 — D4-C Locked)

### 9.1 Complete AST Constructor Audit (`FileOperations(...)`)

Full AST scan across all `.py` files in `M:\LocalAI\agent_system` (`2026-12-03`):

| Classification | Count | Files | `emergency_stop=` Passed? | Shared or Private Controller? |
|---|---:|---|---|---|
| **Production** | **1** | `main.py:179` (`AssistantREPL.__init__`) | **YES** (`emergency_stop=self.emergency_stop`) | **Shared** across `AssistantREPL`, `FileOperations`, `AgentWorkflow`, `EngineeringTaskRunner`, `GovernedMemoryStore`, `ReadOnlyPCHealthMonitor` |
| **Test (explicit controller)** | **4** | `test_phase18_mutation_security.py:54`, `test_phase18_mutation_security.py:160` (negative invalid type test), `test_phase19_adversarial_audit.py:39`, `test_phase20_forensic_verification.py:90` *(plus new `test_phase21_forensic_concurrency_and_audit.py:42`)* | **YES** | Shared test controller (or negative test string) |
| **Test (compatibility default)** | **49** | 13 test files (`test_phase4..10`, `test_phase17_1_runtime_integration`, `test_phase18:162`, `test_phase_b_*`, `test_phase_cd_local_infra`, `test_production_gate_security_matrix`) | **NO** (`emergency_stop=None`) | **Private** fresh `EmergencyStopController()` allocated at `file_ops.py:167` |
| **Development utility / Unknown** | **0** | None | N/A | N/A |
| **TOTAL (before P21 test file)** | **54** | 1 prod + 15 test files | 5 explicit / 49 default | 1 prod shared / 49 test private |

**Multi-Controller Domain Risk (`file_ops.py:167`):** When `emergency_stop=None`, `FileOperations.__init__` silently allocates a brand-new private `EmergencyStopController()`. If a future production module constructs `FileOperations(pm)` without passing the application's shared `EmergencyStopController`, activating the user's global `stop` / `kill-switch on` would **NOT** stop mutations executed through that unlinked `FileOperations` instance — creating two independent Emergency Stop domains! Currently, zero production code has this bug because `main.py:179` is the sole production caller, and `project_pipeline.py:87-99` receives an already-built `file_ops` (though note `project_pipeline.py:98` ALSO defaults `emergency_stop=None -> EmergencyStopController()`, so callers should pass the same controller to both!).

### 9.2 Evaluation of `FileOperations.create_governed(...)`

Proposed classmethod:
```python
@classmethod
def create_governed(
    cls,
    permissions: PermissionManager,
    *,
    emergency_stop: EmergencyStopController,
    backups_dir: Path | None = None,
    logs_dir: Path | None = None,
    state_dir: Path | None = None,
) -> "FileOperations":
```
- **Required controller & type validation:** Passing missing/`None`/non-`EmergencyStopController` raises `EmergencyStopError` (fail-closed; strictly requires keyword-only `emergency_stop` with no `None` default).
- **Cannot accidentally create a second controller:** Never instantiates `EmergencyStopController()`.
- **Constructor bypass:** Direct `FileOperations(pm)` still exists for 49 legacy test call sites -> runtime bypass by production code is prevented only by code review + static AST audit + optional deprecation/runtime flag.
- **Testability & compatibility:** Dependency injection stays 100% testable; all 49 existing test calls keep passing without mass edits.

### 9.3 `production_gate.audit_static_production_invariants` AST Analysis (False-Positive / False-Negative Matrix)

Current implementation (`production_gate.py:421-467`) scans all non-`tests/` `.py` files for `sys.executable`, `getattr(sys, "executable")`, and `run_in_job_object(...)` outside `windows_job.py`.

**An AST rule is a valuable CI/Gate guardrail, NOT a proof of runtime safety.**

| Case | Category | Naive AST Rule (`Call.func == "FileOperations"`) Behavior | Mitigation in D4-C AST Rule |
|---|---|---|---|
| `from file_ops import FileOperations as FO; FO(pm)` | **False Negative** | Missed if rule only checks literal `"FileOperations"` | Track `ImportFrom` / `Import` aliases per module (`aliased_names`) |
| `cls = FileOperations; cls(pm)` | **False Negative** | Missed without dataflow tracking | Track simple module/local `Assign` aliases to known `FileOperations` names |
| `def make_fo(pm): return FileOperations(pm)` (factory wrapper) | **Caught** (flagged inside wrapper) | Detected at `FileOperations(pm)` inside wrapper | Allow direct `FileOperations(...)` **only** inside `file_ops.py` (`create_governed` / `__init__`), require `FileOperations.create_governed(...)` in all other production files |
| `importlib.import_module("file_ops")` / `getattr(mod, "FileOperations")` | **False Negative** | Dynamic reflection bypasses pure AST | Explicitly document as AST boundary; disallow dynamic `getattr(..., "FileOperations")` pattern too |
| `class CustomFileOps(FileOperations): pass; CustomFileOps(pm)` | **False Negative** | Subclass instantiation missed | Flag any production `ClassDef` inheriting from `FileOperations` unless explicitly audited |
| `def f(fo: FileOperations)` (type annotation) | **False Positive Risk** | Safe if rule checks `ast.Call` only (not `ast.Name` in annotations) | Only match `ast.Call` nodes (never annotations or imports) |
| `if cond: FileOperations(pm)` (conditional construction) | **Caught** | `ast.walk` visits inside `If` branches | Works reliably |
| `tests/` directory | **False Positive Risk** | Excluded by `if "tests" in rel_parts: continue` (`L427`) | Preserves 49 test call sites |
| `FileOperations.create_governed(pm, emergency_stop=None)` | **False Negative** for AST if `None` passed via variable | Runtime `create_governed` rejects `None` with `EmergencyStopError`; AST can also flag literal `emergency_stop=None` | Defense-in-depth: AST enforces `create_governed` usage + runtime enforces `isinstance(..., EmergencyStopController)` |

---

## 10. Emergency Stop Atomicity Models & Concurrency Verification (Section 6)

### 10.1 Comparison of Atomicity Models A / B / C / D

| Model | Mechanism | Deadlock Risk | Stop Activation Latency | OS Syscall Race Window | Complexity & Failure Modes | Verdict |
|---|---|---|---|---|---|---|
| **Model A (Current)** | Separate locks: `FileOperations._mutation_lock` (`RLock`) + `EmergencyStopController._lock` (`RLock`), strict ordering `_mutation_lock -> _lock` | **Zero** (strict leaf lock ordering) | **Sub-microsecond** (never waits for disk I/O) | Single already-started OS `write`/`move` syscall finishes; all subsequent steps blocked | Missing `applied_targets` on mid-batch stop + `VULN-P21-02` | Baseline (sound concurrency, needs D5 reporting) |
| **Model B (Shared lock)** | Single lock shared by `FileOperations` mutations and `activate_kill_switch` | High if combined with gate revocation locks | **UNACCEPTABLE:** `activate_kill_switch()` blocks behind slow disk I/O, `fsync()`, or locked files — starvation/delay during emergency! | Still cannot preempt an OS syscall once started unless lock held across entire I/O | Severe emergency-stop responsiveness degradation | **REJECTED** |
| **Model C (Mutation lease / generation counter)** | Increment monotonic generation on kill-switch; mutation checks generation before & after syscall | Zero | Sub-microsecond | **Still cannot stop an already-started OS write syscall**; can only detect post-write and log/warn (auto-undo while kill-switch is ON violates zero-mutation-during-stop!) | Higher complexity, no prevention gain over Model A | **NOT RECOMMENDED** |
| **Model D (Recommended)** | Preserve Model A separate locks + multi-point pre-write checks (`L379,382,397,468,527,529,573,577,611,613,623,657,659,690,721,723,738`), explicitly document OS syscall boundary, add structured mid-batch partial-state reporting (D5) | **Zero** | **Sub-microsecond** | Honestly bounded to single OS syscall (`Checked before mutation but not atomically coupled`) | Lowest complexity, highest determinism, aligns with local-workstation threat model | **RECOMMENDED** |

### 10.2 Section 6.1 — All 12 Deterministic Concurrency Scenarios Verified

All 12 required scenarios were implemented and executed in `tests/test_phase21_forensic_concurrency_and_audit.py` using **`threading.Event` and `threading.Barrier` only (`0` `time.sleep` calls!)**:

| # | Required Scenario (Section 6.1) | Phase 21 Test Name | Sync Primitive | Result |
|---|---|---|---|---|
| 1 | Stop before mutation begins | `test_p21_s01_stop_before_mutation_begins` | Direct pre-call | **PASS** |
| 2 | Stop between initial check (`L379`) and lock acquisition (`L381`) | `test_p21_s02_stop_between_initial_check_and_lock_acquisition` | `threading.Event` x2 + `_mutation_lock` | **PASS** |
| 3 | Stop after lock acquisition (`L384`), before write (`L397`) | `test_p21_s03_stop_after_lock_acquisition_before_write` | `threading.Event` x2 | **PASS** |
| 4 | Stop immediately before write syscall (`L462` -> `L468`) | `test_p21_s04_stop_immediately_before_write_syscall` | `threading.Event` x2 | **PASS** |
| 5 | Stop during a batch | `test_p21_s05_s06_stop_during_batch_after_first_file_applied` | `threading.Event` x2 | **PASS** |
| 6 | Stop after one file has been applied (verify undo consistency) | `test_p21_s05_s06_stop_during_batch_after_first_file_applied` | `threading.Event` x2 | **PASS** |
| 7 | Two concurrent mutation attempts (same file) | `test_p21_s07_two_concurrent_mutation_attempts_barrier` | `threading.Barrier(2)` | **PASS** |
| 8 | `undo_last` while Emergency Stop activates | `test_p21_s08_undo_while_emergency_stop_activates` | `threading.Event` x2 | **PASS** |
| 9 | `quarantine_delete` while Emergency Stop activates | `test_p21_s09_quarantine_while_emergency_stop_activates` | `threading.Event` x2 | **PASS** |
| 10 | Exception during lock-held mutation (rollback + unlock) | `test_p21_s10_s12_exception_during_lock_held_mutation_restores_file_and_releases_lock` | `os.fsync` fault injection | **PASS** |
| 11 | Repeated Emergency Stop activation (4 concurrent threads) | `test_p21_s11_repeated_concurrent_emergency_stop_activation_is_idempotent` | `threading.Barrier(4)` | **PASS** |
| 12 | Lock release after exception (verified from second thread) | `test_p21_s10_s12_exception_during_lock_held_mutation_restores_file_and_releases_lock` | Second `threading.Thread` | **PASS** |

---

## 11. Batch Mutation & Recovery Analysis (Section 7 — D5 Locked)

### 11.1 Answers to All 10 Section 7 Recovery Questions (`file_ops.py:714-763`)

1. **How many operations can be applied before failure?** Between `0` and `len(plans) - 1`. All plans pass upfront `_validate_text_content` + `_validate_write_target` (`L729-733`) before byte 1 is written, so static path/size errors apply `0` files; mid-batch runtime errors (TOCTOU, disk full, Emergency Stop) can occur after $k \in [1, N-1]$ files are applied.
2. **Is the operation transactional?** **NO.** NTFS user-space file writes without TxF (deprecated by Microsoft) are not ACID atomic across multiple files. `apply_plans_batch` provides **best-effort compensating rollback** via `undo_last()` for non-EmergencyStop errors.
3. **Is rollback possible?** Yes for non-EmergencyStop errors (`L746-751` calls `undo_last()` in reverse order while holding `_mutation_lock`). **Intentionally NOT executed** during Emergency Stop because kill-switch forbids *all* mutations including rollback.
4. **Does undo metadata remain available?** **YES.** Each successful `apply_plan` appends its verified record (including `.bak` path and `backup_sha256`) to `undo_stack.json` (`L516-518`) before step $k+1$ begins (`test_p20_batch_*` & `test_p21_s05_s06_*` verified).
5. **Is undo itself blocked by Emergency Stop?** **YES** (`file_ops.py:527, 529, 573, 577`). Verified in `test_p21_s05_s06_*`: `undo_last` raises `EmergencyStopError` until `reset_kill_switch(confirm_user=True)` is executed by the user.
6. **Can users identify partial state?** **POORLY TODAY.** On `L738` Emergency Stop, raw `EmergencyStopError` carries **no** `applied_targets` or `undo_count`; users must manually inspect `undo_stack.json`. On `L740` Emergency Stop (`VULN-P21-02`), `BatchApplyError` carries `applied_targets`, `rollback_failures`, and `recovery_records`, but loses `isinstance(exc, EmergencyStopError)`!
7. **Is the result logged?** `FileOperations.apply_plans_batch` itself does not write to `TaskLogger` (logging is the REPL/caller's responsibility, and `apply_plans_batch` is not yet wired into `main.py`).
8. **Could repeated recovery damage files?** `undo_last()` pops from `undo_stack.json` (`L582`) only *after* restoring the file; however, if an external edit occurred after the partial batch, `undo_last()` overwrites with the pre-batch backup (intended behavior, though it does not check post-batch hash). Calling `undo_last()` more times than `applied_count` would pop **earlier unrelated** user writes! Hence returning exact `undo_count = len(applied_targets)` is critical.
9. **Is recovery idempotent?** Calling `undo_last()` once per applied record restores exact pre-batch state; calling it extra times is **NOT** idempotent (it undoes older stack entries). Structured `recovery_records` / `undo_count` prevents over-undoing.
10. **Is a failed undo distinguishable from an incomplete batch?** On non-EmergencyStop `BatchApplyError`, yes (`applied_targets`, `rolled_back_targets`, `rollback_failures` are separate lists). On Emergency Stop, **NO (`VULN-P21-02`)**: `L738` gives no list at all, while `L740` falsely puts EmergencyStop-blocked undos into `rollback_failures` as if disk rollback failed!

### 11.2 Evaluation of Proposed D5 API Designs & Recommendation

| Proposed Design | Pros | Cons | Assessment |
|---|---|---|---|
| `BatchApplyError` (existing, `RuntimeError`) | Already carries `applied_targets`, `rolled_back_targets`, `rollback_failures`, `recovery_records` | Not an `EmergencyStopError` subclass; callers catching `EmergencyStopError` miss mid-step stops | Keep for **non-EmergencyStop** partial failures |
| **`EmergencyStopError` with `applied_targets` / `BatchEmergencyStopError(EmergencyStopError)`** | Preserves `isinstance(exc, EmergencyStopError)` AND `isinstance(exc, AccessDeniedError)`; explicitly carries `applied_targets`, `remaining_targets`, `undo_ready=bool(applied_targets)`, `undo_count=len(applied_targets)`, `recovery_records`; skips futile `undo_last` loop while stopped | Small new subclass in `file_ops.py` | **RECOMMENDED (Combined with `BatchMutationResult` for success path or unified fields)** |
| `undo_ready` metadata | Prevents users from trying undo before reset or over-undoing | Useful as attribute on exception/result, not standalone API | Include as `undo_ready: bool` + `undo_count: int` |
| `BatchMutationResult` (non-raising return) | Rich structured payload | **DANGEROUS if it suppresses exceptions** — callers ignoring return status could assume full success! | Use ONLY for successful returns or attached metadata, **never** swallow `EmergencyStopError`! |

**Single Recommended D5 Design (API NOT Changed in Phase 21):**
Add `BatchEmergencyStopError(EmergencyStopError)` (preserving `isinstance(..., EmergencyStopError)` and `AccessDeniedError`) with immutable attributes `applied_targets: tuple[str, ...]`, `remaining_targets: tuple[str, ...]`, `failed_target: str`, `undo_ready: bool`, `undo_count: int`, `recovery_records: tuple[dict[str, object], ...]`. In `apply_plans_batch`, catch `EmergencyStopError` **separately** before `except Exception:` (and handle `L738` identically) so **both** `L738` and `L740` immediately raise `BatchEmergencyStopError` (when `applied_targets` is non-empty, or plain `EmergencyStopError` / `BatchEmergencyStopError` with `applied_targets=()`) **without** executing futile `undo_last` calls while kill-switch is active. Full specification in Report 3 §6.

---

## 12. `ApprovalGate` / `ValidationGate` Separation & Mutation Route Audit (Section 8)

Target conceptual chain:
`EmergencyStopController -> WorkspaceRootPolicy -> ValidationGate -> ApprovalGate -> FileOperations`

| # | Route / Entry Point | Caller | Emergency Stop | WorkspaceRootPolicy / Path | ValidationGate | ApprovalGate | FileOperations | Differs From Governed Chain? / Risk |
|---|---|---|---|---|---|---|---|---|
| 1 | **Router `write`** (`ask ...` -> `main.py:1217-1234`, `from_router=True`) | `AssistantREPL._execute_tokens` -> `_run_planned_change(validate_llm_plan=True)` | 4 points (`L1034, L1100, L1123` + `apply_plan`) | `file_ops.prepare_write` + `apply_plan` | **YES** (`validate_pending_write` + RAM `ValidationGate` at `L1066-1083, L1112`) | **YES** (`confirm_with_user` + RAM `ApprovalGate` at `L1089, L1111, L1113`) | `file_ops.apply_plan` (`L1124`) | **NO** (Full governed chain) |
| 2 | **Direct REPL `write`** (`main.py:1217-1234`, `from_router=False`) | User direct command -> `_run_planned_change(validate_llm_plan=False)` | 4 points (`L1034, L1100, L1123` + `apply_plan`) | `file_ops.prepare_write` + `apply_plan` | **SKIPPED (`AUDIT-04b`)** | `confirm_with_user` (`input()`), **NO RAM `ApprovalGate` ticket** | `file_ops.apply_plan` (`L1124`) | **YES — `AUDIT-04b` (`MEDIUM`, D2 pending).** Direct write can create `.pth`, `sitecustomize.py`, `conftest.py`, `pytest.ini` in workspace. Untouched per D2. |
| 3 | **Router `replace`** (`ask ...` -> `main.py:1236-1253`, `from_router=True`) | `AssistantREPL._execute_tokens` -> `_run_planned_change(validate_llm_plan=True)` | 4 points + `apply_plan` | `file_ops.prepare_replace` + `apply_plan` | **YES** (full RAM `ValidationGate` on final `plan.new_content`) | **YES** (`input()` + RAM `ApprovalGate`) | `file_ops.apply_plan` (`L1124`) | **NO** (Full governed chain) |
| 4 | **Direct REPL `replace`** (`main.py:1236-1253`, `from_router=False`) | User direct command -> `_run_planned_change(validate_llm_plan=False)` | 4 points + `apply_plan` | `file_ops.prepare_replace` + `apply_plan` | **SKIPPED (`AUDIT-04b`)** | `confirm_with_user` (`input()`), **NO RAM `ApprovalGate` ticket** | `file_ops.apply_plan` (`L1124`) | **YES — `AUDIT-04b` (`MEDIUM`, D2 pending).** Multi-step `replace` can poison an existing file. Untouched per D2. |
| 5 | **Markdown draft `--save`** (`research report --save`, `idea draft --save`, `project draft --save`) | `main.py:_save_markdown_draft_secure` (`L276-294`, router blocked) | 4 points + `apply_plan` | Explicit `permissions.assert_path_allowed(write=True)` + `file_ops` | **YES** (`validate_llm_plan=True`) | **YES** (`input()` + RAM `ApprovalGate`) | `file_ops.apply_plan` (`L1124`) | **NO** (Full governed chain) |
| 6 | **LangGraph `agent` / `debug` / `resume`** (`graph/nodes.py`, `graph/workflow.py`) | `AgentWorkflow` (`validate_write -> human_approval -> apply_write`) | `validate_write`, `human_approval`, `_reverify_and_prompt_approval`, `apply_write`, `apply_plan` | `_resolve_validation_workspace` + `file_ops` | **YES** (`_validate_pending_write_central`, mandatory re-val on restart `workflow.py:334`) | **YES** (`interrupt` + `confirm_with_user` + RAM `ApprovalGate`) | `file_ops.apply_plan` (`nodes.py:1952`) | **NO** (Full governed chain) |
| 7 | **Engineering tasks (`task` / `resume`)** (`engineering_runner.py`) | `EngineeringTaskRunner._prompt_and_apply` (`L964-1164`) | Pre-prompt, post-confirm (`L1063`), per-plan (`L1087`), `apply_plan` (`L1145`) | `file_ops` + workspace root | **YES** (`_run_tester` + RAM `ValidationGate`, mandatory re-val on restart `L918`) | **YES** (`confirm_with_user` + RAM `ApprovalGate` per plan) | `file_ops.apply_plan` (`L1145`) | **NO** (Full governed chain) |
| 8 | **Project Pipeline API** (`project_pipeline.py:169-262`) | Library API (`SecureProjectDeliveryPipeline`, not yet wired to REPL) | Entry (`L179`) + `apply_plan` (`L230`) + `undo_last` (`L237`) | `file_ops` | **YES** (`has_validated_plan` + `consume_validated_plan`) | **YES** (Reviewer + `has_grant` + `consume_for_plan`) | `file_ops.apply_plan` + auto-`undo_last` on post-test fail | **NO** (Full governed chain; library-only today) |
| 9 | **Batch (`apply_plans_batch`)** (`file_ops.py:714-763`) | Low-level library API (not wired to REPL) | Entry (`L721`), in-lock (`L723`), per-step (`L738`) + `apply_plan` | Pre-validates all targets (`L729-733`) | Caller responsibility (low-level API) | Caller responsibility (low-level API) | `file_ops.apply_plan` (`L740`) | Low-level primitive; future REPL command (Phase 25) must place ValidationGate + ApprovalGate in front + fix `VULN-P21-02` (D5). |
| 10 | **Direct REPL `undo`** (`main.py:1255-1281`) | User-only (`from_router=True` blocked) | `L1267` + `undo_last` (`L527,529,573,577`) | Allowlist + backup root + reparse + backup SHA-256 | N/A (restores verified pre-image backup) | User-invoked command (no extra `input()` prompt) | `file_ops.undo_last` (`L1268`) | Documented intentional design (reverts prior approved write; router blocked). |
| 11 | **Quarantine / Restore** (`file_ops.py:603-712`) | Low-level library API (not wired to REPL) | Entry, in-lock, pre-move/pre-open (`L611,613,623,657,659,690`) | `_validate_write_target` + quarantine root + reparse + SHA-256 | N/A (reversible move/restore) | Caller responsibility (low-level API) | `shutil.move` / `O_CREAT\|O_EXCL` | Low-level primitive; Phase 25 REPL exposure must add explicit user `confirm_with_user` + `ApprovalGate`. |
| 12 | **Research ingestion (`research add --from-file`)** (`main.py:340-441`) | User-only (`from_router=True` blocked) | `assert_tool_allowed("research.add", is_mutating=True)` (`L347`) | `assert_path_allowed(write=False)` + `is_protected_path` + protected basenames + `.sqlite/.db` blocklist | `DATA_ONLY_NEVER_EXECUTE` + `assert_no_forbidden_secrets` + `build_isolated_research_context` flags | User-only internal state write (`state/local_research_state.json`) | Internal JSON state write (`L246`, not workspace file) | **SAFE** (`AUDIT-03` verified; never writes user workspace files or triggers tools). |
| 13 | **Other internal state writes** (`gmem`, `allow`, `project scan`) | User-only (`from_router=True` blocked on `gmem` mutations & `allow`) | All check `emergency_stop.assert_tool_allowed(..., is_mutating=True)` | `config.json` / `state/*.sqlite` | `GovernedMemoryStore` enforces `DataProvenance` ISO-8601 + `assert_no_forbidden_secrets` | User-only R1/R2 commands | SQLite / `config.json` | Safe; `allow` is R2 user-only (`from_router=False` enforced at `L1175`). |

---

## 13. Adversarial Security Test Quality & Conceptual Mutation Coverage Matrix (Section 9)

### 13.1 Suite-Wide Static Quality Metrics (`31` Existing + `1` New = `32` Test Files)

- **Existing suite (`31` files):** `310` `def test_*`, `1,704` `assert`, `358` `pytest.raises`, `21` `time.sleep` (exclusively inside live process-exit polling / child sleep scripts in `test_phase17_1_*` & `test_production_gate_real_isolation_templates.py`; **0** `time.sleep` in Phase 18/19/20/21 concurrency tests!), `0` `xfail`, `40` `test_win_real_*` functions.
- **New Phase 21 file (`tests/test_phase21_forensic_concurrency_and_audit.py`):** `11` `def test_*`, `57` `assert`, `19` `pytest.raises`, **`0` `time.sleep`**, **`0` `skip`**, **`0` `xfail`**.
- **Isolation & Cleanup:** All filesystem/SQLite tests use `tmp_path`; zero writes to repository workspace files or real `config.json` / `state/`.
- **Mock vs Real Windows vs Skipped Real-CPython Honesty:**
  - Pure unit/mock/offline-contract & local-FS security tests: **~355 passed**.
  - Real Windows 11 OS tests (synthetic processes: Job Object, HANDLE_LIST, AppContainer Low IL, ACL, LockFileEx): **26 passed** (including 10 in `test_phase17_1_job_object.py`).
  - Real CPython 3.13.15 + 6 pinned wheels isolation tests: **0 passed / 11 `SKIPPED`** (honestly skipped due to `PRODUCTION_RUNTIME_SPEC` unpinned `None`).

### 13.2 Conceptual Mutation-Oriented Coverage Matrix

*(No production code was mutated; each row reasons over removing the named invariant conceptually and maps exact failing tests + gaps.)*

| Security Invariant | Source Implementation | Test Coverage (Would Fail If Removed) | Evidence (Executed in P21) | Gap |
|---|---|---|---|---|
| **Kill-switch blocks direct `FileOperations` mutations** | `file_ops.py:170-198` (`_assert_mutation_allowed`) | `test_p18_a01_a05_*`, `test_p21_s01_*` | PASSED | None |
| **Pre-write Emergency Stop inside `_mutation_lock` (`apply_plan`, `undo_last`, `quarantine_delete`)** | `file_ops.py:382, 397, 468, 573, 577, 623, 690` | `test_p19_tur_c_scenario_1_*`, `test_p19_tur_c_scenario_5_*`, `test_p21_s02..s04_*`, `test_p21_s08_*`, `test_p21_s09_*` | PASSED | Missing dedicated 2-thread pre-open stop test specifically for `restore_quarantined_file:690` (`L690` is verified by code inspection + entry test `test_p18_a01_a05_*`) |
| **Fail-closed on `None`/corrupt/raising EmergencyStopController** | `file_ops.py:163-166, 186-198` | `test_p18_a06_a08_*`, `test_p19_second_fresh_controller_*` | PASSED | Ungoverned production `FileOperations(pm)` default still creates private controller (D4-C) |
| **Read-only blocks mutations, allows reads, survives kill-switch reset** | `emergency_stop.py:129-184` | `test_p18_b11_b16_*`, `test_phase_b_emergency_stop.py` | PASSED | None |
| **Single-use `ValidationProof` consumption (no replay)** | `approval_gate.py:212-220` | `test_matrix_17_*`, `test_p18_cd17_29_*` | PASSED | No monotonic TTL expiry yet (D3); no dedicated 2-thread `ValidationGate.consume_validated_plan` barrier race test yet (covered in D3 test plan) |
| **ApprovalGate never replaces ValidationGate** | `approval_gate.py`, `graph/nodes.py:1891`, `engineering_runner.py:1003`, `project_pipeline.py:194`, `autonomy_policy.py:175` | `test_matrix_19_*`, `test_p18_cd17_29_*`, `test_p20_autonomy_policy_*` | PASSED | Direct REPL `from_router=False` bypasses `ValidationGate` (`AUDIT-04b`, D2) |
| **RAM-only proof non-serialization & secret redaction** | `approval_gate.py:42-46, 129-133, 153-157`, `task_log.py:24-48`, `data_governance.py:65-91` | `test_p18_g43_g48_*`, `test_p21_ram_only_*`, `test_task_log.py` | PASSED | **`VULN-P21-01`**: `repr(proof)`/`str(proof)`/`asdict(proof)` expose `proof_token`; bare token not redacted |
| **Plan fingerprint + TOCTOU hash + `O_EXCL` + `msvcrt.locking`** | `file_ops.py:79-104, 393-465` | `test_matrix_18_*`, `test_p18_e31_*`, `test_p18_e32_e34_*`, `test_p21_s07_*` | PASSED | `undo_last:574` uses `write_bytes` without `fsync`; `restore_quarantined_file:692` doesn't wrap `FileExistsError` -> `TOCTOUError` |
| **Workspace boundary, protected paths, NTFS junction, ADS, traversal** | `permissions.py:52-125, 235-258`, `file_ops.py:200-275` | `test_p18_f35_f42_*`, `test_permissions.py`, `test_phase_b_security_contracts.py` | PASSED | None |
| **Job Object `CREATE_SUSPENDED -> Assign -> Resume` + `HANDLE_LIST` + cleanup** | `windows_job.py:846-1165` | `test_phase17_1_job_object.py` (10 real Win11 + 11 mock), `test_matrix_09..12_*` | PASSED | `_close_handle_safe` silent ignore (D4-A); `DIE_ON_UNHANDLED_EXCEPTION` not set (D4-B); `CreateProcessW` `get_last_error()` ordering (`VULN-P21-04`) |
| **No host Python fallback & tamper fail-closed** | `production_gate.py:175-468`, `runtime_staging.py` | `test_production_gate.py`, `test_production_gate_security_matrix.py` (17 tests) | PASSED | Real CPython 3.13.15 isolation (`PG-06..PG-14`) **11 `SKIPPED`** (D1 blocker) |
| **Prompt injection `DATA_ONLY` & ISO-8601 provenance** | `data_governance.py`, `research_models.py`, `life_ops_schemas.py` | `test_repl_local_interface.py`, `test_phase_cd_local_infra.py`, `test_phase_e_readonly_foundation.py` | PASSED | Live web research not implemented (D7) |

---

## 14. Production Gate Status (Section 10)

Executed `M:\LocalAI\.venv\Scripts\python.exe -m production_gate` without modifying any artifact or manifest:

| Metric | Observed Result |
|---|---|
| **Exit Code** | `2` |
| **Overall Status** | `PRODUCTION NOT READY` (`is_production_ready: false`) |
| **Passed / Blocked** | **`0 / 15` VERIFIED (`15 / 15` BLOCKED)** |
| **Artifacts Directory** | `C:\Users\ekncj\AppData\Local\LocalAI\runtime_artifacts` (`artifacts_dir_exists: false`) |
| **Missing Artifact Files (`7/7`)** | `python-3.13.15-embed-amd64.zip`, `pytest-9.2.0-py3-none-any.whl`, `pygments-2.21.0-py3-none-any.whl`, `pluggy-1.7.0-py3-none-any.whl`, `packaging-26.4-py3-none-any.whl`, `iniconfig-2.3.1-py3-none-any.whl`, `colorama-0.4.6-py2.py3-none-any.whl` |
| **Unpinned Hashes (`8/8`)** | All 7 artifacts (`UNPINNED_NONE`) + `manifest_pinned: false` (`pinned_manifest_sha256 = None`) |
| **Static No-Host-Fallback Audit** | `static_no_host_fallback_ok: true`, `static_violations: []` |
| **Live CPython Test Status** | `11 SKIPPED` (0 passed, 0 faked) |
| **Blocker Breakdown** | `EXTERNAL_ARTIFACTS`: PG-01, PG-03, PG-04, PG-05 (`4`); `USER_AUTHORITY`: PG-02, PG-15 (`2`); `REAL_ISOLATION_EVIDENCE`: PG-06..PG-14 (`9`) |
| **Comparison vs Phase 20** | Identical (`0/15 BLOCKED — PRODUCTION NOT READY`, `PG_EXIT=2`) |

---

## 15. Test Execution Results (Section 13)

### 15.1 Focused Security Suite

- **Command:** `M:\LocalAI\.venv\Scripts\python.exe -m pytest -p no:cacheprovider tests/test_phase21_forensic_concurrency_and_audit.py tests/test_phase20_forensic_verification.py tests/test_phase19_adversarial_audit.py tests/test_phase18_mutation_security.py tests/test_phase_b_emergency_stop.py tests/test_phase_b_security_contracts.py tests/test_production_gate.py tests/test_production_gate_security_matrix.py tests/test_phase17_1_job_object.py tests/test_repl_local_interface.py -rs -v`
- **Start / End (UTC):** `2026-12-03T10:06:31Z` -> `2026-12-03T10:06:40Z`
- **Duration:** `8.22s` wall (`6.92s` pytest)
- **Exit Code:** `0`
- **Counts:** **`123 passed, 1 skipped, 0 failed, 0 deselected, 0 errors`**
- **Skip Reason (`1`):** `tests/test_phase17_1_job_object.py:390` (`test_win_real_code_validator_profiles_isolated_and_pytest`) — unpinned CPython 3.13.15 runtime artifacts.
- **Breakdown:** Includes `11/11` new Phase 21 deterministic tests + `10/10` live Windows 11 synthetic Job Object tests + `11/11` mock Windows Job Object tests + `9/9` Phase 20 + `18/18` Phase 19 + `11/11` Phase 18 + `21/21` Production Gate offline tests.

### 15.2 Full Offline Regression Suite

- **Command:** `M:\LocalAI\.venv\Scripts\python.exe -m pytest -p no:cacheprovider -m "not live" -rs -q`
- **Start / End (UTC):** `2026-12-03T10:06:56Z` -> `2026-12-03T10:08:11Z`
- **Duration:** `75.72s` wall (`74.37s` pytest)
- **Exit Code:** `0`
- **Counts:** **`381 passed, 11 skipped, 6 deselected, 0 failed, 0 errors`**
- **Delta vs Phase 20 (`370 passed, 11 skipped, 6 deselected`):** **`+11 passed`** (`tests/test_phase21_forensic_concurrency_and_audit.py`), `0` new skips, `0` failures.
- **Honest Breakdown of All 11 Skips:**
  1. `tests/test_phase17_1_job_object.py:390` (1 skip — unpinned CPython 3.13.15)
  2. `tests/test_phase17_1_runtime_integration.py:1237` (1 skip — unpinned CPython 3.13.15)
  3. `tests/test_phase17_1_runtime_staging.py:1002` (1 skip — `PRODUCTION_RUNTIME_SPEC` placeholder `None`)
  4. `tests/test_phase7_live_and_validation.py:245` (1 skip — unpinned CPython 3.13.15)
  5. `tests/test_phase8_platform_and_sandbox.py:95, 155` (2 skips — unpinned CPython 3.13.15)
  6. `tests/test_production_gate_real_isolation_templates.py:34` (5 skips — `PG-06..PG-14`, `unpinned=7/7, manifest_pinned=False`)
- **Mock vs Real Windows Distinction:** `26` synthetic Windows 11 OS tests passed (Job Object, HANDLE_LIST, AppContainer Low IL, ACL, LockFileEx with synthetic host/PowerShell processes); **`0`** real CPython 3.13.15 AppContainer isolation tests have run (`11 skipped`).

---

## 16. Git Integrity Results (Section 15)

| Check | TUR A Baseline | Phase 21 Final State | Match / Status |
|---|---|---|---|
| **Branch** | `phase17.1-job-object` | `phase17.1-job-object` | **EXACT MATCH** |
| **HEAD** | `7a0f10b4e09c77a277c489ec2e99f5074fcc8194` | `7a0f10b4e09c77a277c489ec2e99f5074fcc8194` | **EXACT MATCH** |
| **Staged files (`git diff --cached --stat`)** | `0` | `0` | **EXACT MATCH (`0` staged)** |
| **Tracked modified files (` M`)** | `23` (`+6456 / -782`) | `23` (`+6456 / -782`) | **ZERO tracked files modified by Phase 21!** |
| **`git diff --check`** | Exit `0` | Exit `0` | **CLEAN** |
| **Pre-existing untracked entries** | `61` | `61` (all preserved, 0 deleted, 0 overwritten) | **100% PRESERVED** |
| **New files created by Phase 21 (`4`)** | — | `PHASE21_INITIAL_REPOSITORY_BASELINE.md`, `PHASE21_VALIDATION_PROOF_WINDOWS_JOB_AND_GOVERNANCE_AUDIT.md`, `PHASE21_USER_DECISIONS_AND_PHASE22_IMPLEMENTATION_BLUEPRINT.md`, `tests/test_phase21_forensic_concurrency_and_audit.py` | Expected untracked additions only (`65` untracked total) |
| **Production files changed by Phase 21** | — | **NONE (`0` files)** | All locked files untouched |

*(Final Git commands executed immediately after writing Reports 2 and 3 to verify exact parity.)*

---

## 17. Newly Discovered Vulnerabilities & Forensic Findings

| ID | Severity | Location | Finding & Reproducible Evidence | Status / Target Decision |
|---|---|---|---|---|
| **`VULN-P21-01`** | **MEDIUM** | `approval_gate.py:118-134` (`ValidationProof`), `task_log.py:30-33`, `data_governance.py:48` | `ValidationProof` has no custom `__repr__` / `__str__` or `field(repr=False)`. Verified live: `proof.proof_token in repr(proof) == True`, `proof.proof_token in str(proof) == True`, and `json.dumps(dataclasses.asdict(proof))` / `json.dumps(vars(proof))` succeed with raw `proof_token`. Bare `proof_token` without `"proof_token="` bypasses `redact_secrets()` and `assert_no_forbidden_secrets()`. Mitigated today only because no current production caller logs/formats `ValidationProof`. | Unfixed (locked in `approval_gate.py`); **mandatory amendment added to D3** |
| **`VULN-P21-02`** | **LOW-MEDIUM** | `file_ops.py:737-763` (`apply_plans_batch`) | Timing-dependent exception mismatch: Emergency Stop at `L738` raises `EmergencyStopError` (dropping `applied_targets`), whereas Emergency Stop inside `L740` (`apply_plan`) is caught by `L743: except Exception:`, executes futile `undo_last` calls while stopped, and raises `BatchApplyError` (`RuntimeError`, NOT `EmergencyStopError` / `AccessDeniedError`). Callers catching `except EmergencyStopError:` miss this path. | Unfixed (locked under D5); **full fix designed in D5 (`BatchEmergencyStopError`)** |
| **`VULN-P21-03`** | **LOW** | `approval_gate.py:33, 65, 144, 196` | `ApprovalGate._process_secret` and `ValidationGate._process_secret` are generated in `__init__` (`secrets.token_bytes(32)`) and never used anywhere; `ticket_id` and `proof_token` are unverified random strings not HMAC-bound to `_process_secret`. | Architectural ambiguity; optional hardening note in D3 |
| **`VULN-P21-04`** | **LOW** | `windows_job.py:964-990`, `L1157-1164` | (a) `CreateProcessW` reads `ctypes.get_last_error()` at `L989` *after* five `_close_handle_safe` calls (`L977-986`) — safe when `CloseHandle` succeeds (`winerr=2` verified live), but clobbered if any `CloseHandle` fails or logs under D4-A; (b) `L1163-1164` closes `h_out_read`/`h_err_read` after `2.0s` reader join timeout even if a hung child keeps the daemon thread inside synchronous `ReadFile`. | Unfixed (locked under D4-A); **(a) incorporated into D4-A spec** |
| **`VULN-P21-05`** | **LOW** | `file_ops.py:365, 574, 598, 692, 701` | `restore_quarantined_file` (`L692`) does not wrap `FileExistsError` into `TOCTOUError` and `L701` lacks `CLEANUP_FAILED` reporting; `undo_last` (`L574`) uses `write_bytes` without `os.fsync`; `undo_stack.json` (`L365`) and `quarantine_index.json` (`L598`) use non-atomic `write_text`. | Deferred to Phase 25 hardening |
| **`DOC-P21-01`** | **INFO** | Phase 19/20 reports | Line-offset drift (`main.py:151->179`, `1095->1124`, `1239->1268`) and `FileOperations(` test call count (`49 omitted` vs `53 total` across `15` test files). | Corrected in this report |

---

## 18. Residual Risks

1. **CRITICAL — Production Gate `0/15 BLOCKED` (D1):** 7/7 CPython 3.13.15 + wheel offline artifacts missing, 8/8 hashes `None`, 11 real-CPython isolation tests `SKIPPED`. System is **NOT production ready** for untrusted code execution.
2. **MEDIUM — `AUDIT-04b` Direct REPL Write Governance (D2):** `from_router=False` skips `ValidationGate` and RAM `ApprovalGate`, allowing direct REPL writes to `.pth`/`sitecustomize.py`/`conftest.py`/`pytest.ini`.
3. **MEDIUM — `VULN-P21-01` `ValidationProof` Representation Exposure (D3):** Raw `proof_token` visible in `repr(proof)`/`str(proof)`/`asdict(proof)` and bare token unredacted if accidentally formatted in debuggers/tracebacks.
4. **LOW-MEDIUM — Unbounded `ValidationProof` Lifetime (D3):** Abandoned validated plans stay in RAM until restart/revoke.
5. **LOW-MEDIUM — Mid-Batch Emergency Stop Exception Mismatch & Partial State UX (D5):** `VULN-P21-02` + missing `applied_targets` on `L738` stop.
6. **LOW — `FileOperations` Default Private Controller (D4-C) & `windows_job.py` Observability/WER (D4-A, D4-B):** Future production callers could forget `emergency_stop=`; `CloseHandle` failures are silent; crashing native children may trigger WER dialogs without `0x00000400`.
7. **LOW — OS Syscall Boundary (Model D):** Single already-started OS `write`/`move` syscall cannot be preempted mid-call by user-space Emergency Stop.

---

## 19. Phase 21 Maturity Review (Section 12), Self-Audit (Section 17) & Independent Acceptance Recommendation (Section 18)

### 19.1 14-Area Architecture & Maturity Assessment (Section 12)

| # | Area | Status Distinction (`Implemented / Tested / Verified / Prod-Ready`) | Score (0–5) | Evidence & Missing Capabilities |
|---|---|---|---|---|
| 1 | Core agent architecture | Implemented, Tested, Verified; Not Prod-Ready | **3/5** | `main.py` (1864L), `graph/workflow.py` (699L), `graph/nodes.py` (2142L), `engineering_runner.py` (1280L); lacks async job control & live LLM telemetry |
| 2 | Security and governance | Implemented, Tested, Verified; Pending D2/D3/D4/PG-15 | **4/5** | `approval_gate.py`, `emergency_stop.py`, `data_governance.py`, `task_log.py`, `production_gate.py`, `autonomy_policy.py`; P21 uncovered `VULN-P21-01` (`MEDIUM`) & `VULN-P21-02` (`LOW-MEDIUM`) |
| 3 | File and workspace operations | Implemented, Tested, Verified | **4/5** | `file_ops.py` (763L), `permissions.py` (354L); 12/12 concurrency scenarios verified; lacks REPL exposure for quarantine/batch & D5 |
| 4 | Isolated code execution | Implemented, Mock/Synthetic-OS Tested; **BLOCKED (`0/15`)** | **2/5** | `windows_job.py` (1923L), `windows_appcontainer.py` (2010L), `runtime_staging.py` (1686L), `code_validator.py` (1421L); 26 synthetic OS tests pass, **0** real CPython 3.13.15 tests pass (`11 skipped`) |
| 5 | Research capability | Local schema/REPL only; No live web | **2/5** | `research_models.py` (430L) + `main.py` `research add/list/report` (`DATA_ONLY`); no live allowlisted fetcher or contradiction engine |
| 6 | Idea-to-project pipeline | Templates in REPL; Delivery pipeline library-only | **2/5** | `project_artifacts.py` (407L), `project_pipeline.py` (282L); `SecureProjectDeliveryPipeline` not wired to REPL, blocked by PG for live tests |
| 7 | Governed memory | Implemented, Tested, Verified in REPL; Not wired to agent context | **3/5** | `life_ops_schemas.py` (`GovernedMemoryStore` SQLite, ISO-8601, secret guard, `gmem` REPL); lacks governed context retrieval |
| 8 | PC Health | Implemented, Tested, Verified in REPL (`R0`) | **3/5** | `pc_health_readonly.py` (340L), `health` REPL; honest `"veri yok"`, `action_executed=False`; lacks historical trend logging |
| 9 | Daily routines | Data schemas only (`auto_execute=False`) | **1/5** | `SummaryReport`, `RoutineSpec` in `life_ops_schemas.py`; no REPL command, scheduler, or executor |
| 10 | External integrations | Contracts & in-memory mocks only | **1/5** | `integration_contracts.py` (459L); zero OAuth, vault, or real Gmail/Calendar/GitHub connectors |
| 11 | User experience | Functional Turkish CLI/REPL; Limited operational UX | **2/5** | `_split_command` hardened, diff/confirm works; lacks batch/quarantine/reconcile commands, progress indicators, GUI |
| 12 | Observability and auditability | Implemented (`TaskLogger`, `StructuredLogger`, `AgentMetricsStore`) | **3/5** | Redacted `tasks.jsonl`, `events.jsonl`, `metrics.sqlite`; `CloseHandle` warning log pending (D4-A), `ValidationProof.__repr__` pending (D3) |
| 13 | Recovery and reversibility | Strong single-file undo/quarantine; Batch mid-stop UX gap | **3.5/5** | `.bak` SHA-256 undo, reversible quarantine, `reconcile_quarantined_executions()`; lacks D5 `BatchEmergencyStopError` & REPL `reconcile`/`quarantine` |
| 14 | Human approval boundaries | Dual-gate enforced on router/graph/runner; `AUDIT-04b` open | **4/5** | `confirm_with_user` non-bypassable (`--yes/-y/--force` blocked), RAM `ApprovalGate` separate from `ValidationGate`; D2 `AUDIT-04b` unresolved |

### 19.2 Three Separate Maturity Scores (Honest, Evidence-Based)

1. **A. Local Engineering Maturity:** **`53.5%`** *(uncertainty range: **`49%–55%`**; compared to Phase 20's `54.0%` (`50%–56%`): essentially unchanged / conservatively adjusted `-0.5%` to reflect newly discovered `VULN-P21-01` and `VULN-P21-02`, balanced by stronger deterministic concurrency proof across all 12 Section 6.1 scenarios and live Windows 11 ABI verification).*
2. **B. Daily User-Facing Functionality:** **`38%`** *(uncertainty range: **`35%–42%`**; unchanged from Phase 20 — zero new user features were added in this forensic phase; local notes/research/idea/project drafts/gmem/health/safe file ops work offline, while live research, routines, external connectors, quarantine/batch REPL UX, and isolated CPython execution remain absent).*
3. **C. Production-Ready Secure Autonomy:** **`0%` (`PRODUCTION NOT READY`)** *(unchanged from Phase 20 — hard-gated by `PG-01..PG-15 = 0/15 BLOCKED`, `7/7` missing CPython 3.13.15 artifacts, `11 skipped` live isolation tests, and `autonomy_policy.py` not yet wired into live orchestration).*

### 19.3 Final Self-Audit (Section 17 — 20/20 Answered Honestly)

| # | Question | Answer | Evidence |
|---|---|---|---|
| 1 | Did you preserve all initial modified files? | **YES** | Identical 23 tracked modified files (`+6456 / -782`, 0 edits) |
| 2 | Did you preserve all initial untracked files? | **YES** | All 61 pre-existing untracked entries preserved intact |
| 3 | Did you avoid staging? | **YES** | `git diff --cached --stat` is empty (`0` staged) |
| 4 | Did you avoid committing? | **YES** | HEAD unchanged (`7a0f10b4e09c77a277c489ec2e99f5074fcc8194`) |
| 5 | Did you avoid branch changes? | **YES** | Branch unchanged (`phase17.1-job-object`) |
| 6 | Did you avoid shutdown and power operations? | **YES** | Zero shutdown, sleep, hibernation, or `powercfg` calls |
| 7 | Did you avoid external network access? | **YES** | Strictly offline execution; zero external network requests |
| 8 | Did you avoid downloading runtime artifacts? | **YES** | Zero downloads; `runtime_artifacts` still absent |
| 9 | Did you preserve ValidationGate and ApprovalGate separation? | **YES** | `approval_gate.py` untouched; separation verified by `test_p18_cd17_29_*`, `test_matrix_19_*` |
| 10 | Did you avoid implementing AUDIT-04b? | **YES** | `main.py` untouched; `from_router=False` preserved |
| 11 | Did you avoid implementing D3 without approval? | **YES** | `approval_gate.py` untouched; Option D audited & amended in blueprint only |
| 12 | Did you avoid implementing D4 without approval? | **YES** | `windows_job.py`, `file_ops.py`, `production_gate.py` untouched |
| 13 | Did you avoid implementing D5? | **YES** | `file_ops.py:apply_plans_batch` untouched |
| 14 | Did you avoid changing Production Gate requirements? | **YES** | `production_gate.py` untouched; `0/15 BLOCKED`, `PG_EXIT=2` |
| 15 | Did you preserve RAM-only security evidence? | **YES** | `test_p21_ram_only_*` & `test_p18_g43_g48_*` PASSED; `VULN-P21-01` documented for D3 |
| 16 | Did you run the full offline regression to completion? | **YES** | Completed (`75.72s` wall, `381 passed, 11 skipped, 6 deselected`) |
| 17 | Did you record the actual exit code? | **YES** | Focused exit `0`; Full offline exit `0`; Production Gate exit `2` |
| 18 | Did you report skipped tests honestly? | **YES** | All 11 skips enumerated with exact file/line/reason; never counted as PASS |
| 19 | Did you distinguish mock Windows tests from real Windows tests? | **YES** | Separated mock unit tests vs 26 synthetic real-Win11 OS tests vs 11 skipped real-CPython tests |
| 20 | Did you create all three reports without overwriting existing files? | **YES** | All 3 Phase 21 reports created with `Overwrite=false` after confirming `Test-Path == False` |

### 19.4 Independent Acceptance Recommendation (Section 18)

**VERDICT: `GO`**

- **Justification:** Complete forensic scope (Sections 1–17) achieved; all 11 Phase 20 claims independently re-validated; all 12 deterministic Emergency Stop concurrency scenarios verified with `Event`/`Barrier` (`0` sleeps); live Windows 11 ABI validation of `0x00000400` completed; full offline regression passed (`381 passed, 11 skipped, 6 deselected, 0 failed`); zero newly discovered critical/high vulnerabilities (findings `VULN-P21-01` Medium and `VULN-P21-02..05` Low-Medium/Low are documented with concrete specifications in Report 3); Git integrity 100% preserved; zero unauthorized implementations.
- **Explicit Boundary:** `GO` certifies **Phase 21 forensic investigation and decision-preparation readiness ONLY**. The system remains **`PRODUCTION NOT READY` (`0/15 BLOCKED`)**.
