# PHASE 22A — MONOTONIC TTL SECURITY REPORT

- **Date:** `2026-12-03`
- **Target Module:** `approval_gate.py` (`ValidationGate`, `ValidationProof`, `_validate_ttl_seconds_to_ns`, `_read_clock_ns_strict`)
- **Single-Source Default Constant:** `DEFAULT_VALIDATION_PROOF_TTL_SECONDS: float = 600.0` (`approval_gate.py:33`)
- **Maximum Hard Cap:** `MAX_VALIDATION_PROOF_TTL_SECONDS: float = 86_400.0` (`approval_gate.py:34`, prevents float-to-nanosecond overflow)

---

## 1. Monotonic Time Architecture (Sections 3.1 – 3.2)

- **Default Clock Source:** `time.monotonic_ns` (integer nanosecond arithmetic — zero floating-point drift, completely immune to NTP/user wall-clock rollbacks and forward wall-clock jumps).
- **Deterministic Test Injection:** `ValidationGate.__init__(self, *, proof_ttl_seconds: float = DEFAULT_VALIDATION_PROOF_TTL_SECONDS, clock_ns: Callable[[], int] | None = None, clock: Callable[[], float] | None = None)` accepts either an integer nanosecond clock (`clock_ns`) or a float-seconds clock (`clock`, converted strictly to integer nanoseconds); supplying both raises `ValueError`.
- **Single Source of Truth:** Default `600.0` seconds is defined solely in `DEFAULT_VALIDATION_PROOF_TTL_SECONDS` (`approval_gate.py:33`) — zero magic numbers and no externally controllable env-var/config override.
- **No Wall-Clock `expires_at` Field:** `ValidationProof` stores `created_monotonic_ns: int` (RAM-only monotonic tick); `"expires_at"` remains absent from `ValidationProof.__dataclass_fields__` (preserving `test_matrix_17_*` invariant).

---

## 2. Strict Invalid TTL Rejection (Section 3.3)

`_validate_ttl_seconds_to_ns(ttl_seconds)` (`approval_gate.py:102-119`) fails closed with `ValueError` for every invalid input:

| Input Class | Tested Examples (`test_p22a_09_*`) | Outcome |
|---|---|---|
| `None` | `None` | `ValueError` |
| Non-finite floats | `float("nan")`, `float("inf")`, `float("-inf")` | `ValueError` |
| Zero / Negative | `0`, `0.0`, `-1`, `-0.001` | `ValueError` |
| Python `bool` (`int` subclass!) | `True`, `False` | `ValueError` (explicit `isinstance(..., bool)` guard BEFORE `(int, float)`) |
| Wrong types | `"600"`, `"10.5"`, `object()`, `[]` | `ValueError` |
| Overflow / Excessive ceiling | `10**400` (`OverflowError` caught), `1e300` (`> 86_400.0s`) | `ValueError` |
| Sub-nanosecond rounding to `0` ns | `1e-12` (`round(1e-12 * 1e9) == 0`) | `ValueError` |

---

## 3. All 8 TTL Boundary & Anomaly States (Sections 3.4 – 3.5)

Enforced atomically inside `ValidationGate._lookup_or_consume` under `self._lock` (`approval_gate.py:456-515`) using the half-open valid interval **`[created_ns, created_ns + ttl_ns)`**:

