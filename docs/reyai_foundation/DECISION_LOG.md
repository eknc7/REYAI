# DECISION LOG (PHASE C)
- **D1:** Keep `reyai_ui_server.py` localhost-only (`127.0.0.1`) with port-matched `Origin` CSRF validation and `403 MOBILE_REMOTE_DISABLED` until explicit user approval.
- **D2:** Route `ReyaiUIBackend.chat()` through `ModelGateway.generate()` with `PrivacyPolicyEngine` + `BudgetManager` + `TelemetryCollector` enforcement.
- **D3:** Use atomic SQLite `BEGIN IMMEDIATE` reservations (`reserve_budget`/`settle_reservation`/`release_reservation`) in `BudgetManager`; fail-closed on `NaN`, negative, or unknown costs.
- **D4:** Use HMAC-signed single-use `EgressConsent` tokens and PII floor (`PRIVATE_USER`) in `PrivacyPolicyEngine`.
- **D5:** Do not lock Brand V2 finalist (`finalist_1`/`finalist_2`/`finalist_3`) until explicit user approval; expose all finalists neutrally in Settings at `>= 24px`.
- **D6:** Keep `LMStudioAdapter` honest via live `/v1/models` health probing (`UNAVAILABLE` / `NOT_AVAILABLE` when LM Studio server is `OFF`).
