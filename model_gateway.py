"""Central ModelGateway & Provider Adapters (LM Studio, OpenAI Responses, Anthropic, Gemini)."""

from __future__ import annotations

import hashlib
import json
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterator, Sequence

from budget_manager import BudgetExceededError, BudgetManager
from data_governance import SecretLeakError
from emergency_stop import EmergencyStopController, EmergencyStopError
from llm_interface import (
    LLMClient,
    LLMClientError,
    LMStudioClient,
    MockLLMClient,
    _NoRedirectHandler,
    normalize_reasoning_effort,
)
from model_router import AgentRole, ModelRouter
from observability import AgentMetricsStore, StructuredLogger
from pc_health_readonly import PCHealthSnapshot
from platform_adapter import SecretVault
from privacy_policy import DataClass, EgressConsent, OperatingMode, PrivacyPolicyEngine
from resource_manager import ResourceRoutingDecision, ResourceRoutingPolicy, TaskResourceRequirement
from task_log import redact_secrets

_SAFE_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,128}$")


class ProviderStatus(str, Enum):
    READY_LOCAL = "READY_LOCAL"
    NOT_CONFIGURED = "NOT_CONFIGURED"
    CONFIGURED_NOT_LIVE_VERIFIED = "CONFIGURED_NOT_LIVE_VERIFIED"
    LIVE_VERIFIED = "LIVE_VERIFIED"
    UNAVAILABLE = "UNAVAILABLE"


class ProviderError(RuntimeError):
    """Normalized provider failure with error taxonomy."""

    def __init__(self, message: str, *, error_kind: str = "provider_error", retryable: bool = False) -> None:
        super().__init__(redact_secrets(message))
        self.error_kind = error_kind
        self.retryable = retryable


HttpTransportFn = Callable[[str, dict[str, str], dict[str, Any], float], tuple[int, dict[str, str], str]]


def _default_http_transport(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout: float,
) -> tuple[int, dict[str, str], str]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    opener = urllib.request.build_opener(_NoRedirectHandler(), urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        return exc.code, dict(exc.headers), err_body
    except (TimeoutError, socket.timeout) as exc:
        raise ProviderError(f"Provider request timed out ({timeout}s).", error_kind="timeout", retryable=True) from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (TimeoutError, socket.timeout)):
            raise ProviderError(f"Provider request timed out ({timeout}s).", error_kind="timeout", retryable=True) from exc
        raise ProviderError(f"Provider network error: {exc.reason}", error_kind="network", retryable=True) from exc
    except OSError as exc:
        raise ProviderError(f"Provider transport error: {exc}", error_kind="network", retryable=True) from exc


@dataclass(frozen=True)
class ModelCapability:
    model_id: str
    provider: str
    context_window: int
    supports_tools: bool = True
    supports_streaming: bool = True
    supports_vision: bool = False
    is_local: bool = False
    input_cost_per_1k: float = 0.0
    output_cost_per_1k: float = 0.0
    strengths: tuple[str, ...] = ("general",)
    estimated_vram_mb: float = 0.0
    estimated_ram_mb: float = 512.0
    latency_tier: str = "medium"


@dataclass(frozen=True)
class ToolCall:
    call_id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class StreamEvent:
    event_type: str
    delta: str = ""
    tool_call: ToolCall | None = None


REASONING_MIN_MAX_TOKENS: dict[str, int] = {
    "none": 2048,
    "low": 2048,
    "medium": 4096,
    "high": 6144,
}


def resolve_reasoning_max_tokens(
    requested_max_tokens: int,
    *,
    reasoning_effort: str | None = None,
    fast_mode: bool = True,
) -> int:
    """Compute safe dynamic max_tokens floor by reasoning_effort so local responses do not truncate."""
    eff = normalize_reasoning_effort(reasoning_effort, fast_mode=fast_mode)
    if eff is None:
        min_tokens = REASONING_MIN_MAX_TOKENS["medium"]
    else:
        min_tokens = REASONING_MIN_MAX_TOKENS.get(eff, 2048)
    return max(int(requested_max_tokens), min_tokens)


@dataclass(frozen=True)
class ModelRequest:
    task_id: str
    prompt: str
    system_prompt: str = ""
    task_type: str = "general"  # simple | architecture | coding | sensitive_analysis | large_analysis | independent_review | general
    role: AgentRole = "assistant"
    data_class: DataClass | None = None
    preferred_provider: str | None = None
    preferred_model: str | None = None
    tools: tuple[dict[str, Any], ...] = ()
    stream: bool = False
    max_tokens: int = 2048
    estimated_input_tokens: int = 256
    cancel_event: threading.Event | None = None
    latency_target: str | None = None
    required_context_tokens: int = 0
    fast_mode: bool = True
    reasoning_effort: str | None = None
    temperature: float | None = None
    images: tuple[dict[str, Any], ...] = ()
    messages: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class ModelResponse:
    provider: str
    model: str
    text: str
    tool_calls: tuple[ToolCall, ...] = ()
    stream_events: tuple[StreamEvent, ...] = ()
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    latency_sec: float = 0.0
    is_cloud: bool = False
    live_verified: bool = False
    routing_reason: str = ""
    hardware_sufficient: bool = True
    hardware_assessment: str = ""
    cloud_recommended: bool = False
    egress_permitted: bool = False
    data_class: str = "NORMAL_PROJECT"
    reasoning_content: str = ""
    ttft_ms: float | None = None
    tokens_per_sec: float | None = None
    context_window: int = 0


@dataclass(frozen=True)
class RoutingDecision:
    provider: str
    model: str
    is_cloud: bool
    reason: str
    estimated_cost_usd: float
    hardware_sufficient: bool = True
    hardware_assessment: str = ""
    cloud_recommended: bool = False
    egress_permitted: bool = False
    data_class: str = "NORMAL_PROJECT"


def _reject_subscription_token(key: str) -> None:
    lowered = key.strip().lower()
    if any(tok in lowered for tok in ("chatgpt_plus", "claude_pro", "session_cookie", "web_subscription")):
        raise ProviderError(
            "Consumer web subscriptions (ChatGPT Plus / Claude Pro) are not valid API keys. Configure a real API key.",
            error_kind="auth",
            retryable=False,
        )


def parse_openai_responses_sse(raw_sse: str) -> tuple[str, tuple[ToolCall, ...], tuple[StreamEvent, ...], dict[str, int]]:
    """Parse OpenAI Responses API SSE stream into normalized text, tool calls, events, and usage."""
    text_parts: list[str] = []
    events: list[StreamEvent] = []
    tool_buffers: dict[str, dict[str, Any]] = {}
    usage = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}

    for line in raw_sse.splitlines():
        clean = line.strip()
        if not clean.startswith("data:"):
            continue
        data_str = clean[5:].strip()
        if not data_str or data_str == "[DONE]":
            continue
        try:
            ev = json.loads(data_str)
        except json.JSONDecodeError as exc:
            raise ProviderError(f"Malformed OpenAI SSE JSON chunk: {exc}", error_kind="parse") from exc
        ev_type = str(ev.get("type", ""))
        if ev_type == "response.output_text.delta":
            delta = str(ev.get("delta", ""))
            text_parts.append(delta)
            events.append(StreamEvent(event_type=ev_type, delta=delta))
        elif ev_type == "response.output_item.added":
            item = ev.get("item") or {}
            if item.get("type") == "function_call":
                iid = str(item.get("id") or item.get("call_id") or "")
                tool_buffers[iid] = {
                    "call_id": str(item.get("call_id") or iid),
                    "name": str(item.get("name") or ""),
                    "args": "",
                }
                events.append(StreamEvent(event_type=ev_type))
        elif ev_type == "response.function_call_arguments.delta":
            iid = str(ev.get("item_id") or "")
            if iid in tool_buffers:
                tool_buffers[iid]["args"] += str(ev.get("delta", ""))
            events.append(StreamEvent(event_type=ev_type, delta=str(ev.get("delta", ""))))
        elif ev_type == "response.function_call_arguments.done":
            iid = str(ev.get("item_id") or "")
            if iid in tool_buffers and "arguments" in ev:
                tool_buffers[iid]["args"] = str(ev.get("arguments") or "")
            events.append(StreamEvent(event_type=ev_type))
        elif ev_type == "response.output_item.done":
            item = ev.get("item") or {}
            if item.get("type") == "function_call":
                iid = str(item.get("id") or item.get("call_id") or "")
                if iid not in tool_buffers:
                    tool_buffers[iid] = {
                        "call_id": str(item.get("call_id") or iid),
                        "name": str(item.get("name") or ""),
                        "args": str(item.get("arguments") or ""),
                    }
            events.append(StreamEvent(event_type=ev_type))
        elif ev_type == "response.completed":
            resp_obj = ev.get("response") or {}
            raw_u = resp_obj.get("usage") or {}
            usage = {
                "input_tokens": int(raw_u.get("input_tokens") or 0),
                "output_tokens": int(raw_u.get("output_tokens") or 0),
                "total_tokens": int(raw_u.get("total_tokens") or 0),
            }
            events.append(StreamEvent(event_type=ev_type))

    calls: list[ToolCall] = []
    for buf in tool_buffers.values():
        try:
            parsed_args = json.loads(buf["args"]) if buf["args"].strip() else {}
        except json.JSONDecodeError:
            parsed_args = {"_raw": buf["args"]}
        calls.append(ToolCall(call_id=buf["call_id"], name=buf["name"], arguments=parsed_args))

    return "".join(text_parts), tuple(calls), tuple(events), usage


def parse_anthropic_sse(raw_sse: str) -> tuple[str, tuple[ToolCall, ...], tuple[StreamEvent, ...], dict[str, int]]:
    """Parse Anthropic Messages API SSE stream."""
    text_parts: list[str] = []
    events: list[StreamEvent] = []
    tool_buffers: dict[int, dict[str, Any]] = {}
    usage = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}

    for line in raw_sse.splitlines():
        clean = line.strip()
        if not clean.startswith("data:"):
            continue
        data_str = clean[5:].strip()
        if not data_str:
            continue
        try:
            ev = json.loads(data_str)
        except json.JSONDecodeError as exc:
            raise ProviderError(f"Malformed Anthropic SSE JSON chunk: {exc}", error_kind="parse") from exc
        ev_type = str(ev.get("type", ""))
        if ev_type == "message_start":
            u = (ev.get("message") or {}).get("usage") or {}
            usage["input_tokens"] = int(u.get("input_tokens") or 0)
            events.append(StreamEvent(event_type=ev_type))
        elif ev_type == "content_block_start":
            idx = int(ev.get("index") or 0)
            blk = ev.get("content_block") or {}
            if blk.get("type") == "tool_use":
                tool_buffers[idx] = {
                    "call_id": str(blk.get("id") or ""),
                    "name": str(blk.get("name") or ""),
                    "args": "",
                }
            events.append(StreamEvent(event_type=ev_type))
        elif ev_type == "content_block_delta":
            idx = int(ev.get("index") or 0)
            delta = ev.get("delta") or {}
            if delta.get("type") == "text_delta":
                txt = str(delta.get("text") or "")
                text_parts.append(txt)
                events.append(StreamEvent(event_type=ev_type, delta=txt))
            elif delta.get("type") == "input_json_delta" and idx in tool_buffers:
                pj = str(delta.get("partial_json") or "")
                tool_buffers[idx]["args"] += pj
                events.append(StreamEvent(event_type=ev_type, delta=pj))
        elif ev_type == "message_delta":
            u = ev.get("usage") or {}
            if "output_tokens" in u:
                usage["output_tokens"] = int(u.get("output_tokens") or 0)
            events.append(StreamEvent(event_type=ev_type))

    usage["total_tokens"] = usage["input_tokens"] + usage["output_tokens"]
    calls: list[ToolCall] = []
    for buf in tool_buffers.values():
        try:
            parsed_args = json.loads(buf["args"]) if buf["args"].strip() else {}
        except json.JSONDecodeError:
            parsed_args = {"_raw": buf["args"]}
        calls.append(ToolCall(call_id=buf["call_id"], name=buf["name"], arguments=parsed_args))
    return "".join(text_parts), tuple(calls), tuple(events), usage


