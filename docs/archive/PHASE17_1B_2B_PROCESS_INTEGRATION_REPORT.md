# Phase 17.1B-2B — Windows AppContainer Process Integration Report

**Date:** 2026-12-01  
**Repository:** `M:\LocalAI\agent_system`  
**Branch:** `phase17.1-job-object`  
**Base Commit:** `af2572d` (`chore(agent-system): establish phase 17.0 verified baseline`)  
**Status:** Complete (ready for Phase 17.1B-3 Python Runtime Staging; uncommitted per workflow)

---

## 1. Scope and Architecture

Phase 17.1B-2B integrates the Win32 AppContainer profile/ACL layer (`windows_appcontainer.py`) with the existing Windows Job Object + `STARTUPINFOEXW` + `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` runner (`windows_job.py`).

The execution entrypoint `run_in_appcontainer_job(...)` launches a child process inside a zero-capability Windows AppContainer coupled with a Job Object under a single race-free creation transaction (`CREATE_SUSPENDED -> AssignProcessToJobObject -> ResumeThread`). Integration with `code_validator.py` and `engineering_runner.py` and Python runtime staging are intentionally excluded from this phase and deferred to Phase 17.1B-3.

Architecture summary:
- `windows_appcontainer.py` manages AppContainer profile lifecycle, SID validation/derivation, temp-only reparse-safe workspace ACLs, `SECURITY_CAPABILITIES` structure, Low/Untrusted IL pipe SDDL/security descriptors, and sanitized environment construction.
- `windows_job.py` provides the shared `_run_in_job_core(...)` runner, `run_in_job_object(...)` (Job + `HANDLE_LIST`), `_validate_appcontainer_cwd(...)`, and `run_in_appcontainer_job(...)` (Profile + Workspace/CWD validation + ACL + `HANDLE_LIST` + `SECURITY_CAPABILITIES` + Job Object + lifecycle cleanup).

---

## 2. AppContainer Profile Lifecycle

