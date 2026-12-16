# PERFORMANCE BASELINE
- **Full Regression Suite:** `567 passed, 17 skipped in 84.05s` (`0` failed).
- **ReyaiUIBackend Startup Latency:** `98.55 ms` (measured with `MockLLMClient`, local SQLite stores).
- **Intelligence Status API Latency:** `0.77 ms` (`get_intelligence_status()`).
- **Process Memory RSS:** `37.41 MB` (measured via `psutil`).
- **UI CDP Audit (`reyai_design_studio`):** `60.0–62.9 FPS`, `0` console/network errors, `0 px` horizontal overflow.