def parse_gemini_sse(raw_sse: str) -> tuple[str, tuple[ToolCall, ...], tuple[StreamEvent, ...], dict[str, int]]:
    """Parse Gemini streamGenerateContent SSE stream."""
    text_parts: list[str] = []
    events: list[StreamEvent] = []
    calls: list[ToolCall] = []
    usage = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}

    for line in raw_sse.splitlines():
        clean = line.strip()
        if not clean.startswith("data:"):
            continue
        data_str = clean[5:].strip()
        if not data_str or data_str == "[DONE]":
            continue
        try:
            ev = json.loads(data_str)
        except json.JSONDecodeError as exc:
            raise ProviderError(f"Malformed Gemini SSE JSON chunk: {exc}", error_kind="parse") from exc
        for cand in ev.get("candidates") or []:
            content = cand.get("content") or {}
            for part in content.get("parts") or []:
                if isinstance(part, dict):
                    if "text" in part:
                        txt = str(part["text"])
                        text_parts.append(txt)
                        events.append(StreamEvent(event_type="gemini.text.delta", delta=txt))
                    elif "functionCall" in part:
                        fc = part["functionCall"]
                        tc = ToolCall(
                            call_id=str(fc.get("name") or "fc"),
                            name=str(fc.get("name") or ""),
                            arguments=dict(fc.get("args") or {}),
                        )
                        calls.append(tc)
                        events.append(StreamEvent(event_type="gemini.function_call", tool_call=tc))
        meta = ev.get("usageMetadata") or {}
        if meta:
            p_tok = int(meta.get("promptTokenCount") or 0)
            c_tok = int(meta.get("candidatesTokenCount") or 0)
            t_tok = int(meta.get("totalTokenCount") or (p_tok + c_tok))
            usage = {"input_tokens": p_tok, "output_tokens": c_tok, "total_tokens": t_tok}

    return "".join(text_parts), tuple(calls), tuple(events), usage


class BaseModelProvider(ABC):
    """Unified provider adapter contract."""

    provider_name: str
    is_cloud: bool

    @abstractmethod
    def status(self) -> ProviderStatus: ...

    @abstractmethod
    def list_models(self) -> tuple[ModelCapability, ...]: ...

    @abstractmethod
    def invoke(self, request: ModelRequest, *, model: str) -> ModelResponse: ...


class LMStudioAdapter(BaseModelProvider):
    """Local LM Studio adapter wrapping ModelRouter & LMStudioClient."""

    provider_name = "lmstudio"
    is_cloud = False

    def __init__(
        self,
        *,
        model_router: ModelRouter | None = None,
        llm_client: LLMClient | None = None,
        available: bool | None = None,
    ) -> None:
        self._router = model_router
        self._client = llm_client
        self._available_override = available
        self._health_cache: tuple[float, bool] | None = None
        self._health_lock = threading.Lock()
        self._live_loaded_ids: set[str] = set()

    def is_model_loaded(self, model_id: str) -> bool:
        return model_id in self._live_loaded_ids

    def _is_mock_backed(self) -> bool:
        if isinstance(self._client, MockLLMClient):
            return True
        if self._router is not None and self._router.custom_clients is not None:
            return True
        return False

    def invalidate_health_cache(self) -> None:
        with self._health_lock:
            self._health_cache = None

    def _is_available(self) -> bool:
        if self._available_override is not None:
            return bool(self._available_override)
        if self._is_mock_backed():
            return True
        now = time.monotonic()
        with self._health_lock:
            if self._health_cache is not None and (now - self._health_cache[0]) < 3.0:
                return self._health_cache[1]
        ok = False
        if isinstance(self._client, LMStudioClient):
            ok = self._client.check_health(timeout=0.4)
        else:
            ok = LMStudioClient().check_health(timeout=0.4)
        with self._health_lock:
            self._health_cache = (now, ok)
        return ok

    def status(self) -> ProviderStatus:
        return ProviderStatus.READY_LOCAL if self._is_available() else ProviderStatus.UNAVAILABLE

    @staticmethod
    def _capability_for_id(mid: str) -> ModelCapability:
        lower = mid.lower()
        if "7b" in lower or "8b" in lower or "coder" in lower:
            return ModelCapability(
                model_id=mid,
                provider="lmstudio",
                context_window=8192,
                supports_tools=True,
                supports_streaming=True,
                is_local=True,
                strengths=("coding", "architecture", "sensitive_analysis", "general"),
                estimated_vram_mb=5100.0,
                estimated_ram_mb=5600.0,
                latency_tier="medium",
            )
        if "4b" in lower or "3b" in lower or "1.5b" in lower:
            return ModelCapability(
                model_id=mid,
                provider="lmstudio",
                context_window=8192,
                supports_tools=True,
                supports_streaming=True,
                is_local=True,
                strengths=("simple", "general", "sensitive_analysis"),
                estimated_vram_mb=4400.0,
                estimated_ram_mb=4600.0,
                latency_tier="fast",
            )
        return ModelCapability(
            model_id=mid,
            provider="lmstudio",
            context_window=8192,
            supports_tools=True,
            supports_streaming=True,
            is_local=True,
            strengths=("general", "sensitive_analysis"),
            estimated_vram_mb=4800.0,
            estimated_ram_mb=5120.0,
            latency_tier="medium",
        )

    def list_models(self) -> tuple[ModelCapability, ...]:
        if isinstance(self._client, LMStudioClient) and not self._is_mock_backed() and self._is_available():
            try:
                live_ids = [m for m in self._client.list_models(timeout=1.0) if "embed" not in m.lower()]
                if live_ids:
                    self._live_loaded_ids = set(live_ids)
                    return tuple(self._capability_for_id(mid) for mid in live_ids)
            except Exception:
                pass
        return (
            self._capability_for_id("qwen/qwen3.5-4b"),
            self._capability_for_id("qwen2.5-coder-7b-instruct"),
        )

    def invoke_stream(self, request: ModelRequest, *, model: str) -> Iterator[dict[str, Any]]:
        """Yield live stream events ({type: reasoning|content|done}) from LM Studio or mock client."""
        if request.cancel_event is not None and request.cancel_event.is_set():
            raise ProviderError("LM Studio request cancelled.", error_kind="cancelled", retryable=False)
        if not self._is_available():
            raise ProviderError("LM Studio local provider is unavailable (NOT_AVAILABLE).", error_kind="network", retryable=True)
        eff_max_tokens = resolve_reasoning_max_tokens(
            request.max_tokens,
            reasoning_effort=request.reasoning_effort,
            fast_mode=request.fast_mode,
        )
        try:
            if self._client is not None:
                if hasattr(self._client, "iter_generate_stream"):
                    if isinstance(self._client, LMStudioClient):
                        yield from self._client.iter_generate_stream(
                            request.prompt,
                            system_prompt=request.system_prompt,
                            cancel_event=request.cancel_event,
                            model_override=model,
                            max_tokens_override=eff_max_tokens,
                            fast_mode=request.fast_mode,
                            reasoning_effort=request.reasoning_effort,
                            temperature=request.temperature,
                            images=request.images or None,
                            messages_override=request.messages or None,
                            tools=request.tools or None,
                        )
                    else:
                        yield from self._client.iter_generate_stream(
                            request.prompt,
                            system_prompt=request.system_prompt,
                            cancel_event=request.cancel_event,
                            model_override=model,
                            max_tokens_override=eff_max_tokens,
                        )
                    return
                if isinstance(self._client, MockLLMClient):
                    text = self._client.generate(
                        request.prompt,
                        system_prompt=request.system_prompt,
                        tools=request.tools or None,
                        messages_override=request.messages or None,
                        reasoning_effort=request.reasoning_effort,
                        temperature=request.temperature,
                        images=request.images or None,
                    )
                    mock_tcs = getattr(self._client, "last_tool_calls", None) or []
                    if mock_tcs:
                        yield {"type": "tool_calls", "tool_calls": list(mock_tcs)}
                else:
                    text = self._client.generate(request.prompt, system_prompt=request.system_prompt)
                used_model = self._client.model_name
                if text:
                    parts = re.findall(r"\S+\s*", text) or [text]
                    for part in parts:
                        if request.cancel_event is not None and request.cancel_event.is_set():
                            raise ProviderError("LM Studio request cancelled.", error_kind="cancelled", retryable=False)
                        yield {"type": "content", "text": part}
                yield {"type": "done", "model": used_model, "usage": getattr(self._client, "last_usage", None) or {}}
                return
            client = LMStudioClient(model=model, max_tokens=eff_max_tokens)
            yield from client.iter_generate_stream(
                request.prompt,
                system_prompt=request.system_prompt,
                cancel_event=request.cancel_event,
                model_override=model,
                max_tokens_override=eff_max_tokens,
                fast_mode=request.fast_mode,
                reasoning_effort=request.reasoning_effort,
                temperature=request.temperature,
                images=request.images or None,
                messages_override=request.messages or None,
                tools=request.tools or None,
            )
        except LLMClientError as exc:
            low = str(exc).lower()
            err_kind = "timeout" if ("zaman aşım" in low or "timeout" in low) else "network"
            raise ProviderError(f"LM Studio local error: {exc}", error_kind=err_kind, retryable=True) from exc

    def invoke(self, request: ModelRequest, *, model: str) -> ModelResponse:
        if request.cancel_event is not None and request.cancel_event.is_set():
            raise ProviderError("LM Studio request cancelled.", error_kind="cancelled", retryable=False)
        if not self._is_available():
            raise ProviderError("LM Studio local provider is unavailable (NOT_AVAILABLE).", error_kind="network", retryable=True)
        started = time.perf_counter()
        stream_events: tuple[StreamEvent, ...] = ()
        is_mock = self._is_mock_backed()
        eff_max_tokens = resolve_reasoning_max_tokens(
            request.max_tokens,
            reasoning_effort=request.reasoning_effort,
            fast_mode=request.fast_mode,
        )
        raw_tool_calls: list[dict[str, Any]] = []
        reasoning_content = ""
        try:
            if self._client is not None:
                if request.stream and isinstance(self._client, LMStudioClient):
                    text, chunks, usage_raw = self._client.generate_stream(
                        request.prompt,
                        system_prompt=request.system_prompt,
                        cancel_event=request.cancel_event,
                        model_override=model,
                        max_tokens_override=eff_max_tokens,
                        fast_mode=request.fast_mode,
                        reasoning_effort=request.reasoning_effort,
                        temperature=request.temperature,
                        images=request.images or None,
                        messages_override=request.messages or None,
                    )
                    usage = usage_raw or {}
                    reasoning_content = str(getattr(self._client, "last_reasoning_content", "") or "")
                    stream_events = tuple(StreamEvent(event_type="lmstudio.delta", delta=c) for c in chunks)
                    used_model = model or self._client.model_name
                elif isinstance(self._client, LMStudioClient):
                    text = self._client.generate(
                        request.prompt,
                        system_prompt=request.system_prompt,
                        model_override=model,
                        max_tokens_override=eff_max_tokens,
                        fast_mode=request.fast_mode,
                        reasoning_effort=request.reasoning_effort,
                        temperature=request.temperature,
                        images=request.images or None,
                        messages_override=request.messages or None,
                        tools=request.tools or None,
                    )
                    usage = self._client.last_usage or {}
                    reasoning_content = str(getattr(self._client, "last_reasoning_content", "") or "")
                    raw_tool_calls = list(getattr(self._client, "last_tool_calls", None) or [])
                    used_model = model or self._client.model_name
                elif isinstance(self._client, MockLLMClient):
                    text = self._client.generate(
                        request.prompt,
                        system_prompt=request.system_prompt,
                        tools=request.tools or None,
                        messages_override=request.messages or None,
                        reasoning_effort=request.reasoning_effort,
                        temperature=request.temperature,
                        images=request.images or None,
                    )
                    usage = getattr(self._client, "last_usage", None) or {}
                    raw_tool_calls = list(getattr(self._client, "last_tool_calls", None) or [])
                    used_model = self._client.model_name
                else:
                    text = self._client.generate(request.prompt, system_prompt=request.system_prompt)
                    usage = getattr(self._client, "last_usage", None) or {}
                    used_model = self._client.model_name
            elif self._router is not None:
                text = self._router.generate(request.role, request.prompt, system_prompt=request.system_prompt)
                meta = self._router.last_call_meta or {}
                usage = {
                    "prompt_tokens": meta.get("prompt_tokens") or 0,
                    "completion_tokens": meta.get("completion_tokens") or 0,
                    "total_tokens": meta.get("total_tokens") or 0,
                }
                used_model = str(meta.get("model_name") or model)
            else:
                client = LMStudioClient(model=model, max_tokens=eff_max_tokens)
                if request.stream:
                    text, chunks, usage_raw = client.generate_stream(
                        request.prompt,
                        system_prompt=request.system_prompt,
                        cancel_event=request.cancel_event,
                        model_override=model,
                        max_tokens_override=eff_max_tokens,
                        fast_mode=request.fast_mode,
                        reasoning_effort=request.reasoning_effort,
                        temperature=request.temperature,
                        images=request.images or None,
                    )
                    usage = usage_raw or {}
                    reasoning_content = str(getattr(client, "last_reasoning_content", "") or "")
                    stream_events = tuple(StreamEvent(event_type="lmstudio.delta", delta=c) for c in chunks)
                else:
                    text = client.generate(
                        request.prompt,
                        system_prompt=request.system_prompt,
                        model_override=model,
                        max_tokens_override=eff_max_tokens,
                        fast_mode=request.fast_mode,
                        reasoning_effort=request.reasoning_effort,
                        temperature=request.temperature,
                        images=request.images or None,
                        messages_override=request.messages or None,
                        tools=request.tools or None,
                    )
                    usage = client.last_usage or {}
                    reasoning_content = str(getattr(client, "last_reasoning_content", "") or "")
                    raw_tool_calls = list(getattr(client, "last_tool_calls", None) or [])
                used_model = client.model_name
        except LLMClientError as exc:
            msg = str(exc)
            lower = msg.lower()
            if "thinking_budget_exhausted" in lower:
                raise ProviderError(msg, error_kind="thinking_budget_exhausted", retryable=False) from exc
            if "404" in lower or "bulunamadı" in lower:
                raise ProviderError(msg, error_kind="model_not_found", retryable=False) from exc
            if "zaman aşımı" in lower or "timeout" in lower:
                raise ProviderError(msg, error_kind="timeout", retryable=True) from exc
            if "iptal" in lower or "cancel" in lower:
                raise ProviderError(msg, error_kind="cancelled", retryable=False) from exc
            raise ProviderError(msg, error_kind="network", retryable=True) from exc
        except RuntimeError as exc:
            raise ProviderError(str(exc), error_kind="provider_error", retryable=False) from exc

        elapsed = round(time.perf_counter() - started, 4)
        p_tok = int(usage.get("prompt_tokens") or 0)
        c_tok = int(usage.get("completion_tokens") or 0)
        t_tok = int(usage.get("total_tokens") or (p_tok + c_tok))
        client_metrics = getattr(self._client, "last_metrics", None) if self._client is not None else None
        if not isinstance(client_metrics, dict):
            client_metrics = {}
        ttft_ms = client_metrics.get("ttft_ms")
        if ttft_ms is None:
            ttft_ms = round(max(0.0, elapsed * 1000.0), 1)
        tps = client_metrics.get("tokens_per_sec")
        if tps is None and c_tok > 0:
            tps = round(c_tok / max(0.05, elapsed), 1)
        parsed_tcs = tuple(
            ToolCall(
                call_id=str(tc.get("id") or f"call_{idx + 1}"),
                name=str(tc.get("name") or ""),
                arguments=tc.get("arguments") if isinstance(tc.get("arguments"), dict) else {},
            )
            for idx, tc in enumerate(raw_tool_calls)
            if tc.get("name")
        )
        return ModelResponse(
            provider="lmstudio",
            model=used_model,
            text=text,
            tool_calls=parsed_tcs,
            stream_events=stream_events,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            total_tokens=t_tok,
            estimated_cost_usd=0.0,
            latency_sec=elapsed,
            is_cloud=False,
            live_verified=not is_mock,
            reasoning_content=reasoning_content,
            ttft_ms=ttft_ms,
            tokens_per_sec=tps,
            context_window=self._capability_for_id(used_model).context_window,
        )