- Implemented in `windows_appcontainer.py` (`create_appcontainer_profile`, `derive_appcontainer_sid`, `verify_appcontainer_profile_exists`, `delete_appcontainer_profile`) serialized by `_PROFILE_LIFECYCLE_LOCK` (`threading.RLock`).
- Profile names must match `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$` and cannot contain `..`, `/`, or `\`.
- Creation uses `userenv.CreateAppContainerProfile` with zero capabilities and verifies creation by inspecting `HKCU\Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppContainer\Mappings\<SID>`.
- **Profile ownership safety:** `AppContainerProfileInfo.created_new` explicitly tracks whether the current invocation created the profile or opened a pre-existing profile (`exist_ok=True`). Both `run_in_appcontainer_job` (`profile_owned`) and `AppContainerWorkspaceSandbox` (`self.profile_owned`) only delete the profile on cleanup when `delete_profile_on_exit` is true **and** `created_new` is true (`profile_owned=True`), preventing accidental deletion of pre-existing profiles.

---

## 3. SID and ACL Behavior

- `validate_appcontainer_sid_string` restricts SIDs to `S-1-15-2-*` and explicitly rejects broad well-known group SIDs (`S-1-15-2-1` and `S-1-15-2-2`).
- `validate_temp_workspace_path` restricts ACL grants/revocations strictly to existing subdirectories strictly inside `allowed_temp_root` (default `%TEMP%`), rejecting relative paths, `..`, ADS `:`, drive roots, root itself, and any symlink/NTFS junction/reparse point along ancestor segments or in the subtree.
- `_validate_appcontainer_cwd` validates caller-supplied `cwd` values before ACL grant, ensuring `cwd` is absolute, ADS/traversal-free, resolves inside `eff_ws`, exists as a directory, and contains no symlinks/junctions/reparse points (`_assert_not_reparse_node`). When `cwd is None`, `eff_cwd` defaults to `eff_ws`.
- `grant_workspace_acl` / `revoke_workspace_acl` apply `APPCONTAINER_WORKSPACE_RWX_MASK = 0x001301FF` (RWX + Delete, excluding `WRITE_DAC` and `WRITE_OWNER`) with `OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE` using `GetNamedSecurityInfoW` -> `SetEntriesInAclW` -> `SetNamedSecurityInfoW`, preserving all pre-existing ACEs idempotently.
- `build_appcontainer_pipe_sddl` generates `D:P(A;;GA;;;<user_sid>)(A;;GA;;;<ac_sid>)S:(ML;;NW;;;S-1-16-0)` via `ConvertStringSecurityDescriptorToSecurityDescriptorW` so the AppContainer child can use its inherited stdio pipes.

---

## 4. `SECURITY_CAPABILITIES`

- Defined in `windows_appcontainer.py` (`SECURITY_CAPABILITIES`) matching Win32 x64 ABI (24 bytes: `AppContainerSid` @ 0, `Capabilities` @ 8, `CapabilityCount` @ 16, `Reserved` @ 20).
- Configured strictly as zero-capability: `CapabilityCount = 0`, `Capabilities = None`, `Reserved = 0`, with runtime invariant re-validation before `UpdateProcThreadAttribute(PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES)`.
- `CapabilityCount == 0` disables network capabilities (`internetClient` / `privateNetworkClientServer`) at the Windows kernel/AppContainer token level without requiring WFP rules.

---

## 5. `STARTUPINFOEXW` and `HANDLE_LIST`

- In AppContainer mode, `_run_in_job_core` initializes `InitializeProcThreadAttributeList(..., dwAttributeCount=2, ...)` and attaches both:
  1. `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` containing deduplicated `[h_in_read, h_out_write, h_err_write]`.
  2. `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES`.
- Instead of opening `"NUL"` (as in plain Job Object mode), AppContainer mode allocates a dedicated anonymous stdin pipe (`_create_inheritable_stdin_pipe`) protected by the AppContainer pipe security descriptor (`_p_pipe_sd`), inherits only its read end, and closes the parent stdin ends immediately after `CreateProcessW`.
- `CreateProcessW` uses `bInheritHandles=True`, `CREATE_SUSPENDED | CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT | EXTENDED_STARTUPINFO_PRESENT`, sanitized `build_appcontainer_env(eff_ws)` (omitting host secrets and redirecting `TEMP`, `TMP`, `LOCALAPPDATA`, `APPDATA`, `USERPROFILE` to the sandbox workspace), and `lpDesktop = r"Winsta0\Default"`.
- Buffers (`handle_array`, `sec_caps`, `attr_buf`) remain alive across `CreateProcessW` and are torn down via `DeleteProcThreadAttributeList` in `finally`.

---

## 6. Job Object Integration and Process Lifecycle

1. `CreateJobObjectW` + `_configure_job_object` (`ActiveProcessLimit`, `ProcessMemoryLimit`, `JobMemoryLimit`, optional `CpuRateControl` hard cap, `KILL_ON_JOB_CLOSE`).
2. `CreateProcessW` with `CREATE_SUSPENDED`.
3. Parent closes `h_out_write`, `h_err_write`, `h_in_read`, `h_in_write` immediately after `CreateProcessW` returns.
4. `AssignProcessToJobObject(h_job, h_process)` runs **before** `ResumeThread(h_thread)`; failure terminates `h_process` immediately without resuming.
5. Two daemon `_drain_pipe` threads start reading stdout/stderr continuously to EOF (bounding retained bytes at `max_output_bytes` without stalling pipes).
6. `ResumeThread(h_thread)` -> `WaitForSingleObject(h_process, timeout_ms)`.
7. Timeout triggers `TerminateJobObject(h_job, 1)` + bounded wait + termination of the entire process tree.
8. Returns `JobRunResult(..., job_enforced=True, handle_list_enforced=True, appcontainer_enforced=True)`.

---

## 7. Resource Cleanup

- `_run_in_job_core` `finally` cleans up in safe order:
  - `DeleteProcThreadAttributeList(attr_buf)`
  - `TerminateJobObject` + `CloseHandle(h_job)` (on non-normal exits)
  - Close any remaining pipe write/stdin handles
  - Bounded `join(timeout=2.0)` on `t_out`/`t_err` **before** closing `h_out_read` and `h_err_read`
  - Close `h_thread` and `h_process`
- `run_in_appcontainer_job` `finally` frees native allocations (`LocalFree` on `p_pipe_sd` and `p_ac_sid`), revokes temporary workspace ACL (`revoke_workspace_acl`), deletes auto-created `owned_workspace`, and deletes the AppContainer profile only if `delete_profile_on_exit and profile_owned`.
- Cleanup errors after a successful main execution are never silently swallowed; they raise `JobObjectError`.

---

## 8. Fail-Closed Guarantees

- Non-Windows hosts (`os.name != "nt"`) immediately raise `JobObjectUnavailableError` / `AppContainerUnavailableError`; no fallback to `subprocess.run` or standard user tokens exists.
- Invalid profile names, invalid SIDs, well-known SIDs, unsafe workspaces/cwds, reparse points, pipe SD allocation failures, attribute-list failures, `CreateProcessW` failures, `AssignProcessToJobObject` failures, and `ResumeThread` failures all abort cleanly without running an unconfined process.
- Pre-existing profiles (`created_new=False`) are preserved rather than deleted.

---

## 9. Real Windows Integration-Test Environment

- **OS:** Microsoft Windows 11 Home Single Language (10.0.26300, x64)
- **User privilege:** Standard non-administrator user (`IsUserAnAdmin() == False`)
- **Python runtime:** `M:\LocalAI\.venv\Scripts\python.exe` (Python `3.13.15`, `pytest 9.2.0`, `psutil 7.2.2`)
- **Test workspace isolation:** All real integration tests execute strictly against ephemeral directories created under `%TEMP%` with synthetic payloads only.

---

## 10. Exact Test Commands and Outputs

### A. Flaky Socket Handle Test — 5 Consecutive Runs
Command (executed in loop for `i = 1..5`):
```powershell
& "M:\LocalAI\.venv\Scripts\python.exe" -m pytest -p no:cacheprovider -v tests/test_phase17_1_job_object.py -k test_win_real_direct_base_executable_file_and_socket_handle_controls
```
- **Run 1:** Exit code `0` — `1 passed, 21 deselected in 0.26s`
- **Run 2:** Exit code `0` — `1 passed, 21 deselected in 0.21s`
- **Run 3:** Exit code `0` — `1 passed, 21 deselected in 0.37s`
- **Run 4:** Exit code `0` — `1 passed, 21 deselected in 0.20s`
- **Run 5:** Exit code `0` — `1 passed, 21 deselected in 0.20s`

**Why the revised socket test is reliable:** Instead of calling `kernel32.GetHandleInformation(h_sock)` (which only probes whether *some* kernel object happens to occupy numeric slot `h_sock` in the child's handle table and therefore collided intermittently with startup handles), the parent binds `sock` to `("127.0.0.1", 0)` and the child probes `ws2_32.getsockname(h_sock, ...)` after `WSAStartup`. The positive control verifies the exact bound port (`PORT={bound_port}`), and the negative control (`run_in_job_object`) verifies `SOCK_OK=False|PORT=0|WSAERR=10038` (`WSAENOTSOCK`), proving object identity rather than slot occupancy.

### B. All Phase 17.1 Test Suites
Command:
```powershell
& "M:\LocalAI\.venv\Scripts\python.exe" -m pytest -p no:cacheprovider -v tests/test_phase17_1_job_object.py tests/test_phase17_1_appcontainer.py tests/test_phase17_1_appcontainer_process.py
```
- **Exit code:** `0`
- **Result:** `51 passed in 11.54s` (`22` Job Object + `16` AppContainer Profile/ACL + `13` AppContainer Process tests; `0` failed, `0` skipped).

### C. Full Offline Regression Suite
Command:
```powershell
& "M:\LocalAI\.venv\Scripts\python.exe" -m pytest -p no:cacheprovider -v -m "not live"
```
- **Exit code:** `0`
- **Result:** `176 passed, 6 deselected in 67.92s (0:01:07)` (`0` failed, `0` skipped). Note: the `6 deselected` items are tests marked `@pytest.mark.live` (live LLM calls), intentionally excluded by `-m "not live"`.

---

## 11. Files Changed

Working tree changes relative to `af2572d` across Phase 17.1A–17.1B-2B:
- Modified (Phase 17.1A): [code_validator.py](file:///M:/LocalAI/agent_system/code_validator.py), [engineering_runner.py](file:///M:/LocalAI/agent_system/engineering_runner.py)
- Core modules (Phase 17.1A–17.1B-2B): [windows_job.py](file:///M:/LocalAI/agent_system/windows_job.py), [windows_appcontainer.py](file:///M:/LocalAI/agent_system/windows_appcontainer.py)
- Tests: [tests/test_phase17_1_job_object.py](file:///M:/LocalAI/agent_system/tests/test_phase17_1_job_object.py), [tests/test_phase17_1_appcontainer.py](file:///M:/LocalAI/agent_system/tests/test_phase17_1_appcontainer.py), [tests/test_phase17_1_appcontainer_process.py](file:///M:/LocalAI/agent_system/tests/test_phase17_1_appcontainer_process.py)
- Reports/Docs: `PHASE17_OPEN_SOURCE_BENCHMARK.md`, `PHASE17_1B_APPCONTAINER_DESIGN.md`, `PHASE17_1B_1_HANDLE_LIST_REPORT.md`, `PHASE17_1B_1_INDEPENDENT_AUDIT.md`, `PHASE17_1B_1_1_HARDENING_REPORT.md`, `PHASE17_1B_2A_APPCONTAINER_PROFILE_REPORT.md`, and this report `PHASE17_1B_2B_PROCESS_INTEGRATION_REPORT.md`.

Specific remediations applied in this final 17.1B-2B remediation pass:
- `tests/test_phase17_1_job_object.py`: Fixed flaky socket handle negative-control check to use bound socket `ws2_32.getsockname` / `WSAENOTSOCK (10038)`.
- `windows_job.py`: Added explicit `profile_owned` gating on deletion and `_validate_appcontainer_cwd` workspace/reparse containment validation.
- `windows_appcontainer.py`: Added `self.profile_owned` gating to `AppContainerWorkspaceSandbox` and updated the module-level docstring.
- `tests/test_phase17_1_appcontainer_process.py`: Added mock/unit tests for profile ownership preservation and explicit `cwd` positive/negative validation.

---

## 12. Known Limitations

1. **Host Python interpreter cannot yet execute inside AppContainer:** Without staged runtime ACLs (`S-1-15-2-1` / profile SID RX on a dedicated runtime directory), launching `%USERPROFILE%` Python (`sys._base_executable`) fails with `0xC0000135` (`STATUS_DLL_NOT_FOUND`), as verified by `test_win_real_appcontainer_launch_non_admin_and_python_boundary`.
2. **`code_validator.py` / `engineering_runner.py` still execute Python under Job Object only:** AppContainer enforcement for validator workloads requires Phase 17.1B-3 runtime staging first.
3. **`build_appcontainer_env` `extra_env`:** Caller-supplied `extra_env` overrides non-required keys unless constrained by the caller (`LOCALAPPDATA`/`USERPROFILE`/`TEMP`/`TMP` are defaulted if empty, not locked against non-empty caller overrides).
4. **No WFP / Windows Filtering Platform rules:** Network isolation relies on AppContainer `CapabilityCount=0` rather than custom WFP firewall filters.

---

## 13. Deferred Work for Phase 17.1B-3

1. Dedicated, read-only Python runtime staging outside `%USERPROFILE%` (or vetted runtime ACL layout) with verification that AppContainer can execute `python.exe -I` reliably on Windows 11 Home without exposing user files or writable stdlib locations.
2. Integration into `code_validator.py` and `engineering_runner.py` with end-to-end AppContainer validation tests.
3. Read-only/staged workspace snapshot handling for multi-file `pytest` runs inside AppContainer.

---

## 14. Security Claims Supported by Evidence

- Zero-capability AppContainer creation and process launch succeed on Windows 11 Home as a non-admin user (`S-1-16-4096` Low IL confirmed via `whoami /groups`).
- Reads/writes succeed in the granted temp workspace while reads/writes to outside temp folders, `%USERPROFILE%`, and the Python runtime folder are denied by the OS.
- Outbound TCP (`1.1.1.1:443`), DNS (`example.com`), and localhost loopback (`127.0.0.1`) connections fail from inside the AppContainer, with zero connections accepted by the host test socket.
- `CREATE_BREAKAWAY_FROM_JOB` fails with `WinError 5` (`ERROR_ACCESS_DENIED`), `ActiveProcessLimit=1` blocks child spawning, child processes inherit AppContainer isolation, and Job Object timeouts terminate both parent and child processes.
- `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` blocks inheritance of unlisted file (`ReadFile` -> `WinError 6`) and bound socket (`ws2_32.getsockname` -> `WSAENOTSOCK 10038`) handles across 5 consecutive real Windows runs.
- Fail-closed error handling aborts process creation or terminates suspended processes across mocked failure paths with no fallback to `subprocess.run` or normal user tokens, and pre-existing profiles are not deleted.

---

## 15. Security Claims NOT Proven by the Current Tests

- **Complete system security:** AppContainer + Job Objects reduce blast radius but cannot be claimed as a complete or unbreakable security boundary against Windows kernel/OS vulnerabilities or side channels.
- **Malicious Python code containment end-to-end inside AppContainer:** Because Python runtime staging is deferred to Phase 17.1B-3, live `code_validator.py` Python execution still runs under Job Object + `HANDLE_LIST` rather than AppContainer.
- **Non-Windows parity:** Real AppContainer/Job Object execution was only verified on Windows 11 Home; non-Windows behavior is only tested via mocks verifying fail-closed `UnavailableError` exceptions.
- **Untrusted host-level callers passing malicious `extra_env` or `System32` args:** Callers of `run_in_appcontainer_job` are trusted internal orchestrator components, not untrusted code directly.
