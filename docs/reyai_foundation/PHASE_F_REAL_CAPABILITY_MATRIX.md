# REYAI PHASE F — REAL CAPABILITY MATRIX (20 MODÜL DENETİMİ)

Sınıflandırma: `LIVE_VERIFIED` | `INTEGRATION_VERIFIED` | `CODE_ONLY` | `MOCK_ONLY` | `PARTIAL` | `NOT_IMPLEMENTED` | `NOT_VERIFIED`

| # | Modül / Alan | Sınıflandırma | Dosya & Sınıf | API / Test Kanıtı | Eksikler, Riskler & Kullanıcı Etkisi |
|---|---|---|---|---|---|
| 1 | `PlatformAdapter` (Windows) | `LIVE_VERIFIED` | `platform_adapter.py`: `WindowsPlatformAdapter`, `SecretVault` | `test_phase_b_platform_adapter.py`, `test_phase_d_cross_platform_adapters.py` | RTX 4060 `nvidia-smi` + DPAPI canlı doğrulandı. AMD/Intel GPU yok (`F-EXT-02`). |
| 2 | `PlatformAdapter` (macOS / Linux) | `MOCK_ONLY` (macOS) / `NOT_IMPLEMENTED` (Linux) | `platform_adapter.py`: `MacOSPlatformAdapter` | `test_phase_d_cross_platform_adapters.py` (mocked runner) | Fiziksel Mac'te **`NOT_TESTED_ON_MACOS`**; Linux `PlatformUnsupportedError`. |
| 3 | `Hardware Detection` | `INTEGRATION_VERIFIED` | `pc_health_readonly.py`: `ReadOnlyPCHealthMonitor` | `nvidia-smi` + `psutil` canlı çıktı (`5808/8188 MiB`) | Yalnızca NVIDIA GPU okur; AMD Radeon 780M görünmez. |
| 4 | `Model Manager` (`ModelGateway`) | `LIVE_VERIFIED` (Yerel) / `MOCK_ONLY` (Bulut) | `model_gateway.py`: `ModelGateway`, `LMStudioAdapter` | `test_phase_d_live_lmstudio.py`, `test_phase_c_model_gateway_and_providers.py` | OpenAI/Anthropic/Gemini canlı anahtarsız `MOCK_ONLY`. |
| 5 | `Model Router` | `INTEGRATION_VERIFIED` | `model_router.py`: `ModelRouter` | `test_phase_b_model_gateway.py` | `lms.exe` CLI'ya sıkı bağlı; Ollama/vLLM yok. |
| 6 | `LLM Interface` | `LIVE_VERIFIED` | `llm_interface.py`: `LMStudioClient` | `qwen/qwen3.5-4b` canlı sohbet & `409` SSE akış | `Supports_tools=False`; tool-calling yerel modelde kapalı. |
| 7 | `Three Agent Runtime` | `PARTIAL` | `three_agent_runtime.py`: `ThreeAgentCoordinator` | `test_phase_e_live_lmstudio_three_agents.py`, `task-654` | Canlı LLM ile çalışıyor ama SMYRAL/PHALYON gerçek araç çağırmıyor (`F-COORD-01`). |
| 8 | `Agent Registry` | `INTEGRATION_VERIFIED` | `agent_registry.py`: `AgentRegistry`, `AgentOrchestrator`, `AgentMessage` | `test_phase_e_three_agent_identity_and_memory.py` | Sağlam HMAC & yetki sınırı; mesaj/durum RAM içi (SQLite'a tam kalıcı değil). |
| 9 | `Adaptive Agent Scheduler` | `PARTIAL` | `three_agent_runtime.py`: `AdaptiveAgentScheduler` | `test_phase_e_adaptive_scheduler.py` + Phase F simülasyon | Profil & OOM kuyruğu çalışıyor; KV-cache/model-swap gerçek ölçümü yok (`F-RES-01`). |
| 10 | `Layered Memory` | `INTEGRATION_VERIFIED` | `layered_memory.py`: `LayeredMemoryManager` | `test_phase_e_three_agent_identity_and_memory.py` | SQLite + tombstone + `session` ajan izolasyonu çalışıyor; vektör RAG yok (`F-EXT-01`). |
| 11 | `Task Planner` | `INTEGRATION_VERIFIED` | `task_planner.py`: `MultiSessionTaskPlanner` | `test_phase_b_ui_api_and_security.py` | SQLite çok oturumlu planlar çalışıyor. |
| 12 | `Task Execution` (`DurableTaskEngine`) | `LIVE_VERIFIED` | `durable_task_engine.py`: `DurableTaskEngine` | `test_phase_d_live_lmstudio.py`, `test_phase_e_live_lmstudio_three_agents.py` | `CREATED->SUCCEEDED`, kilit & kurtarma doğrulanmış. |
| 13 | `Skill System` | `INTEGRATION_VERIFIED` | `skill_manager.py`, `learning_system.py` | `test_reyai_skills_ecosystem.py` | Skill seçimi, doğrulama ve `/learn` onay kapısı gerçek. |
| 14 | `Permission System` & `ApprovalGate` | `INTEGRATION_VERIFIED` | `permissions.py`, `approval_gate.py` | `test_phase4_langgraph.py`, `test_phase_c_durable_tasks_and_agents.py` | Çekirdek güçlü; ancak HTTP API'de `confirm_user=True` auth eksik (`F-SEC-01`). |
| 15 | `Emergency Stop` | `INTEGRATION_VERIFIED` | `emergency_stop.py`: `EmergencyStopController` | `test_phase_c_emergency_stop_mcp_memory_mobile.py` | Ajan aktör sıfırlama engeli sağlam; HTTP endpoint auth eksik (`F-SEC-01`). |
| 16 | `Model Foundry` | `CODE_ONLY` / `MOCK_ONLY` | `model_foundry.py`: `ModelFoundry` | `test_phase_e_adaptive_scheduler.py` | Yalnızca mimari sözleşme (`BLOCKED_USER_APPROVAL`); gerçek eğitim motoru yok. |
| 17 | `Automation` & `ComputerUse` | `PARTIAL` (`MCPBridge`) / `MOCK_ONLY` (`ComputerUse`, `Proactive`) | `mcp_and_computer_use.py`, `three_agent_runtime.py` | `test_phase_c_emergency_stop_mcp_memory_mobile.py` | `ComputerUseController` gerçek OS kontrolü yapmaz; proaktif kurallar RAM'de. |
| 18 | `UI ve API` | `PARTIAL` | `reyai_ui_server.py`, `ui/app.js` | `test_phase_e_security_resilience_and_ui.py` | Gerçek backend bağlı; ancak `chat(target_agent="fatih")` çevrimdışı `HTTP 500` (`F-UI-01`) + sıfır browser DOM testi. |
| 19 | `Observability` & `Data Governance` | `INTEGRATION_VERIFIED` | `observability.py`, `telemetry.py`, `data_governance.py`, `task_log.py` | `test_phase_c_privacy_and_egress_security.py` | PII/sır maskeleme ve span metrikleri gerçek çalışıyor. |
| 20 | `Cloud Providers` (LLM & GPU) | `MOCK_ONLY` (`NOT_CONFIGURED`) | `model_gateway.py`, `cloud_compute.py` | `test_phase_c_budget_and_cloud_compute.py` | OpenAI/Anthropic/Gemini/Modal/RunPod/Lambda canlı doğrulanmadı. |
