"""Model advisor, GGUF download lifecycle, multi-disk target, and embedded llama-server runtime mixin."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from data_governance import assert_no_forbidden_secrets
from llm_interface import MockLLMClient
from local_runtime import DEFAULT_READY_TIMEOUT_SEC, probe_system_memory
from model_advisor import (
    annotate_disks_for_model,
    list_hf_repo_gguf_files,
    recommend_models_for_hardware,
    scan_system_hardware,
    search_hf_gguf_models,
)


class ModelsBackendMixin:
    """Local model management, advisor, downloads, and embedded CUDA llama-server controls."""

    def _on_local_model_activated(self, model_key: str, *, provider: str | None = None) -> None:
        clean_key = str(model_key or "").strip()
        if not clean_key:
            return
        if hasattr(self.llm_client, "_model"):
            try:
                setattr(self.llm_client, "_model", clean_key)
            except Exception:
                pass
        active_prov = provider
        if active_prov is None:
            rt = getattr(self, "llama_runtime", None)
            if rt is not None and rt.active_model_alias == clean_key and rt.check_health(timeout=0.35):
                active_prov = "llama_server"
        if active_prov and hasattr(self.model_gateway, "activate_local_provider"):
            self.model_gateway.activate_local_provider(active_prov, clean_key)
        for pname in ("llama_server", "lmstudio", "ollama"):
            prov = self.model_gateway._providers.get(pname)
            if prov is not None:
                if hasattr(prov, "invalidate_health_cache"):
                    prov.invalidate_health_cache()
                try:
                    if prov.status().value == "READY_LOCAL":
                        prov.list_models()
                except Exception:
                    pass
        self.task_logger.log(f"model activate {clean_key}", "başarılı", f"local_model_activated:{active_prov or 'auto'}")

    def select_best_local_gguf(self) -> dict[str, Any] | None:
        """Select the best local `.gguf` candidate: last used persisted GGUF > best VRAM fit > smallest."""
        try:
            ggufs = [g for g in self.model_manager.list_local_gguf_models() if not g.get("is_embedding")]
        except Exception:
            return None
        if not ggufs:
            return None

        rec = self.model_manager.get_persisted_active_model_record() if hasattr(self.model_manager, "get_persisted_active_model_record") else None
        if isinstance(rec, dict):
            want_path = str(rec.get("gguf_path") or "").strip().lower()
            want_key = str(rec.get("model_key") or "").strip().lower()
            want_id = str(rec.get("model_id") or "").strip().lower()
            for g in ggufs:
                if want_path and str(g.get("path") or "").strip().lower() == want_path:
                    return g
            for g in ggufs:
                mid = str(g.get("model_id") or "").strip().lower()
                fname = str(g.get("filename") or "").strip().lower()
                if (want_key and (mid == want_key or fname == want_key)) or (want_id and mid == want_id):
                    return g

        # Pick largest GGUF that fits comfortably inside available VRAM; otherwise smallest GGUF
        free_vram_gb: float | None = None
        try:
            mem = self.llama_runtime._memory_probe() if hasattr(self.llama_runtime, "_memory_probe") else probe_system_memory()
            free_vram_gb = mem.get("free_vram_gb") or mem.get("total_vram_gb")
        except Exception:
            free_vram_gb = None

        if free_vram_gb is not None and free_vram_gb > 1.5:
            usable = max(1.0, float(free_vram_gb) - 1.2)
            fitting = [g for g in ggufs if float(g.get("size_gb") or 0.0) <= usable]
            if fitting:
                fitting.sort(key=lambda g: float(g.get("size_gb") or 0.0), reverse=True)
                return fitting[0]
        ggufs_sorted = sorted(ggufs, key=lambda g: float(g.get("size_gb") or 0.0))
        return ggufs_sorted[0]

    def get_auto_start_status(self) -> dict[str, Any]:
        st = getattr(self, "_auto_start_state", None)
        if isinstance(st, dict):
            return dict(st)
        return {"status": "idle", "model": None, "error": None}

    def ensure_default_local_model_ready(self, *, background: bool = False) -> dict[str, Any]:
        """Auto-prepare embedded llama-server with the best local GGUF when LM Studio & llama-server are both offline."""
        if self.emergency_stop.is_kill_switch_active or self.emergency_stop.is_read_only_mode:
            return {"action": "skipped", "reason": "security_locked"}

        # Check whether any local provider is already healthy
        for pname in ("llama_server", "lmstudio", "ollama"):
            prov = self.model_gateway._providers.get(pname)
            if prov is None:
                continue
            if hasattr(prov, "invalidate_health_cache"):
                prov.invalidate_health_cache()
            if prov.status().value == "READY_LOCAL":
                models = [m.model_id for m in prov.list_models()]
                if models:
                    return {"action": "already_ready", "provider": pname, "model": models[0]}

        if not self.llama_runtime.is_binary_available():
            return {"action": "unavailable", "reason": "llama_server_binary_missing"}

        cand = self.select_best_local_gguf()
        if cand is None:
            return {"action": "no_local_gguf", "reason": "no_gguf_found"}

        def _do_start() -> dict[str, Any]:
            self._auto_start_state = {
                "status": "loading",
                "model": cand["model_id"],
                "filename": cand["filename"],
                "path": cand["path"],
                "error": None,
            }
            try:
                res = self.start_llama_runtime({"gguf_path": cand["path"], "alias": cand["model_id"]})
                self._auto_start_state = {
                    "status": "ready",
                    "model": cand["model_id"],
                    "filename": cand["filename"],
                    "path": cand["path"],
                    "error": None,
                }
                return {"action": "started", "provider": "llama_server", "model": cand["model_id"], "runtime": res["llama_runtime"]}
            except Exception as exc:
                self._auto_start_state = {
                    "status": "failed",
                    "model": cand["model_id"],
                    "filename": cand["filename"],
                    "path": cand["path"],
                    "error": str(exc),
                }
                return {"action": "failed", "model": cand["model_id"], "error": str(exc)}

        if background:
            cur = getattr(self, "_auto_start_state", None)
            if isinstance(cur, dict) and cur.get("status") == "loading":
                return {"action": "loading", "model": cur.get("model")}
            self._auto_start_state = {
                "status": "loading",
                "model": cand["model_id"],
                "filename": cand["filename"],
                "path": cand["path"],
                "error": None,
            }
            th = threading.Thread(target=_do_start, name="reyai-llama-autostart", daemon=True)
            th.start()
            return {"action": "starting_background", "model": cand["model_id"], "filename": cand["filename"]}

        return _do_start()

    def get_model_advisor(self, *, refresh: bool = False, target_drive: str | None = None) -> dict[str, Any]:
        """Scan host hardware (RAM, GPU/VRAM, all local fixed Disks) and recommend the most stable local model."""
        snap = self.health_monitor.sample(disk_path=self.repo_root) if refresh else self._get_cached_health_snapshot(max_age_sec=10.0)
        if snap is None:
            snap = self.health_monitor.sample(disk_path=self.repo_root)
        saved_cfg = self.model_manager.get_download_target_config()
        clean_td = str(target_drive).strip() if target_drive and str(target_drive).strip() else None
        pref_drive = clean_td or saved_cfg.get("target_drive")
        pref_dir = None if clean_td else saved_cfg.get("target_dir")
        hardware = scan_system_hardware(
            disk_path=self.repo_root,
            health_snapshot=snap,
            disk_partitions_fn=self.model_manager._disk_partitions_fn,
            preferred_drive=pref_drive,
            preferred_dir=pref_dir,
        )
        inv = self.model_manager.list_installed_and_active()

        installed_keys: set[str] = set(inv["installed_keys"])
        active_keys: set[str] = set(inv["active_keys"])
        lm = self.model_gateway._providers.get("lmstudio")
        if lm is not None and not isinstance(self.llm_client, MockLLMClient):
            try:
                if lm.status().value == "READY_LOCAL":
                    for cap in lm.list_models():
                        active_keys.add(cap.model_id)
                        installed_keys.add(cap.model_id)
            except Exception:
                pass
        if inv.get("persisted_active_model") and not active_keys:
            active_keys.add(str(inv["persisted_active_model"]))

        recommendation = recommend_models_for_hardware(
            hardware,
            installed_keys=installed_keys,
            active_keys=active_keys,
        )
        rec_model = recommendation.get("recommended_model")
        if isinstance(rec_model, dict) and rec_model.get("download_size_gb") is not None:
            req_gb = round(float(rec_model["download_size_gb"]) + 1.5, 1)
            hardware["disks"] = annotate_disks_for_model(hardware.get("disks") or [], required_gb=req_gb)
        download_target = self.model_manager.resolve_download_target(
            target_drive=clean_td,
            target_dir=None,
            disks=hardware.get("disks") or [],
        )
        all_local_ggufs = self.model_manager.list_local_gguf_models(include_mmproj=True)
        local_models = [g for g in all_local_ggufs if not g.get("is_mmproj")]
        local_mmprojs = [g for g in all_local_ggufs if g.get("is_mmproj")]
        gen_settings = self.get_generation_settings()
        return {
            "hardware": hardware,
            "recommendation": recommendation,
            "engine": inv["engine"],
            "llama_runtime": self.llama_runtime.status(),
            "local_gguf_files": local_models,
            "local_mmproj_files": local_mmprojs,
            "generation_settings": gen_settings,
            "installed_keys": sorted(installed_keys),
            "active_keys": sorted(active_keys),
            "download_target": download_target,
            "job": self.model_manager.get_job_status(),
        }

    def get_generation_settings(self) -> dict[str, Any]:
        """Return persisted local generation controls (temperature & ctx_size) and reload status."""
        settings = self.model_manager.get_generation_settings()
        rt_status = self.llama_runtime.status() if getattr(self, "llama_runtime", None) is not None else {}
        active_ctx = int(rt_status.get("ctx_size") or settings["ctx_size"])
        requires_reload = bool(rt_status.get("running") and active_ctx != int(settings["ctx_size"]))
        return {
            **settings,
            "active_ctx_size": active_ctx,
            "requires_reload": requires_reload,
        }

    def update_generation_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Persist temperature and ctx_size sliders and sync llama_runtime default context size."""
        self.emergency_stop.assert_tool_allowed("models.config", is_mutating=True)
        saved = self.model_manager.set_generation_settings(
            temperature=payload.get("temperature"),
            ctx_size=payload.get("ctx_size"),
        )
        if getattr(self, "llama_runtime", None) is not None:
            self.llama_runtime.ctx_size = int(saved["ctx_size"])
        self.task_logger.log(
            "model generation settings",
            "başarılı",
            f"temperature={saved['temperature']} ctx_size={saved['ctx_size']}",
        )
        return self.get_generation_settings()

    def delete_local_gguf_model(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Delete a discovered local `.gguf` (or `mmproj`) file safely and return refreshed advisor snapshot."""
        self.emergency_stop.assert_tool_allowed("models.delete", is_mutating=True)
        raw_path = str(payload.get("gguf_path") or payload.get("path") or "").strip()
        assert_no_forbidden_secrets(raw_path, field_name="gguf_path")
        res = self.model_manager.delete_local_gguf(raw_path)
        if res.get("stopped_runtime"):
            if hasattr(self.model_gateway, "clear_active_local_provider"):
                self.model_gateway.clear_active_local_provider("llama_server")
            prov = self.model_gateway._providers.get("llama_server")
            if prov is not None and hasattr(prov, "invalidate_health_cache"):
                prov.invalidate_health_cache()
        self.task_logger.log(
            f"model delete {res['filename']}",
            "başarılı",
            f"freed={res['freed_gb']}GB stopped_runtime={res['stopped_runtime']}",
        )
        return {
            **res,
            "advisor": self.get_model_advisor(refresh=True),
            "intelligence": self.get_intelligence_status(),
        }

    def set_model_download_target(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Persist user-selected model download drive / folder and return refreshed advisor snapshot."""
        self.emergency_stop.assert_tool_allowed("models.config", is_mutating=True)
        raw_drive = payload.get("target_drive")
        raw_dir = payload.get("target_dir")
        target_drive = str(raw_drive).strip() if raw_drive is not None and str(raw_drive).strip() else None
        target_dir = str(raw_dir).strip() if raw_dir is not None and str(raw_dir).strip() else None
        if target_drive:
            assert_no_forbidden_secrets(target_drive, field_name="target_drive")
        if target_dir:
            assert_no_forbidden_secrets(target_dir, field_name="target_dir")
        saved = self.model_manager.set_download_target_config(
            target_drive=target_drive,
            target_dir=target_dir,
        )
        self.task_logger.log(
            "model target config",
            "başarılı",
            f"drive={saved.get('target_drive')} dir={saved.get('target_dir')}",
        )
        advisor = self.get_model_advisor(refresh=True)
        return {**advisor, "download_target": saved}

    def search_hf_gguf_models(self, *, query: str = "", limit: int = 15) -> dict[str, Any]:
        """Search Hugging Face Hub live for GGUF repositories sorted by downloads."""
        return search_hf_gguf_models(
            query=query,
            limit=limit,
            http_opener=self.model_manager._http_opener,
        )

    def list_hf_repo_gguf_files(self, *, repo_id: str) -> dict[str, Any]:
        """List `.gguf` files, sizes, download URLs, and live VRAM/RAM fit badges for a Hugging Face repo."""
        mem: dict[str, Any] = {}
        try:
            rt = getattr(self, "llama_runtime", None)
            mem = rt._memory_probe() if (rt is not None and hasattr(rt, "_memory_probe")) else probe_system_memory()
        except Exception:
            mem = {}

        free_vram_gb = mem.get("free_vram_gb")
        total_vram_gb = mem.get("total_vram_gb")
        free_ram_gb = mem.get("free_ram_gb")
        total_ram_gb = mem.get("total_ram_gb")

        if free_vram_gb is None or free_ram_gb is None:
            try:
                snap = self._get_cached_health_snapshot(max_age_sec=10.0)
                if snap is not None:
                    if free_ram_gb is None and getattr(snap, "ram_available_mb", None) is not None:
                        free_ram_gb = round(float(snap.ram_available_mb) / 1024.0, 2)
                    if total_ram_gb is None and getattr(snap, "ram_total_mb", None) is not None:
                        total_ram_gb = round(float(snap.ram_total_mb) / 1024.0, 2)
                    v_tot = getattr(snap, "gpu_vram_total_mb", None)
                    v_used = getattr(snap, "gpu_vram_used_mb", None)
                    if total_vram_gb is None and v_tot is not None:
                        total_vram_gb = round(float(v_tot) / 1024.0, 2)
                    if free_vram_gb is None and v_tot is not None:
                        free_vram_gb = round(max(0.0, float(v_tot) - float(v_used or 0.0)) / 1024.0, 2)
            except Exception:
                pass

        return list_hf_repo_gguf_files(
            repo_id=repo_id,
            free_vram_gb=free_vram_gb,
            total_vram_gb=total_vram_gb,
            free_ram_gb=free_ram_gb,
            total_ram_gb=total_ram_gb,
            http_opener=self.model_manager._http_opener,
        )

    def start_model_download(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Start background download & auto-activation for a catalog model or a Hugging Face GGUF file."""
        self.emergency_stop.assert_tool_allowed("models.download", is_mutating=True)
        raw_repo_id = str(payload.get("repo_id") or "").strip()
        raw_filename = str(payload.get("filename") or "").strip()
        raw_drive = payload.get("target_drive")
        raw_dir = payload.get("target_dir")
        target_drive = str(raw_drive).strip() if raw_drive is not None and str(raw_drive).strip() else None
        target_dir = str(raw_dir).strip() if raw_dir is not None and str(raw_dir).strip() else None
        if target_drive:
            assert_no_forbidden_secrets(target_drive, field_name="target_drive")
        if target_dir:
            assert_no_forbidden_secrets(target_dir, field_name="target_dir")

        advisor = self.get_model_advisor(refresh=True, target_drive=target_drive)
        disks = advisor["hardware"].get("disks") or []
        effective_free_gb = advisor["hardware"].get("disk_free_gb")
        if target_drive or target_dir:
            resolved_t = self.model_manager.resolve_download_target(
                target_drive=target_drive,
                target_dir=target_dir,
                disks=disks,
            )
            if resolved_t.get("free_gb") is not None:
                effective_free_gb = resolved_t["free_gb"]

        if raw_repo_id or raw_filename:
            if not raw_repo_id or not raw_filename:
                raise ValueError("Hugging Face indirmesi için hem 'repo_id' hem 'filename' gereklidir.")
            raw_size_bytes = payload.get("size_bytes")
            size_bytes = int(raw_size_bytes) if raw_size_bytes is not None and str(raw_size_bytes).strip().isdigit() else 0
            raw_size_gb = payload.get("size_gb")
            size_gb = float(raw_size_gb) if isinstance(raw_size_gb, (int, float)) and not isinstance(raw_size_gb, bool) else None
            raw_sha = str(payload.get("sha256") or "").strip() or None
            job = self.model_manager.start_hf_gguf_download(
                repo_id=raw_repo_id,
                filename=raw_filename,
                size_bytes=size_bytes,
                size_gb=size_gb,
                expected_sha256=raw_sha,
                disk_free_gb=effective_free_gb,
                target_drive=target_drive,
                target_dir=target_dir,
                disks=disks,
            )
            self.task_logger.log(
                f"model download hf {raw_repo_id}/{raw_filename}",
                "başarılı",
                f"status={job.get('status')} target={job.get('target_dir') or ''}",
            )
            return {"job": job, "model_id": job.get("model_id"), "repo_id": raw_repo_id, "filename": raw_filename}

        raw_id = str(payload.get("model_id") or "recommended").strip()
        assert_no_forbidden_secrets(raw_id, field_name="model_id")
        if raw_id.lower() == "recommended":
            rec_model = advisor["recommendation"].get("recommended_model")
            if not isinstance(rec_model, dict) or not rec_model.get("model_id"):
                raise ValueError("Sistem için önerilen model belirlenemedi.")
            target_id = str(rec_model["model_id"])
        else:
            target_id = raw_id
        job = self.model_manager.start_download_and_activate(
            target_id,
            disk_free_gb=effective_free_gb,
            target_drive=target_drive,
            target_dir=target_dir,
            disks=disks,
            prefer_direct_gguf=bool(payload.get("prefer_direct_gguf", False)),
        )
        self.task_logger.log(
            f"model download {target_id}",
            "başarılı",
            f"status={job.get('status')} target={job.get('target_dir') or ''}",
        )
        return {"job": job, "model_id": target_id}

    def get_model_download_status(self) -> dict[str, Any]:
        return {
            "job": self.model_manager.get_job_status(),
            "active_model": getattr(self.llm_client, "model_name", None),
        }

    def pause_model_download(self) -> dict[str, Any]:
        job = self.model_manager.pause_download()
        self.task_logger.log("model download pause", "başarılı", f"status={job.get('status')}")
        return {"job": job}

    def resume_model_download(self) -> dict[str, Any]:
        job = self.model_manager.resume_download()
        self.task_logger.log("model download resume", "başarılı", f"status={job.get('status')}")
        return {"job": job}

    def cancel_model_download(self) -> dict[str, Any]:
        job = self.model_manager.cancel_download()
        self.task_logger.log("model download cancel", "başarılı", f"status={job.get('status')}")
        return {"job": job}

    def start_llama_runtime(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Start/switch embedded CUDA llama-server directly on a discovered local `.gguf` file."""
        self.emergency_stop.assert_tool_allowed("llama_server.start", is_mutating=True)
        raw_path = str(payload.get("gguf_path") or "").strip()
        assert_no_forbidden_secrets(raw_path, field_name="gguf_path")
        allowed = self.model_manager.resolve_allowed_gguf_path(raw_path)
        alias = str(payload.get("alias") or allowed["model_id"]).strip() or allowed["model_id"]
        assert_no_forbidden_secrets(alias, field_name="alias")
        raw_ctx = payload.get("ctx_size")
        if raw_ctx is not None and str(raw_ctx).strip().isdigit():
            ctx_size: int | None = int(raw_ctx)
        else:
            saved_gen = self.model_manager.get_generation_settings()
            ctx_size = int(saved_gen.get("ctx_size") or 8192)
        raw_mmproj = payload.get("mmproj_path", "auto")
        if raw_mmproj not in (None, "auto", ""):
            mm_allowed = self.model_manager.resolve_allowed_gguf_path(str(raw_mmproj), include_mmproj=True)
            eff_mmproj: str | None = mm_allowed["path"]
        else:
            eff_mmproj = "auto" if raw_mmproj == "auto" else None
        raw_ngl = payload.get("n_gpu_layers", "auto")
        raw_timeout = payload.get("ready_timeout_sec")
        eff_timeout = (
            max(5.0, min(300.0, float(raw_timeout)))
            if isinstance(raw_timeout, (int, float)) and not isinstance(raw_timeout, bool)
            else DEFAULT_READY_TIMEOUT_SEC
        )
        status = self.llama_runtime.start_model(
            allowed["path"],
            alias=alias,
            ctx_size=ctx_size,
            n_gpu_layers=raw_ngl,
            mmproj_path=eff_mmproj,
            ready_timeout_sec=eff_timeout,
        )
        self.model_manager._persist_active_model(
            alias,
            model_id=allowed["model_id"],
            gguf_path=allowed["path"],
            engine="llama_server",
        )
        self._on_local_model_activated(alias, provider="llama_server")
        offload_summary = (status.get("offload") or {}).get("summary_tr") or allowed["filename"]
        self.task_logger.log(f"llama_server start {alias}", "başarılı", offload_summary[:180])
        return {
            "llama_runtime": status,
            "provider": "llama_server",
            "active_model": alias,
            "active_filename": allowed["filename"],
            "advisor": self.get_model_advisor(refresh=True),
            "intelligence": self.get_intelligence_status(),
        }

    def stop_llama_runtime(self) -> dict[str, Any]:
        """Stop embedded llama-server to immediately release GPU VRAM."""
        self.emergency_stop.assert_tool_allowed("llama_server.stop", is_mutating=True)
        status = self.llama_runtime.stop()
        if hasattr(self.model_gateway, "clear_active_local_provider"):
            self.model_gateway.clear_active_local_provider("llama_server")
        prov = self.model_gateway._providers.get("llama_server")
        if prov is not None and hasattr(prov, "invalidate_health_cache"):
            prov.invalidate_health_cache()
        self.task_logger.log("llama_server stop", "başarılı", "vram_released")
        return {
            "llama_runtime": status,
            "advisor": self.get_model_advisor(refresh=True),
            "intelligence": self.get_intelligence_status(),
        }