class LlamaServerAdapter(BaseModelProvider):
    """Embedded `llama-server` (llama.cpp) local provider adapter (OpenAI-compatible localhost HTTP/SSE)."""

    provider_name = "llama_server"
    is_cloud = False

    def __init__(
        self,
        *,
        runtime_manager: Any | None = None,
        base_url: str = "http://127.0.0.1:1235/v1/chat/completions",
        llm_client: LLMClient | None = None,
        available: bool | None = None,
    ) -> None:
        self._runtime = runtime_manager
        self._base_url = base_url
        self._client = llm_client
        self._available_override = available
        self._health_cache: tuple[float, bool] | None = None
        self._health_lock = threading.Lock()
        self._live_loaded_ids: set[str] = set()

    def _effective_client(self, *, model: str | None = None, max_tokens: int = 2048) -> LMStudioClient:
        if isinstance(self._client, LMStudioClient):
            return self._client
        url = self._runtime.chat_completions_url if self._runtime is not None else self._base_url
        eff_model = model or (self._runtime.active_model_alias if self._runtime is not None else None) or "local-gguf"
        return LMStudioClient(base_url=url, model=eff_model, timeout=120.0, max_tokens=max_tokens)

    def invalidate_health_cache(self) -> None:
        with self._health_lock:
            self._health_cache = None

    def is_model_loaded(self, model_id: str) -> bool:
        if self._runtime is not None and self._runtime.active_model_alias == model_id:
            return True
        return model_id in self._live_loaded_ids

    def _is_available(self) -> bool:
        if self._available_override is not None:
            return bool(self._available_override)
        if self._runtime is None and isinstance(self._client, MockLLMClient):
            return True
        now = time.monotonic()
        with self._health_lock:
            if self._health_cache is not None and (now - self._health_cache[0]) < 3.0:
                return self._health_cache[1]
        if self._runtime is not None:
            ok = bool(self._runtime.check_health(timeout=0.35))
        else:
            ok = self._effective_client().check_health(timeout=0.35)
        with self._health_lock:
            self._health_cache = (now, ok)
        return ok

    def status(self) -> ProviderStatus:
        return ProviderStatus.READY_LOCAL if self._is_available() else ProviderStatus.UNAVAILABLE

    def list_models(self) -> tuple[ModelCapability, ...]:
        alias = self._runtime.active_model_alias if self._runtime is not None else None
        if self._is_available():
            try:
                if not isinstance(self._client, MockLLMClient):
                    live_ids = [m for m in self._effective_client().list_models(timeout=0.8) if "embed" not in m.lower()]
                    ordered_ids: list[str] = []
                    if alias:
                        ordered_ids.append(alias)
                    for mid in live_ids:
                        if mid not in ordered_ids:
                            ordered_ids.append(mid)
                    if ordered_ids:
                        self._live_loaded_ids = set(ordered_ids)
                        return tuple(
                            replace(LMStudioAdapter._capability_for_id(mid), provider="llama_server")
                            for mid in ordered_ids
                        )
            except Exception:
                pass
        if alias:
            self._live_loaded_ids = {alias}
            return (replace(LMStudioAdapter._capability_for_id(alias), provider="llama_server"),)
        if isinstance(self._client, MockLLMClient):
            return (replace(LMStudioAdapter._capability_for_id(self._client.model_name), provider="llama_server"),)
        return ()

    def invoke_stream(self, request: ModelRequest, *, model: str) -> Iterator[dict[str, Any]]:
        if request.cancel_event is not None and request.cancel_event.is_set():
            raise ProviderError("Embedded llama-server request cancelled.", error_kind="cancelled", retryable=False)
        if not self._is_available():
            raise ProviderError("Embedded llama-server is unavailable.", error_kind="network", retryable=True)
        eff_max_tokens = resolve_reasoning_max_tokens(
            request.max_tokens,
            reasoning_effort=request.reasoning_effort,
            fast_mode=request.fast_mode,
        )
        try:
            if isinstance(self._client, MockLLMClient):
                text = self._client.generate(
                    request.prompt,
                    system_prompt=request.system_prompt,
                    tools=request.tools or None,
                    messages_override=request.messages or None,
                    reasoning_effort=request.reasoning_effort,
                    temperature=request.temperature,
                    images=request.images or None,
                )
                mock_tcs = getattr(self._client, "last_tool_calls", None) or []
                if mock_tcs:
                    yield {"type": "tool_calls", "tool_calls": list(mock_tcs)}
                if text:
                    for part in (re.findall(r"\S+\s*", text) or [text]):
                        yield {"type": "content", "text": part}
                yield {"type": "done", "model": model or self._client.model_name, "usage": getattr(self._client, "last_usage", None) or {}}
                return
            client = self._effective_client(model=model, max_tokens=eff_max_tokens)
            yield from client.iter_generate_stream(
                request.prompt,
                system_prompt=request.system_prompt,
                cancel_event=request.cancel_event,
                model_override=model,
                max_tokens_override=eff_max_tokens,
                fast_mode=request.fast_mode,
                reasoning_effort=request.reasoning_effort,
                temperature=request.temperature,
                images=request.images or None,
                messages_override=request.messages or None,
                tools=request.tools or None,
            )
        except LLMClientError as exc:
            low = str(exc).lower()
            err_kind = "timeout" if ("zaman aşım" in low or "timeout" in low) else "network"
            raise ProviderError(f"llama-server error: {exc}", error_kind=err_kind, retryable=True) from exc

    def invoke(self, request: ModelRequest, *, model: str) -> ModelResponse:
        if request.cancel_event is not None and request.cancel_event.is_set():
            raise ProviderError("Embedded llama-server request cancelled.", error_kind="cancelled", retryable=False)
        if not self._is_available():
            raise ProviderError("Embedded llama-server is unavailable.", error_kind="network", retryable=True)
        started = time.perf_counter()
        eff_max_tokens = resolve_reasoning_max_tokens(
            request.max_tokens,
            reasoning_effort=request.reasoning_effort,
            fast_mode=request.fast_mode,
        )
        is_mock = isinstance(self._client, MockLLMClient)
        stream_events: tuple[StreamEvent, ...] = ()
        raw_tool_calls: list[dict[str, Any]] = []
        reasoning_content = ""
        try:
            if is_mock and self._client is not None:
                text = self._client.generate(
                    request.prompt,
                    system_prompt=request.system_prompt,
                    tools=request.tools or None,
                    messages_override=request.messages or None,
                    reasoning_effort=request.reasoning_effort,
                    temperature=request.temperature,
                    images=request.images or None,
                )
                usage: dict[str, int] = getattr(self._client, "last_usage", None) or {}
                raw_tool_calls = list(getattr(self._client, "last_tool_calls", None) or [])
                used_model = model or self._client.model_name
            else:
                client = self._effective_client(model=model, max_tokens=eff_max_tokens)
                if request.stream:
                    text, chunks, usage_raw = client.generate_stream(
                        request.prompt,
                        system_prompt=request.system_prompt,
                        cancel_event=request.cancel_event,
                        model_override=model,
                        max_tokens_override=eff_max_tokens,
                        fast_mode=request.fast_mode,
                        reasoning_effort=request.reasoning_effort,
                        temperature=request.temperature,
                        images=request.images or None,
                        messages_override=request.messages or None,
                    )
                    usage = usage_raw or {}
                    reasoning_content = str(getattr(client, "last_reasoning_content", "") or "")
                    stream_events = tuple(StreamEvent(event_type="llama_server.delta", delta=c) for c in chunks)
                else:
                    text = client.generate(
                        request.prompt,
                        system_prompt=request.system_prompt,
                        model_override=model,
                        max_tokens_override=eff_max_tokens,
                        fast_mode=request.fast_mode,
                        reasoning_effort=request.reasoning_effort,
                        temperature=request.temperature,
                        images=request.images or None,
                        messages_override=request.messages or None,
                        tools=request.tools or None,
                    )
                    usage = client.last_usage or {}
                    reasoning_content = str(getattr(client, "last_reasoning_content", "") or "")
                    raw_tool_calls = list(getattr(client, "last_tool_calls", None) or [])
                used_model = model or client.model_name
        except LLMClientError as exc:
            low = str(exc).lower()
            err_kind = "timeout" if ("zaman aşım" in low or "timeout" in low) else "network"
            raise ProviderError(f"llama-server error: {exc}", error_kind=err_kind, retryable=True) from exc

        elapsed = round(time.perf_counter() - started, 4)
        p_tok = int(usage.get("prompt_tokens") or 0)
        c_tok = int(usage.get("completion_tokens") or 0)
        t_tok = int(usage.get("total_tokens") or (p_tok + c_tok))
        rt_ctx = int(getattr(self._runtime, "ctx_size", 0) or 0) if self._runtime is not None else 0
        eff_ctx = rt_ctx or LMStudioAdapter._capability_for_id(used_model).context_window
        ttft_ms = round(max(0.0, elapsed * 1000.0), 1)
        tps = round(c_tok / max(0.05, elapsed), 1) if c_tok > 0 else None
        if not is_mock and "client" in locals():
            cm = getattr(client, "last_metrics", None)
            if isinstance(cm, dict):
                if cm.get("ttft_ms") is not None:
                    ttft_ms = float(cm["ttft_ms"])
                if cm.get("tokens_per_sec") is not None:
                    tps = float(cm["tokens_per_sec"])
        parsed_tcs = tuple(
            ToolCall(
                call_id=str(tc.get("id") or f"call_{idx + 1}"),
                name=str(tc.get("name") or ""),
                arguments=tc.get("arguments") if isinstance(tc.get("arguments"), dict) else {},
            )
            for idx, tc in enumerate(raw_tool_calls)
            if tc.get("name")
        )
        return ModelResponse(
            provider=self.provider_name,
            model=used_model,
            text=text,
            tool_calls=parsed_tcs,
            stream_events=stream_events,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            total_tokens=t_tok,
            estimated_cost_usd=0.0,
            latency_sec=elapsed,
            is_cloud=False,
            live_verified=not is_mock,
            reasoning_content=reasoning_content,
            ttft_ms=ttft_ms,
            tokens_per_sec=tps,
            context_window=eff_ctx,
        )


