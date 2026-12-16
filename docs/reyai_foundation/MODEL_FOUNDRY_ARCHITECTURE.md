# REYAI MODEL FOUNDRY — FUTURE SELF-SPECIALIZATION & LOCAL MODEL TRAINING ARCHITECTURE

**Current Status:** **`ARCHITECTURE_CONTRACT_ONLY_BLOCKED_USER_APPROVAL`** (`model_foundry.py`)  
**Live Training / Model Downloads / Dataset Downloads:** **DISABLED** in Phase E (requires dedicated future user-approved phase).

---

## 1. Architecture & Responsibilities (`model_foundry.py`)
- **Local Model Inventory:** Read-only discovery via `ModelGateway.list_providers_status()`.
- **Agent-Specific Specialization Targets:**
  - **FATİH** (`fatih-specialist-v1`): planning, orchestration, task delegation, verification.
  - **SMYRAL** (`smyral-research-v1`): research, source verification, analysis, document review.
  - **PHALYON** (`phalyon-coder-v1`): software engineering, coding, debugging, testing.
  - Shared base model + per-agent LoRA adapters supported; agent identity, memory, and permissions remain independent of model weights.
- **Quantization (`QuantizationSpec`):** Supports GGUF, QLoRA-4bit, LoRA-8bit metadata (`base_model_ref`, `bit_level` in `{4, 8}`, `quality_loss_metric`, `memory_mb`, `throughput_tok_s`, `license_id`) with `overwrite_original=False` enforced.
- **Dataset Privacy Governance (`TrainingDatasetManifest` & `validate_dataset`):** Rejects private user chats (`contains_private_chats=True`), unapproved datasets (`user_approved=False`), unsanitized/unscanned data, secrets, and prompt-injection samples.
- **Hardware-Aware Training Assessment (`assess_training_hardware`):** Evaluates RAM, VRAM, CPU%, and free disk with OS safety reserves (`2048 MiB` RAM, `768 MiB` VRAM) before planning any future training job.
- **Evaluation Gate, Versioning & Rollback:** `evaluate_version()` requires `turkish_score >= 0.75`, `agent_task_score >= 0.75`, `hallucination_rate <= 0.10`, and `security_passed=True`; `deploy_version()` requires `EVALUATED_PASS` + `confirm_user=True`; `rollback_version()` restores `previous_version_id`.
