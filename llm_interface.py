"""Soyut LLM istemcisi, testler için MockLLMClient ve yerel LMStudioClient.

Ağ erişimi yalnızca localhost / 127.0.0.1 / ::1 adresleriyle sınırlıdır.
"""

from __future__ import annotations

import base64
import json
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Sequence

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "config.json"
DEFAULT_BASE_URL = "http://localhost:1234/v1/chat/completions"
DEFAULT_MODEL = "qwen2.5-coder-7b-instruct"
DEFAULT_TIMEOUT = 30.0
DEFAULT_MAX_TOKENS = 2048
ALLOWED_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
VALID_REASONING_EFFORTS = frozenset({"none", "low", "medium", "high"})
ALLOWED_VISION_IMAGE_MIMES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif"})
MAX_VISION_IMAGES_PER_MSG = 4
MAX_VISION_IMAGE_BYTES = 8 * 1024 * 1024
_DATA_URL_IMAGE_RE = re.compile(r"^data:(image/(?:png|jpeg|jpg|webp|gif));base64,([A-Za-z0-9+/=\s]+)$", re.IGNORECASE)


def normalize_temperature(temperature: float | int | str | None, *, default: float | None = None) -> float | None:
    """Validate and clamp generation temperature strictly into [0.0, 2.0]."""
    if temperature is None or (isinstance(temperature, str) and not temperature.strip()):
        return default
    if isinstance(temperature, bool):
        raise ValueError("Geçersiz sıcaklık (temperature) değeri.")
    try:
        val = float(temperature)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Geçersiz sıcaklık (temperature) değeri: {temperature!r}") from exc
    if val != val or val < 0.0 or val > 2.0:
        raise ValueError("Sıcaklık (temperature) değeri 0.0 ile 2.0 arasında olmalıdır.")
    return round(val, 2)


def _detect_image_mime_from_magic(raw: bytes) -> str | None:
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