class OllamaAdapter(BaseModelProvider):
    """Local Ollama provider adapter (127.0.0.1:11434 OpenAI-compatible /v1/chat/completions + /api/tags)."""

    provider_name = "ollama"
    is_cloud = False

    def __init__(
        self,
        *,
        base_origin: str = "http://127.0.0.1:11434",
        llm_client: LLMClient | None = None,
        available: bool | None = None,
        tags_fetcher: Callable[[str, float], list[str]] | None = None,
    ) -> None:
        self._base_origin = base_origin.rstrip("/")
        self._client = llm_client
        self._available_override = available
        self._tags_fetcher = tags_fetcher
        self._health_cache: tuple[float, bool] | None = None
        self._health_lock = threading.Lock()
        self._live_loaded_ids: set[str] = set()

    @property
    def chat_url(self) -> str:
        return f"{self._base_origin}/v1/chat/completions"

    def invalidate_health_cache(self) -> None:
        with self._health_lock:
            self._health_cache = None

    def _fetch_ollama_models(self, timeout: float = 0.6) -> list[str]:
        if self._tags_fetcher is not None:
            return list(self._tags_fetcher(self._base_origin, timeout))
        opener = urllib.request.build_opener(_NoRedirectHandler(), urllib.request.ProxyHandler({}))
        req = urllib.request.Request(f"{self._base_origin}/api/tags", method="GET")
        with opener.open(req, timeout=timeout) as resp:
            if not (200 <= int(getattr(resp, "status", 200)) < 300):
                return []
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        out: list[str] = []
        for item in data.get("models") or []:
            if isinstance(item, dict) and item.get("name"):
                name = str(item["name"]).strip()
                if name and "embed" not in name.lower():
                    out.append(name)
        return out

    def _is_available(self) -> bool:
        if self._available_override is not None:
            return bool(self._available_override)
        if isinstance(self._client, MockLLMClient):
            return True
        now = time.monotonic()
        with self._health_lock:
            if self._health_cache is not None and (now - self._health_cache[0]) < 3.0:
                return self._health_cache[1]
        ok = False
        try:
            models = self._fetch_ollama_models(timeout=0.35)
            self._live_loaded_ids = set(models)
            ok = len(models) > 0
        except Exception:
            ok = False
        with self._health_lock:
            self._health_cache = (now, ok)
        return ok

    def status(self) -> ProviderStatus:
        return ProviderStatus.READY_LOCAL if self._is_available() else ProviderStatus.UNAVAILABLE

    def list_models(self) -> tuple[ModelCapability, ...]:
        if isinstance(self._client, MockLLMClient):
            return (replace(LMStudioAdapter._capability_for_id(self._client.model_name), provider="ollama"),)
        if self._is_available():
            ids = sorted(self._live_loaded_ids)
            if not ids:
                try:
                    ids = self._fetch_ollama_models(timeout=0.8)
                    self._live_loaded_ids = set(ids)
                except Exception:
                    ids = []
            if ids:
                return tuple(
                    replace(LMStudioAdapter._capability_for_id(mid), provider="ollama")
                    for mid in ids
                )
        return ()

    def _effective_client(self, *, model: str, max_tokens: int) -> LMStudioClient:
        if isinstance(self._client, LMStudioClient):
            return self._client
        return LMStudioClient(base_url=self.chat_url, model=model, max_tokens=max_tokens)

    def invoke_stream(self, request: ModelRequest, *, model: str) -> Iterator[dict[str, Any]]:
        if request.cancel_event is not None and request.cancel_event.is_set():
            raise ProviderError("Ollama request cancelled.", error_kind="cancelled", retryable=False)
        if not self._is_available():
            raise ProviderError("Ollama local provider is unavailable.", error_kind="network", retryable=True)
        eff_max_tokens = resolve_reasoning_max_tokens(
            request.max_tokens,
            reasoning_effort=request.reasoning_effort,
            fast_mode=request.fast_mode,
        )
        try:
            if isinstance(self._client, MockLLMClient):
                text = self._client.generate(
                    request.prompt,
                    system_prompt=request.system_prompt,
                    tools=request.tools or None,
                    messages_override=request.messages or None,
                    reasoning_effort=request.reasoning_effort,
                    temperature=request.temperature,
                    images=request.images or None,
                )
                for part in (re.findall(r"\S+\s*", text) or [text]):
                    yield {"type": "content", "text": part}
                yield {"type": "done", "model": model or self._client.model_name, "usage": {}}
                return
            client = self._effective_client(model=model, max_tokens=eff_max_tokens)
            yield from client.iter_generate_stream(
                request.prompt,
                system_prompt=request.system_prompt,
                cancel_event=request.cancel_event,
                model_override=model,
                max_tokens_override=eff_max_tokens,
                fast_mode=request.fast_mode,
                reasoning_effort=request.reasoning_effort,
                temperature=request.temperature,
                images=request.images or None,
                messages_override=request.messages or None,
                tools=request.tools or None,
            )
        except LLMClientError as exc:
            raise ProviderError(f"Ollama error: {exc}", error_kind="network", retryable=True) from exc

    def invoke(self, request: ModelRequest, *, model: str) -> ModelResponse:
        if request.cancel_event is not None and request.cancel_event.is_set():
            raise ProviderError("Ollama request cancelled.", error_kind="cancelled", retryable=False)
        if not self._is_available():
            raise ProviderError("Ollama local provider is unavailable.", error_kind="network", retryable=True)
        started = time.perf_counter()
        eff_max_tokens = resolve_reasoning_max_tokens(
            request.max_tokens,
            reasoning_effort=request.reasoning_effort,
            fast_mode=request.fast_mode,
        )
        is_mock = isinstance(self._client, MockLLMClient)
        stream_events: tuple[StreamEvent, ...] = ()
        reasoning_content = ""
        try:
            if is_mock and self._client is not None:
                text = self._client.generate(
                    request.prompt,
                    system_prompt=request.system_prompt,
                    tools=request.tools or None,
                    messages_override=request.messages or None,
                    reasoning_effort=request.reasoning_effort,
                    temperature=request.temperature,
                    images=request.images or None,
                )
                usage: dict[str, int] = {}
                used_model = model or self._client.model_name
            else:
                client = self._effective_client(model=model, max_tokens=eff_max_tokens)
                if request.stream:
                    text, chunks, usage_raw = client.generate_stream(
                        request.prompt,
                        system_prompt=request.system_prompt,
                        cancel_event=request.cancel_event,
                        model_override=model,
                        max_tokens_override=eff_max_tokens,
                        fast_mode=request.fast_mode,
                        reasoning_effort=request.reasoning_effort,
                        temperature=request.temperature,
                        images=request.images or None,
                        messages_override=request.messages or None,
                    )
                    usage = usage_raw or {}
                    reasoning_content = str(getattr(client, "last_reasoning_content", "") or "")
                    stream_events = tuple(StreamEvent(event_type="ollama.delta", delta=c) for c in chunks)
                else:
                    text = client.generate(
                        request.prompt,
                        system_prompt=request.system_prompt,
                        model_override=model,
                        max_tokens_override=eff_max_tokens,
                        fast_mode=request.fast_mode,
                        reasoning_effort=request.reasoning_effort,
                        temperature=request.temperature,
                        images=request.images or None,
                        messages_override=request.messages or None,
                        tools=request.tools or None,
                    )
                    usage = client.last_usage or {}
                    reasoning_content = str(getattr(client, "last_reasoning_content", "") or "")
                used_model = model or client.model_name
        except LLMClientError as exc:
            raise ProviderError(f"Ollama error: {exc}", error_kind="network", retryable=True) from exc

        elapsed = round(time.perf_counter() - started, 4)
        p_tok = int(usage.get("prompt_tokens") or 0)
        c_tok = int(usage.get("completion_tokens") or 0)
        t_tok = int(usage.get("total_tokens") or (p_tok + c_tok))
        return ModelResponse(
            provider=self.provider_name,
            model=used_model,
            text=text,
            stream_events=stream_events,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            total_tokens=t_tok,
            estimated_cost_usd=0.0,
            latency_sec=elapsed,
            is_cloud=False,
            live_verified=not is_mock,
            reasoning_content=reasoning_content,
        )


