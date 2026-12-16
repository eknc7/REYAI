from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from budget_manager import BudgetLimits, BudgetManager
from data_governance import SecretLeakError
from emergency_stop import EmergencyStopController, EmergencyStopError
from llm_interface import LMStudioClient, MockLLMClient
from model_gateway import (
    AnthropicAdapter,
    GeminiAdapter,
    LMStudioAdapter,
    ModelGateway,
    ModelRequest,
    OpenAIResponsesAdapter,
    ProviderError,
    ProviderStatus,
)
from platform_adapter import SecretVault
from privacy_policy import DataClass, OperatingMode, PrivacyPolicyEngine


def _make_gw(tmp_path: Path) -> tuple[ModelGateway, SecretVault, PrivacyPolicyEngine, BudgetManager, EmergencyStopController]:
    vault = SecretVault(in_memory_only=True)
    privacy = PrivacyPolicyEngine(OperatingMode.LOCAL)
    budget = BudgetManager(tmp_path / "b.sqlite", limits=BudgetLimits(daily_limit_usd=5.0, monthly_limit_usd=50.0))
    estop = EmergencyStopController()
    gw = ModelGateway(privacy_policy=privacy, budget_manager=budget, emergency_stop=estop)
    return gw, vault, privacy, budget, estop


def test_openai_rest_fallback_anthropic_gemini_streaming_and_tools(tmp_path: Path) -> None:
    gw, vault, privacy, budget, _ = _make_gw(tmp_path)
    try:
        vault.set_secret("openai_api_key", "sk-proj-test-openai-valid-1234567890")
        vault.set_secret("anthropic_api_key", "sk-ant-api03-test-valid-1234567890")
        vault.set_secret("gemini_api_key", "AIzaSyTestValidGeminiKey123456789012345")

        # OpenAI raw REST output[].content[].text without output_text helper
        oa_rest = json.dumps(
            {
                "output": [{"type": "message", "content": [{"type": "output_text", "text": "REST OK"}]}],
                "usage": {"input_tokens": 20, "output_tokens": 5, "total_tokens": 25},
            }
        )
        anth_sse = "\n".join(
            [
                'data: {"type":"message_start","message":{"usage":{"input_tokens":30}}}',
                'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Claude "}}',
                'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Stream"}}',
                'data: {"type":"message_delta","usage":{"output_tokens":12}}',
            ]
        )
        gem_sse = "\n".join(
            [
                'data: {"candidates":[{"content":{"parts":[{"text":"Gem "},{"functionCall":{"name":"lookup","args":{"q":"reyai"}}}]}}]}',
                'data: {"candidates":[{"content":{"parts":[{"text":"SSE"}]}}],"usageMetadata":{"promptTokenCount":10,"candidatesTokenCount":8,"totalTokenCount":18}}',
            ]
        )
        gw.register_provider(OpenAIResponsesAdapter(vault=vault, transport=lambda u, h, p, t: (200, {}, oa_rest)))
        gw.register_provider(AnthropicAdapter(vault=vault, transport=lambda u, h, p, t: (200, {}, anth_sse)))
        gw.register_provider(GeminiAdapter(vault=vault, transport=lambda u, h, p, t: (200, {}, gem_sse)))
        privacy.set_mode(OperatingMode.HYBRID, confirm_user=True)

        r_oa = gw.generate(ModelRequest(task_id="t1", prompt="hi", data_class=DataClass.GENERAL, preferred_provider="openai"))
        assert r_oa.text == "REST OK"

        r_anth = gw.generate(ModelRequest(task_id="t2", prompt="hi", data_class=DataClass.GENERAL, preferred_provider="anthropic", stream=True))
        assert r_anth.text == "Claude Stream"
        assert r_anth.total_tokens == 42

        r_gem = gw.generate(
            ModelRequest(
                task_id="t3",
                prompt="hi",
                data_class=DataClass.GENERAL,
                preferred_provider="gemini",
                stream=True,
                tools=({"name": "lookup", "description": "Lookup", "parameters": {"type": "object"}},),
            )
        )
        assert r_gem.text == "Gem SSE"
        assert len(r_gem.tool_calls) == 1
        assert r_gem.tool_calls[0].name == "lookup"
    finally:
        budget.close()


def test_lmstudio_offline_and_mock_honesty_and_cancellation(tmp_path: Path) -> None:
    gw, _, _, budget, _ = _make_gw(tmp_path)
    try:
        # Unreachable port -> UNAVAILABLE (NOT_AVAILABLE)
        offline_client = LMStudioClient(base_url="http://127.0.0.1:59999/v1/chat/completions", timeout=0.3)
        offline_adapter = LMStudioAdapter(llm_client=offline_client, available=None)
        assert offline_adapter.status() == ProviderStatus.UNAVAILABLE

        # MockLLMClient -> never claims live_verified=True
        mock_adapter = LMStudioAdapter(llm_client=MockLLMClient(default_response="mock"))
        gw.register_provider(mock_adapter)
        r = gw.generate(ModelRequest(task_id="t-mock", prompt="hi", data_class=DataClass.GENERAL))
        assert r.live_verified is False

        # Cancellation event aborts before invoke
        ev = threading.Event()
        ev.set()
        with pytest.raises(ProviderError) as exc_info:
            gw.generate(ModelRequest(task_id="t-cancel", prompt="hi", data_class=DataClass.GENERAL, cancel_event=ev))
        assert exc_info.value.error_kind == "cancelled"
    finally:
        budget.close()