| # | State / Scenario | Condition | Implemented Behavior (Fail-Closed) | `last_rejection_reason` | Test Proof |
|---|---|---|---|---|---|
| 1 | Proof just created | `now_ns == created_ns` (`elapsed_ns == 0`) | **VALID** | `None` | `test_p22a_11_ttl_boundary_all_lifecycle_states` |
| 2 | Proof within TTL | `0 <= elapsed_ns < ttl_ns` (e.g. `ttl_ns - 1`) | **VALID** | `None` | `test_p22a_07_08_*`, `test_p22a_11_*` |
| 3 | Proof at exact TTL boundary | `elapsed_ns == ttl_ns` (`now_ns == expires_ns`) | **EXPIRED -> evicted**, returns `False`/`None` | `"expired"` | `test_p22a_11_ttl_boundary_all_lifecycle_states` |
| 4 | Proof past TTL (or big sleep jump) | `elapsed_ns > ttl_ns` | **EXPIRED -> evicted**, cannot be revived even if clock moves back | `"expired"` | `test_p22a_07_08_*`, `test_p22a_11_*` |
| 5 | Proof appears created in future | `now_ns < created_ns` | **INVALID -> evicted**, returns `False`/`None`, raw token excluded | `"clock_rollback"` | `test_p22a_10_*` |
| 6 | Monotonic clock went backward | `now_ns < self._last_observed_ns` (even if `now_ns >= created_ns`) | **INVALID -> evicted**, `_last_observed_ns` NOT lowered, returns `False`/`None` (and `record_validated_plan` raises `ValueError`) | `"clock_rollback"` | `test_p22a_10_*` |
| 7 | Clock returns invalid value or raises | `None`, `bool`, `str`, `-5`, `NaN`, `Inf`, or `RuntimeError` | **INVALID -> evicted**, returns `False`/`None` (`record_validated_plan` raises `ValueError`) | `"clock_error"` | `test_p22a_10_*` |
| 8 | Runtime TTL modification / tamper | `gate.proof_ttl_seconds = ...` or internal `gate._proof_ttl_ns` mutated | Property raises `AttributeError`; internal tamper caught by both recorded `expires_ns` bound AND `_validate_runtime_ttl_ns()` check -> fail-closed evict | `"expired"` / `"tampered"` | `test_p22a_07_08_*`, `test_p22a_10_*` |

---

## 4. Replay Protection, Context Binding & `_process_secret` HMAC (Section 3.6)

- **Single-use consumption:** `consume_validated_plan` pops `(thread_id, fingerprint)` atomically under `self._lock`; second consumption always returns `None` (`test_p22a_13_14_*`, `test_matrix_17_*`).
- **Context binding verified:**
  - **Task (`thread_id`):** Proof recorded for `"t-ctx"` fails lookup on `"t-other-task"`.
  - **Operation (`write` vs `replace`):** `compute_plan_fingerprint` hashes `plan.operation` -> `write` proof rejected for `replace` plan (`test_p22a_13_14_*`).
  - **Resource (`target`) & Content (`base_sha256`, `new_content`, `diff_text`):** Normalized real target path + preimage/postimage/diff hashes are all part of the canonical fingerprint -> any mutation invalidates the proof.
  - **Cryptographic RAM binding (`VULN-P21-03` closed):** `ValidationGate` now computes `hmac.new(self._process_secret, f"{tid}:{fingerprint}:{created_ns}:{expires_ns}:{raw_token}", sha256)` on record and verifies `hmac.compare_digest` on every lookup/consume.
- **No ApprovalGate Substitution:** When a `ValidationProof` expires while `ApprovalGate` still holds a valid user grant, `SecureProjectDeliveryPipeline.apply_validated_and_approved_plan` fails closed with `PipelineSecurityError` and leaves disk untouched (`test_p22a_13_14_*`).

---

## 5. Concurrency & Lock Discipline (Section 4)

- **Locks Used:**
  1. `ValidationGate._lock` (`threading.Lock`, per-instance) — protects `_proofs`, `_last_observed_ns`, `_last_rejection_reason`.
  2. `_TOKEN_STORE_LOCK` (`threading.Lock`, module-private leaf lock) — protects `_LIVE_PROOF_TOKENS` and `_EPHEMERAL_REDACT_RING`.
- **Strict Lock Ordering & Deadlock Freedom:** `ValidationGate._lock` may acquire `_TOKEN_STORE_LOCK` as a leaf (when instantiating/reading `ValidationProof`); `_TOKEN_STORE_LOCK` **never** calls back into `ValidationGate` or `task_log` or `data_governance`. `_iter_active_ram_tokens()` releases `_TOKEN_STORE_LOCK` before returning its immutable tuple snapshot. Zero lock inversion or deadlock paths exist.
- **Exception Safety:** Every lock acquisition uses `with lock:` context managers; lock release is guaranteed on all exceptions.
- **Verified Deterministic Concurrency Scenarios (`0` `time.sleep`):**
  - 8 threads racing at `Barrier(8)` 1 ns before TTL boundary -> exactly **1 winner**, 7 `None` (`test_p22a_12_concurrent_same_proof_consume_boundary_single_winner`).
  - 8 threads concurrently producing proofs, checking `repr`/`asdict`/`redact_secrets`, verifying cross-task isolation, then racing at `Barrier(8)` at exact expiry -> **0 winners**, `validated_plans=0` (`test_p22a_12_concurrent_ttl_expiry_race_and_distinct_proofs_and_redaction`).
