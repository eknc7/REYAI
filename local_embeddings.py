"""REYAI GPU-Independent CPU/ONNX Local Embedding Service (Item 3).

Runs multilingual/Turkish semantic embeddings strictly on CPU via `fastembed` + `onnxruntime`
(`CPUExecutionProvider`), consuming 0 MB of GPU VRAM so the entire 8 GB GPU remains dedicated
to the local chat LLM.

Includes `HybridEmbeddingChain`:
  1. CPU/ONNX (`LocalOnnxEmbeddingProvider`) — primary, zero-VRAM
  2. LM Studio `/v1/embeddings` (`LMStudioEmbeddingClient`) — optional fallback
  3. Graceful degradation to `lexical_only` (FTS5 + Turkish lexical search) if unavailable
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable, Sequence

try:
    from fastembed import TextEmbedding as _FastEmbedTextEmbedding  # type: ignore[import-untyped]
except Exception:  # pragma: no cover
    _FastEmbedTextEmbedding = None  # type: ignore[assignment]

DEFAULT_CPU_EMBEDDING_MODEL = "intfloat/multilingual-e5-small"
DEFAULT_CPU_EMBEDDING_DIM = 384


class LocalOnnxEmbeddingProvider:
    """Lazy-initialized CPU-only ONNX multilingual embedding provider (0 MB GPU VRAM)."""

    def __init__(
        self,
        *,
        model_name: str = DEFAULT_CPU_EMBEDDING_MODEL,
        cache_dir: Path | str | None = None,
        threads: int | None = None,
        enabled: bool = True,
        backend_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.model_name = str(model_name or DEFAULT_CPU_EMBEDDING_MODEL).strip()
        self.cache_dir = Path(cache_dir).resolve() if cache_dir else None
        self.threads = threads
        self.enabled = bool(enabled)
        self._backend_factory = backend_factory
        self._lock = threading.RLock()
        self._model: Any | None = None
        self._last_error: str | None = None

    @property
    def is_runtime_installed(self) -> bool:
        return self._backend_factory is not None or _FastEmbedTextEmbedding is not None

    def is_available(self) -> bool:
        return bool(self.enabled and self.is_runtime_installed)

    def _ensure_model(self) -> Any:
        with self._lock:
            if self._model is not None:
                return self._model
            if not self.enabled:
                raise RuntimeError("CPU/ONNX embedding servisi devre dışı.")
            factory = self._backend_factory or _FastEmbedTextEmbedding
            if factory is None:
                raise RuntimeError("CPU/ONNX embedding paketi (fastembed / onnxruntime) kurulu değil.")
            kwargs: dict[str, Any] = {
                "model_name": self.model_name,
                "providers": ["CPUExecutionProvider"],
            }
            if self.cache_dir is not None:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                kwargs["cache_dir"] = str(self.cache_dir)
            if self.threads is not None and int(self.threads) > 0:
                kwargs["threads"] = int(self.threads)
            try:
                self._model = factory(**kwargs)
                self._last_error = None
                return self._model
            except TypeError:
                # Fallback for simplified test stub factories that only take model_name
                self._model = factory(model_name=self.model_name)
                self._last_error = None
                return self._model
            except Exception as exc:
                self._last_error = str(exc)
                raise RuntimeError(f"CPU/ONNX embedding modeli yüklenemedi: {exc}") from exc

    def embed_texts(self, texts: Sequence[str], *, is_query: bool = False) -> list[list[float]]:
        clean = [str(t or "").strip() for t in texts]
        if not clean:
            return []
        model = self._ensure_model()
        # E5 multilingual models perform best with "query: " / "passage: " prefixes
        if "e5" in self.model_name.lower():
            prefix = "query: " if is_query else "passage: "
            prepared = [t if t.startswith(("query: ", "passage: ")) else f"{prefix}{t}" for t in clean]
        else:
            prepared = clean
        try:
            raw_vecs = list(model.embed(prepared))
        except Exception as exc:
            with self._lock:
                self._last_error = str(exc)
            raise RuntimeError(f"CPU/ONNX embedding hesaplanamadı: {exc}") from exc

        vectors: list[list[float]] = []
        for v in raw_vecs:
            if hasattr(v, "tolist"):
                vec_list = [float(x) for x in v.tolist()]
            else:
                vec_list = [float(x) for x in v]
            if not vec_list:
                raise RuntimeError("Boş CPU/ONNX embedding vektörü üretildi.")
            vectors.append(vec_list)
        if len(vectors) != len(clean):
            raise RuntimeError("CPU/ONNX embedding vektör sayısı girdi sayısıyla uyuşmuyor.")
        return vectors

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "engine": "cpu_onnx_fastembed",
                "model_name": self.model_name,
                "device": "cpu",
                "vram_mb": 0,
                "enabled": self.enabled,
                "runtime_installed": self.is_runtime_installed,
                "loaded": self._model is not None,
                "cache_dir": str(self.cache_dir) if self.cache_dir else None,
                "last_error": self._last_error,
            }


class HybridEmbeddingChain:
    """Zero-VRAM CPU/ONNX primary embedding provider with optional secondary fallback."""

    def __init__(
        self,
        *,
        primary: LocalOnnxEmbeddingProvider,
        fallback: Any | None = None,
    ) -> None:
        self.primary = primary
        self.fallback = fallback
        self.model_name = primary.model_name
        self.last_active_mode: str = "none"
        self.last_model_name: str = primary.model_name

    def embed_texts(self, texts: Sequence[str], *, is_query: bool = False) -> list[list[float]]:
        if self.primary.is_available():
            try:
                vecs = self.primary.embed_texts(texts, is_query=is_query)
                self.last_active_mode = "cpu_onnx_live"
                self.last_model_name = self.primary.model_name
                self.model_name = self.primary.model_name
                return vecs
            except Exception:
                pass
        if self.fallback is not None:
            vecs = self.fallback.embed_texts(texts)
            self.last_active_mode = "lmstudio_live"
            self.last_model_name = getattr(self.fallback, "model_name", "lmstudio")
            self.model_name = self.last_model_name
            return vecs
        self.last_active_mode = "lexical_only"
        raise RuntimeError("Hiçbir yerel embedding sağlayıcısı kullanılamıyor.")

    def status(self) -> dict[str, Any]:
        return {
            "primary": self.primary.status(),
            "fallback_configured": self.fallback is not None,
            "last_active_mode": self.last_active_mode,
            "last_model_name": self.last_model_name,
        }