class _CloudAPIAdapterBase(BaseModelProvider):
    secret_key_name: str
    endpoint_url: str

    def __init__(
        self,
        *,
        vault: SecretVault,
        live_network_allowed: bool = False,
        transport: HttpTransportFn | None = None,
        timeout: float = 30.0,
        privacy_policy: PrivacyPolicyEngine | None = None,
        emergency_stop: EmergencyStopController | None = None,
    ) -> None:
        self._vault = vault
        self._live_network_allowed = bool(live_network_allowed)
        self._transport = transport
        self._timeout = float(timeout)
        self._last_live_ok = False
        self._privacy_policy = privacy_policy
        self._emergency_stop = emergency_stop

    def bind_guards(
        self,
        *,
        privacy_policy: PrivacyPolicyEngine | None = None,
        emergency_stop: EmergencyStopController | None = None,
    ) -> None:
        if privacy_policy is not None:
            self._privacy_policy = privacy_policy
        if emergency_stop is not None:
            self._emergency_stop = emergency_stop

    def _get_api_key(self) -> str:
        key = self._vault.get_secret(self.secret_key_name)
        if not key:
            raise ProviderError(
                f"{self.provider_name} is NOT_CONFIGURED (missing API key '{self.secret_key_name}').",
                error_kind="auth",
                retryable=False,
            )
        _reject_subscription_token(key)
        return key

    def status(self) -> ProviderStatus:
        if not self._vault.has_secret(self.secret_key_name):
            return ProviderStatus.NOT_CONFIGURED
        if self._last_live_ok:
            return ProviderStatus.LIVE_VERIFIED
        return ProviderStatus.CONFIGURED_NOT_LIVE_VERIFIED

    def _assert_egress_guards(self, request: ModelRequest) -> None:
        if request.cancel_event is not None and request.cancel_event.is_set():
            raise ProviderError(f"{self.provider_name} request cancelled.", error_kind="cancelled", retryable=False)
        if self._emergency_stop is not None:
            self._emergency_stop.assert_tool_allowed(f"provider:{self.provider_name}", is_mutating=True)
        if self._privacy_policy is not None and self._privacy_policy.mode == OperatingMode.LOCAL:
            raise ProviderError(
                f"{self.provider_name} blocked: LOCAL operating mode forbids cloud egress.",
                error_kind="policy_blocked",
                retryable=False,
            )

    def _execute_http(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> tuple[int, dict[str, str], str]:
        if self._transport is not None:
            return self._transport(url, headers, payload, self._timeout)
        if self._privacy_policy is None or self._emergency_stop is None:
            raise ProviderError(
                f"{self.provider_name} live network egress requires bound PrivacyPolicyEngine and EmergencyStopController.",
                error_kind="policy_blocked",
                retryable=False,
            )
        if self._privacy_policy.mode == OperatingMode.LOCAL:
            raise ProviderError(
                f"{self.provider_name} live network egress blocked in LOCAL mode.",
                error_kind="policy_blocked",
                retryable=False,
            )
        if not self._live_network_allowed:
            raise ProviderError(
                f"{self.provider_name} live network egress is disabled (live_network_allowed=False).",
                error_kind="policy_blocked",
                retryable=False,
            )
        return _default_http_transport(url, headers, payload, self._timeout)

    def _pick_pricing_cap(self, model: str) -> ModelCapability:
        models = self.list_models()
        for m in models:
            if m.model_id == model:
                return m
        return max(models, key=lambda m: m.input_cost_per_1k + m.output_cost_per_1k)

    @staticmethod
    def _classify_http_error(status_code: int, body: str, provider: str) -> ProviderError:
        if status_code in {401, 403}:
            return ProviderError(f"{provider} authentication failed (HTTP {status_code}).", error_kind="auth", retryable=False)
        if status_code == 429:
            return ProviderError(f"{provider} rate limit exceeded (HTTP 429).", error_kind="rate_limit", retryable=True)
        if status_code >= 500:
            return ProviderError(f"{provider} server error (HTTP {status_code}).", error_kind="server", retryable=True)
        return ProviderError(f"{provider} request error (HTTP {status_code}): {redact_secrets(body[:180])}", error_kind="bad_request", retryable=False)


class OpenAIResponsesAdapter(_CloudAPIAdapterBase):
    """OpenAI Responses API (/v1/responses) adapter with SSE & tool-calling support."""

    provider_name = "openai"
    is_cloud = True
    secret_key_name = "openai_api_key"
    endpoint_url = "https://api.openai.com/v1/responses"

    def list_models(self) -> tuple[ModelCapability, ...]:
        return (
            ModelCapability(
                model_id="gpt-4o-mini",
                provider="openai",
                context_window=128000,
                supports_tools=True,
                supports_streaming=True,
                is_local=False,
                input_cost_per_1k=0.00015,
                output_cost_per_1k=0.0006,
                strengths=("simple", "general", "coding"),
            ),
            ModelCapability(
                model_id="gpt-4o",
                provider="openai",
                context_window=128000,
                supports_tools=True,
                supports_streaming=True,
                supports_vision=True,
                is_local=False,
                input_cost_per_1k=0.0025,
                output_cost_per_1k=0.01,
                strengths=("architecture", "coding", "large_analysis", "independent_review"),
            ),
        )

    def invoke(self, request: ModelRequest, *, model: str) -> ModelResponse:
        self._assert_egress_guards(request)
        key = self._get_api_key()
        started = time.perf_counter()
        messages = []
        if request.system_prompt:
            messages.append({"role": "system", "content": request.system_prompt})
        messages.append({"role": "user", "content": request.prompt})
        payload: dict[str, Any] = {
            "model": model,
            "input": messages,
            "max_output_tokens": request.max_tokens,
            "stream": request.stream,
        }
        if request.tools:
            payload["tools"] = list(request.tools)

        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}
        status_code, _, raw_body = self._execute_http(self.endpoint_url, headers, payload)
        if status_code >= 400:
            raise self._classify_http_error(status_code, raw_body, "openai")

        elapsed = round(time.perf_counter() - started, 4)
        if request.stream:
            text, calls, events, usage = parse_openai_responses_sse(raw_body)
            p_tok, c_tok, t_tok = usage["input_tokens"], usage["output_tokens"], usage["total_tokens"]
        else:
            try:
                data = json.loads(raw_body)
            except json.JSONDecodeError as exc:
                raise ProviderError(f"OpenAI returned invalid JSON: {exc}", error_kind="parse") from exc
            text = str(data.get("output_text") or "")
            rest_text_parts: list[str] = []
            calls_list: list[ToolCall] = []
            for item in data.get("output") or []:
                if not isinstance(item, dict):
                    continue
                if item.get("type") == "function_call":
                    raw_args = item.get("arguments") or "{}"
                    try:
                        args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                    except json.JSONDecodeError:
                        args = {"_raw": str(raw_args)}
                    calls_list.append(
                        ToolCall(call_id=str(item.get("call_id") or ""), name=str(item.get("name") or ""), arguments=args)
                    )
                elif item.get("type") == "message":
                    for blk in item.get("content") or []:
                        if isinstance(blk, dict) and blk.get("type") in {"output_text", "text"}:
                            rest_text_parts.append(str(blk.get("text") or ""))
            if not text and rest_text_parts:
                text = "".join(rest_text_parts)
            calls = tuple(calls_list)
            events = ()
            u = data.get("usage") or {}
            p_tok = int(u.get("input_tokens") or 0)
            c_tok = int(u.get("output_tokens") or 0)
            t_tok = int(u.get("total_tokens") or (p_tok + c_tok))

        live_ok = self._transport is None and self._live_network_allowed
        if live_ok:
            self._last_live_ok = True

        cap = self._pick_pricing_cap(model)
        cost = (p_tok / 1000.0) * cap.input_cost_per_1k + (c_tok / 1000.0) * cap.output_cost_per_1k
        return ModelResponse(
            provider="openai",
            model=model,
            text=text,
            tool_calls=calls,
            stream_events=events,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            total_tokens=t_tok,
            estimated_cost_usd=round(cost, 6),
            latency_sec=elapsed,
            is_cloud=True,
            live_verified=live_ok,
        )


class AnthropicAdapter(_CloudAPIAdapterBase):
    """Anthropic Claude Messages API (/v1/messages) adapter."""

    provider_name = "anthropic"
    is_cloud = True
    secret_key_name = "anthropic_api_key"
    endpoint_url = "https://api.anthropic.com/v1/messages"

    def list_models(self) -> tuple[ModelCapability, ...]:
        return (
            ModelCapability(
                model_id="claude-3-5-haiku-latest",
                provider="anthropic",
                context_window=200000,
                supports_tools=True,
                supports_streaming=True,
                is_local=False,
                input_cost_per_1k=0.0008,
                output_cost_per_1k=0.004,
                strengths=("simple", "general"),
            ),
            ModelCapability(
                model_id="claude-3-7-sonnet-latest",
                provider="anthropic",
                context_window=200000,
                supports_tools=True,
                supports_streaming=True,
                is_local=False,
                input_cost_per_1k=0.003,
                output_cost_per_1k=0.015,
                strengths=("architecture", "coding", "independent_review"),
            ),
        )

    def invoke(self, request: ModelRequest, *, model: str) -> ModelResponse:
        self._assert_egress_guards(request)
        key = self._get_api_key()
        started = time.perf_counter()
        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": request.max_tokens,
            "messages": [{"role": "user", "content": request.prompt}],
        }
        if request.stream:
            payload["stream"] = True
        if request.system_prompt:
            payload["system"] = request.system_prompt
        if request.tools:
            payload["tools"] = list(request.tools)

        headers = {
            "Content-Type": "application/json",
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
        }
        status_code, _, raw_body = self._execute_http(self.endpoint_url, headers, payload)
        if status_code >= 400:
            raise self._classify_http_error(status_code, raw_body, "anthropic")

        if request.stream:
            text, calls, events, usage = parse_anthropic_sse(raw_body)
            p_tok, c_tok = usage["input_tokens"], usage["output_tokens"]
        else:
            try:
                data = json.loads(raw_body)
            except json.JSONDecodeError as exc:
                raise ProviderError(f"Anthropic returned invalid JSON: {exc}", error_kind="parse") from exc
            text_parts: list[str] = []
            calls_list: list[ToolCall] = []
            for blk in data.get("content") or []:
                if isinstance(blk, dict):
                    if blk.get("type") == "text":
                        text_parts.append(str(blk.get("text") or ""))
                    elif blk.get("type") == "tool_use":
                        calls_list.append(
                            ToolCall(
                                call_id=str(blk.get("id") or ""),
                                name=str(blk.get("name") or ""),
                                arguments=dict(blk.get("input") or {}),
                            )
                        )
            text = "".join(text_parts)
            calls = tuple(calls_list)
            events = ()
            u = data.get("usage") or {}
            p_tok = int(u.get("input_tokens") or 0)
            c_tok = int(u.get("output_tokens") or 0)

        live_ok = self._transport is None and self._live_network_allowed
        if live_ok:
            self._last_live_ok = True

        cap = self._pick_pricing_cap(model)
        cost = (p_tok / 1000.0) * cap.input_cost_per_1k + (c_tok / 1000.0) * cap.output_cost_per_1k
        return ModelResponse(
            provider="anthropic",
            model=model,
            text=text,
            tool_calls=calls,
            stream_events=events,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            total_tokens=p_tok + c_tok,
            estimated_cost_usd=round(cost, 6),
            latency_sec=round(time.perf_counter() - started, 4),
            is_cloud=True,
            live_verified=live_ok,
        )


class GeminiAdapter(_CloudAPIAdapterBase):
    """Google Gemini API adapter."""

    provider_name = "gemini"
    is_cloud = True
    secret_key_name = "gemini_api_key"
    endpoint_url = "https://generativelanguage.googleapis.com/v1beta/models"

    def list_models(self) -> tuple[ModelCapability, ...]:
        return (
            ModelCapability(
                model_id="gemini-2.5-flash",
                provider="gemini",
                context_window=1000000,
                supports_tools=True,
                supports_streaming=True,
                supports_vision=True,
                is_local=False,
                input_cost_per_1k=0.00015,
                output_cost_per_1k=0.0006,
                strengths=("simple", "general", "large_analysis"),
            ),
            ModelCapability(
                model_id="gemini-2.5-pro",
                provider="gemini",
                context_window=1000000,
                supports_tools=True,
                supports_streaming=True,
                supports_vision=True,
                is_local=False,
                input_cost_per_1k=0.00125,
                output_cost_per_1k=0.005,
                strengths=("architecture", "coding", "large_analysis", "independent_review"),
            ),
        )

    def invoke(self, request: ModelRequest, *, model: str) -> ModelResponse:
        self._assert_egress_guards(request)
        if not _SAFE_MODEL_ID_RE.match(model):
            raise ProviderError(f"Invalid Gemini model identifier: {model!r}", error_kind="bad_request", retryable=False)
        key = self._get_api_key()
        started = time.perf_counter()
        action = "streamGenerateContent?alt=sse" if request.stream else "generateContent"
        url = f"{self.endpoint_url}/{model}:{action}"
        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": request.prompt}]}],
            "generationConfig": {"maxOutputTokens": request.max_tokens},
        }
        if request.system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": request.system_prompt}]}
        if request.tools:
            decls = []
            for t in request.tools:
                if isinstance(t, dict):
                    fn = t.get("function") if isinstance(t.get("function"), dict) else t
                    decls.append(
                        {
                            "name": str(fn.get("name") or "tool"),
                            "description": str(fn.get("description") or ""),
                            "parameters": dict(fn.get("parameters") or {"type": "object", "properties": {}}),
                        }
                    )
            if decls:
                payload["tools"] = [{"functionDeclarations": decls}]

        headers = {"Content-Type": "application/json", "x-goog-api-key": key}
        status_code, _, raw_body = self._execute_http(url, headers, payload)
        if status_code >= 400:
            raise self._classify_http_error(status_code, raw_body, "gemini")

        if request.stream:
            text, calls, events, usage = parse_gemini_sse(raw_body)
            p_tok, c_tok, t_tok = usage["input_tokens"], usage["output_tokens"], usage["total_tokens"]
        else:
            try:
                data = json.loads(raw_body)
            except json.JSONDecodeError as exc:
                raise ProviderError(f"Gemini returned invalid JSON: {exc}", error_kind="parse") from exc
            text_parts: list[str] = []
            calls_list: list[ToolCall] = []
            for cand in data.get("candidates") or []:
                content = cand.get("content") or {}
                for part in content.get("parts") or []:
                    if isinstance(part, dict):
                        if "text" in part:
                            text_parts.append(str(part["text"]))
                        elif "functionCall" in part:
                            fc = part["functionCall"]
                            calls_list.append(
                                ToolCall(call_id=str(fc.get("name") or "fc"), name=str(fc.get("name") or ""), arguments=dict(fc.get("args") or {}))
                            )
            text = "".join(text_parts)
            calls = tuple(calls_list)
            events = ()
            meta = data.get("usageMetadata") or {}
            p_tok = int(meta.get("promptTokenCount") or 0)
            c_tok = int(meta.get("candidatesTokenCount") or 0)
            t_tok = int(meta.get("totalTokenCount") or (p_tok + c_tok))

        live_ok = self._transport is None and self._live_network_allowed
        if live_ok:
            self._last_live_ok = True

        cap = self._pick_pricing_cap(model)
        cost = (p_tok / 1000.0) * cap.input_cost_per_1k + (c_tok / 1000.0) * cap.output_cost_per_1k
        return ModelResponse(
            provider="gemini",
            model=model,
            text=text,
            tool_calls=calls,
            stream_events=events,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            total_tokens=t_tok,
            estimated_cost_usd=round(cost, 6),
            latency_sec=round(time.perf_counter() - started, 4),
            is_cloud=True,
            live_verified=live_ok,
        )