def test_secrets_in_system_prompt_or_tools_and_readonly_blocks_cloud(tmp_path: Path) -> None:
    gw, vault, privacy, budget, estop = _make_gw(tmp_path)
    try:
        vault.set_secret("openai_api_key", "sk-proj-valid-key-1234567890abcdef")
        gw.register_provider(OpenAIResponsesAdapter(vault=vault, transport=lambda u, h, p, t: (200, {}, '{"output_text":"ok"}')))
        privacy.set_mode(OperatingMode.CLOUD_PRIORITY, confirm_user=True)

        with pytest.raises(SecretLeakError):
            gw.generate(
                ModelRequest(
                    task_id="t-sys-secret",
                    prompt="hello",
                    system_prompt="Use key AIzaSyFakeGeminiKeyForSecretLeakTest123456",
                    data_class=DataClass.GENERAL,
                )
            )

        # Read-only mode must block paid cloud egress
        estop.enable_read_only_mode("Maintenance")
        with pytest.raises(EmergencyStopError):
            gw.generate(
                ModelRequest(task_id="t-ro", prompt="hello", data_class=DataClass.GENERAL, preferred_provider="openai")
            )
    finally:
        budget.close()


def test_lmstudio_loopback_http_contract_models_stream_404_timeout_disconnect(tmp_path: Path) -> None:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    state = {"mode": "ok"}

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            if self.path == "/v1/models":
                body = json.dumps(
                    {
                        "data": [
                            {"id": "qwen2.5-coder-7b-instruct"},
                            {"id": "qwen/qwen3.5-4b"},
                        ]
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length > 0 else b"{}"
            req_json = json.loads(raw.decode("utf-8"))
            mode = state["mode"]
            if mode == "404":
                err = json.dumps({"error": {"message": "Model not found (404)"}}).encode("utf-8")
                self.send_response(404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
                return
            if mode == "timeout":
                import time

                time.sleep(0.5)
                return
            if mode == "disconnect":
                self.connection.close()
                return

            if req_json.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                chunks = [
                    'data: {"choices":[{"delta":{"content":"Merhaba "}}]}\n\n',
                    'data: {"choices":[{"delta":{"content":"REYAI"}}]}\n\n',
                    'data: {"choices":[],"usage":{"prompt_tokens":4,"completion_tokens":2,"total_tokens":6}}\n\n',
                    "data: [DONE]\n\n",
                ]
                for c in chunks:
                    self.wfile.write(c.encode("utf-8"))
                self.wfile.flush()
                return

            resp_body = json.dumps(
                {
                    "choices": [{"message": {"content": "LOCAL_OK"}}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp_body)))
            self.end_headers()
            self.wfile.write(resp_body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    gw, _vault, _privacy, budget, _estop = _make_gw(tmp_path)
    try:
        port = srv.server_address[1]
        client = LMStudioClient(
            base_url=f"http://127.0.0.1:{port}/v1/chat/completions",
            model="qwen2.5-coder-7b-instruct",
            timeout=0.15,
        )
        assert client.check_health(timeout=1.0) is True
        assert client.list_models(timeout=1.0) == ["qwen2.5-coder-7b-instruct", "qwen/qwen3.5-4b"]

        adapter = LMStudioAdapter(llm_client=client)
        assert adapter.status() == ProviderStatus.READY_LOCAL
        gw.register_provider(adapter)

        resp = gw.generate(ModelRequest(prompt="ping", task_id="lms_ok"))
        assert resp.text == "LOCAL_OK"
        assert resp.live_verified is True
        assert resp.total_tokens == 8

        stream_resp = gw.generate(ModelRequest(prompt="ping", task_id="lms_stream", stream=True))
        assert stream_resp.text == "Merhaba REYAI"
        assert len(stream_resp.stream_events) == 2
        assert stream_resp.live_verified is True

        state["mode"] = "404"
        with pytest.raises(ProviderError) as exc_404:
            adapter.invoke(ModelRequest(prompt="ping", task_id="lms_404"), model="missing")
        assert exc_404.value.error_kind == "model_not_found"

        state["mode"] = "timeout"
        with pytest.raises(ProviderError) as exc_to:
            adapter.invoke(ModelRequest(prompt="ping", task_id="lms_to"), model="qwen2.5-coder-7b-instruct")
        assert exc_to.value.error_kind == "timeout"

        state["mode"] = "disconnect"
        with pytest.raises(ProviderError) as exc_net:
            adapter.invoke(ModelRequest(prompt="ping", task_id="lms_dc"), model="qwen2.5-coder-7b-instruct")
        assert exc_net.value.error_kind == "network"
    finally:
        budget.close()
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2.0)