def validate_chat_images(raw_images: Any) -> list[dict[str, Any]]:
    """Fail-closed validation for base64/data-URL vision images (PNG/JPEG/WEBP/GIF + magic bytes + size bounds)."""
    if raw_images is None:
        return []
    if not isinstance(raw_images, (list, tuple)):
        raise ValueError("'images' alanı bir liste olmalıdır.")
    if len(raw_images) > MAX_VISION_IMAGES_PER_MSG:
        raise ValueError(f"Tek mesajda en fazla {MAX_VISION_IMAGES_PER_MSG} görsel gönderilebilir.")

    validated: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_images, start=1):
        if isinstance(item, str):
            raw_data_url = item.strip()
            raw_name = f"gorsel_{idx}.png"
            declared_mime = ""
            raw_b64 = ""
        elif isinstance(item, dict):
            raw_data_url = str(item.get("data_url") or item.get("url") or "").strip()
            raw_name = str(item.get("name") or f"gorsel_{idx}").strip()[:100]
            declared_mime = str(item.get("mime_type") or "").strip().lower()
            raw_b64 = str(item.get("data_base64") or "").strip()
        else:
            raise ValueError("Her görsel girdisi geçerli bir nesne veya data URL olmalıdır.")

        if raw_data_url:
            m = _DATA_URL_IMAGE_RE.match(raw_data_url)
            if not m:
                raise ValueError(
                    "Desteklenmeyen görsel biçimi. Yalnızca PNG, JPEG, WEBP ve GIF veri URL'leri kabul edilir."
                )
            declared_mime = m.group(1).lower()
            raw_b64 = m.group(2)

        if declared_mime == "image/jpg":
            declared_mime = "image/jpeg"
        if declared_mime not in ALLOWED_VISION_IMAGE_MIMES:
            raise ValueError(f"Desteklenmeyen görsel MIME türü: {declared_mime!r}")
        if not raw_b64:
            raise ValueError("Görsel içeriği boş olamaz.")

        clean_b64 = re.sub(r"\s+", "", raw_b64)
        # Fast pre-check before decoding base64
        if len(clean_b64) > ((MAX_VISION_IMAGE_BYTES * 4) // 3) + 16:
            raise ValueError("Görsel boyutu 8 MB sınırını aşıyor.")
        try:
            decoded = base64.b64decode(clean_b64, validate=True)
        except Exception as exc:
            raise ValueError("Görsel base64 verisi bozuk.") from exc
        if not decoded or len(decoded) > MAX_VISION_IMAGE_BYTES:
            raise ValueError("Görsel boyutu 0 ile 8 MB arasında olmalıdır.")

        detected_mime = _detect_image_mime_from_magic(decoded)
        if detected_mime is None or detected_mime != declared_mime:
            raise ValueError(
                f"Görsel dosya imzası ({detected_mime or 'bilinmiyor'}) bildirilen türle ({declared_mime}) uyuşmuyor."
            )

        safe_name = re.sub(r"[^A-Za-z0-9._\-\s]", "_", raw_name).strip() or f"gorsel_{idx}"
        canonical_b64 = base64.b64encode(decoded).decode("ascii")
        validated.append(
            {
                "name": safe_name[:80],
                "mime_type": detected_mime,
                "size_bytes": len(decoded),
                "data_url": f"data:{detected_mime};base64,{canonical_b64}",
            }
        )
    return validated


def attach_images_to_messages(
    messages: list[dict[str, Any]],
    images: Sequence[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Attach validated OpenAI-compatible image_url content blocks to the final user message."""
    if not images:
        return messages
    out = [dict(m) for m in messages]
    img_blocks = [
        {"type": "image_url", "image_url": {"url": str(img["data_url"])}}
        for img in images
        if isinstance(img, dict) and img.get("data_url")
    ]
    if not img_blocks:
        return out
    for idx in range(len(out) - 1, -1, -1):
        if out[idx].get("role") == "user":
            cur = out[idx].get("content")
            if isinstance(cur, list):
                has_img = any(isinstance(p, dict) and p.get("type") == "image_url" for p in cur)
                if not has_img:
                    out[idx]["content"] = list(cur) + img_blocks
            else:
                text_str = str(cur or "")
                out[idx]["content"] = [{"type": "text", "text": text_str}, *img_blocks]
            return out
    out.append({"role": "user", "content": [{"type": "text", "text": "Bu görseli analiz et."}, *img_blocks]})
    return out


def normalize_reasoning_effort(
    reasoning_effort: str | None = None,
    *,
    fast_mode: bool | None = None,
) -> str | None:
    """Normalize reasoning_effort to 'none'|'low'|'medium'|'high' (or None for legacy fast_mode=False)."""
    if reasoning_effort is not None and str(reasoning_effort).strip():
        clean = str(reasoning_effort).strip().lower()
        if clean in VALID_REASONING_EFFORTS:
            return clean
        raise ValueError(
            f"Geçersiz düşünme seviyesi (reasoning_effort): {reasoning_effort!r}. "
            "Desteklenen değerler: none, low, medium, high."
        )
    if fast_mode is True:
        return "none"
    return None


class LLMClientError(RuntimeError):
    """Yerel LLM sunucusu ile iletişim sırasında oluşan güvenli hata."""


class LocalhostOnlyError(ValueError):
    """Localhost dışındaki bir API URL'si verilmeye çalışıldığında fırlatılır."""


def validate_localhost_url(url: str) -> str:
    """URL'nin http/https ve yalnızca localhost/127.0.0.1/::1 olduğunu doğrular."""
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in {"http", "https"}:
        raise LocalhostOnlyError(
            f"Geçersiz URL şeması '{parsed.scheme}'. Yalnızca http/https desteklenir."
        )
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_LOCAL_HOSTS:
        raise LocalhostOnlyError(
            f"Güvenlik ihlali: '{host}' reddedildi. Yalnızca localhost/127.0.0.1 erişimine izin verilir."
        )
    return url.strip()


def extract_json_obj(raw: str) -> dict[str, Any] | None:
    """Ham LLM çıktısından (opsiyonel ```json çiti dahil) ilk geçerli JSON nesnesini ayrıştırır."""
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*\n?(.*?)\n?```", text, re.DOTALL | re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        decoder = json.JSONDecoder()
        for idx, ch in enumerate(text):
            if ch == "{":
                try:
                    obj, _ = decoder.raw_decode(text, idx)
                    if isinstance(obj, dict):
                        return obj
                except json.JSONDecodeError:
                    continue
        return None


def _strip_think_tags(text: str) -> tuple[str, str]:
    """Strip <think>...</think> blocks from model output and return (clean_answer, reasoning)."""
    if not text:
        return "", ""
    thoughts: list[str] = []

    def _collect(m: re.Match[str]) -> str:
        inner = m.group(1).strip()
        if inner:
            thoughts.append(inner)
        return ""

    cleaned = re.sub(r"<think>([\s\S]*?)</think>", _collect, text, flags=re.IGNORECASE)
    unclosed = re.search(r"<think>([\s\S]*)$", cleaned, flags=re.IGNORECASE)
    if unclosed:
        tail = unclosed.group(1).strip()
        if tail:
            thoughts.append(tail)
        cleaned = cleaned[: unclosed.start()]
    return cleaned.strip(), "\n".join(thoughts).strip()


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Yerel sunucudan dış ağa yönlendirme olasılığını engeller."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise LocalhostOnlyError(f"HTTP yönlendirmesine izin verilmiyor: {newurl}")


@dataclass(frozen=True)
class MockCall:
    """MockLLMClient üzerinden yapılan tek bir çağrının kaydı."""

    prompt: str
    system_prompt: str


class LLMClient(ABC):
    """Tüm yerel model istemcilerinin uygulayacağı soyut temel sınıf."""

    @property
    @abstractmethod
    def model_name(self) -> str:
        """İstemcinin kullandığı model kimliği."""

    @abstractmethod
    def generate(self, prompt: str, system_prompt: str = "") -> str:
        """Verilen isteme karşılık metin yanıtı üretir."""


def _normalize_openai_messages(
    prompt: str,
    system_prompt: str = "",
    messages_override: Sequence[dict[str, Any]] | None = None,
    images: Sequence[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Build OpenAI-compatible messages list preserving system/user/assistant/tool roles, multimodal parts, and tool_calls."""
    if messages_override:
        out: list[dict[str, Any]] = []
        for m in messages_override:
            if not isinstance(m, dict):
                continue
            role = str(m.get("role") or "").strip().lower()
            if role not in {"system", "user", "assistant", "tool"}:
                continue
            item: dict[str, Any] = {"role": role}
            raw_content = m.get("content")
            if isinstance(raw_content, list):
                parts: list[dict[str, Any]] = []
                for p in raw_content:
                    if not isinstance(p, dict):
                        continue
                    ptype = str(p.get("type") or "").strip()
                    if ptype == "text":
                        parts.append({"type": "text", "text": str(p.get("text") or "")})
                    elif ptype == "image_url" and isinstance(p.get("image_url"), dict) and p["image_url"].get("url"):
                        parts.append({"type": "image_url", "image_url": {"url": str(p["image_url"]["url"])}})
                if parts:
                    item["content"] = parts
                else:
                    continue
            elif raw_content is not None:
                item["content"] = str(raw_content)
            elif role == "assistant" and m.get("tool_calls"):
                item["content"] = ""
            else:
                continue
            if role == "assistant" and isinstance(m.get("tool_calls"), list) and m["tool_calls"]:
                item["tool_calls"] = m["tool_calls"]
            if role == "tool":
                if m.get("tool_call_id"):
                    item["tool_call_id"] = str(m["tool_call_id"])
                if m.get("name"):
                    item["name"] = str(m["name"])
            out.append(item)
        if out:
            return attach_images_to_messages(out, images)
    messages: list[dict[str, Any]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})
    return attach_images_to_messages(messages, images)


def _parse_openai_tool_calls(raw_calls: Any) -> list[dict[str, Any]]:
    """Parse OpenAI chat completion tool_calls list into normalized dicts."""
    if not isinstance(raw_calls, list):
        return []
    parsed: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_calls):
        if not isinstance(item, dict):
            continue
        fn = item.get("function") if isinstance(item.get("function"), dict) else {}
        name = str(fn.get("name") or item.get("name") or "").strip()
        if not name:
            continue
        call_id = str(item.get("id") or f"call_{idx + 1}").strip()
        raw_args = fn.get("arguments", item.get("arguments", "{}"))
        if isinstance(raw_args, dict):
            args_dict = raw_args
        elif isinstance(raw_args, str):
            raw_str = raw_args.strip()
            if not raw_str:
                args_dict = {}
            else:
                try:
                    loaded = json.loads(raw_str)
                    args_dict = loaded if isinstance(loaded, dict) else {"value": loaded}
                except json.JSONDecodeError:
                    args_dict = {"_raw": raw_str}
        else:
            args_dict = {}
        parsed.append({"id": call_id, "name": name, "arguments": args_dict})
    return parsed


class MockLLMClient(LLMClient):
    """Ağ ve gerçek model olmadan deterministik yanıt döndüren test istemcisi."""

    def __init__(
        self,
        model: str = "mock-local-llm",
        responses: dict[str, str] | None = None,
        default_response: str = "[mock yanıt]",
        tool_calls_sequence: Sequence[Sequence[dict[str, Any]]] | None = None,
    ) -> None:
        self._model = model
        self._responses = dict(responses) if responses else {}
        self._default_response = default_response
        self._tool_calls_queue: list[list[dict[str, Any]]] = (
            [list(step) for step in tool_calls_sequence] if tool_calls_sequence else []
        )
        self.calls: list[MockCall] = []
        self.last_tool_calls: list[dict[str, Any]] = []
        self.last_tools_passed: list[dict[str, Any]] = []
        self.last_messages_passed: list[dict[str, Any]] = []
        self.last_reasoning_effort: str | None = None
        self.last_temperature: float | None = None
        self.last_images_passed: list[dict[str, Any]] = []

    @property
    def model_name(self) -> str:
        return self._model

    def generate(
        self,
        prompt: str,
        system_prompt: str = "",
        *,
        tools: Sequence[dict[str, Any]] | None = None,
        messages_override: Sequence[dict[str, Any]] | None = None,
        reasoning_effort: str | None = None,
        temperature: float | None = None,
        images: Sequence[dict[str, Any]] | None = None,
    ) -> str:
        self.calls.append(MockCall(prompt=prompt, system_prompt=system_prompt))
        self.last_tools_passed = list(tools) if tools else []
        self.last_messages_passed = list(messages_override) if messages_override else []
        self.last_reasoning_effort = reasoning_effort
        self.last_temperature = temperature
        self.last_images_passed = list(images) if images else []
        if self._tool_calls_queue:
            next_calls = self._tool_calls_queue.pop(0)
            self.last_tool_calls = _parse_openai_tool_calls(next_calls)
            if self.last_tool_calls:
                return ""
        else:
            self.last_tool_calls = []
        return self._responses.get(prompt, self._default_response)


class LMStudioClient(LLMClient):
    """LM Studio OpenAI-uyumlu yerel API istemcisi (yalnızca urllib + localhost)."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        model: str = DEFAULT_MODEL,
        timeout: float = DEFAULT_TIMEOUT,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> None:
        self.base_url = validate_localhost_url(base_url)
        self._model = str(model)
        self.timeout = float(timeout)
        self.max_tokens = int(max_tokens)
        self.last_usage: dict[str, int] | None = None
        self.last_reasoning_content: str = ""
        self.last_finish_reason: str = ""
        self.last_tool_calls: list[dict[str, Any]] = []
        self.last_metrics: dict[str, Any] = {}

    @classmethod
    def from_config(cls, config_path: Path | None = None) -> "LMStudioClient":
        """config.json içindeki 'llm' ayarlarını okur; yoksa varsayılanları kullanır."""
        path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
        llm_cfg: dict[str, object] = {}
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and isinstance(loaded.get("llm"), dict):
                    llm_cfg = loaded["llm"]
            except json.JSONDecodeError:
                llm_cfg = {}

        base_url = str(llm_cfg.get("base_url") or DEFAULT_BASE_URL)
        model = str(llm_cfg.get("model") or DEFAULT_MODEL)
        raw_timeout = llm_cfg.get("timeout", DEFAULT_TIMEOUT)
        try:
            timeout = float(raw_timeout)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            timeout = DEFAULT_TIMEOUT
        return cls(base_url=base_url, model=model, timeout=timeout)

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def models_url(self) -> str:
        parsed = urllib.parse.urlparse(validate_localhost_url(self.base_url))
        return f"{parsed.scheme}://{parsed.netloc}/v1/models"

    def check_health(self, timeout: float = 1.0) -> bool:
        """Probe local LM Studio /v1/models without redirects or proxies."""
        try:
            url = validate_localhost_url(self.models_url)
            req = urllib.request.Request(url, method="GET")
            opener = urllib.request.build_opener(_NoRedirectHandler(), urllib.request.ProxyHandler({}))
            with opener.open(req, timeout=float(timeout)) as resp:
                return 200 <= int(getattr(resp, "status", 200)) < 300
        except Exception:
            return False

    def list_models(self, timeout: float = 2.0) -> list[str]:
        """Fetch loaded/available model IDs from local LM Studio /v1/models."""
        url = validate_localhost_url(self.models_url)
        req = urllib.request.Request(url, method="GET")
        opener = urllib.request.build_opener(_NoRedirectHandler(), urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=float(timeout)) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except LocalhostOnlyError:
            raise
        except Exception as exc:
            raise LLMClientError(f"LM Studio model listesi alınamadı ({url}): {exc}") from exc
        models: list[str] = []
        for item in data.get("data") or []:
            if isinstance(item, dict) and item.get("id"):
                models.append(str(item["id"]))
        return models

    def _open_with_fast_fallback(
        self,
        opener: urllib.request.OpenerDirector,
        payload_dict: dict[str, Any],
        headers: dict[str, str],
        *,
        timeout: float,
    ) -> Any:
        raw = json.dumps(payload_dict, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.base_url, data=raw, headers=headers, method="POST")
        try:
            return opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if exc.code == 400 and (
                "stream_options" in payload_dict
                or "reasoning_effort" in payload_dict
                or "tools" in payload_dict
            ):
                cur_payload = dict(payload_dict)
                if "stream_options" in cur_payload:
                    cur_payload = {k: v for k, v in cur_payload.items() if k != "stream_options"}
                    try:
                        req0 = urllib.request.Request(
                            self.base_url,
                            data=json.dumps(cur_payload, ensure_ascii=False).encode("utf-8"),
                            headers=headers,
                            method="POST",
                        )
                        return opener.open(req0, timeout=timeout)
                    except urllib.error.HTTPError as exc0:
                        if exc0.code != 400 or ("reasoning_effort" not in cur_payload and "tools" not in cur_payload):
                            raise
                # Next try stripping reasoning_effort; if still 400 and tools were present, strip tools too.
                if "reasoning_effort" in cur_payload:
                    fb1 = {k: v for k, v in cur_payload.items() if k != "reasoning_effort"}
                    try:
                        req1 = urllib.request.Request(
                            self.base_url,
                            data=json.dumps(fb1, ensure_ascii=False).encode("utf-8"),
                            headers=headers,
                            method="POST",
                        )
                        return opener.open(req1, timeout=timeout)
                    except urllib.error.HTTPError as exc2:
                        if exc2.code != 400 or "tools" not in fb1:
                            raise
                if "tools" in cur_payload:
                    fb2 = {
                        k: v
                        for k, v in cur_payload.items()
                        if k not in {"stream_options", "reasoning_effort", "tools", "tool_choice"}
                    }
                    req2 = urllib.request.Request(
                        self.base_url,
                        data=json.dumps(fb2, ensure_ascii=False).encode("utf-8"),
                        headers=headers,
                        method="POST",
                    )
                    return opener.open(req2, timeout=timeout)
            raise

    def iter_generate_stream(
        self,
        prompt: str,
        system_prompt: str = "",
        *,
        cancel_event: threading.Event | None = None,
        model_override: str | None = None,
        max_tokens_override: int | None = None,
        fast_mode: bool = True,
        reasoning_effort: str | None = None,
        temperature: float | None = None,
        images: Sequence[dict[str, Any]] | None = None,
        messages_override: Sequence[dict[str, Any]] | None = None,
        tools: Sequence[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Yield live OpenAI-compatible SSE chunks (including tool_calls & vision) from local LM Studio / llama-server."""
        validate_localhost_url(self.base_url)
        if cancel_event is not None and cancel_event.is_set():
            raise LLMClientError("LM Studio akış isteği kullanıcı tarafından iptal edildi.")
        eff_model = str(model_override).strip() if model_override else self._model
        eff_max_tokens = int(max_tokens_override) if max_tokens_override is not None else self.max_tokens
        eff_timeout = float(self.timeout)
        eff_reasoning = normalize_reasoning_effort(reasoning_effort, fast_mode=fast_mode)
        eff_temp = normalize_temperature(temperature, default=0.0)
        messages = _normalize_openai_messages(prompt, system_prompt, messages_override, images=images)

        payload_dict: dict[str, Any] = {
            "model": eff_model,
            "messages": messages,
            "temperature": eff_temp,
            "max_tokens": eff_max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if eff_reasoning is not None:
            payload_dict["reasoning_effort"] = eff_reasoning
        if tools:
            payload_dict["tools"] = list(tools)
            payload_dict["tool_choice"] = tool_choice or "auto"

        opener = urllib.request.build_opener(_NoRedirectHandler(), urllib.request.ProxyHandler({}))
        usage_out: dict[str, int] | None = None
        timings_out: dict[str, Any] | None = None
        finish_reason = ""
        streamed_tool_calls: dict[int, dict[str, Any]] = {}
        started = time.perf_counter()
        first_token_at: float | None = None
        try:
            with self._open_with_fast_fallback(
                opener,
                payload_dict,
                {"Content-Type": "application/json", "Accept": "text/event-stream"},
                timeout=eff_timeout,
            ) as resp:
                for raw_line in resp:
                    if cancel_event is not None and cancel_event.is_set():
                        raise LLMClientError("LM Studio akışı iptal edildi.")
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str or data_str == "[DONE]":
                        continue
                    try:
                        ev = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    for ch in ev.get("choices") or []:
                        if ch.get("finish_reason"):
                            finish_reason = str(ch["finish_reason"])
                        delta_obj = ch.get("delta") or {}
                        rc_delta = delta_obj.get("reasoning_content")
                        if isinstance(rc_delta, str) and rc_delta:
                            if first_token_at is None:
                                first_token_at = time.perf_counter()
                            yield {"type": "reasoning", "text": rc_delta}
                        delta = delta_obj.get("content")
                        if isinstance(delta, str) and delta:
                            if first_token_at is None:
                                first_token_at = time.perf_counter()
                            yield {"type": "content", "text": delta}
                        tc_deltas = delta_obj.get("tool_calls")
                        if isinstance(tc_deltas, list):
                            for tc_d in tc_deltas:
                                if not isinstance(tc_d, dict):
                                    continue
                                idx = int(tc_d.get("index", 0))
                                slot = streamed_tool_calls.setdefault(
                                    idx,
                                    {"id": f"call_{idx + 1}", "type": "function", "function": {"name": "", "arguments": ""}},
                                )
                                if tc_d.get("id"):
                                    slot["id"] = str(tc_d["id"])
                                fn_d = tc_d.get("function") if isinstance(tc_d.get("function"), dict) else {}
                                if fn_d.get("name"):
                                    slot["function"]["name"] += str(fn_d["name"])
                                if fn_d.get("arguments"):
                                    slot["function"]["arguments"] += str(fn_d["arguments"])
                    if isinstance(ev.get("timings"), dict):
                        timings_out = dict(ev["timings"])
                    if isinstance(ev.get("usage"), dict):
                        ru = ev["usage"]
                        usage_out = {
                            "prompt_tokens": int(ru.get("prompt_tokens") or 0),
                            "completion_tokens": int(ru.get("completion_tokens") or 0),
                            "total_tokens": int(ru.get("total_tokens") or 0),
                        }
        except LocalhostOnlyError:
            raise
        except LLMClientError:
            raise
        except (TimeoutError, socket.timeout) as exc:
            raise LLMClientError(f"LM Studio akışı zaman aşımına uğradı ({self.timeout} sn).") from exc
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise LLMClientError(f"LM Studio model bulunamadı veya uç nokta yok (HTTP 404): {eff_model}") from exc
            raise LLMClientError(f"LM Studio sunucusu hata döndürdü (HTTP {exc.code}).") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise LLMClientError(f"LM Studio akışı zaman aşımına uğradı ({self.timeout} sn).") from exc
            raise LLMClientError(f"LM Studio sunucusuna bağlanılamadı ({self.base_url}).") from exc
        except OSError as exc:
            raise LLMClientError(f"LM Studio bağlantı hatası ({self.base_url}): {exc}") from exc

        finished = time.perf_counter()
        if usage_out is None and isinstance(timings_out, dict):
            p_n = int(timings_out.get("prompt_n") or 0)
            c_n = int(timings_out.get("predicted_n") or 0)
            if p_n > 0 or c_n > 0:
                usage_out = {"prompt_tokens": p_n, "completion_tokens": c_n, "total_tokens": p_n + c_n}
        elapsed = max(0.001, finished - started)
        if first_token_at is not None:
            ttft_ms = round(max(0.0, (first_token_at - started) * 1000.0), 1)
        elif isinstance(timings_out, dict) and timings_out.get("prompt_ms") is not None:
            ttft_ms = round(max(0.0, float(timings_out["prompt_ms"])), 1)
        else:
            ttft_ms = round(elapsed * 1000.0, 1)

        tokens_per_sec: float | None = None
        if isinstance(timings_out, dict) and timings_out.get("predicted_per_second") is not None:
            try:
                tps_raw = float(timings_out["predicted_per_second"])
                if tps_raw > 0:
                    tokens_per_sec = round(tps_raw, 1)
            except (TypeError, ValueError):
                tokens_per_sec = None
        if tokens_per_sec is None and usage_out and int(usage_out.get("completion_tokens") or 0) > 0:
            gen_s = max(0.05, (finished - first_token_at) if first_token_at is not None else elapsed)
            tokens_per_sec = round(int(usage_out["completion_tokens"]) / gen_s, 1)

        parsed_tcs = _parse_openai_tool_calls([streamed_tool_calls[k] for k in sorted(streamed_tool_calls.keys())])
        self.last_tool_calls = parsed_tcs
        self.last_usage = usage_out
        self.last_finish_reason = finish_reason
        self.last_metrics = {
            "ttft_ms": ttft_ms,
            "tokens_per_sec": tokens_per_sec,
        }
        if parsed_tcs:
            yield {"type": "tool_calls", "tool_calls": parsed_tcs}
        yield {"type": "done", "model": eff_model, "usage": usage_out or {}, "metrics": dict(self.last_metrics)}

    def generate_stream(
        self,
        prompt: str,
        system_prompt: str = "",
        *,
        cancel_event: threading.Event | None = None,
        model_override: str | None = None,
        max_tokens_override: int | None = None,
        fast_mode: bool = True,
        reasoning_effort: str | None = None,
        temperature: float | None = None,
        images: Sequence[dict[str, Any]] | None = None,
        messages_override: Sequence[dict[str, Any]] | None = None,
    ) -> tuple[str, list[str], dict[str, int] | None]:
        """Stream OpenAI-compatible SSE chunks from local LM Studio with cancellation support."""
        validate_localhost_url(self.base_url)
        if cancel_event is not None and cancel_event.is_set():
            raise LLMClientError("LM Studio akış isteği kullanıcı tarafından iptal edildi.")
        eff_model = str(model_override).strip() if model_override else self._model
        eff_max_tokens = int(max_tokens_override) if max_tokens_override is not None else self.max_tokens
        eff_timeout = float(self.timeout)
        eff_reasoning = normalize_reasoning_effort(reasoning_effort, fast_mode=fast_mode)
        eff_temp = normalize_temperature(temperature, default=0.0)
        messages = _normalize_openai_messages(prompt, system_prompt, messages_override, images=images)

        payload_dict: dict[str, Any] = {
            "model": eff_model,
            "messages": messages,
            "temperature": eff_temp,
            "max_tokens": eff_max_tokens,
            "stream": True,
        }
        if eff_reasoning is not None:
            payload_dict["reasoning_effort"] = eff_reasoning

        opener = urllib.request.build_opener(_NoRedirectHandler(), urllib.request.ProxyHandler({}))
        chunks: list[str] = []
        reasoning_chunks: list[str] = []
        finish_reason = ""
        usage_out: dict[str, int] | None = None

        try:
            with self._open_with_fast_fallback(
                opener,
                payload_dict,
                {"Content-Type": "application/json"},
                timeout=eff_timeout,
            ) as resp:
                for raw_line in resp:
                    if cancel_event is not None and cancel_event.is_set():
                        raise LLMClientError("LM Studio akışı iptal edildi.")
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str or data_str == "[DONE]":
                        continue
                    try:
                        ev = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    for ch in ev.get("choices") or []:
                        if ch.get("finish_reason"):
                            finish_reason = str(ch["finish_reason"])
                        delta_obj = ch.get("delta") or {}
                        delta = delta_obj.get("content")
                        rc_delta = delta_obj.get("reasoning_content")
                        if isinstance(rc_delta, str) and rc_delta:
                            reasoning_chunks.append(rc_delta)
                        if isinstance(delta, str) and delta:
                            chunks.append(delta)
                    if isinstance(ev.get("usage"), dict):
                        ru = ev["usage"]
                        usage_out = {
                            "prompt_tokens": int(ru.get("prompt_tokens") or 0),
                            "completion_tokens": int(ru.get("completion_tokens") or 0),
                            "total_tokens": int(ru.get("total_tokens") or 0),
                        }
        except LocalhostOnlyError:
            raise
        except LLMClientError:
            raise
        except (TimeoutError, socket.timeout) as exc:
            raise LLMClientError(f"LM Studio akışı zaman aşımına uğradı ({self.timeout} sn).") from exc
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise LLMClientError(f"LM Studio model bulunamadı veya uç nokta yok (HTTP 404): {eff_model}") from exc
            raise LLMClientError(f"LM Studio sunucusu hata döndürdü (HTTP {exc.code}).") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise LLMClientError(f"LM Studio akışı zaman aşımına uğradı ({self.timeout} sn).") from exc
            raise LLMClientError(f"LM Studio sunucusuna bağlanılamadı ({self.base_url}).") from exc
        except OSError as exc:
            raise LLMClientError(f"LM Studio bağlantı hatası ({self.base_url}): {exc}") from exc

        self.last_usage = usage_out
        self.last_finish_reason = finish_reason
        raw_joined = "".join(chunks)
        clean_text, inline_think = _strip_think_tags(raw_joined)
        self.last_reasoning_content = "\n".join(p for p in ("".join(reasoning_chunks).strip(), inline_think) if p)
        if not clean_text and self.last_reasoning_content:
            raise LLMClientError(
                "THINKING_BUDGET_EXHAUSTED: Model düşünme çıktısı tüm token bütçesini tüketti ve nihai yanıt üretmedi."
            )
        return clean_text, chunks, usage_out

    def generate(
        self,
        prompt: str,
        system_prompt: str = "",
        *,
        model_override: str | None = None,
        max_tokens_override: int | None = None,
        fast_mode: bool = True,
        reasoning_effort: str | None = None,
        temperature: float | None = None,
        images: Sequence[dict[str, Any]] | None = None,
        messages_override: Sequence[dict[str, Any]] | None = None,
        tools: Sequence[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
    ) -> str:
        validate_localhost_url(self.base_url)
        eff_model = str(model_override).strip() if model_override else self._model
        eff_max_tokens = int(max_tokens_override) if max_tokens_override is not None else self.max_tokens
        eff_timeout = float(self.timeout)
        eff_reasoning = normalize_reasoning_effort(reasoning_effort, fast_mode=fast_mode)
        eff_temp = normalize_temperature(temperature, default=0.0)
        messages = _normalize_openai_messages(prompt, system_prompt, messages_override, images=images)

        payload_dict: dict[str, Any] = {
            "model": eff_model,
            "messages": messages,
            "temperature": eff_temp,
            "max_tokens": eff_max_tokens,
        }
        if eff_reasoning is not None:
            payload_dict["reasoning_effort"] = eff_reasoning
        if tools:
            payload_dict["tools"] = list(tools)
            payload_dict["tool_choice"] = tool_choice or "auto"

        opener = urllib.request.build_opener(_NoRedirectHandler(), urllib.request.ProxyHandler({}))
        started = time.perf_counter()

        try:
            with self._open_with_fast_fallback(
                opener,
                payload_dict,
                {"Content-Type": "application/json"},
                timeout=eff_timeout,
            ) as resp:
                raw_body = resp.read().decode("utf-8", errors="replace")
        except LocalhostOnlyError:
            raise
        except (TimeoutError, socket.timeout) as exc:
            raise LLMClientError(
                f"LM Studio isteği zaman aşımına uğradı ({self.timeout} sn)."
            ) from exc
        except urllib.error.HTTPError as exc:
            raise LLMClientError(
                f"LM Studio sunucusu hata döndürdü (HTTP {exc.code})."
            ) from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise LLMClientError(
                    f"LM Studio isteği zaman aşımına uğradı ({self.timeout} sn)."
                ) from exc
            raise LLMClientError(
                f"LM Studio sunucusuna bağlanılamadı ({self.base_url}). Sunucunun açık olduğundan emin olun."
            ) from exc
        except OSError as exc:
            raise LLMClientError(
                f"LM Studio bağlantı hatası ({self.base_url}): {exc}"
            ) from exc

        try:
            elapsed = max(0.001, time.perf_counter() - started)
            data = json.loads(raw_body)
            choice = data["choices"][0]
            msg = choice["message"]
            raw_content = msg.get("content")
            rc = msg.get("reasoning_content")
            self.last_finish_reason = str(choice.get("finish_reason") or "")
            self.last_tool_calls = _parse_openai_tool_calls(msg.get("tool_calls"))
            content_str = raw_content if isinstance(raw_content, str) else ""
            clean_content, inline_think = _strip_think_tags(content_str)
            rc_str = rc.strip() if isinstance(rc, str) else ""
            self.last_reasoning_content = "\n".join(p for p in (rc_str, inline_think) if p)
            raw_usage = data.get("usage")
            raw_timings = data.get("timings") if isinstance(data.get("timings"), dict) else None
            if isinstance(raw_usage, dict):
                self.last_usage = {
                    "prompt_tokens": int(raw_usage.get("prompt_tokens") or 0),
                    "completion_tokens": int(raw_usage.get("completion_tokens") or 0),
                    "total_tokens": int(raw_usage.get("total_tokens") or 0),
                }
            elif raw_timings is not None:
                p_n = int(raw_timings.get("prompt_n") or 0)
                c_n = int(raw_timings.get("predicted_n") or 0)
                self.last_usage = (
                    {"prompt_tokens": p_n, "completion_tokens": c_n, "total_tokens": p_n + c_n}
                    if (p_n > 0 or c_n > 0)
                    else None
                )
            else:
                self.last_usage = None
            ttft_ms = round(
                float(raw_timings["prompt_ms"])
                if (raw_timings and raw_timings.get("prompt_ms") is not None)
                else (elapsed * 1000.0),
                1,
            )
            tps_val: float | None = None
            if raw_timings and raw_timings.get("predicted_per_second") is not None:
                try:
                    raw_tps = float(raw_timings["predicted_per_second"])
                    if raw_tps > 0:
                        tps_val = round(raw_tps, 1)
                except (TypeError, ValueError):
                    tps_val = None
            if tps_val is None and self.last_usage and int(self.last_usage.get("completion_tokens") or 0) > 0:
                tps_val = round(int(self.last_usage["completion_tokens"]) / max(0.05, elapsed), 1)
            self.last_metrics = {
                "ttft_ms": ttft_ms,
                "tokens_per_sec": tps_val,
            }
            if self.last_tool_calls:
                return clean_content
            if not clean_content and self.last_reasoning_content:
                raise LLMClientError(
                    "THINKING_BUDGET_EXHAUSTED: Model düşünme çıktısı tüm token bütçesini tüketti ve nihai yanıt üretmedi."
                )
            if not isinstance(raw_content, str) and not clean_content:
                raise TypeError("content metin değil")
            return clean_content
        except LLMClientError:
            raise
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise LLMClientError(
                "LM Studio beklenmeyen yanıt biçimi döndürdü."
            ) from exc