class ModelGateway:
    """Central privacy-, budget-, and hardware-aware model routing & execution gateway."""

    def __init__(
        self,
        *,
        privacy_policy: PrivacyPolicyEngine,
        budget_manager: BudgetManager,
        emergency_stop: EmergencyStopController,
        event_logger: StructuredLogger | None = None,
        metrics_store: AgentMetricsStore | None = None,
        telemetry: Any | None = None,
        hardware_snapshot_provider: Callable[[], PCHealthSnapshot | None] | None = None,
        resource_policy: ResourceRoutingPolicy | None = None,
        settings_path: Path | None = None,
    ) -> None:
        if not isinstance(privacy_policy, PrivacyPolicyEngine):
            raise TypeError("ModelGateway requires a valid PrivacyPolicyEngine (fail-closed).")
        if not isinstance(budget_manager, BudgetManager):
            raise TypeError("ModelGateway requires a valid BudgetManager (fail-closed).")
        if not isinstance(emergency_stop, EmergencyStopController):
            raise TypeError("ModelGateway requires a valid EmergencyStopController (fail-closed).")
        self.privacy_policy = privacy_policy
        self.budget_manager = budget_manager
        self.emergency_stop = emergency_stop
        self.event_logger = event_logger
        self.metrics_store = metrics_store
        self.telemetry = telemetry
        self._hardware_snapshot_provider = hardware_snapshot_provider
        self._resource_policy = resource_policy or ResourceRoutingPolicy()
        self._settings_path = Path(settings_path) if settings_path else None
        self._lock = threading.RLock()
        self._providers: dict[str, BaseModelProvider] = {}
        self.auto_routing_enabled: bool = True
        self._routing_history: list[dict[str, Any]] = []
        self._provider_configs: dict[str, dict[str, Any]] = {}
        self._provider_stats: dict[str, dict[str, Any]] = {}
        self._active_local_provider: str | None = None
        self._active_local_model: str | None = None
        self._load_provider_configs()

    def _load_provider_configs(self) -> None:
        if self._settings_path is None or not self._settings_path.exists():
            return
        try:
            raw = json.loads(self._settings_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if isinstance(raw, dict) and isinstance(raw.get("providers"), dict):
            for k, v in raw["providers"].items():
                if isinstance(v, dict):
                    self._provider_configs[str(k)] = {
                        "enabled": bool(v.get("enabled", True)),
                        "preferred_model": v.get("preferred_model"),
                        "allowed_task_types": list(v.get("allowed_task_types") or []),
                        "allowed_data_classes": list(v.get("allowed_data_classes") or []),
                    }

    def _save_provider_configs(self) -> None:
        if self._settings_path is None:
            return
        self._settings_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"schema_version": 1, "providers": self._provider_configs}
        tmp = self._settings_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self._settings_path)

    def _ensure_provider_config(self, provider: str) -> dict[str, Any]:
        with self._lock:
            cfg = self._provider_configs.setdefault(
                provider,
                {
                    "enabled": True,
                    "preferred_model": None,
                    "allowed_task_types": [],
                    "allowed_data_classes": [],
                },
            )
            self._provider_stats.setdefault(
                provider,
                {
                    "request_count": 0,
                    "error_count": 0,
                    "last_error": None,
                    "total_tokens": 0,
                    "total_cost_usd": 0.0,
                    "total_latency_ms": 0.0,
                    "avg_latency_ms": 0.0,
                },
            )
            return cfg

    def set_provider_enabled(self, provider: str, enabled: bool) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("model_gateway_config", is_mutating=True)
        with self._lock:
            cfg = self._ensure_provider_config(provider)
            cfg["enabled"] = bool(enabled)
            self._save_provider_configs()
            return dict(cfg)

    def set_provider_preferences(
        self,
        provider: str,
        *,
        enabled: bool | None = None,
        preferred_model: str | None = None,
        allowed_task_types: Sequence[str] | None = None,
        allowed_data_classes: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("model_gateway_config", is_mutating=True)
        with self._lock:
            cfg = self._ensure_provider_config(provider)
            if enabled is not None:
                cfg["enabled"] = bool(enabled)
            if preferred_model is not None:
                clean_m = preferred_model.strip()
                if clean_m and not _SAFE_MODEL_ID_RE.match(clean_m):
                    raise ValueError(f"Invalid preferred_model: {preferred_model!r}")
                cfg["preferred_model"] = clean_m or None
            if allowed_task_types is not None:
                cfg["allowed_task_types"] = [str(t).strip() for t in allowed_task_types if str(t).strip()]
            if allowed_data_classes is not None:
                cfg["allowed_data_classes"] = [str(d).strip().upper() for d in allowed_data_classes if str(d).strip()]
            self._save_provider_configs()
            return dict(cfg)

    def get_provider_config(self, provider: str) -> dict[str, Any]:
        with self._lock:
            return dict(self._ensure_provider_config(provider))

    def get_routing_history(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._routing_history[-limit:])

    def get_last_routing_decision(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._routing_history[-1]) if self._routing_history else None

    def activate_local_provider(self, provider: str, model_id: str) -> None:
        """Synchronize gateway state to a newly activated local engine & model (e.g. embedded llama_server)."""
        clean_prov = str(provider or "").strip().lower()
        clean_model = str(model_id or "").strip()
        if not clean_prov or not clean_model:
            return
        with self._lock:
            self._active_local_provider = clean_prov
            self._active_local_model = clean_model
            cfg = self._ensure_provider_config(clean_prov)
            cfg["enabled"] = True
            cfg["preferred_model"] = clean_model
            for pname in ("llama_server", "lmstudio", "ollama"):
                prov = self._providers.get(pname)
                if prov is not None and hasattr(prov, "invalidate_health_cache"):
                    prov.invalidate_health_cache()
            # Drop stale routing entries from a different local engine so UI never displays an old model name
            if self._routing_history and self._routing_history[-1].get("provider") != clean_prov:
                self._routing_history.append(
                    {
                        "task_id": "engine_switch",
                        "provider": clean_prov,
                        "model": clean_model,
                        "is_cloud": False,
                        "reason": f"Yerel motor senkronize edildi ({clean_prov}: {clean_model})",
                        "cost_usd": 0.0,
                        "tokens": 0,
                        "latency_sec": 0.0,
                        "hardware_sufficient": True,
                        "hardware_assessment": f"{clean_prov} üzerinde aktif.",
                        "cloud_recommended": False,
                        "egress_permitted": False,
                        "data_class": "NORMAL_PROJECT",
                    }
                )
            elif self._routing_history and self._routing_history[-1].get("model") != clean_model:
                self._routing_history.append(
                    {
                        "task_id": "model_switch",
                        "provider": clean_prov,
                        "model": clean_model,
                        "is_cloud": False,
                        "reason": f"Aktif yerel model güncellendi ({clean_prov}: {clean_model})",
                        "cost_usd": 0.0,
                        "tokens": 0,
                        "latency_sec": 0.0,
                        "hardware_sufficient": True,
                        "hardware_assessment": f"{clean_prov} üzerinde aktif.",
                        "cloud_recommended": False,
                        "egress_permitted": False,
                        "data_class": "NORMAL_PROJECT",
                    }
                )

    def clear_active_local_provider(self, provider: str | None = None) -> None:
        with self._lock:
            if provider is None or self._active_local_provider == provider:
                self._active_local_provider = None
                self._active_local_model = None
            if provider:
                prov = self._providers.get(provider)
                if prov is not None and hasattr(prov, "invalidate_health_cache"):
                    prov.invalidate_health_cache()

    def get_active_local_binding(self) -> tuple[str | None, str | None]:
        with self._lock:
            return self._active_local_provider, self._active_local_model

    def register_provider(self, adapter: BaseModelProvider) -> None:
        if isinstance(adapter, _CloudAPIAdapterBase):
            adapter.bind_guards(privacy_policy=self.privacy_policy, emergency_stop=self.emergency_stop)
        with self._lock:
            self._providers[adapter.provider_name] = adapter
            self._ensure_provider_config(adapter.provider_name)

    def _classify_request(self, request: ModelRequest) -> DataClass:
        parts = [request.prompt]
        if request.system_prompt:
            parts.append(request.system_prompt)
        if request.messages:
            for m in request.messages:
                raw_c = m.get("content")
                if isinstance(raw_c, list):
                    for blk in raw_c:
                        if isinstance(blk, dict) and blk.get("type") == "text":
                            parts.append(str(blk.get("text") or ""))
                elif raw_c is not None:
                    parts.append(str(raw_c))
        if request.tools:
            parts.append(json.dumps(request.tools, ensure_ascii=False))
        combined = "\n".join(parts)
        return self.privacy_policy.classify_data(combined, declared_class=request.data_class)

    def list_providers_status(self) -> list[dict[str, Any]]:
        with self._lock:
            out: list[dict[str, Any]] = []
            for name, prov in self._providers.items():
                cfg = self._ensure_provider_config(name)
                st = dict(self._provider_stats.get(name, {}))
                out.append(
                    {
                        "provider": name,
                        "category": "cloud_llm" if prov.is_cloud else "local_llm",
                        "is_cloud": prov.is_cloud,
                        "enabled": bool(cfg.get("enabled", True)),
                        "preferred_model": cfg.get("preferred_model"),
                        "allowed_task_types": list(cfg.get("allowed_task_types") or []),
                        "allowed_data_classes": list(cfg.get("allowed_data_classes") or []),
                        "status": prov.status().value,
                        "stats": st,
                        "models": [asdict(m) for m in prov.list_models()],
                    }
                )
            return out

    def _assess_local_hardware(
        self,
        cap: ModelCapability,
        *,
        allow_cloud: bool,
        prov: BaseModelProvider | None = None,
    ) -> ResourceRoutingDecision | None:
        if not cap.is_local or self._hardware_snapshot_provider is None:
            return None
        try:
            snap = self._hardware_snapshot_provider()
        except Exception:
            return None
        if snap is None:
            return None
        if isinstance(prov, LlamaServerAdapter) and prov.is_model_loaded(cap.model_id):
            # Model is already loaded in embedded llama-server (including hybrid GPU+RAM offload)
            return ResourceRoutingDecision(
                target="LOCAL",
                local_fit=True,
                reason=f"Model '{cap.model_id}' gömülü llama-server üzerinde zaten yüklü ve hazır.",
            )
        if isinstance(prov, LMStudioAdapter) and prov._is_mock_backed():
            already_resident = prov.is_model_loaded(cap.model_id)
        elif snap.loaded_models:
            already_resident = cap.model_id in snap.loaded_models
        else:
            already_resident = isinstance(prov, LMStudioAdapter) and prov.is_model_loaded(cap.model_id)
        req_vram = 0.0 if already_resident else float(cap.estimated_vram_mb)
        req = TaskResourceRequirement(
            vram_mb=req_vram,
            ram_mb=float(cap.estimated_ram_mb),
            cpu_cores=1,
            workload_type="inference",
        )
        return self._resource_policy.evaluate(snap, req, allow_cloud=allow_cloud)

    def _pick_hardware_aware_local_model(
        self,
        prov: BaseModelProvider,
        request: ModelRequest,
        *,
        allow_cloud: bool,
    ) -> tuple[ModelCapability, bool, str]:
        cfg = self.get_provider_config(prov.provider_name)
        models = prov.list_models()
        ordered: list[ModelCapability] = list(models)
        pref = request.preferred_model or cfg.get("preferred_model")
        if pref:
            for m in models:
                if m.model_id == pref:
                    ordered = [m] + [x for x in models if x.model_id != pref]
                    break
        elif request.latency_target == "fast" or request.task_type == "simple":
            ordered.sort(key=lambda m: (0 if m.latency_tier == "fast" else 1, m.estimated_vram_mb))
        elif request.task_type in {"coding", "architecture", "large_analysis", "independent_review"}:
            ordered.sort(
                key=lambda m: (0 if request.task_type in m.strengths else 1, -m.estimated_vram_mb)
            )
        else:
            ordered.sort(key=lambda m: (0 if request.task_type in m.strengths else 1, m.estimated_vram_mb))

        last_reason = "Donanım ölçümü mevcut değil; varsayılan yerel model seçildi."
        for cand in ordered:
            if request.required_context_tokens > 0 and cand.context_window < request.required_context_tokens:
                continue
            dec = self._assess_local_hardware(cand, allow_cloud=allow_cloud, prov=prov)
            if dec is None:
                return cand, True, last_reason
            if dec.local_fit:
                return cand, True, dec.reason
            if dec.target == "METRICS_UNAVAILABLE":
                # VRAM/RAM partial telemetry on host without GPU metrics should not falsely block local run
                return cand, True, dec.reason
            last_reason = dec.reason
        return ordered[0], False, last_reason

    def route(
        self,
        request: ModelRequest,
        *,
        consent: EgressConsent | None = None,
    ) -> RoutingDecision:
        self.emergency_stop.assert_tool_allowed("model_gateway_route", is_mutating=False)
        data_class = self._classify_request(request)
        if data_class == DataClass.CREDENTIALS_AND_SECRETS:
            raise SecretLeakError("Prompt, system_prompt, or tools contain forbidden secrets/credentials.")

        mode = self.privacy_policy.mode
        allow_cloud_hint = mode != OperatingMode.LOCAL
        with self._lock:
            providers = dict(self._providers)

        def _is_prov_allowed_by_cfg(pname: str) -> tuple[bool, str]:
            cfg = self._ensure_provider_config(pname)
            if not cfg.get("enabled", True):
                return False, f"Provider '{pname}' is disabled in user settings."
            allowed_tasks = cfg.get("allowed_task_types") or []
            if allowed_tasks and request.task_type not in allowed_tasks:
                return False, f"Provider '{pname}' is restricted to task types {allowed_tasks}."
            allowed_dc = cfg.get("allowed_data_classes") or []
            if allowed_dc and data_class.value not in allowed_dc:
                return False, f"Provider '{pname}' is restricted to data classes {allowed_dc}."
            return True, ""

        # Explicit provider selection or disabled auto-routing
        if request.preferred_provider and request.preferred_provider in providers:
            prov = providers[request.preferred_provider]
            ok_cfg, cfg_reason = _is_prov_allowed_by_cfg(prov.provider_name)
            if not ok_cfg:
                raise PermissionError(cfg_reason)
            if prov.status() in {ProviderStatus.NOT_CONFIGURED, ProviderStatus.UNAVAILABLE}:
                raise ProviderError(
                    f"Preferred provider '{prov.provider_name}' is {prov.status().value}.",
                    error_kind="unavailable",
                )
            if not prov.is_cloud:
                cap, hw_ok, hw_msg = self._pick_hardware_aware_local_model(prov, request, allow_cloud=allow_cloud_hint)
                if not hw_ok and mode == OperatingMode.LOCAL:
                    raise ProviderError(f"Yerel donanım yetersiz ve LOCAL mod aktif: {hw_msg}", error_kind="resource_constrained")
            else:
                cap = self._pick_model_for_provider(prov, request)
                hw_ok, hw_msg = True, "Bulut sağlayıcısı seçildi; yerel GPU/VRAM sınırı uygulanmaz."
            dec = self.privacy_policy.evaluate_egress(
                task_id=request.task_id,
                provider=prov.provider_name,
                is_cloud=prov.is_cloud,
                data_class=data_class,
                consent=consent,
                model=cap.model_id,
                consume=False,
            )
            if not dec.allowed:
                raise PermissionError(dec.reason)
            est = self._estimate_cost(cap, request)
            return RoutingDecision(
                prov.provider_name,
                cap.model_id,
                prov.is_cloud,
                f"Explicit/preferred provider ({mode.value})",
                est,
                hardware_sufficient=hw_ok,
                hardware_assessment=hw_msg,
                cloud_recommended=not hw_ok,
                egress_permitted=bool(dec.allowed and prov.is_cloud),
                data_class=data_class.value,
            )

        def _ordered_local_providers() -> list[BaseModelProvider]:
            base_priority = ("llama_server", "lmstudio", "ollama")
            priority = (
                (self._active_local_provider, *(p for p in base_priority if p != self._active_local_provider))
                if self._active_local_provider
                else base_priority
            )
            ordered: list[BaseModelProvider] = []
            seen_names: set[str] = set()
            for pname in priority:
                p = providers.get(pname)
                if p is not None and not p.is_cloud:
                    ordered.append(p)
                    seen_names.add(pname)
            for pname, p in providers.items():
                if not p.is_cloud and pname not in seen_names:
                    ordered.append(p)
            return ordered

        if not self.auto_routing_enabled:
            last_hw_err = ""
            for local in _ordered_local_providers():
                if not self._ensure_provider_config(local.provider_name).get("enabled", True):
                    continue
                if local.status() != ProviderStatus.READY_LOCAL or not local.list_models():
                    continue
                cap, hw_ok, hw_msg = self._pick_hardware_aware_local_model(local, request, allow_cloud=False)
                if hw_ok:
                    return RoutingDecision(
                        local.provider_name,
                        cap.model_id,
                        False,
                        f"Auto-routing disabled; using local engine ({local.provider_name})",
                        0.0,
                        hardware_sufficient=hw_ok,
                        hardware_assessment=hw_msg,
                        cloud_recommended=False,
                        egress_permitted=False,
                        data_class=data_class.value,
                    )
                last_hw_err = hw_msg
            if last_hw_err:
                raise ProviderError(f"Otomatik yönlendirme kapalı ve yerel donanım yetersiz: {last_hw_err}", error_kind="resource_constrained")
            raise ProviderError("Auto-routing disabled and local provider unavailable.", error_kind="unavailable")

        # Sensitive tasks stay local unless explicit valid consent + non-LOCAL mode
        has_valid_consent = consent is not None and mode != OperatingMode.LOCAL
        local_hw_constraint_msg = ""
        if mode == OperatingMode.LOCAL or (
            (request.task_type == "sensitive_analysis" or data_class in {DataClass.SENSITIVE, DataClass.PRIVATE_USER})
            and not has_valid_consent
        ):
            for local in _ordered_local_providers():
                if not self._ensure_provider_config(local.provider_name).get("enabled", True):
                    continue
                if local.status() != ProviderStatus.READY_LOCAL or not local.list_models():
                    continue
                cap, hw_ok, hw_msg = self._pick_hardware_aware_local_model(local, request, allow_cloud=allow_cloud_hint)
                if hw_ok:
                    return RoutingDecision(
                        local.provider_name,
                        cap.model_id,
                        False,
                        f"Privacy/mode ({mode.value}, {data_class.value}) routed locally ({local.provider_name})",
                        0.0,
                        hardware_sufficient=True,
                        hardware_assessment=hw_msg,
                        cloud_recommended=False,
                        egress_permitted=False,
                        data_class=data_class.value,
                    )
                local_hw_constraint_msg = hw_msg
            if local_hw_constraint_msg and mode == OperatingMode.LOCAL:
                raise ProviderError(
                    f"LOCAL mod aktif ve yerel donanım yetersiz ({local_hw_constraint_msg}). Buluta otomatik aktarım yapılmaz.",
                    error_kind="resource_constrained",
                )
            if mode == OperatingMode.LOCAL:
                raise ProviderError("LOCAL mode active and local provider unavailable.", error_kind="unavailable")

        # HYBRID or CLOUD_PRIORITY candidate selection
        candidates: list[tuple[int, BaseModelProvider, ModelCapability, bool, str, bool]] = []
        for prov in providers.values():
            ok_cfg, _ = _is_prov_allowed_by_cfg(prov.provider_name)
            if not ok_cfg:
                continue
            st = prov.status()
            if st in {ProviderStatus.NOT_CONFIGURED, ProviderStatus.UNAVAILABLE}:
                continue
            if not prov.is_cloud:
                cap, hw_ok, hw_msg = self._pick_hardware_aware_local_model(prov, request, allow_cloud=allow_cloud_hint)
                if not hw_ok:
                    local_hw_constraint_msg = hw_msg
                    continue
            else:
                cap = self._pick_model_for_provider(prov, request)
                hw_ok = True
                hw_msg = local_hw_constraint_msg or "Bulut modeli seçildi."
            if request.required_context_tokens > 0 and cap.context_window < request.required_context_tokens:
                continue
            egress = self.privacy_policy.evaluate_egress(
                task_id=request.task_id,
                provider=prov.provider_name,
                is_cloud=prov.is_cloud,
                data_class=data_class,
                consent=consent,
                model=cap.model_id,
                consume=False,
            )
            if not egress.allowed:
                continue
            score = 0
            if request.task_type in cap.strengths:
                score += 20
            if request.tools and cap.supports_tools:
                score += 10
            if mode == OperatingMode.CLOUD_PRIORITY and prov.is_cloud:
                score += 15
            elif mode == OperatingMode.HYBRID and not prov.is_cloud and request.task_type in {"simple", "coding", "general"}:
                score += 10
            elif mode == OperatingMode.HYBRID and prov.is_cloud and request.task_type in {"architecture", "large_analysis", "independent_review"}:
                score += 12
            candidates.append((score, prov, cap, hw_ok, hw_msg, bool(egress.allowed and prov.is_cloud)))

        if not candidates:
            if local_hw_constraint_msg:
                raise ProviderError(
                    f"Yerel donanım yetersiz ({local_hw_constraint_msg}) ve gizlilik/yapılandırma kurallarına uygun bulut sağlayıcısı yok.",
                    error_kind="resource_constrained",
                )
            raise ProviderError("No eligible provider satisfies current mode, privacy, and configuration rules.", error_kind="unavailable")

        candidates.sort(key=lambda item: item[0], reverse=True)
        _, best_prov, best_cap, best_hw_ok, best_hw_msg, best_egress = candidates[0]
        est = self._estimate_cost(best_cap, request)
        return RoutingDecision(
            provider=best_prov.provider_name,
            model=best_cap.model_id,
            is_cloud=best_prov.is_cloud,
            reason=f"Auto-routed ({mode.value}, task_type={request.task_type}, class={data_class.value})",
            estimated_cost_usd=est,
            hardware_sufficient=best_hw_ok,
            hardware_assessment=best_hw_msg,
            cloud_recommended=bool(local_hw_constraint_msg),
            egress_permitted=best_egress,
            data_class=data_class.value,
        )

    @staticmethod
    def _pick_model_for_provider(prov: BaseModelProvider, request: ModelRequest) -> ModelCapability:
        models = prov.list_models()
        if request.preferred_model:
            for m in models:
                if m.model_id == request.preferred_model:
                    return m
        for m in models:
            if request.task_type in m.strengths:
                return m
        return models[0]

    @staticmethod
    def _estimate_cost(cap: ModelCapability, request: ModelRequest) -> float:
        if cap.is_local:
            return 0.0
        est_in = max(request.estimated_input_tokens, (len(request.prompt) + len(request.system_prompt)) // 3)
        return round((est_in / 1000.0) * cap.input_cost_per_1k + (request.max_tokens / 1000.0) * cap.output_cost_per_1k, 6)

    def generate(
        self,
        request: ModelRequest,
        *,
        consent: EgressConsent | None = None,
        fallback_providers: Sequence[str] = (),
    ) -> ModelResponse:
        self.emergency_stop.assert_tool_allowed("model_gateway_generate", is_mutating=False)
        data_class = self._classify_request(request)
        decision = self.route(request, consent=consent)

        order = [decision.provider] + [p for p in fallback_providers if p != decision.provider]
        last_exc: Exception | None = None
        for idx, prov_name in enumerate(order):
            if request.cancel_event is not None and request.cancel_event.is_set():
                raise ProviderError("Model request cancelled by caller.", error_kind="cancelled", retryable=False)

            prov = self._providers.get(prov_name)
            if prov is None or prov.status() in {ProviderStatus.NOT_CONFIGURED, ProviderStatus.UNAVAILABLE}:
                continue

            # Re-check emergency stop (Read-Only mode forbids mutating/paid cloud egress)
            self.emergency_stop.assert_tool_allowed("model_gateway_generate", is_mutating=prov.is_cloud)

            cap = self._pick_model_for_provider(prov, request) if idx > 0 else next(
                (m for m in prov.list_models() if m.model_id == decision.model), prov.list_models()[0]
            )
            payload_hash = hashlib.sha256(f"{request.system_prompt}\n{request.prompt}".encode("utf-8")).hexdigest()

            # Re-verify privacy & consume single-use consent for EVERY candidate
            egress = self.privacy_policy.evaluate_egress(
                task_id=request.task_id,
                provider=prov.provider_name,
                is_cloud=prov.is_cloud,
                data_class=data_class,
                consent=consent,
                model=cap.model_id,
                payload_sha256=payload_hash,
                consume=prov.is_cloud,
            )
            if not egress.allowed:
                continue

            eff_request = request
            if prov.is_cloud:
                clean_prompt, _ = self.privacy_policy.prepare_cloud_payload(
                    request.prompt,
                    task_id=request.task_id,
                    target_provider=prov.provider_name,
                    data_class=data_class,
                )
                clean_sys = request.system_prompt
                if request.system_prompt:
                    clean_sys, _ = self.privacy_policy.prepare_cloud_payload(
                        request.system_prompt,
                        task_id=request.task_id,
                        target_provider=prov.provider_name,
                        data_class=data_class,
                    )
                eff_request = replace(request, prompt=clean_prompt, system_prompt=clean_sys)

            est_cost = self._estimate_cost(cap, eff_request)
            reservation_id: str | None = None
            if prov.is_cloud:
                reservation_id = self.budget_manager.reserve_budget(
                    task_id=request.task_id,
                    category="model",
                    provider=prov.provider_name,
                    model_or_resource=cap.model_id,
                    estimated_cost_usd=est_cost,
                )

            actual_reason = decision.reason if idx == 0 else f"Fallback to {prov.provider_name} after primary failure"
            try:
                try:
                    resp = prov.invoke(eff_request, model=cap.model_id)
                except ProviderError as first_exc:
                    if (
                        not prov.is_cloud
                        and first_exc.error_kind == "timeout"
                        and self._hardware_snapshot_provider is not None
                    ):
                        snap = self._hardware_snapshot_provider()
                        resident_alts = [
                            m.model_id
                            for m in prov.list_models()
                            if m.model_id != cap.model_id and snap and m.model_id in (snap.loaded_models or ())
                        ]
                        if resident_alts:
                            alt_model = resident_alts[0]
                            resp = prov.invoke(eff_request, model=alt_model)
                            actual_reason = f"{actual_reason}; timeout fallback -> resident {alt_model}"
                        else:
                            raise
                    else:
                        raise
                if prov.is_cloud and reservation_id is not None:
                    has_usage = resp.total_tokens > 0
                    self.budget_manager.settle_reservation(
                        reservation_id,
                        actual_cost_usd=resp.estimated_cost_usd if has_usage else None,
                        cost_source="estimated" if has_usage else "unavailable",
                        tokens_in=resp.prompt_tokens,
                        tokens_out=resp.completion_tokens,
                    )
                with self._lock:
                    st = self._ensure_provider_config(resp.provider)  # ensures stats entry exists
                    _ = st
                    pstats = self._provider_stats[resp.provider]
                    pstats["request_count"] += 1
                    pstats["total_tokens"] += int(resp.total_tokens)
                    pstats["total_cost_usd"] = round(float(pstats["total_cost_usd"]) + float(resp.estimated_cost_usd), 6)
                    pstats["total_latency_ms"] += float(resp.latency_sec) * 1000.0
                    pstats["avg_latency_ms"] = round(pstats["total_latency_ms"] / pstats["request_count"], 2)
                    self._routing_history.append(
                        {
                            "task_id": request.task_id,
                            "provider": resp.provider,
                            "model": resp.model,
                            "is_cloud": resp.is_cloud,
                            "reason": actual_reason,
                            "cost_usd": resp.estimated_cost_usd,
                            "tokens": resp.total_tokens,
                            "latency_sec": resp.latency_sec,
                            "hardware_sufficient": decision.hardware_sufficient,
                            "hardware_assessment": decision.hardware_assessment,
                            "cloud_recommended": decision.cloud_recommended,
                            "egress_permitted": bool(egress.allowed and resp.is_cloud),
                            "data_class": data_class.value,
                        }
                    )
                    if len(self._routing_history) > 200:
                        self._routing_history = self._routing_history[-200:]
                if self.event_logger:
                    self.event_logger.log_event(
                        task_id=request.task_id,
                        agent_name=request.role,
                        model_name=resp.model,
                        execution_time=resp.latency_sec,
                        status="succeeded",
                        tokens_used=resp.total_tokens,
                        detail=actual_reason,
                    )
                if self.metrics_store:
                    self.metrics_store.record_agent_run(
                        task_id=request.task_id,
                        agent_name=request.role,
                        model_name=resp.model,
                        execution_time=resp.latency_sec,
                        status="succeeded",
                        prompt_tokens=resp.prompt_tokens,
                        completion_tokens=resp.completion_tokens,
                        total_tokens=resp.total_tokens,
                    )
                if self.telemetry is not None:
                    self.telemetry.record_span(
                        task_id=request.task_id,
                        agent_id=request.role,
                        model=resp.model,
                        provider=resp.provider,
                        duration_ms=resp.latency_sec * 1000.0,
                        tokens_total=resp.total_tokens,
                        estimated_cost_usd=resp.estimated_cost_usd,
                        actual_cost_usd=resp.estimated_cost_usd if resp.total_tokens > 0 else None,
                        status="succeeded",
                    )
                return ModelResponse(
                    provider=resp.provider,
                    model=resp.model,
                    text=resp.text,
                    tool_calls=resp.tool_calls,
                    stream_events=resp.stream_events,
                    prompt_tokens=resp.prompt_tokens,
                    completion_tokens=resp.completion_tokens,
                    total_tokens=resp.total_tokens,
                    estimated_cost_usd=resp.estimated_cost_usd,
                    latency_sec=resp.latency_sec,
                    is_cloud=resp.is_cloud,
                    live_verified=resp.live_verified,
                    routing_reason=actual_reason,
                    hardware_sufficient=decision.hardware_sufficient,
                    hardware_assessment=decision.hardware_assessment,
                    cloud_recommended=decision.cloud_recommended,
                    egress_permitted=bool(egress.allowed and resp.is_cloud),
                    data_class=data_class.value,
                    reasoning_content=resp.reasoning_content,
                    ttft_ms=resp.ttft_ms,
                    tokens_per_sec=resp.tokens_per_sec,
                    context_window=resp.context_window or cap.context_window,
                )
            except (EmergencyStopError, SecretLeakError, BudgetExceededError, PermissionError):
                if reservation_id is not None:
                    self.budget_manager.release_reservation(reservation_id, reason="security_or_budget_abort")
                raise
            except Exception as exc:
                last_exc = exc
                with self._lock:
                    self._ensure_provider_config(prov.provider_name)
                    pstats = self._provider_stats[prov.provider_name]
                    pstats["request_count"] += 1
                    pstats["error_count"] += 1
                    pstats["last_error"] = redact_secrets(str(exc))[:240]
                if reservation_id is not None:
                    self.budget_manager.release_reservation(reservation_id, reason=type(exc).__name__)
                if self.event_logger:
                    self.event_logger.log_event(
                        task_id=request.task_id,
                        agent_name=request.role,
                        model_name=cap.model_id,
                        execution_time=0.0,
                        status="failed",
                        error_type=type(exc).__name__,
                        detail=str(exc),
                    )
                if self.telemetry is not None:
                    self.telemetry.record_span(
                        task_id=request.task_id,
                        agent_id=request.role,
                        model=cap.model_id,
                        provider=prov.provider_name,
                        duration_ms=0.0,
                        tokens_total=0,
                        estimated_cost_usd=0.0,
                        status="failed",
                        error_type=type(exc).__name__,
                    )
                continue

        if last_exc is not None:
            raise last_exc
        raise ProviderError("No eligible fallback provider succeeded.", error_kind="unavailable")

    def stream_generate(
        self,
        request: ModelRequest,
        *,
        consent: EgressConsent | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Route a request with full privacy/emergency-stop enforcement and yield live stream chunks."""
        self.emergency_stop.assert_tool_allowed("model_gateway_generate", is_mutating=False)
        data_class = self._classify_request(request)
        decision = self.route(request, consent=consent)

        prov = self._providers.get(decision.provider)
        if prov is None or prov.status() in {ProviderStatus.NOT_CONFIGURED, ProviderStatus.UNAVAILABLE}:
            raise ProviderError(
                f"Provider '{decision.provider}' is unavailable.",
                error_kind="unavailable",
                retryable=True,
            )

        self.emergency_stop.assert_tool_allowed("model_gateway_generate", is_mutating=prov.is_cloud)
        cap = next((m for m in prov.list_models() if m.model_id == decision.model), prov.list_models()[0])
        payload_hash = hashlib.sha256(f"{request.system_prompt}\n{request.prompt}".encode("utf-8")).hexdigest()
        egress = self.privacy_policy.evaluate_egress(
            task_id=request.task_id,
            provider=prov.provider_name,
            is_cloud=prov.is_cloud,
            data_class=data_class,
            consent=consent,
            model=cap.model_id,
            payload_sha256=payload_hash,
            consume=prov.is_cloud,
        )
        if not egress.allowed:
            raise PermissionError(egress.reason)

        eff_request = replace(request, stream=True)
        if prov.is_cloud:
            clean_prompt, _ = self.privacy_policy.prepare_cloud_payload(
                request.prompt,
                task_id=request.task_id,
                target_provider=prov.provider_name,
                data_class=data_class,
            )
            clean_sys = request.system_prompt
            if request.system_prompt:
                clean_sys, _ = self.privacy_policy.prepare_cloud_payload(
                    request.system_prompt,
                    task_id=request.task_id,
                    target_provider=prov.provider_name,
                    data_class=data_class,
                )
            eff_request = replace(eff_request, prompt=clean_prompt, system_prompt=clean_sys)

        yield {
            "type": "meta",
            "provider": prov.provider_name,
            "model": cap.model_id,
            "is_cloud": prov.is_cloud,
            "data_class": data_class.value,
            "routing_reason": decision.reason,
            "context_window": cap.context_window,
        }

        if hasattr(prov, "invoke_stream"):
            yield from prov.invoke_stream(eff_request, model=cap.model_id)
        else:
            resp = prov.invoke(eff_request, model=cap.model_id)
            if resp.text:
                yield {"type": "content", "text": resp.text}
            yield {
                "type": "done",
                "model": resp.model,
                "usage": {
                    "prompt_tokens": resp.prompt_tokens,
                    "completion_tokens": resp.completion_tokens,
                    "total_tokens": resp.total_tokens,
                },
            }
