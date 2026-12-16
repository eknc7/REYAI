# MODULE STATUS (PHASE C)
- **LOCAL_INTEGRATION_VERIFIED:** `reyai_ui_server.py`, `ui/`, `ui/mobile/`, `platform_adapter.py` (`WindowsPlatformAdapter`, DPAPI `SecretVault`), `privacy_policy.py`, `budget_manager.py`, `model_gateway.py` (`ModelGateway` + `LMStudioAdapter` probe), `llm_interface.py`, `resource_manager.py`, `durable_task_engine.py`, `agent_registry.py`, `mcp_and_computer_use.py`, `layered_memory.py`, `mobile_control.py` (`403 MOBILE_REMOTE_DISABLED`), `telemetry.py`, `emergency_stop.py`, `approval_gate.py`, `data_governance.py`, `task_log.py`, `observability.py`, plus all 18 original core modules.
- **MOCK_VERIFIED / NOT_CONFIGURED:** `OpenAIResponsesAdapter`, `AnthropicAdapter`, `GeminiAdapter` (`model_gateway.py`), `ModalComputeAdapter`, `RunPodComputeAdapter`, `LambdaComputeAdapter` (`cloud_compute.py`).
- **NOT_AVAILABLE (Host Server Off):** Live LM Studio inference at `127.0.0.1:1234` (`lms.exe` installed, server `OFF`).
- **NOT_TESTED_ON_MACOS:** `MacOSPlatformAdapter` in `platform_adapter.py`.
- **PROTOTYPE_ONLY (User Approval Pending):** `reyai_design_studio/` Brand V2 finalists (`finalist_1`, `finalist_2`, `finalist_3`).
