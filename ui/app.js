import {
  createBrandHeaderLockup,
  createIcon,
  createReyhanBlossomMotif,
  createReyhanFiliziMark,
} from "./design_system/icons.js";
import { renderMarkdownInto } from "./markdown_dom.js";

const SCREENS = [
  { id: "chat", label: "Sohbet", icon: "chat" },
  { id: "documents", label: "Belgelerim (RAG)", icon: "learn" },
  { id: "skills", label: "Becerilerim", icon: "skills" },
  { id: "settings", label: "Ayarlar & Gizlilik", icon: "settings" },
];

const LARGE_TEXT_WARN_CHARS = 3500;
const REASONING_STORAGE_KEY = "reyai_reasoning_effort";
const TELEMETRY_STORAGE_KEY = "reyai_telemetry_strip_open";
const TELEMETRY_POLL_MS = 2800;
const ACCENT_STORAGE_KEY = "reyai_accent_color";
const ACCENT_PRESETS = [
  { id: "mor", label: "Mor Reyhan", dotClass: "accent-dot-mor", backendAccent: "mor" },
  { id: "blue", label: "Safir Mavi", dotClass: "accent-dot-blue", backendAccent: "botanical" },
  { id: "graphite", label: "Grafit", dotClass: "accent-dot-graphite", backendAccent: "mono" },
];
const ACCENT_PRESET_MAP = Object.fromEntries(ACCENT_PRESETS.map((a) => [a.id, a]));

const SLASH_COMMANDS = [
  {
    cmd: "/özetle",
    desc: "Metni temel noktalarıyla net maddeler halinde özetle",
    template: "Aşağıdaki metni temel noktalarıyla net ve kısa maddeler halinde özetle: ",
  },
  {
    cmd: "/kod",
    desc: "Temiz, çalışır ve kopyalanabilir kod üret",
    template: "Temiz, çalışır ve iyi yapılandırılmış kod yaz: ",
  },
  {
    cmd: "/ingilizce",
    desc: "Metni doğal ve akıcı İngilizceye çevir",
    template: "Aşağıdaki metni doğal ve akıcı İngilizceye çevir: ",
  },
  {
    cmd: "/hata-ayıkla",
    desc: "Kod veya hata çıktısını incele, kök nedeni bul ve düzelt",
    template: "Aşağıdaki kod veya hata çıktısını incele, kök nedeni bul ve düzeltmeyi göster: ",
  },
  {
    cmd: "/sadeleştir",
    desc: "Metni anlamını bozmadan sade ve akıcı Türkçeye çevir",
    template: "Aşağıdaki metni anlamını koruyarak daha sade, açık ve anlaşılır Türkçeye dönüştür: ",
  },
];
const REASONING_LEVELS = [
  {
    id: "none",
    label: "Kapalı (Hızlı)",
    shortLabel: "Kapalı",
    desc: "İç düşünme kapalı; en hızlı ve doğrudan yanıt (en az 2048 token).",
  },
  {
    id: "low",
    label: "Düşük",
    shortLabel: "Düşük",
    desc: "Kısa iç düşünme adımları ve dengeli hız (en az 2048 token).",
  },
  {
    id: "medium",
    label: "Orta",
    shortLabel: "Orta",
    desc: "Kapsamlı akıl yürütme ve derin analiz (4096 token).",
  },
  {
    id: "high",
    label: "Yüksek",
    shortLabel: "Yüksek",
    desc: "Maksimum akıl yürütme ve uzun yanıt bütçesi (6144 token).",
  },
];
const REASONING_LEVEL_MAP = Object.fromEntries(REASONING_LEVELS.map((r) => [r.id, r]));

function loadSavedReasoningEffort() {
  try {
    const saved = String(window.localStorage?.getItem(REASONING_STORAGE_KEY) || "").trim().toLowerCase();
    if (saved && saved in REASONING_LEVEL_MAP) return saved;
  } catch {
    // Ignore storage access errors in restricted contexts
  }
  return "none";
}

function persistReasoningEffort(level) {
  try {
    window.localStorage?.setItem(REASONING_STORAGE_KEY, level);
  } catch {
    // Ignore storage access errors
  }
}

function loadSavedTelemetryOpen() {
  try {
    const raw = String(window.localStorage?.getItem(TELEMETRY_STORAGE_KEY) || "").trim().toLowerCase();
    return raw === "1" || raw === "true";
  } catch {
    return false;
  }
}

function persistTelemetryOpen(isOpen) {
  try {
    window.localStorage?.setItem(TELEMETRY_STORAGE_KEY, isOpen ? "1" : "0");
  } catch {
    // Ignore storage access errors
  }
}

function loadSavedAccentColor() {
  try {
    const raw = String(window.localStorage?.getItem(ACCENT_STORAGE_KEY) || "").trim().toLowerCase();
    if (raw in ACCENT_PRESET_MAP) return raw;
    if (raw === "botanical") return "blue";
    if (raw === "mono") return "graphite";
  } catch {
    // Ignore storage access errors
  }
  return "mor";
}

function persistAccentColor(accentId) {
  try {
    window.localStorage?.setItem(ACCENT_STORAGE_KEY, accentId);
  } catch {
    // Ignore storage access errors
  }
}

const TURKISH_SKILL_TEMPLATES = [
  {
    name: "3 Maddelik Özetçi",
    classification: "general",
    shortDesc: "Uzun belge ve metinleri en fazla 3 net madde halinde özetler.",
    instruction:
      "Verilen belgeyi veya metni incele, gereksiz detayları çıkar ve en önemli noktaları tam olarak 3 kısa, anlaşılır Türkçe madde halinde özetle.",
    outputFormat: "3 numaralı madde (kısa ve net Türkçe)",
  },
  {
    name: "Sözleşme/Metin Risk Tarayıcı",
    classification: "professional",
    shortDesc: "Cezai şartları, yükümlülükleri ve belirsiz ifadeleri risk derecesiyle listeler.",
    instruction:
      "Sözleşme veya belgeleri incelerken cezai şartları, süre ve fesih maddelerini, tek taraflı yükümlülükleri ve belirsiz ifadeleri tespit edip risk derecesiyle birlikte Türkçe listele.",
    outputFormat: "Risk başlığı, belge alıntısı ve kısa öneri",
  },
  {
    name: "Sade Türkçe Düzenleyici",
    classification: "general",
    shortDesc: "Karmaşık veya ağır metinleri anlamını bozmadan akıcı, sade Türkçeye çevirir.",
    instruction:
      "Verilen metni anlamını koruyarak sade, akıcı ve günlük Türkçeye dönüştür; gereksiz yabancı kelimeleri ve uzun karmaşık cümleleri sadeleştir.",
    outputFormat: "Sadeleştirilmiş akıcı Türkçe metin",
  },
];

const state = {
  screen: "chat",
  overview: null,
  layoutData: null,
  securityData: null,
  intelligenceData: null,
  providersData: null,
  kbDocuments: [],
  kbAnswerResult: null,
  userSkills: [],
  profProfile: null,
  securitySession: null,
  chatOfflineInfo: null,
  reasoningEffort: loadSavedReasoningEffort(),
  chatFastMode: loadSavedReasoningEffort() === "none",
  activeMode: "general", // "general" | "document_expert" | "skill:<skill_id>"
  activeDoc: null, // { doc_id, filename }
  activeDocs: [], // [{ doc_id, filename, chunk_count }]
  chatBusy: false,
  chatAbortController: null,
  chatLog: [],
  chatSessions: [],
  currentSessionId: null,
  chatHistoryQuery: "",
  modelAdvisorData: null,
  selectedTargetDrive: null,
  selectedTargetDir: null,
  modelPollTimer: null,
  modelsModalOpen: false,
  runtimeStartingPath: null,
  hfSearchQuery: "",
  hfSearchResults: [],
  hfSearchLoading: false,
  hfSearchError: "",
  hfSearchExecuted: false,
  hfSelectedRepoId: null,
  hfRepoFiles: [],
  hfRepoFilesLoading: false,
  hfRepoFilesError: "",
  hfRepoMemory: null,
  pendingImages: [],
  pendingDocuments: [],
  generationSettings: { temperature: 0.2, ctx_size: 8192, active_ctx_size: 8192, requires_reload: false },
  accentColor: loadSavedAccentColor(),
  telemetryStripOpen: loadSavedTelemetryOpen(),
  telemetryData: null,
  telemetryTimer: null,
  telemetryInFlight: false,
  contextUsage: { used: 0, max: 8192 },
  editingMessageIdx: null,
  chatAutoScrollPinned: true,
  vramStopping: false,
  cmdPaletteMode: "commands",
  cmdPaletteQuery: "",
  cmdPaletteActiveIdx: 0,
  cmdPaletteItems: [],
  lastFocusedEl: null,
  quotedSelection: "",
  modePopoverOpen: false,
  slashPopoverOpen: false,
  slashActiveIdx: 0,
  slashFiltered: [],
  compactingContext: false,
  userMemories: [],
  watchFolders: [],
  snippingScreen: false,
};

const ALLOWED_VISION_MIMES = new Set(["image/png", "image/jpeg", "image/webp", "image/gif"]);
const ALLOWED_VISION_EXTS = new Set([".png", ".jpg", ".jpeg", ".webp", ".gif"]);
const ALLOWED_DOC_EXTS = new Set([
  ".pdf",
  ".docx",
  ".xlsx",
  ".txt",
  ".md",
  ".csv",
  ".json",
  ".py",
  ".js",
  ".ts",
  ".yaml",
  ".yml",
  ".sql",
  ".html",
  ".css",
  ".log",
]);
const DANGEROUS_FILE_EXTS = new Set([
  ".exe",
  ".bat",
  ".cmd",
  ".com",
  ".msi",
  ".dll",
  ".sys",
  ".scr",
  ".ps1",
  ".vbs",
  ".vbe",
  ".wsf",
  ".wsh",
  ".hta",
  ".cpl",
  ".pif",
  ".sh",
  ".bin",
  ".so",
  ".dylib",
  ".jar",
  ".lnk",
  ".reg",
]);
const MAX_VISION_IMAGE_BYTES = 8 * 1024 * 1024;
const MAX_VISION_IMAGES = 4;
const MAX_DOCK_DOCUMENT_BYTES = 20 * 1024 * 1024;
const MAX_DOCK_DOCUMENTS = 5;

function getFileExtension(filename) {
  const clean = String(filename || "").trim();
  const idx = clean.lastIndexOf(".");
  if (idx <= 0 || idx === clean.length - 1) return "";
  return clean.slice(idx).toLowerCase();
}

function formatFileSize(bytes) {
  const n = Number(bytes || 0);
  if (!Number.isFinite(n) || n <= 0) return "0 B";
  if (n < 1024) return `${Math.round(n)} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10 * 1024 ? 1 : 0)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

function getAttachmentBadgeMeta(ext) {
  const low = String(ext || "").toLowerCase();
  if (low === ".pdf") return { label: "PDF", icon: "file", tone: "pdf" };
  if (low === ".docx") return { label: "DOCX", icon: "file", tone: "doc" };
  if (low === ".xlsx" || low === ".csv") return { label: low.slice(1).toUpperCase(), icon: "summary", tone: "sheet" };
  if ([".py", ".js", ".ts", ".json", ".yaml", ".yml", ".sql", ".html", ".css"].includes(low)) {
    return { label: low.slice(1).toUpperCase(), icon: "code", tone: "code" };
  }
  return { label: (low.slice(1) || "TXT").toUpperCase(), icon: "file", tone: "text" };
}

function readFileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("Görsel okunamadı."));
    reader.readAsDataURL(file);
  });
}

function renderDockAttachmentStrip() {
  const strip = document.getElementById("dock-attachment-strip") || document.getElementById("dock-image-strip");
  if (!strip) return;
  const imgs = Array.isArray(state.pendingImages) ? state.pendingImages : [];
  const docs = Array.isArray(state.pendingDocuments) ? state.pendingDocuments : [];
  if (!imgs.length && !docs.length) {
    strip.replaceChildren();
    strip.hidden = true;
    return;
  }
  strip.hidden = false;
  const nodes = [];

  imgs.forEach((img, idx) => {
    nodes.push(
      el(
        "div",
        { className: "dock-image-thumb-card dock-att-card", role: "listitem", "data-att-kind": "image", "data-img-idx": String(idx) },
        el("img", {
          className: "dock-image-thumb",
          src: img.data_url,
          alt: img.name || `Görsel ${idx + 1}`,
          width: "40",
          height: "40",
        }),
        el(
          "div",
          { className: "dock-att-info" },
          el("span", { className: "dock-image-name", title: img.name || "", textContent: img.name || `Görsel ${idx + 1}` }),
          el("span", { className: "dock-att-meta", textContent: `Görsel · ${formatFileSize(img.size_bytes)}` })
        ),
        el("button", {
          type: "button",
          className: "dock-image-remove",
          "aria-label": `${img.name || "Görseli"} kaldır`,
          onClick: () => {
            state.pendingImages.splice(idx, 1);
            renderDockAttachmentStrip();
          },
          textContent: "×",
        })
      )
    );
  });

  docs.forEach((doc, idx) => {
    const badge = getAttachmentBadgeMeta(doc.ext);
    const statusText =
      doc.status === "indexing"
        ? "İndeksleniyor..."
        : doc.status === "ready"
          ? "Hazır"
          : doc.status === "error"
            ? "Hata"
            : "";
    const statusClass =
      doc.status === "indexing"
        ? "dock-att-status is-indexing"
        : doc.status === "ready"
          ? "dock-att-status is-ready"
          : doc.status === "error"
            ? "dock-att-status is-error"
            : "";

    nodes.push(
      el(
        "div",
        {
          className: `dock-att-card dock-doc-card is-tone-${badge.tone}`,
          role: "listitem",
          "data-att-kind": "document",
          "data-doc-idx": String(idx),
          "data-doc-status": doc.status || "pending",
        },
        el(
          "span",
          { className: `dock-att-icon is-tone-${badge.tone}`, "aria-hidden": "true" },
          createIcon(badge.icon, 16),
          el("span", { className: "dock-att-ext", textContent: badge.label })
        ),
        el(
          "div",
          { className: "dock-att-info" },
          el("span", { className: "dock-image-name", title: doc.name, textContent: doc.name }),
          el(
            "div",
            { className: "dock-att-subrow" },
            el("span", { className: "dock-att-meta", textContent: formatFileSize(doc.size_bytes) }),
            statusText
              ? el("span", {
                  className: statusClass,
                  title: doc.error || statusText,
                  textContent: statusText,
                })
              : null
          )
        ),
        el("button", {
          type: "button",
          className: "dock-image-remove",
          disabled: doc.status === "indexing",
          "aria-label": `${doc.name} dosyasını kaldır`,
          onClick: () => {
            if (doc.status === "indexing") return;
            state.pendingDocuments.splice(idx, 1);
            renderDockAttachmentStrip();
          },
          textContent: "×",
        })
      )
    );
  });

  strip.replaceChildren(...nodes);
}

function renderDockImageStrip() {
  renderDockAttachmentStrip();
}

function guessImageMime(file, ext) {
  const raw = String(file?.type || "").toLowerCase();
  if (raw === "image/jpg") return "image/jpeg";
  if (ALLOWED_VISION_MIMES.has(raw)) return raw;
  if (ext === ".png") return "image/png";
  if (ext === ".jpg" || ext === ".jpeg") return "image/jpeg";
  if (ext === ".webp") return "image/webp";
  if (ext === ".gif") return "image/gif";
  return "";
}

async function addFilesToDock(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) return;
  let addedImages = 0;
  let addedDocs = 0;
  const warnings = [];

  for (const f of files) {
    const fname = String(f.name || "").trim() || "ek_dosya";
    const ext = getFileExtension(fname);

    if (ext && DANGEROUS_FILE_EXTS.has(ext)) {
      warnings.push(`Güvenlik uyarısı: '${fname}' (${ext}) çalıştırılabilir/tehlikeli dosya türü olduğu için engellendi.`);
      continue;
    }

    const imgMime = guessImageMime(f, ext);
    const isImage = Boolean(imgMime && (ALLOWED_VISION_MIMES.has(imgMime) || ALLOWED_VISION_EXTS.has(ext)));
    if (isImage) {
      if (state.pendingImages.length >= MAX_VISION_IMAGES) {
        warnings.push(`Tek mesajda en fazla ${MAX_VISION_IMAGES} görsel eklenebilir.`);
        continue;
      }
      if (!f.size) {
        warnings.push(`'${fname}' boş görsel dosyası olduğu için eklenemedi.`);
        continue;
      }
      if (f.size > MAX_VISION_IMAGE_BYTES) {
        warnings.push(`'${fname}' görseli 8 MB boyut sınırını aşıyor (${formatFileSize(f.size)}).`);
        continue;
      }
      try {
        const dataUrl = await readFileAsDataUrl(f);
        if (!dataUrl.startsWith("data:image/")) continue;
        state.pendingImages.push({
          name: fname || `ekran_goruntusu_${state.pendingImages.length + 1}.png`,
          mime_type: imgMime,
          size_bytes: Number(f.size || 0),
          data_url: dataUrl,
        });
        addedImages += 1;
      } catch (err) {
        warnings.push(`${fname}: ${err.message || "Görsel okunamadı."}`);
      }
      continue;
    }

    if (ext === ".xls") {
      warnings.push(`'${fname}': Eski .xls formatı desteklenmiyor. Lütfen .xlsx veya .csv olarak kaydedip bırakın.`);
      continue;
    }

    if (ext && ALLOWED_DOC_EXTS.has(ext)) {
      if (state.pendingDocuments.length >= MAX_DOCK_DOCUMENTS) {
        warnings.push(`Tek mesajda en fazla ${MAX_DOCK_DOCUMENTS} belge eklenebilir.`);
        continue;
      }
      if (!f.size) {
        warnings.push(`'${fname}' boş dosya olduğu için eklenemedi.`);
        continue;
      }
      if (f.size > MAX_DOCK_DOCUMENT_BYTES) {
        warnings.push(`'${fname}' 20 MB belge boyut sınırını aşıyor (${formatFileSize(f.size)}).`);
        continue;
      }
      const alreadyQueued = state.pendingDocuments.some(
        (d) => d.name === fname && Number(d.size_bytes) === Number(f.size || 0) && d.status !== "error"
      );
      if (alreadyQueued) {
        warnings.push(`'${fname}' zaten ek şeridinde yer alıyor.`);
        continue;
      }
      state.pendingDocuments.push({
        id: `att-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        file: f,
        name: fname,
        ext,
        size_bytes: Number(f.size || 0),
        status: "pending",
        doc_id: null,
        chunk_count: 0,
        error: "",
      });
      addedDocs += 1;
      continue;
    }

    warnings.push(
      `Desteklenmeyen dosya türü: '${fname}' (${ext || "uzantısız"}). Desteklenenler: PDF, DOCX, XLSX, TXT, MD, CSV, Kod (PY/JS/TS/JSON/YAML/SQL/HTML/CSS/LOG) ve PNG/JPG/WEBP/GIF.`
    );
  }

  renderDockAttachmentStrip();
  if (warnings.length) {
    showToast(warnings[0]);
  } else if (addedImages > 0 || addedDocs > 0) {
    const parts = [];
    if (addedDocs > 0) parts.push(`${addedDocs} belge`);
    if (addedImages > 0) parts.push(`${addedImages} görsel`);
    showToast(`${parts.join(" ve ")} eklendi — sorunuzu yazıp gönderebilirsiniz`);
  }
}

async function addImageFilesToDock(fileList) {
  return addFilesToDock(fileList);
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "className") node.className = String(v);
    else if (k === "textContent") node.textContent = String(v);
    else if (k === "value") node.value = String(v);
    else if (k === "checked") node.checked = Boolean(v);
    else if (k.startsWith("on") && typeof v === "function") {
      node.addEventListener(k.slice(2).toLowerCase(), v);
    } else if (v === true) {
      node.setAttribute(k, "");
    } else {
      node.setAttribute(k, String(v));
    }
  }
  for (const ch of children) {
    if (ch === undefined || ch === null || ch === false) continue;
    if (typeof ch === "string" || typeof ch === "number") {
      node.appendChild(document.createTextNode(String(ch)));
    } else {
      node.appendChild(ch);
    }
  }
  return node;
}

let toastTimer = null;
function showToast(msg) {
  const t = document.getElementById("toast");
  if (!t) return;
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, 3200);
}

const sessionChannel = typeof BroadcastChannel !== "undefined" ? new BroadcastChannel("reyai_session_sync") : null;
if (sessionChannel) {
  sessionChannel.onmessage = (ev) => {
    const msg = ev?.data;
    if (!msg || typeof msg !== "object") return;
    if (msg.type === "csrf" && state.securitySession) {
      state.securitySession.csrf_token = msg.csrf_token;
    } else if (msg.type === "login") {
      ensureSecuritySession().then(() => navigate(state.screen));
    }
  };
}

function getActiveEngineModelDisplay() {
  const intel = state.intelligenceData || {};
  const llamaRt = intel.llama_runtime || state.modelAdvisorData?.llama_runtime || {};
  const providers = Array.isArray(intel.providers) ? intel.providers : [];
  const autoStart = intel.auto_start || {};

  if (llamaRt.running && llamaRt.healthy && llamaRt.active_model_alias) {
    return {
      ready: true,
      loading: false,
      provider: "llama_server",
      engineLabel: "llama-server",
      model: String(llamaRt.active_model_alias),
      offloadSummary: llamaRt.offload?.summary_tr || "",
    };
  }
  const llamaProv = providers.find((p) => p.provider === "llama_server" && p.status === "READY_LOCAL");
  if (llamaProv) {
    const mdl = llamaRt.active_model_alias || llamaProv.models?.[0]?.model_id || "Yerel GGUF";
    return {
      ready: true,
      loading: false,
      provider: "llama_server",
      engineLabel: "llama-server",
      model: String(mdl),
      offloadSummary: llamaRt.offload?.summary_tr || "",
    };
  }
  const otherLocal = providers.find((p) => !p.is_cloud && p.status === "READY_LOCAL");
  if (otherLocal) {
    const mdl = otherLocal.models?.[0]?.model_id || intel.active_model_summary?.model || "Yerel Model";
    const lbl = otherLocal.provider === "lmstudio" ? "LM Studio" : otherLocal.provider === "ollama" ? "Ollama" : otherLocal.provider;
    return {
      ready: true,
      loading: false,
      provider: otherLocal.provider,
      engineLabel: lbl,
      model: String(mdl),
      offloadSummary: "",
    };
  }
  if (state.runtimeStartingPath || autoStart.status === "loading") {
    return {
      ready: false,
      loading: true,
      provider: "llama_server",
      engineLabel: "llama-server",
      model: autoStart.model || "Model",
      offloadSummary: "",
    };
  }
  return {
    ready: false,
    loading: false,
    provider: "none",
    engineLabel: "Yerel Motor",
    model: "",
    offloadSummary: "",
  };
}

function isEmbeddedLlamaServerActive() {
  const intel = state.intelligenceData || {};
  const llamaRt = intel.llama_runtime || state.modelAdvisorData?.llama_runtime || {};
  if (llamaRt.running && llamaRt.healthy) return true;
  const info = getActiveEngineModelDisplay();
  return Boolean(info.ready && info.provider === "llama_server");
}

function updateTopModelBadge() {
  const topPill = document.getElementById("top-model-pill");
  const topVramBtn = document.getElementById("btn-top-vram-release");
  const chatBadge = document.getElementById("active-model-badge");
  const info = getActiveEngineModelDisplay();
  const llamaActive = isEmbeddedLlamaServerActive();

  if (topPill) {
    if (info.loading) {
      topPill.textContent = "GPU'ya Yükleniyor...";
      topPill.className = "chip chip-clickable chip-warn";
      topPill.title = `${info.model} gömülü llama-server üzerine yükleniyor... (Modeller / Sistem Tarama)`;
    } else if (info.ready) {
      topPill.textContent = `${info.engineLabel} · ${info.model}`;
      topPill.className = "chip chip-clickable chip-botanical";
      topPill.title = info.offloadSummary
        ? `${info.offloadSummary} · Modeller / Sistem Tarama için tıklayın`
        : `Aktif motor: ${info.engineLabel} (${info.model}) · Modeller / Sistem Tarama için tıklayın`;
    } else {
      topPill.textContent = "Yerel Motor Bağlı Değil";
      topPill.className = "chip chip-clickable chip-warn";
      topPill.title = "Modeller / Sistem Tarama penceresini açmak için tıklayın";
    }
  }
  if (topVramBtn) {
    topVramBtn.hidden = !llamaActive;
    topVramBtn.disabled = Boolean(state.vramStopping || state.runtimeStartingPath);
    topVramBtn.textContent = state.vramStopping ? "Boşaltılıyor..." : "VRAM Boşalt";
  }
  if (chatBadge) {
    if (info.loading) {
      chatBadge.textContent = "GPU'ya Yükleniyor...";
      chatBadge.className = "chip chip-warn";
    } else if (info.ready) {
      chatBadge.textContent = `${info.engineLabel} · ${info.model}`;
      chatBadge.className = "chip chip-botanical";
      chatBadge.title = info.offloadSummary || "";
    } else {
      chatBadge.textContent = "Yerel Model Bağlı Değil";
      chatBadge.className = "chip chip-warn";
    }
  }
}

async function stopLlamaRuntimeQuick() {
  if (state.vramStopping) return;
  if (!isEmbeddedLlamaServerActive()) {
    showToast("Gömülü llama-server şu anda aktif değil");
    return;
  }
  state.vramStopping = true;
  updateTopModelBadge();
  try {
    const res = await apiFetch("/api/v1/models/runtime/stop", { method: "POST", body: {} });
    if (res?.advisor) state.modelAdvisorData = res.advisor;
    const intel = res?.intelligence || (await apiFetch("/api/v1/intelligence/status").catch(() => null));
    if (intel) state.intelligenceData = intel;
    state.vramStopping = false;
    updateSessionBadge();
    showToast("Gömülü llama-server durduruldu — VRAM serbest bırakıldı");
    if (state.modelsModalOpen) renderModelsAdvisorModalBody();
    renderActiveScreen();
    if (state.telemetryStripOpen && !document.hidden) {
      fetchLiveTelemetryOnce();
    }
  } catch (err) {
    state.vramStopping = false;
    updateTopModelBadge();
    showToast(err.message || "VRAM boşaltılamadı.");
  }
}

// =========================================================================
// Feature 1: Slim Toggleable Live Hardware Telemetry Strip
// =========================================================================
function getTelemetrySeverityClass(val, warnAt, dangerAt) {
  if (val == null || Number.isNaN(Number(val))) return "";
  const n = Number(val);
  if (n >= dangerAt) return "is-danger";
  if (n >= warnAt) return "is-warn";
  return "";
}

function renderLiveTelemetryStrip() {
  const strip = document.getElementById("live-telemetry-strip");
  const toggleBtn = document.getElementById("btn-telemetry-toggle");
  if (toggleBtn) {
    toggleBtn.setAttribute("aria-expanded", state.telemetryStripOpen ? "true" : "false");
    toggleBtn.classList.toggle("is-active", Boolean(state.telemetryStripOpen));
  }
  if (!strip) return;
  strip.hidden = !state.telemetryStripOpen;
  if (!state.telemetryStripOpen) return;

  const d = state.telemetryData;
  if (!d) {
    strip.replaceChildren(el("span", { className: "tel-metric", textContent: "Canlı donanım verisi alınıyor..." }));
    return;
  }

  const parts = [];
  const pushSep = () => {
    if (parts.length) parts.push(el("span", { className: "tel-sep", "aria-hidden": "true", textContent: "|" }));
  };

  if (d.gpu_available) {
    const gpuChildren = [
      el("span", { textContent: "GPU" }),
      el("span", {
        className: "tel-metric-val",
        textContent: d.gpu_percent != null ? `%${Math.round(Number(d.gpu_percent))}` : "—",
      }),
    ];
    if (d.gpu_temp_c != null) {
      const tempCls = getTelemetrySeverityClass(d.gpu_temp_c, 80, 90);
      gpuChildren.push(
        el("span", { className: "tel-dot", "aria-hidden": "true", textContent: "·" }),
        el("span", {
          className: `tel-metric-val${tempCls ? ` ${tempCls}` : ""}`,
          textContent: `${Math.round(Number(d.gpu_temp_c))}°C`,
        })
      );
    }
    parts.push(
      el("span", { className: "tel-metric", title: d.gpu_name || "GPU Kullanımı ve Sıcaklık" }, ...gpuChildren)
    );

    if (d.vram_used_gb != null && d.vram_total_gb != null) {
      pushSep();
      const vramCls = getTelemetrySeverityClass(d.vram_percent, 90, 96);
      parts.push(
        el(
          "span",
          {
            className: `tel-metric${vramCls ? ` ${vramCls}` : ""}`,
            title: d.vram_percent != null ? `VRAM Doluluk: %${Number(d.vram_percent).toFixed(1)}` : "VRAM",
          },
          el("span", { textContent: "VRAM" }),
          el("span", {
            className: "tel-metric-val",
            textContent: `${Number(d.vram_used_gb).toFixed(1)}/${Number(d.vram_total_gb).toFixed(1)} GB`,
          })
        )
      );
    }
  } else {
    parts.push(el("span", { className: "tel-metric", textContent: "GPU Yok" }));
  }

  pushSep();
  const cpuChildren = [
    el("span", { textContent: "CPU" }),
    el("span", {
      className: "tel-metric-val",
      textContent: d.cpu_percent != null ? `%${Math.round(Number(d.cpu_percent))}` : "—",
    }),
  ];
  if (d.cpu_temp_c != null) {
    const cpuTempCls = getTelemetrySeverityClass(d.cpu_temp_c, 80, 90);
    cpuChildren.push(
      el("span", { className: "tel-dot", "aria-hidden": "true", textContent: "·" }),
      el("span", {
        className: `tel-metric-val${cpuTempCls ? ` ${cpuTempCls}` : ""}`,
        textContent: `${Math.round(Number(d.cpu_temp_c))}°C`,
      })
    );
  }
  parts.push(
    el(
      "span",
      {
        className: "tel-metric",
        title: d.cpu_temp_c != null ? "İşlemci Kullanımı ve Sıcaklık" : "İşlemci Kullanımı",
      },
      ...cpuChildren
    )
  );

  if (d.ram_used_gb != null && d.ram_total_gb != null) {
    pushSep();
    const ramCls = getTelemetrySeverityClass(d.ram_percent, 90, 96);
    parts.push(
      el(
        "span",
        {
          className: `tel-metric${ramCls ? ` ${ramCls}` : ""}`,
          title: d.ram_percent != null ? `RAM Doluluk: %${Number(d.ram_percent).toFixed(1)}` : "RAM",
        },
        el("span", { textContent: "RAM" }),
        el("span", {
          className: "tel-metric-val",
          textContent: `${Number(d.ram_used_gb).toFixed(1)}/${Number(d.ram_total_gb).toFixed(1)} GB`,
        })
      )
    );
  }

  strip.replaceChildren(...parts);
}

function stopTelemetryPolling() {
  if (state.telemetryTimer) {
    clearInterval(state.telemetryTimer);
    state.telemetryTimer = null;
  }
}

async function fetchLiveTelemetryOnce() {
  if (!state.telemetryStripOpen || document.hidden || state.telemetryInFlight) return;
  state.telemetryInFlight = true;
  try {
    const res = await apiFetch("/api/v1/system/telemetry/live", { timeoutMs: 4000 });
    if (res && typeof res === "object") {
      state.telemetryData = res;
      if (state.telemetryStripOpen) {
        renderLiveTelemetryStrip();
      }
    }
  } catch {
    // Ignore transient poll failure until next tick
  } finally {
    state.telemetryInFlight = false;
  }
}

function syncTelemetryPolling() {
  stopTelemetryPolling();
  renderLiveTelemetryStrip();
  if (!state.telemetryStripOpen || document.hidden) return;
  fetchLiveTelemetryOnce();
  state.telemetryTimer = setInterval(() => {
    if (!state.telemetryStripOpen || document.hidden) {
      stopTelemetryPolling();
      return;
    }
    fetchLiveTelemetryOnce();
  }, TELEMETRY_POLL_MS);
}

function toggleLiveTelemetryStrip(forceOpen = null) {
  const next = typeof forceOpen === "boolean" ? forceOpen : !state.telemetryStripOpen;
  state.telemetryStripOpen = next;
  persistTelemetryOpen(next);
  syncTelemetryPolling();
}

// =========================================================================
// Feature 2: Token Speed Badge & Context Usage Bar Helpers
// =========================================================================
function formatContextUsedLabel(tokens) {
  const n = Math.max(0, Number(tokens || 0));
  return `${(n / 1000).toFixed(1)}K`;
}

function formatContextMaxLabel(tokens) {
  const n = Math.max(1024, Number(tokens || 8192));
  if (n % 1024 === 0) return `${Math.round(n / 1024)}K`;
  if (n % 1000 === 0) return `${Math.round(n / 1000)}K`;
  return `${(n / 1000).toFixed(1)}K`;
}

function setContextUsage(usedTokens, maxTokens = null) {
  const defaultMax = Number(
    state.generationSettings?.active_ctx_size ||
      state.generationSettings?.ctx_size ||
      state.contextUsage?.max ||
      8192
  );
  const nextMax = maxTokens && Number(maxTokens) > 0 ? Number(maxTokens) : defaultMax;
  const nextUsed = Math.max(0, Number(usedTokens || 0));
  state.contextUsage = { used: nextUsed, max: nextMax };
  updateContextIndicator();
}

function updateContextIndicator() {
  const box = document.getElementById("dock-context-indicator");
  const label = document.getElementById("dock-context-text");
  const meter = document.getElementById("dock-context-meter");
  const compactBtn = document.getElementById("btn-compact-context");
  if (!box || !label || !meter) return;
  const used = Math.max(0, Number(state.contextUsage?.used || 0));
  const max = Math.max(1024, Number(state.contextUsage?.max || 8192));
  const pct = Math.min(100, Math.round((used / max) * 100));
  label.textContent = `Bağlam: ${formatContextUsedLabel(used)} / ${formatContextMaxLabel(max)}`;
  meter.value = pct;
  meter.setAttribute("aria-valuenow", String(pct));
  box.title = `Aktif bağlam kullanımı: ${used} / ${max} token (%${pct})`;
  box.classList.toggle("is-warn", pct >= 80 && pct < 95);
  box.classList.toggle("is-danger", pct >= 95);
  if (compactBtn) {
    const canCompact = pct >= 80 && Boolean(state.currentSessionId) && state.chatLog.length > 2;
    compactBtn.hidden = !canCompact;
    compactBtn.disabled = Boolean(state.compactingContext || state.chatBusy);
    compactBtn.textContent = state.compactingContext ? "Sıkıştırılıyor..." : "Sıkıştır";
  }
}

async function compactCurrentSession() {
  if (state.compactingContext || state.chatBusy) return;
  if (!state.currentSessionId) {
    showToast("Sıkıştırılacak kayıtlı bir sohbet oturumu bulunamadı.");
    return;
  }
  state.compactingContext = true;
  updateContextIndicator();
  try {
    const res = await apiFetch(
      `/api/v1/chat/sessions/${encodeURIComponent(state.currentSessionId)}/compact`,
      { method: "POST", body: { keep_recent: 4 } }
    );
    state.compactingContext = false;
    if (res?.session) {
      await openSavedChatSession(res.session.session_id);
      if (res.compacted) {
        showToast(`Bağlam sıkıştırıldı (${res.compacted_count} eski mesaj özetlendi, son ${res.kept_count} mesaj korundu)`);
      } else {
        showToast("Sohbet zaten yeterince kısa; sıkıştırma gerekmedi");
      }
    } else {
      updateContextIndicator();
    }
  } catch (err) {
    state.compactingContext = false;
    updateContextIndicator();
    showToast(err.message || "Bağlam sıkıştırılamadı.");
  }
}

function formatSpeedBadgeText(item) {
  if (!item) return "";
  const tps = Number(item.tokensPerSec);
  const ttftMs = item.ttftMs != null ? Number(item.ttftMs) : null;
  const segs = [];
  if (Number.isFinite(tps) && tps > 0) {
    segs.push(`${tps.toFixed(1)} tok/sn`);
  }
  if (ttftMs != null && Number.isFinite(ttftMs) && ttftMs >= 0) {
    segs.push(`İlk yanıt: ${(ttftMs / 1000).toFixed(1)} sn`);
  }
  return segs.join(" · ");
}

function buildSpeedBadge(item) {
  const txt = formatSpeedBadgeText(item);
  if (!txt) return null;
  return el("div", { className: "msg-speed-badge", textContent: txt });
}

function updateSessionBadge() {
  const pill = document.getElementById("security-pill");
  const liveChip = document.getElementById("sb-live-chip");
  const sec = state.securityData || state.overview?.security;
  const mode = state.intelligenceData?.operating_mode || state.intelligenceData?.mode || "LOCAL";

  if (pill) {
    if (sec?.kill_switch_active) {
      pill.textContent = "Acil Durdurma Aktif";
      pill.className = "chip chip-danger";
    } else if (sec?.read_only_mode) {
      pill.textContent = "Salt-Okunur Kip";
      pill.className = "chip chip-warn";
    } else if (state.securitySession?.authenticated) {
      pill.textContent = "Yerel Oturum Aktif";
      pill.className = "chip chip-botanical";
    } else {
      pill.textContent = "Bağlanıyor...";
      pill.className = "chip";
    }
  }
  if (liveChip) {
    liveChip.replaceChildren(
      el("span", { className: "live-dot" }),
      mode === "LOCAL" ? "Yalnızca Yerel" : "Hibrit Mod"
    );
  }
  updateTopModelBadge();
}

async function ensureSecuritySession() {
  try {
    const resp = await fetch("/api/v1/security/session", { credentials: "same-origin" });
    if (resp.ok) {
      state.securitySession = await resp.json();
      updateSessionBadge();
      return state.securitySession;
    }
  } catch {
    // Fall through to localhost auto-session
  }
  try {
    const autoResp = await fetch("/api/v1/security/session/local-auto", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    if (autoResp.ok) {
      const data = await autoResp.json();
      const nextCsrf = autoResp.headers.get("X-REYAI-CSRF");
      if (nextCsrf) data.csrf_token = nextCsrf;
      state.securitySession = data;
      if (sessionChannel && data.csrf_token) {
        sessionChannel.postMessage({ type: "csrf", csrf_token: data.csrf_token });
      }
      updateSessionBadge();
      return state.securitySession;
    }
  } catch {
    // Retry on next call
  }
  state.securitySession = null;
  updateSessionBadge();
  return null;
}

async function apiFetch(path, options = {}, _retried = false) {
  const isRuntimeStartEndpoint =
    path.includes("/models/runtime/start") ||
    path.includes("/models/runtime/auto-start");
  const isSlowEndpoint =
    path.includes("/chat") ||
    path.includes("/knowledge/ask") ||
    path.includes("/knowledge/upload") ||
    path.includes("/knowledge/documents/upload");
  const timeoutMs = options.timeoutMs || (isRuntimeStartEndpoint ? 120000 : isSlowEndpoint ? 90000 : 15000);
  const method = (options.method || "GET").toUpperCase();

  if (method !== "GET" && (!state.securitySession || !state.securitySession.csrf_token)) {
    await ensureSecuritySession();
  }

  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  if (method !== "GET" && state.securitySession?.csrf_token) {
    headers["X-REYAI-CSRF"] = state.securitySession.csrf_token;
  }
  const opts = {
    method,
    credentials: "same-origin",
    headers,
    signal: ctrl.signal,
  };
  if (options.body !== undefined) {
    opts.body = JSON.stringify(options.body);
  }

  try {
    const resp = await fetch(path, opts);
    const nextCsrf = resp.headers.get("X-REYAI-CSRF");
    if (nextCsrf) {
      if (!state.securitySession) state.securitySession = { authenticated: true };
      state.securitySession.csrf_token = nextCsrf;
      if (sessionChannel) sessionChannel.postMessage({ type: "csrf", csrf_token: nextCsrf });
    }
    const data = await resp.json().catch(() => ({}));
    if (resp.status === 401 && !_retried) {
      const refreshed = await ensureSecuritySession();
      if (refreshed) return apiFetch(path, options, true);
    }
    if (!resp.ok) {
      throw new Error(data.error || "İşlem tamamlanamadı.");
    }
    return data;
  } catch (err) {
    if (err.name === "AbortError") {
      throw new Error("İstek zaman aşımına uğradı. Lütfen tekrar deneyin.");
    }
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

async function requestChallengeAndMutate(action, target, path, body = {}, method = "POST") {
  if (!state.securitySession) {
    await ensureSecuritySession();
  }
  const ch = await apiFetch("/api/v1/security/challenge", {
    method: "POST",
    body: { action, target: target || "" },
  });
  return apiFetch(path, {
    method,
    body: {
      ...body,
      challenge_id: ch.challenge_id,
      confirmation_token: ch.confirmation_token,
    },
  });
}

function arrayBufferToBase64(buf) {
  const bytes = new Uint8Array(buf);
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

// =========================================================================
// Theme & Brand Helpers
// =========================================================================
function getPrefs() {
  return (
    state.layoutData?.layout?.preferences || {
      theme: "light",
      accent: "mor",
      logo_variant: "combined_left",
      show_splash: false,
      reduced_motion: false,
    }
  );
}

function applyThemeAndBrand() {
  const prefs = getPrefs();
  const isDark = prefs.theme === "dark";
  const accentId = state.accentColor in ACCENT_PRESET_MAP ? state.accentColor : "mor";
  const accentMeta = ACCENT_PRESET_MAP[accentId] || ACCENT_PRESETS[0];

  document.body.classList.toggle("theme-dark", isDark);
  document.documentElement.setAttribute("data-accent", accentId);
  document.body.setAttribute("data-accent", accentId);
  document.body.classList.toggle("accent-mor", accentId === "mor");
  document.body.classList.toggle("accent-blue", accentId === "blue");
  document.body.classList.toggle("accent-graphite", accentId === "graphite");
  document.body.classList.toggle("reduced-motion", Boolean(prefs.reduced_motion));

  const themeMeta = document.querySelector('meta[name="theme-color"]');
  if (themeMeta) themeMeta.setAttribute("content", isDark ? "#141416" : "#F5F5F7");

  const sbBrand = document.getElementById("sb-brand");
  if (sbBrand) sbBrand.replaceChildren(createBrandHeaderLockup(prefs.logo_variant, 24));

  const btnTheme = document.getElementById("btn-theme-toggle");
  if (btnTheme) {
    btnTheme.replaceChildren(
      createIcon(isDark ? "sun" : "moon", 14),
      el("span", { textContent: isDark ? "Açık" : "Koyu" })
    );
    btnTheme.title = isDark ? "Açık temaya geç" : "Koyu temaya geç";
  }
}

function setAccentColor(accentId, { announce = true } = {}) {
  const clean = String(accentId || "mor").trim().toLowerCase();
  const resolved = clean in ACCENT_PRESET_MAP ? clean : "mor";
  state.accentColor = resolved;
  persistAccentColor(resolved);
  applyThemeAndBrand();
  if (state.screen === "settings") {
    renderActiveScreen();
  }
  if (announce) {
    showToast(`Vurgu Rengi: ${ACCENT_PRESET_MAP[resolved].label}`);
  }
}

async function savePreferences(partialPrefs) {
  const baseLayout = state.layoutData?.layout || { widgets: [], preferences: getPrefs() };
  const nextLayout = {
    ...baseLayout,
    preferences: { ...getPrefs(), ...partialPrefs },
  };
  try {
    state.layoutData = await apiFetch("/api/v1/home/layout", {
      method: "PUT",
      body: nextLayout,
    });
    applyThemeAndBrand();
    showToast("Görünüm ayarları kaydedildi");
  } catch (err) {
    showToast(err.message);
  }
}

// =========================================================================
// Modal Helpers (Safe DOM only, zero innerHTML)
// =========================================================================
function openModal(title, bodyNode, { wide = false } = {}) {
  state.lastFocusedEl = document.activeElement;
  const backdrop = document.getElementById("modal-backdrop");
  const dialog = document.getElementById("modal-dialog");
  if (dialog) dialog.classList.toggle("modal-wide", Boolean(wide));
  document.getElementById("modal-title").textContent = title;
  const body = document.getElementById("modal-body");
  body.replaceChildren(bodyNode);
  backdrop.hidden = false;
  document.getElementById("btn-modal-close")?.focus();
}

function stopModelProgressPolling() {
  if (state.modelPollTimer) {
    clearInterval(state.modelPollTimer);
    state.modelPollTimer = null;
  }
}

function closeModal() {
  stopModelProgressPolling();
  state.modelsModalOpen = false;
  const dialog = document.getElementById("modal-dialog");
  if (dialog) dialog.classList.remove("modal-wide");
  const backdrop = document.getElementById("modal-backdrop");
  if (backdrop) backdrop.hidden = true;
  if (state.lastFocusedEl && typeof state.lastFocusedEl.focus === "function") {
    state.lastFocusedEl.focus();
  }
}

// =========================================================================
// Modeller / Sistem Tarama Window (Hardware Scan + Smart Advisor + Live Progress)
// =========================================================================
function isModelJobRunning(job) {
  return Boolean(job && ["starting", "downloading", "activating"].includes(job.status));
}

function isModelJobActive(job) {
  return Boolean(job && ["starting", "downloading", "paused", "activating"].includes(job.status));
}

function canPauseOrResumeModelJob(job) {
  return Boolean(job && ["starting", "downloading", "paused"].includes(job.status));
}

function formatBytesMb(bytes) {
  const mb = Number(bytes || 0) / (1024 * 1024);
  if (mb >= 1024) return `${(mb / 1024).toFixed(2)} GB`;
  return `${mb.toFixed(1)} MB`;
}

function formatEtaLabel(sec) {
  if (sec == null || Number.isNaN(Number(sec)) || Number(sec) < 0) return "";
  const s = Math.round(Number(sec));
  if (s >= 60) return `Kalan: ${Math.floor(s / 60)} dk ${s % 60} sn`;
  return `Kalan: ${s} sn`;
}

function updateModelsProgressDom(job) {
  const box = document.getElementById("model-progress-box");
  if (!box || !job) return;
  const showBox = job.status && job.status !== "idle";
  box.hidden = !showBox;
  if (!showBox) return;

  const isPaused = job.status === "paused" || Boolean(job.paused);
  const pct = Math.max(0, Math.min(100, Number(job.progress_percent || 0)));
  const stageEl = document.getElementById("model-progress-stage");
  const pctEl = document.getElementById("model-progress-pct");
  const barEl = document.getElementById("model-progress-bar");
  const speedEl = document.getElementById("model-progress-speed");
  const etaEl = document.getElementById("model-progress-eta");
  const bytesEl = document.getElementById("model-progress-bytes");
  const detailEl = document.getElementById("model-progress-detail");
  const pauseResumeBtn = document.getElementById("btn-model-pause-resume");
  const cancelBtn = document.getElementById("btn-model-cancel");

  if (stageEl) {
    let stageText = job.stage_label || "Hazırlanıyor...";
    if (isPaused && !stageText.includes("(Duraklatıldı)")) {
      stageText = `${stageText} (Duraklatıldı)`;
    }
    stageEl.textContent = stageText;
  }
  if (pctEl) pctEl.textContent = `%${pct.toFixed(pct % 1 === 0 ? 0 : 1)}`;
  if (barEl) {
    barEl.value = pct;
    barEl.setAttribute("aria-valuenow", String(Math.round(pct)));
  }
  const speedBps = Number(job.speed_bps || 0);
  if (speedEl) {
    speedEl.textContent = !isPaused && speedBps > 0 ? `${(speedBps / (1024 * 1024)).toFixed(1)} MB/sn` : "";
    speedEl.hidden = !speedEl.textContent;
  }
  if (etaEl) {
    etaEl.textContent = !isPaused ? formatEtaLabel(job.eta_seconds) : "";
    etaEl.hidden = !etaEl.textContent;
  }
  const dlBytes = Number(job.downloaded_bytes || 0);
  const totBytes = Number(job.total_bytes || 0);
  if (bytesEl) {
    bytesEl.textContent =
      dlBytes > 0 ? (totBytes > 0 ? `${formatBytesMb(dlBytes)} / ${formatBytesMb(totBytes)}` : formatBytesMb(dlBytes)) : "";
    bytesEl.hidden = !bytesEl.textContent;
  }
  if (detailEl) {
    detailEl.textContent = job.error ? `Hata: ${job.error}` : job.detail || "";
    detailEl.hidden = !detailEl.textContent;
  }
  if (pauseResumeBtn) {
    pauseResumeBtn.hidden = !canPauseOrResumeModelJob(job);
    pauseResumeBtn.textContent = isPaused ? "Devam Et" : "Duraklat";
    pauseResumeBtn.className = isPaused ? "btn btn-primary btn-sm" : "btn btn-sm";
  }
  if (cancelBtn) {
    cancelBtn.hidden = !isModelJobActive(job);
  }
}

function startModelProgressPolling() {
  stopModelProgressPolling();
  state.modelPollTimer = setInterval(async () => {
    if (!state.modelsModalOpen) {
      stopModelProgressPolling();
      return;
    }
    try {
      const res = await apiFetch("/api/v1/models/download/status");
      const job = res?.job;
      if (!job) return;
      if (state.modelAdvisorData) state.modelAdvisorData.job = job;
      updateModelsProgressDom(job);

      if (job.status === "paused" || job.paused) {
        stopModelProgressPolling();
        return;
      }

      if (!isModelJobRunning(job)) {
        stopModelProgressPolling();
        if (job.status === "completed") {
          showToast(job.stage_label || "Model indirildi ve aktif edildi!");
          const intel = await apiFetch("/api/v1/intelligence/status").catch(() => null);
          if (intel) state.intelligenceData = intel;
          updateSessionBadge();
          renderActiveScreen();
        } else if (job.status === "failed") {
          showToast(job.error || "Model indirme başarısız oldu.");
        }
        await refreshModelsAdvisorData({ refresh: true });
      }
    } catch {
      // Transient poll errors are ignored until next tick
    }
  }, 700);
}

function getActiveDiskSelection(data) {
  const hw = data?.hardware || {};
  const disks = Array.isArray(hw.disks) ? hw.disks : [];
  const target = data?.download_target || {};
  const wantedDrive = state.selectedTargetDrive || target.target_drive || hw.selected_drive || hw.default_drive || null;
  let selectedDisk = null;
  if (wantedDrive) {
    const up = String(wantedDrive).toUpperCase();
    selectedDisk = disks.find((d) => String(d.drive || "").toUpperCase() === up) || null;
  }
  if (!selectedDisk) {
    selectedDisk = disks.find((d) => d.is_selected) || disks.find((d) => d.is_default) || disks[0] || null;
  }
  const activeDrive = selectedDisk?.drive || wantedDrive || null;
  const activeDir =
    (state.selectedTargetDrive &&
      activeDrive &&
      String(state.selectedTargetDrive).toUpperCase() === String(activeDrive).toUpperCase() &&
      state.selectedTargetDir) ||
    selectedDisk?.target_dir ||
    selectedDisk?.default_models_dir ||
    target.target_dir ||
    hw.selected_target_dir ||
    hw.disk_path ||
    "";
  return { disks, selectedDisk, activeDrive, activeDir };
}

async function selectModelTargetDrive(disk) {
  if (!disk || !disk.drive) return;
  const nextDrive = disk.drive;
  const nextDir = disk.target_dir || disk.default_models_dir || "";
  state.selectedTargetDrive = nextDrive;
  state.selectedTargetDir = nextDir;
  if (state.modelAdvisorData?.hardware?.disks) {
    for (const d of state.modelAdvisorData.hardware.disks) {
      d.is_selected = String(d.drive || "").toUpperCase() === String(nextDrive).toUpperCase();
    }
    state.modelAdvisorData.hardware.selected_drive = nextDrive;
    state.modelAdvisorData.hardware.selected_target_dir = nextDir;
    state.modelAdvisorData.hardware.disk_free_gb = disk.free_gb;
    state.modelAdvisorData.hardware.disk_total_gb = disk.total_gb;
    state.modelAdvisorData.hardware.disk_free_percent = disk.free_percent;
  }
  if (state.modelAdvisorData?.download_target) {
    state.modelAdvisorData.download_target.target_drive = nextDrive;
    state.modelAdvisorData.download_target.target_dir = nextDir;
  }
  renderModelsAdvisorModalBody();
  try {
    const res = await apiFetch("/api/v1/models/download/target", {
      method: "POST",
      body: { target_drive: nextDrive, target_dir: nextDir },
    });
    if (res?.hardware) {
      state.modelAdvisorData = res;
      state.selectedTargetDrive = res.download_target?.target_drive || nextDrive;
      state.selectedTargetDir = res.download_target?.target_dir || nextDir;
      renderModelsAdvisorModalBody();
    }
    showToast(`Hedef indirme diski kaydedildi: ${nextDrive} (${nextDir})`);
  } catch (err) {
    showToast(err.message);
  }
}

async function startModelDownloadFlow(modelId) {
  try {
    const { activeDrive, activeDir } = getActiveDiskSelection(state.modelAdvisorData);
    const body = { model_id: modelId };
    if (activeDrive) body.target_drive = activeDrive;
    if (activeDir) body.target_dir = activeDir;
    const res = await apiFetch("/api/v1/models/download", {
      method: "POST",
      body,
    });
    if (res?.job) {
      if (state.modelAdvisorData) state.modelAdvisorData.job = res.job;
      renderModelsAdvisorModalBody();
      updateModelsProgressDom(res.job);
      if (isModelJobRunning(res.job)) {
        startModelProgressPolling();
      } else if (res.job.status === "completed") {
        showToast(res.job.stage_label || "Model aktif edildi!");
        await refreshModelsAdvisorData({ refresh: true });
      }
    }
  } catch (err) {
    showToast(err.message);
  }
}

function formatCompactCount(num) {
  const n = Number(num || 0);
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return String(Math.round(n));
}

async function runHfModelSearch(rawQuery) {
  const q = String(rawQuery ?? state.hfSearchQuery ?? "").trim();
  state.hfSearchQuery = q;
  state.hfSearchLoading = true;
  state.hfSearchError = "";
  state.hfSearchExecuted = true;
  state.hfSelectedRepoId = null;
  state.hfRepoFiles = [];
  state.hfRepoFilesError = "";
  renderModelsAdvisorModalBody();
  try {
    const res = await apiFetch(`/api/v1/models/search?q=${encodeURIComponent(q)}&limit=15`, { timeoutMs: 20000 });
    state.hfSearchResults = Array.isArray(res?.models) ? res.models : [];
    state.hfSearchLoading = false;
  } catch (err) {
    state.hfSearchResults = [];
    state.hfSearchLoading = false;
    state.hfSearchError = err.message || "Hugging Face araması tamamlanamadı.";
  }
  renderModelsAdvisorModalBody();
}

async function loadHfRepoFiles(repoId) {
  if (!repoId) return;
  if (state.hfSelectedRepoId === repoId && !state.hfRepoFilesLoading && state.hfRepoFiles.length) {
    state.hfSelectedRepoId = null;
    state.hfRepoFiles = [];
    state.hfRepoFilesError = "";
    renderModelsAdvisorModalBody();
    return;
  }
  state.hfSelectedRepoId = repoId;
  state.hfRepoFiles = [];
  state.hfRepoFilesLoading = true;
  state.hfRepoFilesError = "";
  renderModelsAdvisorModalBody();
  try {
    const res = await apiFetch(`/api/v1/models/repo-files?repo_id=${encodeURIComponent(repoId)}`, { timeoutMs: 20000 });
    if (state.hfSelectedRepoId !== repoId) return;
    state.hfRepoFiles = Array.isArray(res?.files) ? res.files : [];
    state.hfRepoMemory = res?.memory || null;
    state.hfRepoFilesLoading = false;
  } catch (err) {
    if (state.hfSelectedRepoId !== repoId) return;
    state.hfRepoFiles = [];
    state.hfRepoFilesLoading = false;
    state.hfRepoFilesError = err.message || "GGUF dosyaları listelenemedi.";
  }
  renderModelsAdvisorModalBody();
}

async function startHfGgufDownloadFlow(repoId, fileItem) {
  if (!repoId || !fileItem?.filename) return;
  try {
    const { activeDrive, activeDir } = getActiveDiskSelection(state.modelAdvisorData);
    const body = {
      repo_id: repoId,
      filename: fileItem.filename,
      size_bytes: Number(fileItem.size_bytes || 0),
      size_gb: Number(fileItem.size_gb || 0),
    };
    if (fileItem.sha256) body.sha256 = fileItem.sha256;
    if (activeDrive) body.target_drive = activeDrive;
    if (activeDir) body.target_dir = activeDir;
    const res = await apiFetch("/api/v1/models/download", {
      method: "POST",
      body,
    });
    if (res?.job) {
      if (state.modelAdvisorData) state.modelAdvisorData.job = res.job;
      renderModelsAdvisorModalBody();
      updateModelsProgressDom(res.job);
      if (isModelJobRunning(res.job)) {
        startModelProgressPolling();
      } else if (res.job.status === "completed") {
        showToast(res.job.stage_label || "Model indirildi ve aktif edildi!");
        await refreshModelsAdvisorData({ refresh: true });
      }
    }
  } catch (err) {
    showToast(err.message);
  }
}

function buildHfSearchSection(busy, selectedFreeGb) {
  const searchInput = el("input", {
    id: "hf-model-search-input",
    type: "search",
    className: "input",
    value: state.hfSearchQuery || "",
    placeholder: "Hugging Face'te GGUF Model Ara... (örn: Qwen3, Llama 3.1, Gemma, DeepSeek)",
    "aria-label": "Hugging Face'te GGUF Model Ara",
    onInput: (ev) => {
      state.hfSearchQuery = ev.target.value;
    },
    onKeydown: (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        runHfModelSearch(searchInput.value);
      }
    },
  });

  const searchBtn = el("button", {
    id: "btn-hf-model-search",
    type: "button",
    className: "btn btn-primary btn-sm",
    disabled: state.hfSearchLoading,
    onClick: () => runHfModelSearch(searchInput.value),
    textContent: state.hfSearchLoading ? "Aranıyor..." : "Ara",
  });

  const quickQueries = ["Qwen3", "Llama", "Gemma", "DeepSeek", "Mistral"];
  const quickRow = el(
    "div",
    { className: "hf-quick-chips" },
    el("span", { className: "muted", textContent: "Hızlı Ara:" }),
    ...quickQueries.map((term) =>
      el("button", {
        type: "button",
        className: "btn-ghost-xs",
        disabled: state.hfSearchLoading,
        onClick: () => runHfModelSearch(term),
        textContent: term,
      })
    )
  );

  const resultsBox = el("div", { className: "hf-results-list", id: "hf-search-results" });
  if (state.hfSearchLoading) {
    resultsBox.appendChild(el("p", { className: "muted", textContent: "Hugging Face Hub taranıyor..." }));
  } else if (state.hfSearchError) {
    resultsBox.appendChild(el("p", { className: "muted", textContent: `Arama hatası: ${state.hfSearchError}` }));
  } else if (state.hfSearchExecuted && !state.hfSearchResults.length) {
    resultsBox.appendChild(el("p", { className: "muted", textContent: "Eşleşen GGUF deposu bulunamadı." }));
  } else if (state.hfSearchResults.length) {
    for (const repo of state.hfSearchResults) {
      const isSelected = state.hfSelectedRepoId === repo.repo_id;
      const repoBtn = el("button", {
        type: "button",
        className: `btn btn-sm ${isSelected ? "" : "btn-primary"} btn-hf-select-repo`,
        onClick: () => loadHfRepoFiles(repo.repo_id),
        textContent: isSelected ? "Gizle" : "GGUF Sürümlerini Göster",
      });

      const card = el(
        "article",
        {
          className: `hf-repo-card${isSelected ? " is-selected" : ""}`,
          "data-repo-id": repo.repo_id,
        },
        el(
          "div",
          { className: "hf-repo-head" },
          el(
            "div",
            {},
            el("div", { className: "hf-repo-id", textContent: repo.repo_id }),
            el(
              "div",
              { className: "btn-group mt-1" },
              el("span", { className: "chip", textContent: `${formatCompactCount(repo.downloads)} indirme` }),
              el("span", { className: "chip", textContent: `${formatCompactCount(repo.likes)} beğeni` }),
              repo.gated ? el("span", { className: "chip chip-warn", textContent: "Erişim İzni Gerekli" }) : null
            )
          ),
          repoBtn
        )
      );

      if (isSelected) {
        const filesPanel = el("div", { className: "hf-files-panel", id: "hf-repo-files-list" });
        if (state.hfRepoFilesLoading) {
          filesPanel.appendChild(el("p", { className: "muted", textContent: ".gguf dosyaları ve boyutları çekiliyor..." }));
        } else if (state.hfRepoFilesError) {
          filesPanel.appendChild(el("p", { className: "muted", textContent: `Dosyalar alınamadı: ${state.hfRepoFilesError}` }));
        } else if (!state.hfRepoFiles.length) {
          filesPanel.appendChild(el("p", { className: "muted", textContent: "Bu depoda indirilebilir .gguf dosyası bulunamadı." }));
        } else {
          for (const f of state.hfRepoFiles) {
            const fitChipClass =
              f.fit_code === "mmproj"
                ? "chip-mode-skill"
                : f.fit_code === "full_gpu"
                  ? "chip-botanical"
                  : f.fit_code === "insufficient_memory"
                    ? "chip-danger"
                    : "chip-mode-general";
            const diskOk = selectedFreeGb == null || f.size_gb <= 0 || selectedFreeGb >= Number(f.size_gb) + 1.5;
            filesPanel.appendChild(
              el(
                "div",
                { className: "hf-file-row", "data-filename": f.filename },
                el(
                  "div",
                  {},
                  el("div", { className: "hf-file-name", textContent: f.basename || f.filename }),
                  el(
                    "div",
                    { className: "btn-group mt-1" },
                    f.is_mmproj ? el("span", { className: "chip chip-mode-skill", textContent: "Vision (mmproj)" }) : null,
                    el("span", { className: "chip", textContent: f.quantization || "GGUF" }),
                    el("span", { className: "chip", textContent: f.size_gb > 0 ? `${Number(f.size_gb).toFixed(2)} GB` : "Boyut bilinmiyor" }),
                    el("span", { className: `chip ${fitChipClass}`, textContent: f.fit_label || "Hibrit GPU+RAM" }),
                    !diskOk ? el("span", { className: "chip chip-warn", textContent: "Seçili Diskte Alan Yetersiz" }) : null
                  )
                ),
                el("button", {
                  type: "button",
                  className: "btn btn-primary btn-sm btn-hf-download",
                  disabled: busy || !diskOk,
                  onClick: () => startHfGgufDownloadFlow(repo.repo_id, f),
                  textContent: "İndir",
                })
              )
            );
          }
        }
        card.appendChild(filesPanel);
      }

      resultsBox.appendChild(card);
    }
  } else {
    resultsBox.appendChild(
      el("p", {
        className: "muted",
        textContent: "Hugging Face Hub'da tüm açık kaynak GGUF modellerini arayın, boyutlarını ve GPU/RAM uyumluluğunu görerek seçili diske tek tıkla indirin.",
      })
    );
  }

  return el(
    "section",
    { className: "disk-selector-section hf-search-section", id: "hf-gguf-search-section" },
    el(
      "div",
      { className: "disk-selector-head" },
      el("strong", { textContent: "Hugging Face Canlı GGUF Model Arama" }),
      el("span", { className: "chip chip-mode-general", textContent: "Canlı Hub · Range: 206 Destekli" })
    ),
    el(
      "search",
      { className: "hf-search-form" },
      el("label", { className: "visually-hidden", for: "hf-model-search-input", textContent: "Hugging Face'te GGUF Model Ara" }),
      searchInput,
      searchBtn
    ),
    quickRow,
    resultsBox
  );
}

async function refreshModelsAdvisorData({ refresh = false } = {}) {
  const data = await apiFetch(`/api/v1/models/advisor?refresh=${refresh ? "1" : "0"}`);
  state.modelAdvisorData = data;
  if (data?.generation_settings) {
    state.generationSettings = { ...state.generationSettings, ...data.generation_settings };
  }
  state.selectedTargetDrive = data?.download_target?.target_drive || data?.hardware?.selected_drive || null;
  state.selectedTargetDir = data?.download_target?.target_dir || data?.hardware?.selected_target_dir || null;
  if (state.modelsModalOpen) {
    renderModelsAdvisorModalBody();
    if (isModelJobRunning(data?.job)) {
      startModelProgressPolling();
    }
  }
  return data;
}

function syncRangeSliderCss(slider) {
  if (!slider) return;
  slider.style.setProperty("--attr-min", slider.min || "0");
  slider.style.setProperty("--attr-max", slider.max || "100");
  slider.style.setProperty("--control-value", slider.value || "0");
}

function describeTemperature(temp) {
  const v = Number(temp || 0);
  if (v <= 0.15) return `${v.toFixed(2)} · Kesin / Deterministik`;
  if (v <= 0.5) return `${v.toFixed(2)} · Dengeli`;
  if (v <= 0.9) return `${v.toFixed(2)} · Yaratıcı`;
  return `${v.toFixed(2)} · Çok Yaratıcı`;
}

function buildGenerationSettingsSection(llamaRt, busy, rtStarting) {
  const gs = state.generationSettings || { temperature: 0.2, ctx_size: 8192 };
  const tempVal = Number.isFinite(Number(gs.temperature)) ? Number(gs.temperature) : 0.2;
  const ctxVal = Math.max(8192, Math.min(32768, Number(gs.ctx_size || 8192)));

  const tempReadout = el("span", {
    id: "slider-temperature-val",
    className: "gen-slider-val",
    textContent: describeTemperature(tempVal),
  });
  const tempSlider = el("input", {
    id: "slider-temperature",
    type: "range",
    className: "gen-slider",
    min: "0",
    max: "2",
    step: "0.05",
    value: String(tempVal),
    "aria-valuetext": describeTemperature(tempVal),
    onInput: (ev) => {
      const v = Number(ev.target.value);
      syncRangeSliderCss(ev.target);
      const txt = describeTemperature(v);
      tempReadout.textContent = txt;
      ev.target.setAttribute("aria-valuetext", txt);
      state.generationSettings.temperature = v;
    },
  });
  syncRangeSliderCss(tempSlider);

  const ctxReadout = el("span", {
    id: "slider-ctx-size-val",
    className: "gen-slider-val",
    textContent: `${ctxVal} token`,
  });
  const ctxSlider = el("input", {
    id: "slider-ctx-size",
    type: "range",
    className: "gen-slider",
    min: "8192",
    max: "32768",
    step: "2048",
    value: String(ctxVal),
    "aria-valuetext": `${ctxVal} token bağlam penceresi`,
    onInput: (ev) => {
      const v = Number(ev.target.value);
      syncRangeSliderCss(ev.target);
      const txt = `${v} token`;
      ctxReadout.textContent = txt;
      ev.target.setAttribute("aria-valuetext", `${v} token bağlam penceresi`);
      state.generationSettings.ctx_size = v;
    },
  });
  syncRangeSliderCss(ctxSlider);

  const activeRunning = Boolean(llamaRt.running && llamaRt.active_model_path);
  const activeCtx = Number(llamaRt.ctx_size || 8192);
  const needsReload = activeRunning && activeCtx !== ctxVal;

  const saveBtn = el("button", {
    id: "btn-save-gen-settings",
    type: "button",
    className: "btn btn-primary btn-sm",
    disabled: busy || rtStarting,
    onClick: async (ev) => {
      const btn = ev.currentTarget;
      btn.disabled = true;
      btn.textContent = "Kaydediliyor...";
      try {
        const res = await apiFetch("/api/v1/models/settings", {
          method: "POST",
          body: {
            temperature: Number(tempSlider.value),
            ctx_size: Number(ctxSlider.value),
          },
        });
        state.generationSettings = { ...state.generationSettings, ...res };
        if (state.modelAdvisorData) state.modelAdvisorData.generation_settings = state.generationSettings;
        showToast(
          res.requires_reload
            ? `Ayarlar kaydedildi (Temperature: ${res.temperature}, Bağlam: ${res.ctx_size}). Yeni bağlam için modeli yeniden yükleyin.`
            : `Üretim ayarları kaydedildi (Temperature: ${res.temperature}, Bağlam: ${res.ctx_size})`
        );
        renderModelsAdvisorModalBody();
      } catch (err) {
        showToast(err.message);
        btn.disabled = false;
        btn.textContent = "Ayarları Kaydet";
      }
    },
    textContent: "Ayarları Kaydet",
  });

  const reloadBtn = needsReload
    ? el("button", {
        id: "btn-reload-with-ctx",
        type: "button",
        className: "btn btn-sm",
        disabled: busy || rtStarting,
        onClick: async () => {
          state.runtimeStartingPath = llamaRt.active_model_path;
          updateTopModelBadge();
          renderModelsAdvisorModalBody();
          try {
            const res = await apiFetch("/api/v1/models/runtime/start", {
              method: "POST",
              timeoutMs: 120000,
              body: {
                gguf_path: llamaRt.active_model_path,
                alias: llamaRt.active_model_alias,
                ctx_size: Number(ctxSlider.value),
              },
            });
            state.runtimeStartingPath = null;
            if (res?.advisor) state.modelAdvisorData = res.advisor;
            if (res?.intelligence) state.intelligenceData = res.intelligence;
            updateSessionBadge();
            showToast(`Model ${ctxSlider.value} token bağlam penceresiyle yeniden yüklendi!`);
            renderModelsAdvisorModalBody();
            renderActiveScreen();
          } catch (err) {
            state.runtimeStartingPath = null;
            updateTopModelBadge();
            showToast(err.message);
            renderModelsAdvisorModalBody();
          }
        },
        textContent: `Yeni Bağlamla Yeniden Yükle (${ctxVal})`,
      })
    : null;

  return el(
    "section",
    { className: "disk-selector-section", id: "generation-settings-panel" },
    el(
      "div",
      { className: "disk-selector-head" },
      el(
        "div",
        { className: "btn-group" },
        el("strong", { textContent: "Temel Üretim Ayarları" }),
        el("span", { className: "chip", textContent: `Aktif Bağlam: ${activeCtx} token` })
      ),
      el("div", { className: "btn-group" }, reloadBtn, saveBtn)
    ),
    el(
      "div",
      { className: "gen-settings-grid" },
      el(
        "div",
        { className: "gen-slider-field" },
        el(
          "div",
          { className: "gen-slider-head" },
          el("label", { for: "slider-temperature", textContent: "Temperature (Yaratıcılık)" }),
          tempReadout
        ),
        tempSlider,
        el("span", { className: "hw-stat-sub", textContent: "0.0: kesin ve tekrarlanabilir · 0.7+: daha yaratıcı yanıtlar" })
      ),
      el(
        "div",
        { className: "gen-slider-field" },
        el(
          "div",
          { className: "gen-slider-head" },
          el("label", { for: "slider-ctx-size", textContent: "Bağlam Uzunluğu (Context)" }),
          ctxReadout
        ),
        ctxSlider,
        el("span", { className: "hw-stat-sub", textContent: "En az 8192 token; daha büyük değerler uzun sohbetlerde daha fazla VRAM kullanır" })
      )
    )
  );
}

async function deleteLocalGgufWithConfirm(fileItem) {
  if (!fileItem?.path) return;
  const label = fileItem.filename || fileItem.model_id || "GGUF dosyası";
  openConfirmModal(
    "Yerel Model Dosyasını Sil",
    `'${label}' (${fileItem.size_gb} GB) diskten kalıcı olarak silinecek.${fileItem.is_mmproj ? " (Vision projektör dosyası)" : ""} Onaylıyor musunuz?`,
    async () => {
      const res = await requestChallengeAndMutate(
        "model_gguf_delete",
        fileItem.path,
        "/api/v1/models/local/delete",
        { gguf_path: fileItem.path },
        "POST"
      );
      if (res?.advisor) state.modelAdvisorData = res.advisor;
      if (res?.intelligence) state.intelligenceData = res.intelligence;
      updateSessionBadge();
      showToast(`'${label}' silindi (${res?.freed_gb ?? fileItem.size_gb} GB yer açıldı)`);
      openModelsAdvisorModal({ refresh: false });
      renderActiveScreen();
    }
  );
}

function renderModelsAdvisorModalBody() {
  const body = document.getElementById("modal-body");
  if (!body || !state.modelsModalOpen) return;
  const data = state.modelAdvisorData;
  if (!data) {
    body.replaceChildren(el("p", { className: "muted", textContent: "Donanım taranıyor..." }));
    return;
  }

  const hw = data.hardware || {};
  const rec = data.recommendation || {};
  const recModel = rec.recommended_model || null;
  const eng = data.engine || {};
  const job = data.job || { status: "idle", progress_percent: 0 };
  const busy = isModelJobActive(job);
  const isPaused = job.status === "paused" || Boolean(job.paused);

  const ramText = hw.ram_total_gb != null ? `${Number(hw.ram_total_gb).toFixed(1)} GB` : "Veri yok";
  const ramSub = hw.ram_available_gb != null ? `Serbest: ${Number(hw.ram_available_gb).toFixed(1)} GB` : "Toplam bellek";
  const gpuText = hw.gpu_name ? hw.gpu_name : "Harici GPU Yok";
  const gpuSub =
    hw.gpu_vram_total_gb != null
      ? `VRAM: ${Number(hw.gpu_vram_total_gb).toFixed(1)} GB${hw.has_dedicated_gpu ? " (Harici)" : " (Dahili)"}`
      : "CPU üzerinde çalışır";

  const { disks, selectedDisk, activeDrive, activeDir } = getActiveDiskSelection(data);
  const selectedFreeGb = selectedDisk ? Number(selectedDisk.free_gb) : hw.disk_free_gb != null ? Number(hw.disk_free_gb) : null;
  const recRequiredGb = recModel && recModel.download_size_gb != null ? Number(recModel.download_size_gb) + 1.5 : 4.0;
  const modelFitsDisk = (m) => {
    if (!m) return false;
    if (m.installed) return true;
    if (selectedFreeGb == null) return Boolean(m.fits_disk);
    return selectedFreeGb >= Number(m.download_size_gb || 0) + 1.5;
  };

  const tierChipClass =
    rec.tier === "high" ? "chip-botanical" : rec.tier === "medium" ? "chip-mode-general" : "chip-warn";

  const rescanBtn = el("button", {
    type: "button",
    className: "btn btn-sm",
    disabled: busy,
    onClick: async (ev) => {
      const btn = ev.currentTarget;
      btn.disabled = true;
      btn.textContent = "Taranıyor...";
      try {
        await refreshModelsAdvisorData({ refresh: true });
        showToast("Sistem donanımı ve yerel diskler yeniden tarandı");
      } catch (err) {
        showToast(err.message);
        btn.disabled = false;
        btn.textContent = "Yeniden Tara";
      }
    },
    textContent: "Yeniden Tara",
  });

  // Multi-disk selector card (replaces single "Boş Disk Alanı" stat)
  const diskGrid = el("div", { className: "disk-options-grid", role: "radiogroup", "aria-label": "Hedef İndirme Diski" });
  if (disks.length) {
    for (const d of disks) {
      const isChecked = activeDrive && String(d.drive || "").toUpperCase() === String(activeDrive).toUpperCase();
      const freeGb = Number(d.free_gb || 0);
      const totalGb = Number(d.total_gb || 0);
      const freePct = Number(d.free_percent || 0);
      const usedPct = Math.max(0, Math.min(100, Math.round(100 - freePct)));
      const isSufficient = freeGb >= recRequiredGb;
      const folderPath = d.target_dir || d.default_models_dir || "";

      const radio = el("input", {
        type: "radio",
        name: "model-target-drive",
        className: "disk-radio-input",
        value: d.drive,
        checked: Boolean(isChecked),
        disabled: busy,
        onChange: () => {
          if (!busy) selectModelTargetDrive(d);
        },
      });

      const card = el(
        "label",
        {
          className: `disk-option-card${isChecked ? " is-selected" : ""}${!isSufficient ? " is-low-space" : ""}`,
          "data-drive": d.drive,
        },
        el(
          "div",
          { className: "disk-option-top" },
          el(
            "div",
            { className: "disk-option-title-row" },
            radio,
            el("span", { className: "disk-drive-name", textContent: d.drive }),
            d.is_default ? el("span", { className: "chip chip-mode-general", textContent: "Varsayılan" }) : null
          ),
          el("span", {
            className: `chip ${isSufficient ? "chip-botanical" : "chip-warn"}`,
            textContent: isSufficient ? "Yeterli Alan" : "Yetersiz Alan",
          })
        ),
        el("div", {
          className: "disk-space-text",
          textContent: `${freeGb.toFixed(1)} GB / ${totalGb.toFixed(0)} GB Boş (%${Math.round(freePct)})`,
        }),
        el("progress", {
          className: "disk-usage-bar",
          max: "100",
          value: String(usedPct),
          "aria-label": `${d.drive} disk kullanım oranı`,
        }),
        el("div", {
          className: "disk-folder-path",
          title: folderPath,
          textContent: `Klasör: ${folderPath}`,
        })
      );
      diskGrid.appendChild(card);
    }
  } else {
    const fallbackDiskText = hw.disk_free_gb != null ? `${Number(hw.disk_free_gb).toFixed(1)} GB Boş` : "Disk bilgisi alınamadı";
    diskGrid.appendChild(el("p", { className: "muted", textContent: fallbackDiskText }));
  }

  const customDirInput = el("input", {
    id: "input-custom-target-dir",
    type: "text",
    className: "input",
    value: activeDir || "",
    disabled: busy,
    placeholder: "Örn: M:\\REYAI_Models",
    "aria-label": "Özel model indirme klasörü",
  });
  const saveDirBtn = el("button", {
    id: "btn-save-target-dir",
    type: "button",
    className: "btn btn-sm",
    disabled: busy,
    onClick: async () => {
      const val = customDirInput.value.trim();
      if (!val) {
        showToast("Lütfen geçerli bir klasör yolu girin.");
        return;
      }
      try {
        const res = await apiFetch("/api/v1/models/download/target", {
          method: "POST",
          body: { target_dir: val },
        });
        if (res?.hardware) {
          state.modelAdvisorData = res;
          state.selectedTargetDrive = res.download_target?.target_drive || null;
          state.selectedTargetDir = res.download_target?.target_dir || val;
          renderModelsAdvisorModalBody();
        }
        showToast(`Özel hedef klasör kaydedildi: ${val}`);
      } catch (err) {
        showToast(err.message);
      }
    },
    textContent: "Klasörü Kaydet",
  });

  const diskSelectorBox = el(
    "section",
    { className: "disk-selector-section", id: "model-disk-selector" },
    el(
      "div",
      { className: "disk-selector-head" },
      el(
        "div",
        {},
        el("span", { className: "hw-stat-label", textContent: "Hedef İndirme Diski" }),
        el("div", {
          id: "active-target-dir-label",
          className: "disk-active-dir",
          textContent: activeDir ? `Aktif hedef dizin: ${activeDir}` : "Hedef dizin belirlenmedi",
        })
      ),
      recModel
        ? el("span", {
            className: "hw-stat-sub",
            textContent: `Önerilen model için gerekli: ~${recRequiredGb.toFixed(1)} GB`,
          })
        : null
    ),
    diskGrid,
    el("div", { className: "custom-dir-row" }, customDirInput, saveDirBtn)
  );

  const engineDisplayName =
    eng.engine === "llama_server"
      ? "Gömülü llama-server (CUDA)"
      : eng.engine === "lmstudio"
        ? "LM Studio"
        : eng.engine === "ollama"
          ? "Ollama"
          : "Yerel Motor Bulunamadı";

  const hwSection = el(
    "div",
    { className: "stack" },
    el(
      "div",
      { className: "toolbar-row" },
      el(
        "div",
        { className: "btn-group" },
        el("strong", { textContent: "Algılanan Donanım" }),
        el("span", { className: `chip ${tierChipClass}`, textContent: `${rec.tier_label || "Sistem"} · ${rec.tier_range || ""}` }),
        el("span", {
          className: `chip ${eng.available ? "chip-botanical" : "chip-warn"}`,
          textContent: eng.available ? `Motor: ${engineDisplayName}` : "Yerel Motor Bulunamadı",
        })
      ),
      rescanBtn
    ),
    el(
      "div",
      { className: "hw-grid hw-grid-2" },
      el(
        "div",
        { className: "hw-stat-card" },
        el("span", { className: "hw-stat-label", textContent: "Toplam RAM" }),
        el("span", { className: "hw-stat-val", textContent: ramText }),
        el("span", { className: "hw-stat-sub", textContent: ramSub })
      ),
      el(
        "div",
        { className: "hw-stat-card" },
        el("span", { className: "hw-stat-label", textContent: "Ekran Kartı (GPU / VRAM)" }),
        el("span", { className: "hw-stat-val", textContent: gpuText }),
        el("span", { className: "hw-stat-sub", textContent: gpuSub })
      )
    ),
    diskSelectorBox
  );

  // Live Progress Box
  const progressBox = el(
    "div",
    {
      id: "model-progress-box",
      className: "model-progress-box",
      hidden: !job.status || job.status === "idle",
      "aria-live": "polite",
    },
    el(
      "div",
      { className: "model-progress-head" },
      el("span", {
        id: "model-progress-stage",
        textContent:
          isPaused && !(job.stage_label || "").includes("(Duraklatıldı)")
            ? `${job.stage_label || "İndiriliyor"} (Duraklatıldı)`
            : job.stage_label || "Hazırlanıyor...",
      }),
      el(
        "div",
        { className: "btn-group" },
        el("span", {
          id: "model-progress-pct",
          className: "model-progress-pct",
          textContent: `%${Math.round(Number(job.progress_percent || 0))}`,
        }),
        el("button", {
          id: "btn-model-pause-resume",
          type: "button",
          className: isPaused ? "btn btn-primary btn-sm" : "btn btn-sm",
          hidden: !canPauseOrResumeModelJob(job),
          onClick: async () => {
            const curJob = state.modelAdvisorData?.job || job;
            const currentlyPaused = curJob.status === "paused" || Boolean(curJob.paused);
            const endpoint = currentlyPaused ? "/api/v1/models/download/resume" : "/api/v1/models/download/pause";
            try {
              const r = await apiFetch(endpoint, { method: "POST", body: {} });
              if (r?.job) {
                if (state.modelAdvisorData) state.modelAdvisorData.job = r.job;
                updateModelsProgressDom(r.job);
                if (r.job.status === "paused" || r.job.paused) {
                  stopModelProgressPolling();
                  showToast("İndirme duraklatıldı");
                } else {
                  startModelProgressPolling();
                  showToast("İndirme kaldığı yerden devam ediyor");
                }
              }
            } catch (err) {
              showToast(err.message);
            }
          },
          textContent: isPaused ? "Devam Et" : "Duraklat",
        }),
        el("button", {
          id: "btn-model-cancel",
          type: "button",
          className: "btn btn-danger btn-sm",
          hidden: !busy,
          onClick: async () => {
            try {
              const r = await apiFetch("/api/v1/models/download/cancel", { method: "POST", body: {} });
              if (r?.job) {
                state.modelAdvisorData.job = r.job;
                updateModelsProgressDom(r.job);
              }
              stopModelProgressPolling();
              showToast("İndirme iptal edildi");
              renderModelsAdvisorModalBody();
            } catch (err) {
              showToast(err.message);
            }
          },
          textContent: "İptal",
        })
      )
    ),
    el("progress", {
      id: "model-progress-bar",
      className: "model-progress-bar",
      max: "100",
      value: String(Number(job.progress_percent || 0)),
      "aria-label": "Model indirme ve kurulum ilerlemesi",
    }),
    el(
      "div",
      { className: "model-progress-metrics" },
      el("span", { id: "model-progress-bytes", className: "chip", hidden: true }),
      el("span", { id: "model-progress-speed", className: "chip chip-botanical", hidden: true }),
      el("span", { id: "model-progress-eta", className: "chip", hidden: true })
    ),
    el("div", {
      id: "model-progress-detail",
      className: "model-progress-detail",
      textContent: job.error ? `Hata: ${job.error}` : job.detail || "",
      hidden: !(job.error || job.detail),
    })
  );

  // Embedded llama-server (CUDA) Direct GGUF Runtime Panel
  const llamaRt = data.llama_runtime || {};
  const localGgufs = (Array.isArray(data.local_gguf_files) ? data.local_gguf_files : []).filter((g) => !g.is_embedding);
  const localMmprojs = Array.isArray(data.local_mmproj_files) ? data.local_mmproj_files : [];
  const rtRunning = Boolean(llamaRt.running && llamaRt.healthy);
  const rtStarting = Boolean(state.runtimeStartingPath);
  const offloadNote = llamaRt.offload?.summary_tr || "";
  const rtPanel = el(
    "section",
    { className: "disk-selector-section", id: "llama-runtime-panel" },
    el(
      "div",
      { className: "disk-selector-head" },
      el(
        "div",
        { className: "btn-group" },
        el("strong", { textContent: "Gömülü Motor (llama-server CUDA)" }),
        el("span", {
          className: `chip ${rtRunning ? "chip-botanical" : rtStarting ? "chip-warn" : llamaRt.binary_available ? "chip-mode-general" : "chip-warn"}`,
          textContent: rtStarting
            ? "GPU'ya Yükleniyor..."
            : rtRunning
              ? `Çalışıyor: ${llamaRt.active_model_alias || "Yerel GGUF"}`
              : llamaRt.binary_available
                ? "Hazır (Boşta)"
                : "İkili Dosya Yok",
        }),
        rtRunning && llamaRt.vision_enabled
          ? el("span", { className: "chip chip-mode-skill", textContent: `Vision Aktif (${llamaRt.active_mmproj_filename || "mmproj"})` })
          : null,
        rtRunning && offloadNote
          ? el("span", { className: "chip", title: offloadNote, textContent: offloadNote.slice(0, 68) })
          : null
      ),
      rtRunning
        ? el("button", {
            id: "btn-llama-runtime-stop",
            type: "button",
            className: "btn btn-danger btn-sm",
            disabled: rtStarting,
            onClick: async (ev) => {
              const btn = ev.currentTarget;
              btn.disabled = true;
              btn.textContent = "Durduruluyor...";
              try {
                const res = await apiFetch("/api/v1/models/runtime/stop", { method: "POST", body: {} });
                if (res?.advisor) state.modelAdvisorData = res.advisor;
                const intel = res?.intelligence || (await apiFetch("/api/v1/intelligence/status").catch(() => null));
                if (intel) state.intelligenceData = intel;
                updateSessionBadge();
                showToast("Gömülü llama-server durduruldu (VRAM serbest bırakıldı)");
                renderModelsAdvisorModalBody();
                renderActiveScreen();
              } catch (err) {
                showToast(err.message);
                btn.disabled = false;
                btn.textContent = "Durdur (VRAM Boşalt)";
              }
            },
            textContent: "Durdur (VRAM Boşalt)",
          })
        : null
    ),
    localGgufs.length || localMmprojs.length
      ? el(
          "div",
          { className: "list-compact", id: "local-gguf-list" },
          ...localGgufs.slice(0, 12).map((g) => {
            const isLoadedHere =
              rtRunning &&
              llamaRt.active_model_path &&
              String(llamaRt.active_model_path).toLowerCase() === String(g.path).toLowerCase();
            const isStartingThis =
              rtStarting &&
              String(state.runtimeStartingPath).toLowerCase() === String(g.path).toLowerCase();
            return el(
              "div",
              { className: "row-item" },
              el(
                "div",
                {},
                el(
                  "div",
                  { className: "btn-group" },
                  el("strong", { textContent: g.filename }),
                  g.supports_vision
                    ? el("span", {
                        className: "chip chip-mode-skill",
                        title: `Eşleşen görsel projektör: ${g.mmproj_filename || "mmproj"}`,
                        textContent: "Vision (mmproj)",
                      })
                    : null
                ),
                el("div", { className: "muted", textContent: `${g.size_gb} GB · ${g.directory}` })
              ),
              el(
                "div",
                { className: "btn-group" },
                el("button", {
                  type: "button",
                  className: `btn btn-sm ${isLoadedHere ? "" : "btn-primary"} btn-launch-gguf`,
                  disabled: busy || rtStarting || !llamaRt.binary_available || isLoadedHere,
                  "aria-busy": isStartingThis ? "true" : undefined,
                  onClick: async (ev) => {
                    const btn = ev.currentTarget;
                    state.runtimeStartingPath = g.path;
                    btn.disabled = true;
                    btn.setAttribute("aria-busy", "true");
                    btn.textContent = "GPU'ya Yükleniyor...";
                    updateTopModelBadge();
                    renderModelsAdvisorModalBody();
                    try {
                      const res = await apiFetch("/api/v1/models/runtime/start", {
                        method: "POST",
                        timeoutMs: 120000,
                        body: {
                          gguf_path: g.path,
                          alias: g.model_id,
                          ctx_size: Number(state.generationSettings?.ctx_size || 8192),
                        },
                      });
                      state.runtimeStartingPath = null;
                      if (res?.advisor) state.modelAdvisorData = res.advisor;
                      const intel = res?.intelligence || (await apiFetch("/api/v1/intelligence/status").catch(() => null));
                      if (intel) state.intelligenceData = intel;
                      state.chatOfflineInfo = null;
                      updateSessionBadge();
                      const offloadTxt = res?.llama_runtime?.offload?.summary_tr;
                      showToast(
                        offloadTxt
                          ? `${g.filename} yüklendi — ${offloadTxt}`
                          : `${g.filename} gömülü llama-server üzerinde aktif edildi!`
                      );
                      renderModelsAdvisorModalBody();
                      renderActiveScreen();
                    } catch (err) {
                      state.runtimeStartingPath = null;
                      updateTopModelBadge();
                      showToast(err.message);
                      renderModelsAdvisorModalBody();
                    }
                  },
                  textContent: isStartingThis ? "GPU'ya Yükleniyor..." : isLoadedHere ? "Aktif (GPU)" : "Yükle / Başlat",
                }),
                el("button", {
                  type: "button",
                  className: "btn btn-danger btn-sm btn-delete-gguf",
                  disabled: busy || rtStarting,
                  "aria-label": `${g.filename} dosyasını sil`,
                  onClick: () => deleteLocalGgufWithConfirm(g),
                  textContent: "Sil",
                })
              )
            );
          }),
          ...localMmprojs.slice(0, 6).map((mm) =>
            el(
              "div",
              { className: "row-item" },
              el(
                "div",
                {},
                el(
                  "div",
                  { className: "btn-group" },
                  el("strong", { textContent: mm.filename }),
                  el("span", { className: "chip chip-mode-skill", textContent: "Vision Projektör (mmproj)" })
                ),
                el("div", { className: "muted", textContent: `${mm.size_gb} GB · ${mm.directory}` })
              ),
              el("button", {
                type: "button",
                className: "btn btn-danger btn-sm btn-delete-gguf",
                disabled: busy || rtStarting,
                "aria-label": `${mm.filename} dosyasını sil`,
                onClick: () => deleteLocalGgufWithConfirm(mm),
                textContent: "Sil",
              })
            )
          )
        )
      : el("p", {
          className: "muted",
          textContent: "Yerel klasörlerde henüz .gguf dosyası bulunamadı. Aşağıdan bir model indirebilir veya mevcut .gguf dosyanızı hedef klasöre koyabilirsiniz.",
        })
  );

  // Primary Recommended Model Card
  let recCard = null;
  if (recModel) {
    const recActionLabel = recModel.active
      ? "Aktif Model"
      : recModel.installed
        ? "Önerilen Modeli Aktif Et"
        : "Önerilen Modeli İndir";
    recCard = el(
      "section",
      { className: "recommended-model-card", id: "recommended-model-card" },
      el(
        "div",
        { className: "recommended-model-head" },
        el(
          "div",
          {},
          el("span", { className: "chip chip-botanical", textContent: `Sisteminize En Uygun · ${rec.tier_label}` }),
          el("h3", { className: "recommended-model-title mt-2", textContent: recModel.display_name }),
          el("p", { className: "muted mt-2", textContent: recModel.summary })
        ),
        el("button", {
          id: "btn-download-recommended",
          type: "button",
          className: "btn btn-primary btn-sm",
          disabled: busy || recModel.active || !eng.available || !modelFitsDisk(recModel),
          onClick: () => startModelDownloadFlow(recModel.model_id),
          textContent: busy && job.model_id === recModel.model_id ? "İndiriliyor..." : recActionLabel,
        })
      ),
      el(
        "div",
        { className: "btn-group" },
        el("span", { className: "chip", textContent: `Boyut: ${recModel.param_size}` }),
        el("span", { className: "chip", textContent: `Format: ${recModel.quantization}` }),
        el("span", { className: "chip", textContent: `İndirme: ~${recModel.download_size_gb} GB` }),
        recModel.installed ? el("span", { className: "chip chip-botanical", textContent: "Bilgisayarda Kurulu" }) : null
      )
    );
  }

  // Full Catalog List (all 3 tiers)
  const tierLabels = { low: "Düşük Sistem", medium: "Orta Sistem", high: "Güçlü Sistem" };
  const catalogList = el("div", { className: "list-compact" });
  for (const m of rec.catalog || []) {
    const fitsActiveDisk = modelFitsDisk(m);
    const btnText = m.active ? "Aktif" : m.installed ? "Aktif Et" : "İndir ve Aktif Et";
    const effFitLabel = !m.installed && !fitsActiveDisk ? "Yetersiz Disk" : m.fit_label;
    const statusChipClass = m.active
      ? "chip-botanical"
      : !m.installed && !fitsActiveDisk
        ? "chip-warn"
        : m.recommended
          ? "chip-botanical"
          : m.fit_status === "compatible"
            ? ""
            : "chip-warn";
    catalogList.appendChild(
      el(
        "div",
        { className: "row-item" },
        el(
          "div",
          {},
          el("strong", { textContent: `${m.display_name}` }),
          el("div", {
            className: "muted",
            textContent: `${tierLabels[m.tier] || m.tier} · ${m.param_size} (${m.quantization}) · ~${m.download_size_gb} GB · ${m.summary}`,
          })
        ),
        el(
          "div",
          { className: "btn-group" },
          el("span", { className: `chip ${statusChipClass}`, textContent: m.active ? "Aktif" : effFitLabel }),
          el("button", {
            type: "button",
            className: `btn btn-sm ${m.recommended && !m.active ? "btn-primary" : ""}`,
            disabled: busy || m.active || !eng.available || !fitsActiveDisk,
            onClick: () => startModelDownloadFlow(m.model_id),
            textContent: btnText,
          })
        )
      )
    );
  }

  const hfSearchSection = buildHfSearchSection(busy, selectedFreeGb);
  const genSettingsSection = buildGenerationSettingsSection(llamaRt, busy, rtStarting);

  const wrapper = el(
    "div",
    { className: "stack" },
    hwSection,
    rtPanel,
    genSettingsSection,
    progressBox,
    hfSearchSection,
    recCard,
    el("div", { className: "card-head mt-2" }, el("h3", { className: "card-title", textContent: "Tüm Yerel Model Seçenekleri (Düşük / Orta / Güçlü)" })),
    catalogList
  );
  body.replaceChildren(wrapper);
  updateModelsProgressDom(job);
}

async function openModelsAdvisorModal({ refresh = false } = {}) {
  state.modelsModalOpen = true;
  openModal("Modeller / Sistem Tarama", el("p", { className: "muted", textContent: "Bilgisayar donanımı taranıyor..." }), { wide: true });
  try {
    await refreshModelsAdvisorData({ refresh });
  } catch (err) {
    showToast(err.message);
    const body = document.getElementById("modal-body");
    if (body) body.replaceChildren(el("p", { className: "muted", textContent: `Tarama tamamlanamadı: ${err.message}` }));
  }
}

function openConfirmModal(title, message, onConfirm) {
  const box = el(
    "div",
    { className: "stack" },
    el("p", { textContent: message }),
    el(
      "div",
      { className: "btn-group mt-3" },
      el("button", { type: "button", className: "btn btn-sm", onClick: closeModal, textContent: "Vazgeç" }),
      el("button", {
        type: "button",
        className: "btn btn-primary btn-sm",
        onClick: async (ev) => {
          const btn = ev.currentTarget;
          btn.disabled = true;
          try {
            await onConfirm();
            closeModal();
          } catch (err) {
            showToast(err.message);
            btn.disabled = false;
          }
        },
        textContent: "Onayla",
      })
    )
  );
  openModal(title, box);
}

// =========================================================================
// Navigation & Data Loading (4 Core Screens)
// =========================================================================
function renderSidebar() {
  const nav = document.getElementById("sb-nav");
  if (!nav) return;
  nav.replaceChildren();
  for (const scr of SCREENS) {
    const btn = el(
      "button",
      {
        type: "button",
        className: `nav-item${state.screen === scr.id ? " active" : ""}`,
        "aria-current": state.screen === scr.id ? "page" : undefined,
        onClick: () => {
          document.body.classList.remove("nav-open");
          navigate(scr.id);
        },
      },
      createIcon(scr.icon, 18),
      el("span", { textContent: scr.label })
    );
    nav.appendChild(btn);
  }
  renderChatHistorySidebar();
}

async function refreshChatSessions(query = state.chatHistoryQuery) {
  try {
    const qParam = query ? `?q=${encodeURIComponent(query)}` : "";
    const res = await apiFetch(`/api/v1/chat/sessions${qParam}`);
    state.chatSessions = Array.isArray(res?.sessions) ? res.sessions : [];
    renderChatHistorySidebar();
  } catch {
    // Ignore transient errors while unauthenticated
  }
}

async function openSavedChatSession(sessionId) {
  if (!sessionId || state.chatBusy) return;
  try {
    const res = await apiFetch(`/api/v1/chat/sessions/${encodeURIComponent(sessionId)}`);
    const sess = res?.session;
    if (!sess) return;
    state.currentSessionId = sess.session_id;
    state.chatOfflineInfo = null;
    state.editingMessageIdx = null;
    state.chatLog = (sess.messages || []).map((m) => ({
      messageId: m.message_id || null,
      role: m.role === "user" ? "user" : "assistant",
      text: String(m.content || ""),
      rawReply: String(m.content || ""),
      thinking: String(m.thinking || ""),
      meta: String(m.meta || ""),
      ttftMs: m.ttft_ms != null ? Number(m.ttft_ms) : (m.metrics?.ttft_ms ?? null),
      tokensPerSec: m.tokens_per_sec != null ? Number(m.tokens_per_sec) : (m.metrics?.tokens_per_sec ?? null),
      contextUsedTokens: m.context_used_tokens ?? m.metrics?.context_used_tokens ?? null,
      contextMaxTokens: m.context_max_tokens ?? m.metrics?.context_max_tokens ?? null,
      citations: Array.isArray(m.citations) ? m.citations : [],
      appliedSkills: Array.isArray(m.applied_skills) ? m.applied_skills : [],
      sufficientEvidence: m.sufficient_evidence !== false,
      activeMode: m.active_mode || "general",
      activeModeKind:
        (m.active_mode || "general") in BUILTIN_MODE_MAP
          ? m.active_mode
          : String(m.active_mode || "").startsWith("skill:")
            ? "skill"
            : "general",
      activeModeLabel: m.active_mode_label || "",
      streaming: false,
    }));
    const sessCtxUsed = Number(sess.context_used_tokens || 0);
    const sessCtxMax = Number(sess.context_max_tokens || state.generationSettings?.active_ctx_size || 8192);
    setContextUsage(sessCtxUsed, sessCtxMax);
    state.screen = "chat";
    renderSidebar();
    renderActiveScreen();
  } catch (err) {
    showToast(err.message);
  }
}

async function deleteSavedChatSession(sessionId) {
  if (!sessionId) return;
  try {
    await apiFetch(`/api/v1/chat/sessions/${encodeURIComponent(sessionId)}`, {
      method: "DELETE",
      body: {},
    });
    if (state.currentSessionId === sessionId) {
      state.currentSessionId = null;
      state.chatLog = [];
    }
    showToast("Sohbet silindi");
    await refreshChatSessions();
    if (state.screen === "chat") renderActiveScreen();
  } catch (err) {
    showToast(err.message);
  }
}

function startFreshChatThread() {
  if (state.chatBusy) stopActiveChatStream();
  state.currentSessionId = null;
  state.chatLog = [];
  state.chatOfflineInfo = null;
  state.editingMessageIdx = null;
  setContextUsage(0);
  state.screen = "chat";
  renderSidebar();
  renderActiveScreen();
  document.getElementById("dock-input")?.focus();
}

function renderChatHistorySidebar() {
  const host = document.getElementById("sb-history");
  if (!host) return;
  const searchIn = el("input", {
    type: "search",
    className: "sb-history-search",
    id: "sb-history-search",
    placeholder: "Sohbet ara...",
    "aria-label": "Sohbet geçmişinde ara",
    value: state.chatHistoryQuery || "",
    onInput: (ev) => {
      state.chatHistoryQuery = ev.target.value;
      refreshChatSessions(state.chatHistoryQuery);
    },
  });

  const listEl = el("div", { className: "sb-history-list", id: "sb-history-list" });
  const sessions = Array.isArray(state.chatSessions) ? state.chatSessions : [];
  if (!sessions.length) {
    listEl.appendChild(
      el("div", {
        className: "muted",
        textContent: state.chatHistoryQuery ? "Eşleşen sohbet yok." : "Kayıtlı sohbet henüz yok.",
      })
    );
  } else {
    for (const s of sessions) {
      const isAct = state.currentSessionId && state.currentSessionId === s.session_id;
      listEl.appendChild(
        el(
          "div",
          { className: `sb-history-item${isAct ? " is-active" : ""}`, "data-session-id": s.session_id },
          el("button", {
            type: "button",
            className: "sb-history-open",
            title: s.title || "Sohbet",
            onClick: () => {
              document.body.classList.remove("nav-open");
              openSavedChatSession(s.session_id);
            },
            textContent: s.title || "Yeni Sohbet",
          }),
          el(
            "div",
            { className: "sb-history-actions" },
            el(
              "button",
              {
                type: "button",
                className: "sb-history-export",
                title: "Sohbeti Markdown (.md) olarak indir",
                "aria-label": `${s.title || "Sohbet"} oturumunu Markdown olarak indir`,
                onClick: (ev) => {
                  ev.stopPropagation();
                  exportChatSessionAsMarkdown(s.session_id, s.title || "Sohbet");
                },
              },
              createIcon("download", 13)
            ),
            el("button", {
              type: "button",
              className: "sb-history-del",
              title: "Sohbeti sil",
              "aria-label": `${s.title || "Sohbet"} oturumunu sil`,
              onClick: (ev) => {
                ev.stopPropagation();
                deleteSavedChatSession(s.session_id);
              },
              textContent: "×",
            })
          )
        )
      );
    }
  }

  host.replaceChildren(
    el(
      "div",
      { className: "sb-history-head" },
      el("span", { className: "sb-history-title", textContent: "Sohbet Geçmişi" }),
      el("button", {
        type: "button",
        className: "btn-ghost-xs",
        id: "btn-sidebar-new-chat",
        onClick: () => {
          startFreshChatThread();
          showToast("Yeni sohbet başlatıldı");
        },
        textContent: "+ Yeni",
      })
    ),
    searchIn,
    listEl
  );
}

async function refreshCoreStatus() {
  const [ov, lay, intel, genSet] = await Promise.all([
    apiFetch("/api/v1/system/overview").catch(() => null),
    apiFetch("/api/v1/home/layout").catch(() => null),
    apiFetch("/api/v1/intelligence/status").catch(() => null),
    apiFetch("/api/v1/models/settings").catch(() => null),
  ]);
  if (ov) {
    state.overview = ov;
    state.securityData = ov.security || null;
  }
  if (lay) state.layoutData = lay;
  if (intel) state.intelligenceData = intel;
  if (genSet) {
    state.generationSettings = { ...state.generationSettings, ...genSet };
    setContextUsage(state.contextUsage?.used || 0, genSet.active_ctx_size || genSet.ctx_size || 8192);
  }
  applyThemeAndBrand();
  updateSessionBadge();
}

async function navigate(screenId) {
  const valid = SCREENS.some((s) => s.id === screenId);
  state.screen = valid ? screenId : "chat";
  renderSidebar();
  try {
    if (state.screen === "documents") {
      const [docs, wf] = await Promise.all([
        apiFetch("/api/v1/knowledge/documents").catch(() => ({ documents: [] })),
        apiFetch("/api/v1/rag/watch-folders").catch(() => ({ folders: [] })),
      ]);
      state.kbDocuments = docs.documents || [];
      state.watchFolders = wf.folders || [];
    } else if (state.screen === "skills") {
      const [sk, prof] = await Promise.all([
        apiFetch("/api/v1/skill-builder/skills").catch(() => ({ skills: [] })),
        apiFetch("/api/v1/knowledge/profiles").catch(() => ({ profile: null })),
      ]);
      state.userSkills = sk.skills || [];
      state.profProfile = prof.profile || null;
    } else if (state.screen === "settings") {
      const [sec, intel, prov, mem] = await Promise.all([
        apiFetch("/api/v1/security/status").catch(() => null),
        apiFetch("/api/v1/intelligence/status").catch(() => null),
        apiFetch("/api/v1/settings/providers").catch(() => null),
        apiFetch("/api/v1/memory").catch(() => ({ memories: [] })),
      ]);
      if (sec) state.securityData = sec;
      if (intel) state.intelligenceData = intel;
      if (prov) state.providersData = prov;
      state.userMemories = Array.isArray(mem?.memories) ? mem.memories : [];
      updateSessionBadge();
    } else if (state.screen === "chat") {
      const [intel, docs, sk] = await Promise.all([
        apiFetch("/api/v1/intelligence/status").catch(() => null),
        apiFetch("/api/v1/knowledge/documents").catch(() => ({ documents: [] })),
        apiFetch("/api/v1/skill-builder/skills").catch(() => ({ skills: [] })),
      ]);
      if (intel) state.intelligenceData = intel;
      state.kbDocuments = docs.documents || [];
      state.userSkills = sk.skills || [];
      updateSessionBadge();
    }
  } catch (err) {
    showToast(err.message);
  }
  renderModeSwitcher();
  renderActiveScreen();
}

// =========================================================================
// Mode Switcher (6 Built-In Modes + Active User Skill Modes)
// =========================================================================
const BUILTIN_MODES = [
  {
    id: "general",
    kind: "general",
    icon: "chat",
    label: "Genel Sohbet",
    shortLabel: "Genel Sohbet",
    shortDesc: "Belge koruması kapalı, özgür ve doğal sohbet.",
    guardLabel: "Belge Koruması Kapalı",
    placeholder: "Genel bir soru sorun veya özgürce sohbet edin...",
    welcomeText: "Merhaba! Genel Sohbet modundasınız — belge yüklü olsa bile genel sorularınızı kendi bilgimle özgürce yanıtlarım.",
    supportsDocFocus: false,
  },
  {
    id: "document_expert",
    kind: "document_expert",
    icon: "learn",
    label: "Belge Uzmanı",
    shortLabel: "Belge Uzmanı",
    shortDesc: "Sadece yüklü belgelerden kanıt ve sayfa numarasıyla yanıt verir (Yerel Belge Koruması aktif).",
    guardLabel: "Yerel Belge Koruması Aktif",
    placeholder: "Yüklü belgelerinizden kanıtlı ve sayfa numaralı bilgi isteyin...",
    welcomeText: "Belge Uzmanı modundasınız. Sorularınız yalnızca yüklü belgelerinizden kanıt ve sayfa numarasıyla yanıtlanır; belgede olmayan bilgiler için Yerel Belge Koruması devreye girer.",
    supportsDocFocus: true,
  },
  {
    id: "summarizer",
    kind: "summarizer",
    icon: "summary",
    label: "Özetçi",
    shortLabel: "Özetçi",
    shortDesc: "Uzun metinleri veya yüklü belgeyi doğrudan 3 net maddede özetler.",
    guardLabel: "3 Net Madde",
    placeholder: "Özetlenecek metni yapıştırın veya yüklü belgenizi özetlemesini isteyin...",
    welcomeText: "Özetçi modundasınız. Uzun bir metin yapıştırın veya yüklü belgenizi belirtin; doğrudan 3 net maddede özetleyeyim.",
    supportsDocFocus: true,
  },
  {
    id: "code_assistant",
    kind: "code_assistant",
    icon: "code",
    label: "Kod Asistanı",
    shortLabel: "Kod Asistanı",
    shortDesc: "Yazılım ve hata ayıklama odaklı; gereksiz açıklama yapmadan temiz, kopyalanabilir kod blokları üretir.",
    guardLabel: "Temiz Kod",
    placeholder: "Hata mesajını, kodu veya istediğiniz fonksiyonu yazın...",
    welcomeText: "Kod Asistanı modundasınız. Hata ayıklama veya kod yazımı isteyin; gereksiz uzatma olmadan temiz, kopyalanabilir kod blokları üreteyim.",
    supportsDocFocus: false,
  },
  {
    id: "study_coach",
    kind: "study_coach",
    icon: "coach",
    label: "Ders & Çalışma Koçu",
    shortLabel: "Çalışma Koçu",
    shortDesc: "Karmaşık konuları sıfırdan, basit örneklerle anlatır ve istenirse kısa pratik soruları çıkarır.",
    guardLabel: "Anlatım & Pratik",
    placeholder: "Öğrenmek istediğiniz konuyu veya pratik soru talebinizi yazın...",
    welcomeText: "Ders & Çalışma Koçu modundasınız. Karmaşık konuları sıfırdan basit örneklerle anlatabilir ve isterseniz kısa pratik soruları hazırlayabilirim.",
    supportsDocFocus: false,
  },
  {
    id: "text_editor",
    kind: "text_editor",
    icon: "edit",
    label: "Metin Düzenleyici",
    shortLabel: "Metin Düzenleyici",
    shortDesc: "Verilen metni/e-postayı imla hatasız, daha profesyonel veya daha akıcı hale getirir.",
    guardLabel: "İmla & Akıcılık",
    placeholder: "Düzenlenecek metni veya e-postayı buraya yapıştırın...",
    welcomeText: "Metin Düzenleyici modundasınız. Metninizi veya e-postanızı yapıştırın; imla hatasız, daha profesyonel ve akıcı hale getireyim.",
    supportsDocFocus: false,
  },
];

const BUILTIN_MODE_MAP = Object.fromEntries(BUILTIN_MODES.map((m) => [m.id, m]));

function getActiveUserSkills() {
  return (Array.isArray(state.userSkills) ? state.userSkills : []).filter((s) => s && s.status === "active");
}

function getActiveModeInfo() {
  const raw = String(state.activeMode || "general");
  if (raw in BUILTIN_MODE_MAP) {
    const m = BUILTIN_MODE_MAP[raw];
    if (m.id === "document_expert" && state.activeDoc) {
      return {
        ...m,
        placeholder: `'${state.activeDoc.filename}' belgesinden kanıtlı ve sayfa numaralı soru sorun...`,
        welcomeText: `'${state.activeDoc.filename}' belgesi için Belge Uzmanı modu hazır! Yalnızca belgedeki kanıtlara ve sayfa numaralarına göre yanıt verilir.`,
        skill: null,
      };
    }
    if (m.id === "summarizer" && state.activeDoc) {
      return {
        ...m,
        placeholder: `'${state.activeDoc.filename}' belgesini 3 maddede özetletmek için yazın veya yeni metin yapıştırın...`,
        skill: null,
      };
    }
    return { ...m, skill: null };
  }
  if (raw.startsWith("skill:")) {
    const skillId = raw.slice("skill:".length);
    const sk = getActiveUserSkills().find((s) => s.skill_id === skillId);
    if (sk) {
      const needsDocs = Boolean(sk.requires_documents);
      const descTxt = sk.output_format
        ? `${sk.name} becerisi aktif — yanıt yalnızca bu biçime göre üretilir (${sk.output_format}).`
        : `${sk.name} becerisi aktif — yanıt yalnızca bu becerinin kurallarına göre üretilir.`;
      return {
        id: `skill:${sk.skill_id}`,
        kind: "skill",
        icon: "skills",
        label: `Beceri: ${sk.name}`,
        shortLabel: sk.name,
        shortDesc: descTxt,
        guardLabel: needsDocs ? "Belge Destekli Beceri" : "Biçim Odaklı Beceri",
        placeholder: `'${sk.name}' biçiminde yanıt almak için soru yazın veya metin yapıştırın...`,
        welcomeText: `'${sk.name}' Beceri Modu aktif. Sorunuzu yazın veya metninizi yapıştırın; yanıt yalnızca bu görevin formatına göre hazırlanır.`,
        supportsDocFocus: true,
        skill: sk,
      };
    }
    state.activeMode = "general";
  }
  return { ...BUILTIN_MODE_MAP.general, skill: null };
}

function syncDockModeVisuals() {
  const info = getActiveModeInfo();
  const dockInner = document.getElementById("dock-inner");
  if (dockInner) {
    dockInner.setAttribute("data-active-mode", info.kind);
  }
  const pill = document.getElementById("dock-mode-pill");
  if (pill) {
    pill.setAttribute("data-mode-kind", info.kind);
    pill.setAttribute("aria-expanded", state.modePopoverOpen ? "true" : "false");
    pill.replaceChildren(
      createIcon(info.icon, 13),
      el("span", { textContent: info.shortLabel }),
      createIcon("chevronDown", 12)
    );
    pill.title = `${info.label} — Mod değiştirmek için tıklayın`;
  }
  const dockInput = document.getElementById("dock-input");
  if (dockInput) {
    dockInput.placeholder = info.placeholder;
  }
}

function closeModePopover() {
  state.modePopoverOpen = false;
  const pop = document.getElementById("mode-popover");
  if (pop) pop.hidden = true;
  const pill = document.getElementById("dock-mode-pill");
  if (pill) pill.setAttribute("aria-expanded", "false");
}

function toggleModePopover(forceOpen = null) {
  const next = typeof forceOpen === "boolean" ? forceOpen : !state.modePopoverOpen;
  if (next) closeSlashPopover();
  state.modePopoverOpen = next;
  renderModeSwitcher();
  const pop = document.getElementById("mode-popover");
  if (pop) pop.hidden = !state.modePopoverOpen;
  const pill = document.getElementById("dock-mode-pill");
  if (pill) pill.setAttribute("aria-expanded", state.modePopoverOpen ? "true" : "false");
}

function setActiveMode(modeId, { announce = true } = {}) {
  state.activeMode = String(modeId || "general");
  const info = getActiveModeInfo();
  closeModePopover();
  renderModeSwitcher();
  if (state.screen === "chat") {
    renderActiveScreen();
  }
  if (announce) {
    showToast(`Aktif Mod: ${info.label}`);
  }
}

function renderModeSwitcher() {
  const pop = document.getElementById("mode-popover");
  const info = getActiveModeInfo();
  syncDockModeVisuals();
  if (!pop) return;

  const activeSkills = getActiveUserSkills();
  const makePopItem = ({ id, kind, icon, text, desc }) => {
    const isChecked = info.id === id;
    return el(
      "button",
      {
        type: "button",
        role: "menuitemradio",
        className: "mode-popover-item",
        "data-mode": id,
        "data-mode-kind": kind,
        "aria-checked": isChecked ? "true" : "false",
        "aria-pressed": isChecked ? "true" : "false",
        onClick: () => setActiveMode(id),
      },
      createIcon(icon, 15),
      el(
        "div",
        {},
        el("div", { className: "mode-popover-item-title", textContent: text }),
        desc ? el("div", { className: "mode-popover-item-desc", textContent: desc }) : null
      )
    );
  };

  const nodes = [
    el("div", { className: "mode-popover-section", textContent: "Sohbet Modları" }),
    ...BUILTIN_MODES.map((m) =>
      makePopItem({
        id: m.id,
        kind: m.kind,
        icon: m.icon,
        text:
          m.id === "document_expert" && state.kbDocuments.length
            ? `${m.label} (${state.kbDocuments.length})`
            : m.label,
        desc: m.shortDesc,
      })
    ),
  ];

  if (activeSkills.length) {
    nodes.push(el("div", { className: "mode-popover-section", textContent: "Beceri Modları" }));
    for (const sk of activeSkills) {
      nodes.push(
        makePopItem({
          id: `skill:${sk.skill_id}`,
          kind: "skill",
          icon: "skills",
          text: sk.name,
          desc: sk.output_format || sk.description || "Özel beceri modu",
        })
      );
    }
  }

  pop.replaceChildren(...nodes);
}

// =========================================================================
// Select & Ask ("Seç ve Sor"), Quote Chip & "/" Slash Commands
// =========================================================================
function hideSelectionAskButton() {
  const btn = document.getElementById("selection-ask-btn");
  if (btn) btn.hidden = true;
}

function getValidChatSelection() {
  const sel = typeof window.getSelection === "function" ? window.getSelection() : null;
  if (!sel || sel.isCollapsed || sel.rangeCount === 0) return null;
  const text = String(sel.toString() || "").trim();
  if (text.length < 3) return null;
  const streamEl = document.getElementById("chat-stream");
  if (!streamEl) return null;
  const anchorEl = sel.anchorNode?.nodeType === 1 ? sel.anchorNode : sel.anchorNode?.parentElement;
  const focusEl = sel.focusNode?.nodeType === 1 ? sel.focusNode : sel.focusNode?.parentElement;
  if (!anchorEl || !focusEl) return null;
  if (!streamEl.contains(anchorEl) || !streamEl.contains(focusEl)) return null;
  const msgA = anchorEl.closest(".msg");
  const msgF = focusEl.closest(".msg");
  if (!msgA || !msgF) return null;
  if (anchorEl.closest("input, textarea, button") || focusEl.closest("input, textarea, button")) return null;
  const range = sel.getRangeAt(0);
  const rect = range.getBoundingClientRect();
  if (!rect || (rect.width === 0 && rect.height === 0)) return null;
  return { text, rect };
}

function updateSelectionAskButton() {
  const btn = document.getElementById("selection-ask-btn");
  if (!btn) return;
  if (state.screen !== "chat" || state.modelsModalOpen) {
    btn.hidden = true;
    return;
  }
  const found = getValidChatSelection();
  if (!found) {
    btn.hidden = true;
    return;
  }
  btn.dataset.selectedText = found.text;
  btn.hidden = false;
  const btnW = btn.offsetWidth || 108;
  const btnH = btn.offsetHeight || 30;
  const pad = 10;
  let left = found.rect.left + found.rect.width / 2 - btnW / 2;
  let top = found.rect.top - btnH - 8;
  if (top < 64) top = found.rect.bottom + 8;
  left = Math.max(pad, Math.min(window.innerWidth - btnW - pad, left));
  top = Math.max(pad, Math.min(window.innerHeight - btnH - pad, top));
  btn.style.left = `${Math.round(left)}px`;
  btn.style.top = `${Math.round(top)}px`;
}

function formatQuotePreview(rawText, maxLen = 120) {
  const clean = String(rawText || "").replace(/\s+/g, " ").trim();
  if (clean.length <= maxLen) return clean;
  return `${clean.slice(0, maxLen).trimEnd()}...`;
}

function buildQuotedPrompt(selectedQuote, userQuestion) {
  const q = String(selectedQuote || "").trim();
  const ask = String(userQuestion || "").trim();
  if (!q) return ask;
  if (!ask) return `Şu bölüm hakkında açıkla:\n> ${q}`;
  return `Şu bölüm hakkında:\n> ${q}\n\n${ask}`;
}

function renderDockQuoteChip() {
  const chip = document.getElementById("dock-quote-chip");
  if (!chip) return;
  const q = String(state.quotedSelection || "").trim();
  if (!q) {
    chip.replaceChildren();
    chip.hidden = true;
    return;
  }
  const preview = formatQuotePreview(q, 120);
  chip.hidden = false;
  chip.replaceChildren(
    el("span", {
      className: "dock-quote-text",
      title: q,
      textContent: `↳ "${preview}"`,
    }),
    el("button", {
      type: "button",
      className: "dock-quote-close",
      id: "btn-clear-quote-chip",
      "aria-label": "Alıntıyı kaldır",
      onClick: () => clearQuotedSelection(),
      textContent: "×",
    })
  );
}

function setQuotedSelection(rawText) {
  const clean = String(rawText || "").trim();
  if (clean.length < 3) return;
  state.quotedSelection = clean.slice(0, 2000);
  hideSelectionAskButton();
  try {
    window.getSelection()?.removeAllRanges();
  } catch {
    // Ignore selection clear errors
  }
  renderDockQuoteChip();
  const dockInput = document.getElementById("dock-input");
  dockInput?.focus();
}

function clearQuotedSelection() {
  state.quotedSelection = "";
  renderDockQuoteChip();
}

function foldTurkishForMatch(str) {
  return String(str || "")
    .replace(/İ/g, "i")
    .replace(/I/g, "i")
    .replace(/ı/g, "i")
    .replace(/Ş/g, "s")
    .replace(/ş/g, "s")
    .replace(/Ğ/g, "g")
    .replace(/ğ/g, "g")
    .replace(/Ü/g, "u")
    .replace(/ü/g, "u")
    .replace(/Ö/g, "o")
    .replace(/ö/g, "o")
    .replace(/Ç/g, "c")
    .replace(/ç/g, "c")
    .toLowerCase();
}

function closeSlashPopover() {
  state.slashPopoverOpen = false;
  state.slashFiltered = [];
  state.slashActiveIdx = 0;
  const pop = document.getElementById("slash-cmd-popover");
  if (pop) pop.hidden = true;
}

function applySlashCommand(item) {
  if (!item) return;
  const dockInput = document.getElementById("dock-input");
  closeSlashPopover();
  if (!dockInput) return;
  dockInput.value = item.template;
  dockInput.focus();
  if (typeof dockInput.setSelectionRange === "function") {
    dockInput.setSelectionRange(dockInput.value.length, dockInput.value.length);
  }
}

function renderSlashPopover() {
  const pop = document.getElementById("slash-cmd-popover");
  if (!pop) return;
  const items = state.slashFiltered || [];
  if (!state.slashPopoverOpen || !items.length) {
    pop.hidden = true;
    return;
  }
  pop.hidden = false;
  if (state.slashActiveIdx >= items.length) state.slashActiveIdx = 0;
  if (state.slashActiveIdx < 0) state.slashActiveIdx = items.length - 1;
  pop.replaceChildren(
    ...items.map((item, idx) =>
      el(
        "button",
        {
          type: "button",
          role: "option",
          "aria-selected": idx === state.slashActiveIdx ? "true" : "false",
          className: `slash-cmd-item${idx === state.slashActiveIdx ? " is-active" : ""}`,
          onMouseenter: () => {
            state.slashActiveIdx = idx;
            renderSlashPopover();
          },
          onMousedown: (ev) => {
            ev.preventDefault();
            applySlashCommand(item);
          },
        },
        el("span", { className: "slash-cmd-name", textContent: item.cmd }),
        el("span", { className: "slash-cmd-desc", textContent: item.desc })
      )
    )
  );
}

function updateSlashPopoverForInput(rawVal) {
  const val = String(rawVal || "");
  if (!val.startsWith("/") || /\s/.test(val)) {
    closeSlashPopover();
    return;
  }
  const needle = foldTurkishForMatch(val);
  const matches = SLASH_COMMANDS.filter(
    (item) =>
      foldTurkishForMatch(item.cmd).includes(needle) ||
      foldTurkishForMatch(item.desc).includes(needle.slice(1))
  );
  if (!matches.length) {
    closeSlashPopover();
    return;
  }
  closeModePopover();
  state.slashFiltered = matches;
  state.slashPopoverOpen = true;
  if (state.slashActiveIdx >= matches.length) state.slashActiveIdx = 0;
  renderSlashPopover();
}

async function triggerScreenSnip() {
  if (state.snippingScreen) return;
  state.snippingScreen = true;
  const btn = document.getElementById("btn-dock-screen-snip");
  if (btn) btn.disabled = true;
  showToast("Ekran kırpma alanı seçin (İptal: Esc)...");
  try {
    const res = await apiFetch("/api/v1/system/screen-snip", {
      method: "POST",
      body: {},
      timeoutMs: 70000,
    });
    if (res?.cancelled) {
      showToast("Ekran kırpma iptal edildi");
      return;
    }
    if (res?.data_url) {
      if (state.pendingImages.length >= MAX_VISION_IMAGES) {
        showToast(`Tek mesajda en fazla ${MAX_VISION_IMAGES} görsel eklenebilir.`);
        return;
      }
      state.pendingImages.push({
        name: res.filename || `ekran_kirpma_${state.pendingImages.length + 1}.png`,
        mime_type: res.mime_type || "image/png",
        size_bytes: Number(res.size_bytes || 0),
        data_url: res.data_url,
      });
      renderDockAttachmentStrip();
      if (state.screen !== "chat") {
        await navigate("chat");
      }
      document.getElementById("dock-input")?.focus();
      showToast("Ekran kırpıldı — sorunuzu yazıp gönderebilirsiniz");
    }
  } catch (err) {
    showToast(err.message || "Ekran kırpma tamamlanamadı.");
  } finally {
    state.snippingScreen = false;
    if (btn) btn.disabled = false;
  }
}

async function forkSessionAtMessage(messageId) {
  if (state.chatBusy || !state.currentSessionId || !messageId) return;
  try {
    const res = await apiFetch(
      `/api/v1/chat/sessions/${encodeURIComponent(state.currentSessionId)}/fork`,
      {
        method: "POST",
        body: { message_id: messageId },
      }
    );
    const forked = res?.session;
    if (forked?.session_id) {
      await refreshChatSessions();
      await openSavedChatSession(forked.session_id);
      showToast(`Sohbet dallandırıldı: ${forked.title}`);
    }
  } catch (err) {
    showToast(err.message || "Sohbet dallandırılamadı.");
  }
}

function formatFullChatAsMarkdown(title, messages, createdAt = null) {
  const now = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  const stamp =
    createdAt ||
    `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ${pad(now.getHours())}:${pad(now.getMinutes())}`;
  const lines = [
    `# ${String(title || "REYAI Sohbeti").trim()}`,
    "",
    `> Tarih: ${stamp}`,
    "",
  ];
  for (const m of Array.isArray(messages) ? messages : []) {
    const roleLbl = m.role === "user" ? "Kullanıcı" : "REYAI";
    const body = String(m.content ?? m.text ?? "").trim();
    if (!body) continue;
    lines.push(`## ${roleLbl}`, "", body, "");
  }
  return lines.join("\n").trim() + "\n";
}

function triggerMarkdownFileDownload(filename, mdContent) {
  const blob = new Blob([mdContent], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = el("a", { href: url, download: filename });
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  showToast(`${filename} indirildi`);
}

async function exportChatSessionAsMarkdown(sessionId = null, titleHint = "") {
  let title = titleHint || "REYAI Sohbeti";
  let messages = [];
  let createdAt = null;
  if (sessionId && sessionId !== state.currentSessionId) {
    try {
      const res = await apiFetch(`/api/v1/chat/sessions/${encodeURIComponent(sessionId)}`);
      const sess = res?.session;
      if (sess) {
        title = sess.title || title;
        messages = Array.isArray(sess.messages) ? sess.messages : [];
        createdAt = sess.created_at || null;
      }
    } catch (err) {
      showToast(err.message || "Sohbet dışa aktarılamadı.");
      return;
    }
  } else {
    const curMeta = state.chatSessions.find((s) => s.session_id === state.currentSessionId);
    title = curMeta?.title || title;
    createdAt = curMeta?.created_at || null;
    messages = (state.chatLog || []).map((m) => ({ role: m.role, content: m.rawReply || m.text || "" }));
  }
  if (!messages.length) {
    showToast("Dışa aktarılacak sohbet mesajı bulunamadı.");
    return;
  }
  const now = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  const slug = String(title)
    .toLowerCase()
    .replace(/[^a-z0-9\u00c0-\u024f]+/gi, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 42) || "sohbet";
  const filename = `reyai-${slug}-${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}.md`;
  const md = formatFullChatAsMarkdown(title, messages, createdAt);
  triggerMarkdownFileDownload(filename, md);
}

function renderActiveScreen() {
  const mount = document.getElementById("screen-mount");
  if (!mount) return;
  mount.replaceChildren();
  if (state.screen === "documents") renderDocuments(mount);
  else if (state.screen === "skills") renderSkills(mount);
  else if (state.screen === "settings") renderSettings(mount);
  else renderChat(mount);
}

// =========================================================================
// Screen 1: Sohbet (Unified Fast SSE + Local RAG + Turkish Skills + Badges)
// =========================================================================
function buildMessageBadges(item) {
  const citations = Array.isArray(item.citations) ? item.citations : [];
  const skills = Array.isArray(item.appliedSkills) ? item.appliedSkills : [];
  const toolCalls = Array.isArray(item.toolCalls) ? item.toolCalls : [];
  const noEvidence = item.sufficientEvidence === false;
  const modeKind = item.activeModeKind || "";
  const modeLabel = item.activeModeLabel || "";
  const showModeBadge = Boolean(modeLabel && !(modeKind === "skill" && skills.length));
  if (!citations.length && !skills.length && !toolCalls.length && !noEvidence && !showModeBadge) return null;

  const row = el("div", { className: "msg-badges" });
  if (showModeBadge) {
    row.appendChild(
      el("span", {
        className: `badge-pill badge-mode-${modeKind || "general"}`,
        textContent: `Mod: ${modeLabel}`,
      })
    );
  }
  if (noEvidence) {
    row.appendChild(el("span", { className: "badge-pill badge-warn", textContent: "Belgede Kanıt Bulunamadı" }));
  }
  for (const tc of toolCalls) {
    const isDenied = tc.status === "denied" || tc.status === "error";
    const dur = typeof tc.duration_ms === "number" ? ` · ${Math.round(tc.duration_ms)} ms` : "";
    row.appendChild(
      el("span", {
        className: `badge-pill ${isDenied ? "badge-tool-denied" : "badge-tool"}`,
        title: tc.summary ? `${tc.name || ""}: ${tc.summary}` : String(tc.name || "Yerel araç"),
        textContent: `Araç: ${tc.label || tc.name}${dur}`,
      })
    );
  }
  for (const sk of skills) {
    row.appendChild(
      el("span", {
        className: "badge-pill badge-skill",
        textContent: `Beceri: ${sk.name}`,
      })
    );
  }
  const seenDocPage = new Set();
  for (const c of citations) {
    const key = `${c.filename}#${c.page_number}`;
    if (seenDocPage.has(key)) continue;
    seenDocPage.add(key);
    row.appendChild(
      el("button", {
        type: "button",
        className: "badge-pill badge-source badge-clickable",
        title: c.excerpt ? `${c.excerpt} — Tam kaynağı görmek için tıklayın` : "Tam kaynağı görmek için tıklayın",
        onClick: () => openCitationInspectorModal(c),
        textContent: `Belge: ${c.filename} · s.${c.page_number}`,
      })
    );
  }
  return row;
}

const EMBEDDING_MODE_LABELS = {
  cpu_onnx_live: "CPU/ONNX Vektör (0 MB VRAM)",
  lmstudio_live: "LM Studio Vektör",
  lexical_only: "Türkçe FTS5 Sözcük Arama",
};

async function openDocumentChunksModal(doc, { page = null, highlightExcerpt = "" } = {}) {
  if (!doc || !doc.doc_id) {
    showToast("Bu kaynağa ait belge kimliği bulunamadı.");
    return;
  }
  const titleText = page != null ? `Kaynak Önizleme — ${doc.filename} (Sayfa ${page})` : `Belge İnceleyici — ${doc.filename}`;
  openModal(titleText, el("p", { className: "muted", textContent: "Belge bölümleri yükleniyor..." }), { wide: true });

  const loadChunks = async (filterPage) => {
    const body = document.getElementById("modal-body");
    if (!body) return;
    try {
      const q = filterPage != null ? `?page=${encodeURIComponent(filterPage)}&limit=60` : "?limit=60";
      const res = await apiFetch(`/api/v1/knowledge/documents/${encodeURIComponent(doc.doc_id)}/chunks${q}`);
      const meta = res?.document || doc;
      const chunks = Array.isArray(res?.chunks) ? res.chunks : [];
      const warnings = Array.isArray(meta.warnings) ? meta.warnings : [];
      const hasOcr = warnings.some((w) => String(w).includes("OCR_APPLIED"));

      const metaChips = el(
        "div",
        { className: "btn-group" },
        el("span", { className: "chip", textContent: `${meta.page_count || 1} Sayfa` }),
        el("span", { className: "chip", textContent: `${meta.chunk_count || chunks.length} Bölüm` }),
        el("span", {
          className: "chip chip-botanical",
          textContent: EMBEDDING_MODE_LABELS[meta.embedding_mode] || meta.embedding_mode || "İndeksli",
        }),
        hasOcr ? el("span", { className: "chip chip-mode-general", textContent: "Yerel OCR Uygulandı" }) : null
      );

      const controls = el(
        "div",
        { className: "toolbar-row" },
        metaChips,
        el(
          "div",
          { className: "btn-group" },
          filterPage != null
            ? el("button", {
                type: "button",
                className: "btn btn-sm",
                onClick: () => loadChunks(null),
                textContent: "Tüm Sayfaları Göster",
              })
            : null,
          el("button", {
            type: "button",
            className: "btn btn-primary btn-sm",
            onClick: async () => {
              state.activeDoc = { doc_id: meta.doc_id, filename: meta.filename };
              state.activeDocs = [];
              state.activeMode = "document_expert";
              closeModal();
              showToast(`'${meta.filename}' için Belge Uzmanı modu açıldı`);
              await navigate("chat");
              document.getElementById("dock-input")?.focus();
            },
            textContent: "Bu Belgeyle Sohbet Et",
          })
        )
      );

      const excerptBox = highlightExcerpt
        ? el(
            "div",
            { className: "citation-highlight-box" },
            el("strong", { textContent: "Eşleşen Kanıt Alıntısı:" }),
            el("p", { className: "mt-1", textContent: highlightExcerpt })
          )
        : null;

      const warnBox = warnings.length
        ? el(
            "div",
            { className: "muted" },
            ...warnings.map((w) => el("div", { textContent: `Not: ${w}` }))
          )
        : null;

      const list = el("div", { className: "stack", id: "doc-chunks-list" });
      if (!chunks.length) {
        list.appendChild(el("p", { className: "muted", textContent: "Bu sayfa için indekslenmiş bölüm bulunamadı." }));
      } else {
        for (const ch of chunks) {
          list.appendChild(
            el(
              "article",
              { className: "chunk-preview-card" },
              el(
                "div",
                { className: "chunk-preview-head" },
                el("strong", { textContent: `Sayfa ${ch.page_number} · Bölüm #${Number(ch.chunk_index) + 1}` }),
                ch.section ? el("span", { className: "chip", textContent: ch.section }) : null
              ),
              el("div", { className: "chunk-preview-text", textContent: ch.content || "" })
            )
          );
        }
      }

      body.replaceChildren(el("div", { className: "stack" }, controls, excerptBox, warnBox, list));
    } catch (err) {
      body.replaceChildren(el("p", { className: "muted", textContent: `Belge bölümleri yüklenemedi: ${err.message}` }));
    }
  };

  await loadChunks(page);
}

function openCitationInspectorModal(citation) {
  if (!citation) return;
  if (citation.doc_id) {
    openDocumentChunksModal(
      { doc_id: citation.doc_id, filename: citation.filename || "Belge" },
      { page: citation.page_number || null, highlightExcerpt: citation.excerpt || "" }
    );
    return;
  }
  openModal(
    `Kaynak Önizleme — ${citation.filename || "Belge"} (Sayfa ${citation.page_number || 1})`,
    el(
      "div",
      { className: "citation-highlight-box" },
      el("strong", { textContent: citation.section || `Sayfa ${citation.page_number || 1}` }),
      el("p", { className: "mt-2", textContent: citation.excerpt || "Alıntı metni bulunamadı." })
    )
  );
}

function dedupeCitations(citations) {
  const out = [];
  const seen = new Set();
  for (const c of Array.isArray(citations) ? citations : []) {
    const key = `${c.filename}#${c.page_number}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(c);
  }
  return out;
}

function formatReplyTextForCopy(item) {
  const lines = [String(item.text || "").trim()];
  const skills = Array.isArray(item.appliedSkills) ? item.appliedSkills : [];
  const cites = dedupeCitations(item.citations);
  if (skills.length || cites.length) {
    lines.push("");
    if (skills.length) {
      lines.push(`Uygulanan Beceriler: ${skills.map((s) => s.name).join(", ")}`);
    }
    if (cites.length) {
      lines.push("Kaynaklar:");
      for (const c of cites) {
        lines.push(`- ${c.filename} (Sayfa ${c.page_number})`);
      }
    }
  }
  return lines.join("\n").trim();
}

function formatReplyAsMarkdown(item) {
  const now = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  const stamp = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ${pad(now.getHours())}:${pad(now.getMinutes())}`;
  const lines = [
    "# REYAI Yanıtı",
    "",
    `> Tarih: ${stamp}${item.meta ? ` · ${item.meta}` : ""}`,
    "",
    String(item.text || "").trim(),
  ];
  const skills = Array.isArray(item.appliedSkills) ? item.appliedSkills : [];
  const cites = dedupeCitations(item.citations);
  if (skills.length) {
    lines.push("", "## Uygulanan Beceriler (Kurallar)");
    for (const sk of skills) {
      lines.push(`- ${sk.name}`);
    }
  }
  if (cites.length) {
    lines.push("", "## Kullanılan Belge Kaynakları");
    for (const c of cites) {
      const exc = c.excerpt ? ` — _${String(c.excerpt).replace(/\s+/g, " ").trim()}_` : "";
      lines.push(`- **${c.filename}** (Sayfa ${c.page_number})${exc}`);
    }
  }
  lines.push("");
  return lines.join("\n");
}

async function copyTextToClipboard(text) {
  if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    await navigator.clipboard.writeText(text);
    return;
  }
  const ta = el("textarea", { className: "dropzone-input", value: text });
  document.body.appendChild(ta);
  ta.select();
  try {
    document.execCommand("copy");
  } finally {
    ta.remove();
  }
}

function downloadReplyMarkdown(item) {
  const now = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  const filename = `reyai-yanit-${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}.md`;
  const md = formatReplyAsMarkdown(item);
  const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = el("a", { href: url, download: filename });
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  showToast(`${filename} indirildi`);
}

function buildPcApprovalCards(item) {
  const approvals = Array.isArray(item.pendingApprovals) ? item.pendingApprovals : [];
  if (!approvals.length) return null;
  const wrap = el("div", { className: "pc-approvals-stack" });

  for (const card of approvals) {
    const status = String(card.status || "pending");
    const stateCls =
      status === "approved"
        ? "is-approved"
        : status === "rejected"
          ? "is-rejected"
          : status === "failed"
            ? "is-failed"
            : "";
    const statusLabels = {
      pending: "Onay Bekliyor",
      executing: "Çalıştırılıyor...",
      approved: "Onaylandı ve Çalıştırıldı",
      rejected: "Reddedildi",
      failed: "Hata Oluştu",
      expired: "Süresi Doldu",
      revoked: "İptal Edildi",
    };
    const chipClass =
      status === "approved"
        ? "chip-botanical"
        : status === "rejected" || status === "failed" || status === "revoked"
          ? "chip-danger"
          : "chip-warn";

    const article = el(
      "article",
      { className: `pc-approval-card ${stateCls}`, "data-approval-id": card.approval_id || "" },
      el(
        "header",
        { className: "pc-approval-head" },
        el("h3", { className: "pc-approval-title", textContent: `PC İşlem Onayı · ${card.tool_label || card.tool_name}` }),
        el(
          "div",
          { className: "btn-group" },
          el("span", { className: "chip chip-warn", textContent: card.risk_tier || "R2" }),
          el("span", { className: `chip ${chipClass}`, textContent: statusLabels[status] || status })
        )
      ),
      el(
        "div",
        { className: "pc-approval-meta" },
        el("div", {}, el("strong", { textContent: "Araç: " }), String(card.tool_name || "")),
        card.target ? el("div", {}, el("strong", { textContent: "Hedef Yol: " }), String(card.target)) : null,
        card.detail_summary ? el("div", { className: "muted", textContent: card.detail_summary }) : null,
        card.command_preview ? el("code", { className: "pc-approval-code", textContent: card.command_preview }) : null
      )
    );

    if (status === "pending") {
      const approveBtn = el("button", {
        type: "button",
        className: "btn btn-primary btn-sm btn-pc-approve",
        onClick: async () => {
          approveBtn.disabled = true;
          rejectBtn.disabled = true;
          approveBtn.textContent = "Çalıştırılıyor...";
          card.status = "executing";
          try {
            const res = await apiFetch(
              `/api/v1/chat/pc-approvals/${encodeURIComponent(card.approval_id)}/approve`,
              { method: "POST", body: {} }
            );
            if (res?.approval) {
              Object.assign(card, res.approval);
            } else {
              card.status = res?.ok ? "approved" : "failed";
              card.result = res?.result || null;
            }
            showToast(card.result?.summary || "PC işlemi onaylandı ve tamamlandı");
          } catch (err) {
            card.status = "failed";
            card.result = { ok: false, error: err.message, summary: err.message };
            showToast(err.message);
          }
          renderActiveScreen();
        },
        textContent: "İzin Ver (Onayla)",
      });
      const rejectBtn = el("button", {
        type: "button",
        className: "btn btn-danger btn-sm btn-pc-reject",
        onClick: async () => {
          approveBtn.disabled = true;
          rejectBtn.disabled = true;
          rejectBtn.textContent = "Reddediliyor...";
          try {
            const res = await apiFetch(
              `/api/v1/chat/pc-approvals/${encodeURIComponent(card.approval_id)}/reject`,
              { method: "POST", body: { reason: "Kullanıcı sohbet kartından reddetti." } }
            );
            if (res?.approval) {
              Object.assign(card, res.approval);
            } else {
              card.status = "rejected";
            }
            showToast("PC işlemi reddedildi");
          } catch (err) {
            showToast(err.message);
            approveBtn.disabled = false;
            rejectBtn.disabled = false;
            rejectBtn.textContent = "Reddet";
            return;
          }
          renderActiveScreen();
        },
        textContent: "Reddet",
      });
      article.appendChild(el("footer", { className: "pc-approval-actions" }, approveBtn, rejectBtn));
    }

    if (card.result) {
      const r = card.result;
      const outText = r.stdout || r.stderr || r.error || "";
      article.appendChild(
        el(
          "div",
          { className: "pc-approval-result" },
          el("strong", { textContent: r.summary || (r.ok ? "İşlem tamamlandı." : "İşlem tamamlanamadı.") }),
          r.sandbox_mode
            ? el("span", { className: "chip chip-botanical", textContent: `Sandbox: ${r.sandbox_mode}` })
            : null,
          outText ? el("code", { className: "pc-approval-code", textContent: String(outText).slice(0, 1200) }) : null
        )
      );
    }

    wrap.appendChild(article);
  }
  return wrap;
}

function buildMessageActions(item, itemIdx) {
  if (item.role === "user" || !String(item.text || "").trim()) return null;
  const copyBtn = el("button", {
    type: "button",
    className: "btn-ghost-xs",
    onClick: async () => {
      try {
        await copyTextToClipboard(formatReplyTextForCopy(item));
        copyBtn.textContent = "Kopyalandı";
        setTimeout(() => {
          copyBtn.textContent = "Kopyala";
        }, 1500);
      } catch {
        showToast("Panoya kopyalanamadı");
      }
    },
    textContent: "Kopyala",
  });
  const mdBtn = el("button", {
    type: "button",
    className: "btn-ghost-xs",
    onClick: () => downloadReplyMarkdown(item),
    textContent: "Markdown İndir (.md)",
  });
  const regenBtn = el("button", {
    type: "button",
    className: "btn-ghost-xs btn-regenerate-reply",
    disabled: state.chatBusy,
    onClick: () => regenerateAssistantReply(itemIdx),
    textContent: "Yeniden Üret",
  });
  const forkBtn =
    state.currentSessionId && item.messageId
      ? el("button", {
          type: "button",
          className: "btn-ghost-xs btn-fork-msg",
          disabled: state.chatBusy,
          title: "Bu mesajdan itibaren yeni bir sohbet dalı oluştur",
          onClick: () => forkSessionAtMessage(item.messageId),
          textContent: "Dallandır",
        })
      : null;
  return el("div", { className: "msg-actions" }, copyBtn, mdBtn, regenBtn, forkBtn);
}

function updateDockSendButton() {
  const btn = document.getElementById("btn-dock-send");
  if (!btn) return;
  if (state.chatBusy) {
    btn.textContent = "Durdur";
    btn.className = "btn btn-danger btn-sm btn-pill";
    btn.setAttribute("aria-label", "Yanıt akışını durdur");
  } else {
    btn.textContent = "Gönder";
    btn.className = "btn btn-primary btn-sm btn-pill";
    btn.setAttribute("aria-label", "Mesajı gönder");
  }
}

function stopActiveChatStream() {
  if (state.chatAbortController) {
    try {
      state.chatAbortController.abort();
    } catch {
      // Ignore double abort
    }
    state.chatAbortController = null;
  }
}

async function saveEditedUserMessageAndRegenerate(userIdx, rawNewText) {
  if (state.chatBusy) return;
  const item = state.chatLog[userIdx];
  if (!item || item.role !== "user") return;
  const cleanNew = String(rawNewText || "").trim();
  if (!cleanNew) {
    showToast("Düzenlenen mesaj boş olamaz.");
    return;
  }
  try {
    if (state.currentSessionId && item.messageId) {
      const res = await apiFetch(
        `/api/v1/chat/sessions/${encodeURIComponent(state.currentSessionId)}/messages/${encodeURIComponent(item.messageId)}`,
        {
          method: "PATCH",
          body: { content: cleanNew },
        }
      );
      if (res?.session) {
        setContextUsage(
          Number(res.session.context_used_tokens || 0),
          Number(res.session.context_max_tokens || state.contextUsage?.max || 8192)
        );
      }
    }
    const updatedDisplay =
      cleanNew.length > LARGE_TEXT_WARN_CHARS
        ? `${cleanNew.slice(0, 280)}...\n\n[Uzun metin (${cleanNew.length} karakter) — otomatik belge parçalamasına yönlendirildi]`
        : cleanNew;
    state.chatLog = state.chatLog.slice(0, userIdx + 1);
    state.chatLog[userIdx] = {
      ...item,
      text: updatedDisplay,
      rawReply: cleanNew.slice(0, 2000),
    };
    state.editingMessageIdx = null;
    await sendChatMessage(cleanNew, { regenerate: true });
  } catch (err) {
    showToast(err.message || "Mesaj düzenlenemedi.");
  }
}

async function regenerateAssistantReply(assistantIndex) {
  if (state.chatBusy) return;
  let userIdx = -1;
  for (let i = Math.min(assistantIndex, state.chatLog.length - 1) - 1; i >= 0; i -= 1) {
    if (state.chatLog[i]?.role === "user") {
      userIdx = i;
      break;
    }
  }
  if (userIdx < 0) {
    showToast("Yeniden üretilecek kullanıcı sorusu bulunamadı.");
    return;
  }
  const promptText = String(state.chatLog[userIdx].rawReply || state.chatLog[userIdx].text || "").trim();
  if (!promptText) return;
  // Keep everything up to and including the user turn; drop the old assistant reply
  state.chatLog = state.chatLog.slice(0, userIdx + 1);
  await sendChatMessage(promptText, { regenerate: true });
}

function syncDockReasoningPill() {
  const pill = document.getElementById("dock-reasoning-pill");
  const info = REASONING_LEVEL_MAP[state.reasoningEffort] || REASONING_LEVEL_MAP.none;
  if (!pill) return;
  pill.setAttribute("data-effort", info.id);
  pill.textContent = `Düşünme: ${info.shortLabel}`;
  pill.title = `Düşünme Seviyesi: ${info.label} — ${info.desc}`;
}

function setReasoningEffort(level, { announce = true } = {}) {
  const clean = String(level || "none").trim().toLowerCase();
  const resolved = clean in REASONING_LEVEL_MAP ? clean : "none";
  state.reasoningEffort = resolved;
  state.chatFastMode = resolved === "none";
  persistReasoningEffort(resolved);
  syncDockReasoningPill();
  if (state.screen === "chat") {
    renderActiveScreen();
  }
  if (announce) {
    const info = REASONING_LEVEL_MAP[resolved];
    showToast(`Düşünme Seviyesi: ${info.label}`);
  }
}

function buildThinkingBox(thinkingText, { streaming = false, initiallyOpen = false } = {}) {
  const clean = String(thinkingText || "").trim();
  if (!clean) return null;
  const details = el(
    "details",
    { className: "thinking-box", open: Boolean(initiallyOpen) },
    el("summary", {
      className: "thinking-summary",
      textContent: streaming ? "Düşünme Süreci (oluşturuluyor...)" : "Düşünme Süreci",
    }),
    el("div", { className: "thinking-body", textContent: clean })
  );
  return details;
}

function renderChat(root) {
  const engineInfo = getActiveEngineModelDisplay();
  const lmReady = engineInfo.ready;
  const readyCandidate = state.intelligenceData?.ready_gguf_candidate || null;
  const llamaRt = state.intelligenceData?.llama_runtime || {};
  const activeSkillCount = getActiveUserSkills().length;
  const modeInfo = getActiveModeInfo();
  syncDockReasoningPill();

  const reasoningSelector = el(
    "div",
    { className: "reasoning-control", id: "reasoning-effort-selector" },
    el("span", { className: "reasoning-control-label", textContent: "Düşünme Seviyesi:" }),
    el(
      "div",
      { className: "reasoning-segmented", role: "group", "aria-label": "Düşünme Seviyesi" },
      ...REASONING_LEVELS.map((lvl) =>
        el("button", {
          type: "button",
          className: "reasoning-seg-btn",
          "data-effort": lvl.id,
          "aria-pressed": state.reasoningEffort === lvl.id ? "true" : "false",
          title: lvl.desc,
          onClick: () => setReasoningEffort(lvl.id),
          textContent: lvl.label,
        })
      )
    )
  );

  const newChatBtn = el("button", {
    type: "button",
    className: "btn btn-sm",
    onClick: () => {
      startFreshChatThread();
      showToast("Yeni sohbet başlatıldı");
    },
    textContent: "Yeni Sohbet",
  });

  const modeChip = el("span", {
    id: "active-mode-chip",
    className: `chip chip-mode-${modeInfo.kind}`,
    title: modeInfo.guardLabel,
    textContent: `Aktif Mod: ${modeInfo.label}`,
  });

  const ctxChip = el("span", {
    className: "chip",
    textContent: `${state.kbDocuments.length} Belge · ${activeSkillCount} Aktif Beceri`,
  });

  const statusChip = el("span", {
    id: "active-model-badge",
    className: `chip ${lmReady ? "chip-botanical" : "chip-warn"}`,
    title: engineInfo.offloadSummary || "",
    textContent: engineInfo.loading
      ? "GPU'ya Yükleniyor..."
      : lmReady
        ? `${engineInfo.engineLabel} · ${engineInfo.model}`
        : "Yerel Model Bağlı Değil",
  });

  const visionChip = llamaRt.vision_enabled
    ? el("span", {
        id: "vision-ready-chip",
        className: "chip chip-mode-skill",
        title: `Görsel Anlama (Vision) aktif · Projektör: ${llamaRt.active_mmproj_filename || "mmproj"}`,
        textContent: "Vision Hazır",
      })
    : null;

  const chatShell = el("div", { className: "chat-screen-shell" });
  chatShell.append(
    el(
      "div",
      { className: "greet-row" },
      el(
        "div",
        {},
        el("h1", { className: "greet-title", textContent: "Sohbet" }),
        el("p", {
          className: "greet-sub",
          textContent: "Dosya veya görsel sürükleyip bırakın, + düğmesinden seçin ya da Ctrl+V ile ekran görüntüsü yapıştırın.",
        })
      ),
      el("div", { className: "btn-group" }, modeChip, ctxChip, statusChip, visionChip, reasoningSelector, newChatBtn)
    )
  );

  if (state.activeDoc && modeInfo.supportsDocFocus) {
    const activeNames =
      Array.isArray(state.activeDocs) && state.activeDocs.length > 1
        ? state.activeDocs.map((d) => d.filename).join(", ")
        : state.activeDoc.filename;
    chatShell.appendChild(
      el(
        "div",
        { className: "focus-doc-bar" },
        el(
          "span",
          {},
          el("strong", { textContent: "Odak Belge: " }),
          activeNames,
          " — Sorularınız bu belge bağlamına dayalı ve kaynaklı yanıtlanır."
        ),
        el("button", {
          type: "button",
          className: "btn btn-sm",
          onClick: () => {
            state.activeDoc = null;
            state.activeDocs = [];
            renderModeSwitcher();
            renderActiveScreen();
            showToast("Belge odaklaması kaldırıldı");
          },
          textContent: "Odaklamayı Kaldır",
        })
      )
    );
  }

  if (state.chatOfflineInfo || !lmReady) {
    const quickLaunchBtn =
      readyCandidate && llamaRt.binary_available
        ? el("button", {
            id: "btn-quick-start-gguf",
            type: "button",
            className: "btn btn-primary btn-sm",
            disabled: Boolean(state.runtimeStartingPath) || engineInfo.loading,
            onClick: async (ev) => {
              const btn = ev.currentTarget;
              state.runtimeStartingPath = readyCandidate.path;
              btn.disabled = true;
              btn.textContent = "GPU'ya Yükleniyor...";
              updateTopModelBadge();
              try {
                const res = await apiFetch("/api/v1/models/runtime/start", {
                  method: "POST",
                  timeoutMs: 120000,
                  body: { gguf_path: readyCandidate.path, alias: readyCandidate.model_id },
                });
                state.runtimeStartingPath = null;
                if (res?.intelligence) state.intelligenceData = res.intelligence;
                state.chatOfflineInfo = null;
                updateSessionBadge();
                showToast(`${readyCandidate.filename} gömülü llama-server üzerinde hazır!`);
                renderActiveScreen();
              } catch (err) {
                state.runtimeStartingPath = null;
                updateTopModelBadge();
                showToast(err.message);
                btn.disabled = false;
                btn.textContent = `Tek Tıkla Başlat (${readyCandidate.filename})`;
              }
            },
            textContent:
              state.runtimeStartingPath || engineInfo.loading
                ? "GPU'ya Yükleniyor..."
                : `Tek Tıkla Başlat (${readyCandidate.filename})`,
          })
        : null;

    const reconnectBtn = el("button", {
      type: "button",
      className: quickLaunchBtn ? "btn btn-sm" : "btn btn-primary btn-sm",
      onClick: async (ev) => {
        const btn = ev.currentTarget;
        btn.disabled = true;
        btn.textContent = "Kontrol ediliyor...";
        try {
          const r = await apiFetch("/api/v1/intelligence/reconnect", { method: "POST", body: {} });
          if (r.connected) state.chatOfflineInfo = null;
          showToast(r.message || "Bağlantı kontrol edildi");
          await navigate("chat");
        } catch (err) {
          showToast(err.message);
          btn.disabled = false;
          btn.textContent = "Yeniden Bağlan";
        }
      },
      textContent: "Yeniden Bağlan",
    });
    chatShell.appendChild(
      el(
        "section",
        { className: "card" },
        el("div", { className: "card-head" }, el("h2", { className: "card-title", textContent: "Yerel Model Bağlantısı" })),
        el("p", {
          className: "muted",
          textContent: engineInfo.loading
            ? `Gömülü llama-server arka planda '${engineInfo.model}' modelini GPU/RAM üzerine yüklüyor...`
            : quickLaunchBtn
              ? "LM Studio kapalıysa diskteki .gguf modelini gömülü llama-server ile tek tıkla başlatabilirsiniz."
              : "Gömülü llama-server veya LM Studio uygulamasını başlattıktan sonra Yeniden Bağlan düğmesine tıklayın.",
        }),
        el(
          "div",
          { className: "btn-group mt-3" },
          quickLaunchBtn,
          reconnectBtn,
          el("button", {
            type: "button",
            className: "btn btn-sm",
            onClick: () => openModelsAdvisorModal({ refresh: true }),
            textContent: "Modeller / Sistem Tarama",
          })
        )
      )
    );
  }

  const stream = el("div", { className: "chat-stream", id: "chat-stream" });
  if (!state.chatLog.length) {
    stream.appendChild(el("div", { className: "msg msg-ai", textContent: modeInfo.welcomeText }));
  } else {
    const deferThreshold = state.chatLog.length > 8 ? state.chatLog.length - 6 : 0;
    for (let i = 0; i < state.chatLog.length; i++) {
      const item = state.chatLog[i];
      const isLive = Boolean(item.streaming);
      const isDeferredPast = !isLive && i < deferThreshold;
      const bubble = el("div", {
        className: `msg ${item.role === "user" ? "msg-user" : "msg-ai"}${isDeferredPast ? " msg-history-deferred" : ""}`,
      });
      if (isLive) {
        const statusEl = el("div", {
          id: "live-ai-status",
          className: "muted",
          textContent: item.status || "",
          hidden: !item.status,
        });
        const thinkingWrap = el("div", { id: "live-ai-thinking", hidden: !item.thinking });
        const initThinkBox = buildThinkingBox(item.thinking, { streaming: true });
        if (initThinkBox) thinkingWrap.appendChild(initThinkBox);
        const textEl = el("div", { id: "live-ai-text", className: "md-body" });
        renderMarkdownInto(textEl, item.text || "", { onCopyCode: copyTextToClipboard });
        const approvalsWrap = el("div", { id: "live-ai-approvals", hidden: true });
        const badgesWrap = el("div", { id: "live-ai-badges", hidden: true });
        const speedEl = el("div", {
          id: "live-ai-speed",
          className: "msg-speed-badge",
          textContent: formatSpeedBadgeText(item),
          hidden: !formatSpeedBadgeText(item),
        });
        const metaEl = el("div", {
          id: "live-ai-meta",
          className: "muted mt-2",
          textContent: item.meta || "",
          hidden: !item.meta,
        });
        bubble.append(statusEl, thinkingWrap, textEl, approvalsWrap, badgesWrap, speedEl, metaEl);
      } else {
        if (item.role === "user") {
          if (Array.isArray(item.attachedDocs) && item.attachedDocs.length) {
            bubble.appendChild(
              el(
                "div",
                { className: "msg-docs-row" },
                ...item.attachedDocs.map((doc) => {
                  const badge = getAttachmentBadgeMeta(doc.file_ext || getFileExtension(doc.filename));
                  return el(
                    "span",
                    { className: "msg-doc-chip", title: doc.filename },
                    createIcon(badge.icon, 13),
                    el("span", { textContent: doc.filename })
                  );
                })
              )
            );
          }
          if (Array.isArray(item.images) && item.images.length) {
            bubble.appendChild(
              el(
                "div",
                { className: "msg-images-row" },
                ...item.images.map((img, imgIdx) =>
                  el("img", {
                    className: "msg-img-thumb",
                    src: img.data_url,
                    alt: img.name || `Ekli görsel ${imgIdx + 1}`,
                  })
                )
              )
            );
          }
          if (state.editingMessageIdx === i) {
            const editTa = el("textarea", {
              className: "msg-edit-textarea",
              "aria-label": "Mesajı düzenle",
              value: String(item.rawReply || item.text || ""),
              onKeydown: (ev) => {
                if (ev.key === "Escape") {
                  ev.preventDefault();
                  state.editingMessageIdx = null;
                  renderActiveScreen();
                  return;
                }
                if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) {
                  if (ev.isComposing || ev.keyCode === 229) return;
                  ev.preventDefault();
                  saveEditedUserMessageAndRegenerate(i, editTa.value);
                }
              },
            });
            const cancelEditBtn = el("button", {
              type: "button",
              className: "btn btn-sm",
              onClick: () => {
                state.editingMessageIdx = null;
                renderActiveScreen();
              },
              textContent: "Vazgeç",
            });
            const saveEditBtn = el("button", {
              type: "button",
              className: "btn btn-primary btn-sm btn-save-edit-regen",
              disabled: state.chatBusy,
              onClick: () => saveEditedUserMessageAndRegenerate(i, editTa.value),
              textContent: "Kaydet ve Yeniden Üret",
            });
            bubble.appendChild(
              el(
                "div",
                { className: "msg-edit-box" },
                editTa,
                el("div", { className: "msg-edit-actions" }, cancelEditBtn, saveEditBtn)
              )
            );
            queueMicrotask(() => {
              editTa.focus();
              editTa.setSelectionRange(editTa.value.length, editTa.value.length);
            });
          } else {
            bubble.appendChild(el("div", { textContent: item.text }));
            bubble.appendChild(
              el(
                "div",
                { className: "msg-user-actions" },
                state.currentSessionId && item.messageId
                  ? el("button", {
                      type: "button",
                      className: "btn-edit-user-msg btn-fork-msg",
                      disabled: state.chatBusy,
                      "aria-label": "Bu mesajdan sohbeti dallandır",
                      onClick: () => forkSessionAtMessage(item.messageId),
                      textContent: "Dallandır",
                    })
                  : null,
                el("button", {
                  type: "button",
                  className: "btn-edit-user-msg",
                  disabled: state.chatBusy,
                  "aria-label": "Bu mesajı düzenle ve yeniden üret",
                  onClick: () => {
                    state.editingMessageIdx = i;
                    renderActiveScreen();
                  },
                  textContent: "Düzenle",
                })
              )
            );
          }
        } else {
          const thinkBox = buildThinkingBox(item.thinking, { streaming: false });
          if (thinkBox) bubble.appendChild(thinkBox);
          const mdEl = el("div", { className: "md-body" });
          renderMarkdownInto(mdEl, item.text || "", { onCopyCode: copyTextToClipboard });
          bubble.appendChild(mdEl);
        }
        const approvalCards = buildPcApprovalCards(item);
        if (approvalCards) bubble.appendChild(approvalCards);
        const badges = buildMessageBadges(item);
        if (badges) bubble.appendChild(badges);
        if (item.role !== "user") {
          const speedBadge = buildSpeedBadge(item);
          if (speedBadge) bubble.appendChild(speedBadge);
        }
        if (item.meta) {
          bubble.appendChild(el("div", { className: "muted mt-2", textContent: item.meta }));
        }
        const actions = buildMessageActions(item, i);
        if (actions) bubble.appendChild(actions);
      }
      stream.appendChild(bubble);
    }
  }
  chatShell.appendChild(stream);
  root.appendChild(chatShell);
  scrollChatToBottom({ force: state.chatAutoScrollPinned });
}

function isNearChatBottom(thresholdPx = 96) {
  const scrollWrap = document.getElementById("screen-mount");
  if (!scrollWrap) return true;
  return scrollWrap.scrollHeight - scrollWrap.scrollTop - scrollWrap.clientHeight <= thresholdPx;
}

function scrollChatToBottom({ force = false } = {}) {
  const scrollWrap = document.getElementById("screen-mount");
  if (!scrollWrap) return;
  if (!force && !state.chatAutoScrollPinned) return;
  scrollWrap.scrollTop = scrollWrap.scrollHeight;
}

async function openChatStreamResponse(body, signal = undefined, _retried = false) {
  if (!state.securitySession || !state.securitySession.csrf_token) {
    await ensureSecuritySession();
  }
  const headers = { "Content-Type": "application/json", Accept: "text/event-stream" };
  if (state.securitySession?.csrf_token) {
    headers["X-REYAI-CSRF"] = state.securitySession.csrf_token;
  }
  const resp = await fetch("/api/v1/chat/stream", {
    method: "POST",
    credentials: "same-origin",
    headers,
    signal,
    body: JSON.stringify(body),
  });
  const nextCsrf = resp.headers.get("X-REYAI-CSRF");
  if (nextCsrf) {
    if (!state.securitySession) state.securitySession = { authenticated: true };
    state.securitySession.csrf_token = nextCsrf;
    if (sessionChannel) sessionChannel.postMessage({ type: "csrf", csrf_token: nextCsrf });
  }
  if (resp.status === 401 && !_retried) {
    const refreshed = await ensureSecuritySession();
    if (refreshed) return openChatStreamResponse(body, signal, true);
  }
  return resp;
}

async function sendChatMessage(text, { regenerate = false } = {}) {
  if (state.chatBusy) return;
  closeSlashPopover();
  closeModePopover();
  hideSelectionAskButton();
  const attachedImages = regenerate ? [] : state.pendingImages.slice();
  const pendingDocs = regenerate ? [] : state.pendingDocuments.filter((d) => d.status !== "error");
  const activeQuote = regenerate ? "" : String(state.quotedSelection || "").trim();
  const cleanRaw = String(text || "").trim();
  const combinedRaw = activeQuote ? buildQuotedPrompt(activeQuote, cleanRaw) : cleanRaw;
  const clean =
    combinedRaw ||
    (attachedImages.length && pendingDocs.length
      ? "Ekli belgeleri ve görselleri analiz et."
      : pendingDocs.length
        ? "Bu belgeyi analiz et ve önemli noktalarını özetle."
        : attachedImages.length
          ? "Bu görseli analiz et."
          : "");
  if (!clean) return;
  if (!regenerate && activeQuote) {
    clearQuotedSelection();
  }

  state.chatBusy = true;
  updateDockSendButton();

  // 1. Upload any pending documents to /api/v1/knowledge/upload with live badge status (İndeksleniyor... -> Hazır)
  const uploadedDocs = [];
  if (pendingDocs.length) {
    let anyUploadError = false;
    for (const docItem of pendingDocs) {
      if (docItem.status === "ready" && docItem.doc_id) {
        uploadedDocs.push({
          doc_id: docItem.doc_id,
          filename: docItem.name,
          file_ext: docItem.ext,
          chunk_count: docItem.chunk_count || 0,
        });
        continue;
      }
      docItem.status = "indexing";
      docItem.error = "";
      renderDockAttachmentStrip();
      try {
        const buf = await docItem.file.arrayBuffer();
        const res = await apiFetch("/api/v1/knowledge/upload", {
          method: "POST",
          body: {
            filename: docItem.name,
            content_base64: arrayBufferToBase64(buf),
            scope: "personal",
          },
        });
        docItem.status = "ready";
        docItem.doc_id = res.doc_id;
        docItem.chunk_count = Number(res.chunk_count || 0);
        uploadedDocs.push({
          doc_id: res.doc_id,
          filename: res.filename || docItem.name,
          file_ext: res.file_ext || docItem.ext,
          chunk_count: docItem.chunk_count,
        });
        renderDockAttachmentStrip();
      } catch (err) {
        anyUploadError = true;
        docItem.status = "error";
        docItem.error = err.message || "İndekslenemedi";
        renderDockAttachmentStrip();
        showToast(`${docItem.name}: ${docItem.error}`);
      }
    }

    if (uploadedDocs.length) {
      const lastUploaded = uploadedDocs[uploadedDocs.length - 1];
      state.activeDoc = { doc_id: lastUploaded.doc_id, filename: lastUploaded.filename };
      state.activeDocs = uploadedDocs.slice();
      if (state.activeMode === "general") {
        state.activeMode = "document_expert";
      }
      apiFetch("/api/v1/knowledge/documents")
        .then((docsRes) => {
          if (Array.isArray(docsRes?.documents)) {
            state.kbDocuments = docsRes.documents;
            renderModeSwitcher();
          }
        })
        .catch(() => {});
      renderModeSwitcher();
      // Keep only failed items on the strip so the user can see errors; clear indexed docs
      const uploadedIds = new Set(uploadedDocs.map((d) => d.doc_id));
      state.pendingDocuments = state.pendingDocuments.filter((d) => !d.doc_id || !uploadedIds.has(d.doc_id));
    } else if (anyUploadError && !cleanRaw && !attachedImages.length) {
      state.chatBusy = false;
      updateDockSendButton();
      return;
    }
  }

  if (!regenerate && (attachedImages.length || uploadedDocs.length)) {
    state.pendingImages = [];
    renderDockAttachmentStrip();
  }

  if (!regenerate && clean.length > LARGE_TEXT_WARN_CHARS) {
    showToast("Uzun metin algılandı — hızlı analiz için otomatik olarak parçalara ayrılıyor...");
  }

  const baseForHistory = regenerate ? state.chatLog.slice(0, -1) : state.chatLog;
  const history = baseForHistory
    .slice(-12)
    .map((item) => ({
      sender: item.role === "user" ? "user" : "assistant",
      content: String(item.rawReply ?? item.text ?? "").trim().slice(0, 2000),
    }))
    .filter((m) => m.content.length > 0);

  const userDisplay =
    clean.length > LARGE_TEXT_WARN_CHARS
      ? `${clean.slice(0, 280)}...\n\n[Uzun metin (${clean.length} karakter) — otomatik belge parçalamasına yönlendirildi]`
      : clean;

  const modeInfo = getActiveModeInfo();
  let userMsgRef = null;
  if (!regenerate) {
    userMsgRef = {
      messageId: null,
      role: "user",
      text: userDisplay,
      rawReply: clean.slice(0, 2000),
      images: attachedImages,
      attachedDocs: uploadedDocs,
    };
    state.chatLog.push(userMsgRef);
  } else {
    for (let k = state.chatLog.length - 1; k >= 0; k -= 1) {
      if (state.chatLog[k]?.role === "user") {
        userMsgRef = state.chatLog[k];
        break;
      }
    }
  }
  const aiMsg = {
    messageId: null,
    role: "assistant",
    text: "",
    rawReply: "",
    thinking: "",
    reasoningEffort: state.reasoningEffort,
    status: "Düşünüyor...",
    meta: "",
    ttftMs: null,
    tokensPerSec: null,
    contextUsedTokens: null,
    contextMaxTokens: null,
    activeMode: modeInfo.id,
    activeModeKind: modeInfo.kind,
    activeModeLabel: modeInfo.shortLabel,
    citations: [],
    appliedSkills: [],
    pendingApprovals: [],
    sufficientEvidence: true,
    streaming: true,
  };
  state.chatLog.push(aiMsg);
  state.chatAutoScrollPinned = true;
  state.chatAbortController = new AbortController();
  updateDockSendButton();
  state.screen = "chat";
  renderSidebar();
  renderActiveScreen();
  scrollChatToBottom({ force: true });

  const updateLiveDom = () => {
    const statusEl = document.getElementById("live-ai-status");
    const thinkingWrap = document.getElementById("live-ai-thinking");
    const textEl = document.getElementById("live-ai-text");
    const approvalsWrap = document.getElementById("live-ai-approvals");
    const badgesWrap = document.getElementById("live-ai-badges");
    const speedEl = document.getElementById("live-ai-speed");
    const metaEl = document.getElementById("live-ai-meta");
    if (statusEl) {
      statusEl.textContent = aiMsg.status || "";
      statusEl.hidden = !aiMsg.status;
    }
    if (thinkingWrap) {
      const cleanThink = String(aiMsg.thinking || "").trim();
      if (cleanThink) {
        let detailsEl = thinkingWrap.querySelector("details.thinking-box");
        if (!detailsEl) {
          detailsEl = buildThinkingBox(cleanThink, { streaming: aiMsg.streaming });
          if (detailsEl) thinkingWrap.replaceChildren(detailsEl);
        } else {
          const sumEl = detailsEl.querySelector("summary.thinking-summary");
          const bodyEl = detailsEl.querySelector(".thinking-body");
          if (sumEl) {
            sumEl.textContent = aiMsg.streaming ? "Düşünme Süreci (oluşturuluyor...)" : "Düşünme Süreci";
          }
          if (bodyEl) bodyEl.textContent = cleanThink;
        }
        thinkingWrap.hidden = false;
      } else {
        thinkingWrap.replaceChildren();
        thinkingWrap.hidden = true;
      }
    }
    if (textEl) {
      renderMarkdownInto(textEl, aiMsg.text || "", { onCopyCode: copyTextToClipboard });
    }
    if (approvalsWrap) {
      const builtCards = buildPcApprovalCards(aiMsg);
      if (builtCards) {
        approvalsWrap.replaceChildren(builtCards);
        approvalsWrap.hidden = false;
      } else {
        approvalsWrap.replaceChildren();
        approvalsWrap.hidden = true;
      }
    }
    if (badgesWrap) {
      const built = buildMessageBadges(aiMsg);
      if (built) {
        badgesWrap.replaceChildren(built);
        badgesWrap.hidden = false;
      } else {
        badgesWrap.replaceChildren();
        badgesWrap.hidden = true;
      }
    }
    if (speedEl) {
      const spdTxt = formatSpeedBadgeText(aiMsg);
      speedEl.textContent = spdTxt;
      speedEl.hidden = !spdTxt;
    }
    if (metaEl) {
      metaEl.textContent = aiMsg.meta || "";
      metaEl.hidden = !aiMsg.meta;
    }
    scrollChatToBottom({ force: false });
  };

  let liveRafId = null;
  const flushLiveDomNow = () => {
    if (liveRafId !== null) {
      cancelAnimationFrame(liveRafId);
      liveRafId = null;
    }
    updateLiveDom();
  };
  const scheduleLiveDomFlush = () => {
    if (liveRafId !== null) return;
    liveRafId = requestAnimationFrame(() => {
      liveRafId = null;
      updateLiveDom();
    });
  };

  try {
    const reqBody = {
      message: clean,
      history,
      fast_mode: state.reasoningEffort === "none",
      reasoning_effort: state.reasoningEffort,
      temperature: Number(state.generationSettings?.temperature ?? 0.2),
      active_mode: modeInfo.id,
      regenerate: Boolean(regenerate),
    };
    if (attachedImages.length) {
      reqBody.images = attachedImages;
    }
    if (uploadedDocs.length) {
      reqBody.attached_doc_ids = uploadedDocs.map((d) => d.doc_id);
    }
    if (state.currentSessionId) {
      reqBody.session_id = state.currentSessionId;
    }
    if (modeInfo.supportsDocFocus && state.activeDoc?.doc_id) {
      reqBody.doc_id = state.activeDoc.doc_id;
    }

    const resp = await openChatStreamResponse(reqBody, state.chatAbortController.signal);
    if (!resp.ok) {
      const errData = await resp.json().catch(() => ({}));
      throw new Error(errData.error || "İstek tamamlanamadı.");
    }
    if (!resp.body || typeof resp.body.getReader !== "function") {
      throw new Error("Tarayıcı canlı akışı desteklemiyor.");
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let sseBuf = "";

    const handleFrame = (frame) => {
      const lines = frame.split(/\r?\n/);
      for (const rawLine of lines) {
        const line = rawLine.trim();
        if (!line.startsWith("data:")) continue;
        const jsonStr = line.slice(5).trim();
        if (!jsonStr) continue;
        let ev = null;
        try {
          ev = JSON.parse(jsonStr);
        } catch {
          continue;
        }
        if (ev.type === "status") {
          if (!aiMsg.text) {
            aiMsg.status = ev.text || "Düşünüyor...";
            flushLiveDomNow();
          }
        } else if (ev.type === "thinking") {
          const tPiece = String(ev.text || "");
          if (tPiece) {
            aiMsg.thinking += tPiece;
            if (!aiMsg.text) {
              aiMsg.status = "Düşünüyor...";
            }
            scheduleLiveDomFlush();
          }
        } else if (ev.type === "tool_call" && ev.tool) {
          if (!Array.isArray(aiMsg.toolCalls)) aiMsg.toolCalls = [];
          aiMsg.toolCalls.push(ev.tool);
          if (!aiMsg.text) {
            aiMsg.status = `Araç çalıştı: ${ev.tool.label || ev.tool.name}...`;
          }
          flushLiveDomNow();
        } else if (ev.type === "approval_required" && ev.approval) {
          if (!Array.isArray(aiMsg.pendingApprovals)) aiMsg.pendingApprovals = [];
          if (!aiMsg.pendingApprovals.some((c) => c.approval_id === ev.approval.approval_id)) {
            aiMsg.pendingApprovals.push(ev.approval);
          }
          aiMsg.status = `Onay bekleniyor: ${ev.approval.tool_label || ev.approval.tool_name}`;
          flushLiveDomNow();
        } else if (ev.type === "delta") {
          const piece = String(ev.text || "");
          if (piece) {
            aiMsg.status = "";
            aiMsg.text += piece;
            aiMsg.rawReply += piece;
            scheduleLiveDomFlush();
          }
        } else if (ev.type === "done") {
          aiMsg.status = "";
          state.chatOfflineInfo = null;
          if (ev.session_id) {
            state.currentSessionId = String(ev.session_id);
          }
          if (ev.user_message_id && userMsgRef) {
            userMsgRef.messageId = String(ev.user_message_id);
          }
          if (ev.assistant_message_id) {
            aiMsg.messageId = String(ev.assistant_message_id);
          }
          if (typeof ev.ttft_ms === "number" && Number.isFinite(ev.ttft_ms)) {
            aiMsg.ttftMs = ev.ttft_ms;
          }
          if (typeof ev.tokens_per_sec === "number" && Number.isFinite(ev.tokens_per_sec)) {
            aiMsg.tokensPerSec = ev.tokens_per_sec;
          }
          if (typeof ev.context_used_tokens === "number" && Number.isFinite(ev.context_used_tokens)) {
            aiMsg.contextUsedTokens = ev.context_used_tokens;
            const ctxMax =
              typeof ev.context_max_tokens === "number" && ev.context_max_tokens > 0
                ? ev.context_max_tokens
                : state.contextUsage?.max || 8192;
            aiMsg.contextMaxTokens = ctxMax;
            setContextUsage(ev.context_used_tokens, ctxMax);
          }
          aiMsg.citations = Array.isArray(ev.citations) ? ev.citations : [];
          aiMsg.appliedSkills = Array.isArray(ev.applied_skills) ? ev.applied_skills : [];
          if (Array.isArray(ev.tool_calls)) {
            aiMsg.toolCalls = ev.tool_calls;
          }
          if (Array.isArray(ev.pending_approvals) && ev.pending_approvals.length) {
            if (!Array.isArray(aiMsg.pendingApprovals)) aiMsg.pendingApprovals = [];
            for (const card of ev.pending_approvals) {
              if (!aiMsg.pendingApprovals.some((c) => c.approval_id === card.approval_id)) {
                aiMsg.pendingApprovals.push(card);
              }
            }
          }
          aiMsg.sufficientEvidence = ev.sufficient_evidence !== false;
          if (ev.active_mode) {
            aiMsg.activeMode = String(ev.active_mode);
            aiMsg.activeModeKind =
              aiMsg.activeMode in BUILTIN_MODE_MAP
                ? aiMsg.activeMode
                : aiMsg.activeMode.startsWith("skill:")
                  ? "skill"
                  : "general";
          }
          if (ev.active_mode_label) {
            aiMsg.activeModeLabel = String(ev.active_mode_label);
          }
          if (modeInfo.supportsDocFocus && ev.auto_indexed_doc?.doc_id) {
            state.activeDoc = {
              doc_id: ev.auto_indexed_doc.doc_id,
              filename: ev.auto_indexed_doc.filename,
            };
          }
          const locLabel = ev.is_cloud ? "Bulut" : "Yerel";
          const evEffort = String(ev.reasoning_effort || state.reasoningEffort || "none");
          const effortInfo = REASONING_LEVEL_MAP[evEffort];
          const modeLabel =
            evEffort === "none"
              ? "Hızlı"
              : `Düşünme: ${ev.reasoning_label || effortInfo?.shortLabel || evEffort}`;
          if (typeof ev.thinking === "string" && ev.thinking.trim()) {
            aiMsg.thinking = ev.thinking.trim();
          }
          const elapsedTxt = typeof ev.elapsed_s === "number" ? ` · ${ev.elapsed_s} sn` : "";
          aiMsg.meta = `${ev.model || "Yerel Model"} · ${locLabel} · ${modeLabel}${elapsedTxt}`;
          if (!aiMsg.text.trim()) {
            aiMsg.text = "Yanıt alınamadı.";
          }
          flushLiveDomNow();
        } else if (ev.type === "error") {
          aiMsg.status = "";
          const errMsg = ev.error || "Yanıt akışı kesildi.";
          state.chatOfflineInfo = { error: errMsg };
          if (!aiMsg.text.trim()) {
            aiMsg.text = `Bağlantı Sorunu: ${errMsg}`;
            aiMsg.rawReply = "";
          } else {
            aiMsg.meta = `Uyarı: ${errMsg}`;
          }
          flushLiveDomNow();
        }
      }
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      sseBuf += decoder.decode(value, { stream: true });
      const parts = sseBuf.split(/\r?\n\r?\n/);
      sseBuf = parts.pop() || "";
      for (const part of parts) {
        if (part.trim()) handleFrame(part);
      }
    }
    sseBuf += decoder.decode();
    if (sseBuf.trim()) handleFrame(sseBuf);
    if (!aiMsg.text.trim()) {
      aiMsg.status = "";
      aiMsg.text = "Yanıt alınamadı.";
    }
  } catch (err) {
    aiMsg.status = "";
    if (err && err.name === "AbortError") {
      if (!aiMsg.text.trim()) {
        aiMsg.text = "Yanıt akışı kullanıcı tarafından durduruldu.";
        aiMsg.rawReply = "";
      }
      aiMsg.meta = "Kullanıcı tarafından durduruldu";
      showToast("Yanıt akışı durduruldu");
    } else {
      aiMsg.text = `İstek tamamlanamadı: ${err.message}`;
      aiMsg.rawReply = "";
    }
  } finally {
    if (liveRafId !== null) {
      cancelAnimationFrame(liveRafId);
      liveRafId = null;
    }
    aiMsg.streaming = false;
    state.chatBusy = false;
    state.chatAbortController = null;
    updateDockSendButton();
    renderActiveScreen();
    refreshChatSessions();
  }
}

// =========================================================================
// Screen 2: Belgelerim (RAG) — Drag & Drop + "Bu belgeyle sohbet et"
// =========================================================================
async function uploadDocumentFiles(fileList, scope, statusEl) {
  const files = Array.from(fileList || []);
  if (!files.length) {
    showToast("Lütfen önce bir belge seçin.");
    return;
  }
  let okCount = 0;
  for (const f of files) {
    if (statusEl) statusEl.textContent = `Hazırlanıyor: ${f.name}...`;
    try {
      const buf = await f.arrayBuffer();
      const res = await apiFetch("/api/v1/knowledge/documents/upload", {
        method: "POST",
        body: {
          filename: f.name,
          content_base64: arrayBufferToBase64(buf),
          scope,
        },
      });
      okCount += 1;
      showToast(`${res.filename} eklendi (${res.chunk_count} bölüm hazır)`);
    } catch (err) {
      showToast(`${f.name}: ${err.message}`);
    }
  }
  if (statusEl) statusEl.textContent = "";
  if (okCount > 0) {
    await navigate("documents");
  }
}

function renderDocuments(root) {
  const fileIn = el("input", {
    className: "dropzone-input",
    type: "file",
    multiple: true,
    accept: ".pdf,.docx,.xlsx,.txt,.md,.csv,.json,.py,.js,.ts,.yaml,.yml,.sql,.html,.css,.log",
  });
  const scopeSel = el(
    "select",
    { className: "select" },
    el("option", { value: "personal", textContent: "Kişisel" }),
    el("option", { value: "professional", textContent: "Mesleki" }),
    el("option", { value: "corporate", textContent: "Kurumsal" })
  );
  const uploadStatus = el("div", { className: "muted mt-2", textContent: "" });

  const dropzone = el(
    "div",
    {
      className: "dropzone",
      role: "button",
      tabindex: "0",
      "aria-label": "Belge sürükle bırak veya seç",
      onClick: () => fileIn.click(),
      onKeydown: (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          fileIn.click();
        }
      },
      onDragenter: (ev) => {
        ev.preventDefault();
        dropzone.classList.add("drag-over");
      },
      onDragover: (ev) => {
        ev.preventDefault();
        dropzone.classList.add("drag-over");
      },
      onDragleave: () => {
        dropzone.classList.remove("drag-over");
      },
      onDrop: async (ev) => {
        ev.preventDefault();
        dropzone.classList.remove("drag-over");
        const dropped = ev.dataTransfer?.files;
        if (dropped && dropped.length) {
          await uploadDocumentFiles(dropped, scopeSel.value, uploadStatus);
        }
      },
    },
    el("div", { className: "dropzone-title", textContent: "Belgelerinizi buraya sürükleyip bırakın veya tıklayıp seçin" }),
    el("div", { className: "muted", textContent: "Desteklenen türler: PDF, DOCX, XLSX, TXT, Markdown, CSV ve Kod/Yapılandırma (PY, JS, TS, JSON, YAML, SQL, HTML, CSS, LOG)" }),
    fileIn
  );

  fileIn.addEventListener("change", async () => {
    if (fileIn.files && fileIn.files.length) {
      await uploadDocumentFiles(fileIn.files, scopeSel.value, uploadStatus);
      fileIn.value = "";
    }
  });

  const askIn = el("input", {
    className: "input",
    type: "text",
    placeholder: "Örn: Sözleşmedeki teslim tarihi veya KDV oranı nedir?",
  });

  root.append(
    el(
      "div",
      { className: "greet-row" },
      el(
        "div",
        {},
        el("h1", { className: "greet-title", textContent: "Belgelerim (RAG)" }),
        el("p", {
          className: "greet-sub",
          textContent: "Belgeleriniz yalnızca bilgisayarınızda saklanır, hızla bölümlere ayrılır ve sohbet sırasında kaynak göstererek kullanılır.",
        })
      )
    ),
    el(
      "section",
      { className: "card" },
      el(
        "div",
        { className: "card-head" },
        el("h2", { className: "card-title", textContent: "Belge Ekle (Sürükle-Bırak)" }),
        el("div", { className: "btn-group" }, el("label", { className: "field-label", textContent: "Kategori:" }), scopeSel)
      ),
      dropzone,
      uploadStatus
    ),
    el(
      "section",
      { className: "card" },
      el("div", { className: "card-head" }, el("h2", { className: "card-title", textContent: "Tüm Belgelerimde Hızlı Soru Sor" })),
      el("div", { className: "field" }, askIn),
      el("button", {
        type: "button",
        className: "btn btn-primary btn-sm mt-3",
        onClick: async (ev) => {
          if (!askIn.value.trim()) return;
          const btn = ev.currentTarget;
          btn.disabled = true;
          btn.textContent = "Belgeler taranıyor...";
          try {
            state.kbAnswerResult = await apiFetch("/api/v1/knowledge/ask", {
              method: "POST",
              body: { query: askIn.value.trim(), top_k: 5, fast_mode: true },
            });
            renderActiveScreen();
          } catch (err) {
            showToast(err.message);
          } finally {
            btn.disabled = false;
            btn.textContent = "Belgelerden Yanıtla";
          }
        },
        textContent: "Belgelerden Yanıtla",
      })
    )
  );

  if (state.kbAnswerResult) {
    const ans = state.kbAnswerResult;
    root.appendChild(
      el(
        "section",
        { className: "card" },
        el(
          "div",
          { className: "card-head" },
          el("h2", { className: "card-title", textContent: "Kaynaklı Yanıt" }),
          el("span", {
            className: `chip ${ans.sufficient_evidence ? "chip-botanical" : "chip-warn"}`,
            textContent: ans.sufficient_evidence ? "Belgeye Dayalı" : "Belgede Kanıt Yok",
          })
        ),
        el("pre", { className: "pre-code", textContent: ans.answer || "" }),
        ...(ans.citations || []).map((c) =>
          el(
            "div",
            { className: "row-item" },
            el("span", { textContent: `[${c.citation_id}] ${c.filename} · Sayfa ${c.page_number}` }),
            el("span", { className: "muted", textContent: c.excerpt })
          )
        )
      )
    );
  }

  const docsCard = el(
    "section",
    { className: "card" },
    el("div", { className: "card-head" }, el("h2", { className: "card-title", textContent: `Yüklü Belgeler (${state.kbDocuments.length})` }))
  );
  const docsList = el("div", { className: "list-compact" });
  if (!state.kbDocuments.length) {
    docsList.appendChild(el("p", { className: "muted", textContent: "Henüz yüklenmiş belgeniz yok. Yukarıdaki alana bir belge bırakarak başlayın." }));
  } else {
    const scopeLabels = { personal: "Kişisel", professional: "Mesleki", corporate: "Kurumsal" };
    for (const d of state.kbDocuments) {
      docsList.appendChild(
        el(
          "div",
          { className: "row-item" },
          el(
            "div",
            {},
            el("strong", { textContent: `${d.filename} (${scopeLabels[d.scope] || d.scope})` }),
            el("div", { className: "muted", textContent: `${d.page_count} sayfa · ${d.chunk_count} bölüm hazır` })
          ),
          el(
            "div",
            { className: "btn-group" },
            el("button", {
              type: "button",
              className: "btn btn-sm btn-inspect-doc",
              onClick: () => openDocumentChunksModal(d),
              textContent: "İncele (Parçalar / OCR)",
            }),
            el("button", {
              type: "button",
              className: "btn btn-primary btn-sm",
              onClick: async () => {
                state.activeDoc = { doc_id: d.doc_id, filename: d.filename };
                state.activeDocs = [];
                state.activeMode = "document_expert";
                showToast(`'${d.filename}' için Belge Uzmanı modu açıldı`);
                await navigate("chat");
                document.getElementById("dock-input")?.focus();
              },
              textContent: "Bu belgeyle sohbet et",
            }),
            el("button", {
              type: "button",
              className: "btn btn-danger btn-sm",
              onClick: () =>
                openConfirmModal(
                  "Belgeyi Sil",
                  `'${d.filename}' belgesi kalıcı olarak silinecek. Onaylıyor musunuz?`,
                  async () => {
                    await requestChallengeAndMutate(
                      "knowledge_doc_delete",
                      d.doc_id,
                      `/api/v1/knowledge/documents/${encodeURIComponent(d.doc_id)}`,
                      {},
                      "DELETE"
                    );
                    if (state.activeDoc?.doc_id === d.doc_id) state.activeDoc = null;
                    state.activeDocs = (state.activeDocs || []).filter((x) => x.doc_id !== d.doc_id);
                    showToast("Belge silindi");
                    await navigate("documents");
                  }
                ),
              textContent: "Sil",
            })
          )
        )
      );
    }
  }
  docsCard.appendChild(docsList);
  root.appendChild(docsCard);

  // Automatic Watch Folders Panel (0 MB VRAM CPU/ONNX RAG)
  const watchPathIn = el("input", {
    id: "watch-folder-path-input",
    className: "input",
    type: "text",
    placeholder: "Örn: C:\\Users\\Kullanici\\Belgeler\\Notlar (.pdf, .txt, .md, .py)",
    "aria-label": "İzlenecek klasör yolu",
  });
  const watchList = el("div", { className: "list-compact", id: "watch-folders-list" });
  const folders = Array.isArray(state.watchFolders) ? state.watchFolders : [];
  if (!folders.length) {
    watchList.appendChild(
      el("p", {
        className: "muted",
        textContent: "Henüz izlenen klasör eklenmedi. Eklediğiniz klasördeki .pdf, .txt, .md ve .py dosyaları 0 MB VRAM ile arka planda otomatik indekslenir.",
      })
    );
  } else {
    for (const wf of folders) {
      const lastIdx = wf.last_indexed_at ? `Son indeksleme: ${String(wf.last_indexed_at).slice(0, 19).replace("T", " ")}` : "Henüz taranmadı";
      watchList.appendChild(
        el(
          "div",
          { className: "row-item watch-folder-item", "data-folder-id": wf.folder_id },
          el(
            "div",
            {},
            el(
              "div",
              { className: "btn-group" },
              createIcon("folder", 14),
              el("strong", { textContent: wf.path }),
              el("span", {
                className: `chip ${wf.enabled ? "chip-botanical" : "chip-warn"}`,
                textContent: wf.enabled ? "Aktif" : "Duraklatıldı",
              })
            ),
            el("div", {
              className: "muted mt-1",
              textContent: `${wf.indexed_count || 0} dosya indeksli · ${lastIdx}${wf.last_error ? ` · Uyarı: ${wf.last_error}` : ""}`,
            })
          ),
          el(
            "div",
            { className: "btn-group" },
            el("button", {
              type: "button",
              className: "btn btn-sm",
              onClick: async () => {
                try {
                  await apiFetch(`/api/v1/rag/watch-folders/${encodeURIComponent(wf.folder_id)}`, {
                    method: "PATCH",
                    body: { enabled: !wf.enabled, rescan: !wf.enabled },
                  });
                  showToast(!wf.enabled ? "Klasör izleme devam ediyor" : "Klasör izleme duraklatıldı");
                  await navigate("documents");
                } catch (err) {
                  showToast(err.message);
                }
              },
              textContent: wf.enabled ? "Duraklat" : "Devam Et",
            }),
            el("button", {
              type: "button",
              className: "btn btn-danger btn-sm",
              onClick: async () => {
                try {
                  await apiFetch(`/api/v1/rag/watch-folders/${encodeURIComponent(wf.folder_id)}`, {
                    method: "DELETE",
                    body: {},
                  });
                  showToast("İzlenen klasör kaldırıldı");
                  await navigate("documents");
                } catch (err) {
                  showToast(err.message);
                }
              },
              textContent: "Kaldır",
            })
          )
        )
      );
    }
  }

  root.appendChild(
    el(
      "section",
      { className: "card", id: "watch-folders-card" },
      el(
        "div",
        { className: "card-head" },
        el("h2", { className: "card-title", textContent: `İzlenen Klasörler (${folders.length})` }),
        el("span", { className: "chip chip-botanical", textContent: "0 MB VRAM · Otomatik RAG" })
      ),
      el("p", {
        className: "muted",
        textContent: "Seçilen klasörlere eklenen veya güncellenen .pdf, .txt, .md ve .py dosyaları CPU/ONNX ile sessizce indekslenir; silinen dosyalar indeksten temizlenir.",
      }),
      el(
        "div",
        { className: "inline-add-row" },
        watchPathIn,
        el("button", {
          id: "btn-add-watch-folder",
          type: "button",
          className: "btn btn-primary btn-sm",
          onClick: async (ev) => {
            const p = watchPathIn.value.trim();
            if (!p) {
              showToast("Lütfen izlenecek klasör yolunu girin.");
              return;
            }
            const btn = ev.currentTarget;
            btn.disabled = true;
            btn.textContent = "Ekleniyor...";
            try {
              const res = await apiFetch("/api/v1/rag/watch-folders", {
                method: "POST",
                body: { path: p, scope: "personal" },
              });
              watchPathIn.value = "";
              const idxCnt = res?.scan?.indexed ?? res?.folder?.indexed_count ?? 0;
              showToast(`Klasör izlemeye alındı (${idxCnt} dosya indekslendi)`);
              await navigate("documents");
            } catch (err) {
              showToast(err.message);
              btn.disabled = false;
              btn.textContent = "Klasör Ekle";
            }
          },
          textContent: "Klasör Ekle",
        })
      ),
      watchList
    )
  );
}

// =========================================================================
// Screen 3: Becerilerim (3 Ready Turkish Templates + Rule Builder + Profile)
// =========================================================================
function openEditSkillModal(sk) {
  const descIn = el("input", { className: "input", type: "text", value: sk.description || "" });
  const fmtIn = el("input", { className: "input", type: "text", value: sk.output_format || "" });
  const stepsIn = el("textarea", {
    className: "textarea",
    value: (sk.workflow_steps || []).join("\n"),
    placeholder: "Her satıra bir adım yazın",
  });
  const form = el(
    "div",
    { className: "stack" },
    el("div", { className: "field" }, el("label", { className: "field-label", textContent: "Açıklama" }), descIn),
    el("div", { className: "field" }, el("label", { className: "field-label", textContent: "Yanıt Biçimi" }), fmtIn),
    el("div", { className: "field" }, el("label", { className: "field-label", textContent: "Çalışma Adımları (Satır satır)" }), stepsIn),
    el(
      "div",
      { className: "btn-group mt-3" },
      el("button", { type: "button", className: "btn btn-sm", onClick: closeModal, textContent: "Vazgeç" }),
      el("button", {
        type: "button",
        className: "btn btn-primary btn-sm",
        onClick: async () => {
          const payload = {
            description: descIn.value.trim(),
            output_format: fmtIn.value.trim(),
            workflow_steps: stepsIn.value.split("\n").map((s) => s.trim()).filter(Boolean),
          };
          try {
            if (sk.status === "active") {
              await requestChallengeAndMutate(
                "skill_builder_update",
                sk.skill_id,
                `/api/v1/skill-builder/skills/${encodeURIComponent(sk.skill_id)}`,
                payload,
                "PUT"
              );
            } else {
              await apiFetch(`/api/v1/skill-builder/skills/${encodeURIComponent(sk.skill_id)}`, {
                method: "PUT",
                body: payload,
              });
            }
            closeModal();
            showToast("Beceri güncellendi");
            await navigate("skills");
          } catch (err) {
            showToast(err.message);
          }
        },
        textContent: "Kaydet",
      })
    )
  );
  openModal(`Beceriyi Düzenle: ${sk.name}`, form);
}

async function addTemplateSkill(tpl, btn) {
  btn.disabled = true;
  const origText = btn.textContent;
  btn.textContent = "Ekleniyor...";
  try {
    const drafted = await apiFetch("/api/v1/skill-builder/draft", {
      method: "POST",
      body: {
        instruction: tpl.instruction,
        classification: tpl.classification,
        name_hint: tpl.name,
        output_format: tpl.outputFormat,
      },
    });
    const skId = drafted?.skill?.skill_id;
    if (skId) {
      await requestChallengeAndMutate(
        "skill_builder_approve",
        skId,
        `/api/v1/skill-builder/skills/${encodeURIComponent(skId)}/approve`,
        {}
      );
    }
    showToast(`'${tpl.name}' eklendi ve etkinleştirildi`);
    await navigate("skills");
  } catch (err) {
    showToast(err.message);
    btn.disabled = false;
    btn.textContent = origText;
  }
}

function renderSkills(root) {
  const existingNames = new Set(state.userSkills.map((s) => String(s.name || "").trim().toLowerCase()));

  const tplGrid = el("div", { className: "template-grid" });
  for (const tpl of TURKISH_SKILL_TEMPLATES) {
    const alreadyAdded = existingNames.has(tpl.name.toLowerCase());
    const addBtn = el("button", {
      type: "button",
      className: `btn btn-sm ${alreadyAdded ? "" : "btn-primary"}`,
      disabled: alreadyAdded,
      onClick: (ev) => addTemplateSkill(tpl, ev.currentTarget),
      textContent: alreadyAdded ? "Zaten Ekli" : "Tek Tıkla Ekle",
    });
    tplGrid.appendChild(
      el(
        "div",
        { className: "template-card" },
        el(
          "div",
          {},
          el("div", { className: "template-card-title", textContent: tpl.name }),
          el("p", { className: "muted mt-2", textContent: tpl.shortDesc })
        ),
        el("div", { className: "btn-group" }, addBtn)
      )
    );
  }

  const instIn = el("textarea", {
    className: "textarea",
    placeholder: "Örn: Aylık gelir-gider dosyalarını incelerken KDV tutarlarını ayır ve özet tablo halinde raporla.",
  });
  const clsSel = el(
    "select",
    { className: "select" },
    el("option", { value: "professional", textContent: "Mesleki" }),
    el("option", { value: "personal", textContent: "Kişisel" }),
    el("option", { value: "corporate", textContent: "Kurumsal" }),
    el("option", { value: "general", textContent: "Genel" })
  );
  const nameHintIn = el("input", { className: "input", type: "text", placeholder: "Beceri adı (isteğe bağlı)" });

  root.append(
    el(
      "div",
      { className: "greet-row" },
      el(
        "div",
        {},
        el("h1", { className: "greet-title", textContent: "Becerilerim" }),
        el("p", {
          className: "greet-sub",
          textContent: "Günlük Türkçe ile öğrettiğiniz kurallar, sohbet ve belge analizlerinde otomatik olarak uygulanır.",
        })
      )
    ),
    el(
      "section",
      { className: "card" },
      el("div", { className: "card-head" }, el("h2", { className: "card-title", textContent: "Hazır Türkçe Şablonlar" })),
      el("p", { className: "muted", textContent: "Tek tıkla ekleyip hemen Sohbet ekranında kullanmaya başlayabilirsiniz." }),
      tplGrid
    ),
    el(
      "section",
      { className: "card" },
      el("div", { className: "card-head" }, el("h2", { className: "card-title", textContent: "Kendi Kuralını (Becerini) Öğret" })),
      el("div", { className: "field" }, el("label", { className: "field-label", textContent: "REYAI'nin nasıl çalışmasını istiyorsunuz?" }), instIn),
      el(
        "div",
        { className: "form-row" },
        el("div", { className: "field" }, el("label", { className: "field-label", textContent: "Alan" }), clsSel),
        el("div", { className: "field" }, el("label", { className: "field-label", textContent: "Beceri Adı (İsteğe bağlı)" }), nameHintIn)
      ),
      el("button", {
        type: "button",
        className: "btn btn-primary btn-sm mt-3",
        onClick: async () => {
          if (!instIn.value.trim()) {
            showToast("Lütfen bir kural veya talimat yazın.");
            return;
          }
          try {
            await apiFetch("/api/v1/skill-builder/draft", {
              method: "POST",
              body: {
                instruction: instIn.value.trim(),
                classification: clsSel.value,
                name_hint: nameHintIn.value.trim() || null,
              },
            });
            instIn.value = "";
            nameHintIn.value = "";
            showToast("Taslak oluşturuldu; aşağıdan Onayla diyerek etkinleştirebilirsiniz.");
            await navigate("skills");
          } catch (err) {
            showToast(err.message);
          }
        },
        textContent: "Taslak Oluştur",
      })
    )
  );

  const skCard = el(
    "section",
    { className: "card" },
    el("div", { className: "card-head" }, el("h2", { className: "card-title", textContent: `Öğretilen Beceriler (${state.userSkills.length})` }))
  );
  const skList = el("div", { className: "list-compact" });
  const clsLabels = { professional: "Mesleki", personal: "Kişisel", corporate: "Kurumsal", general: "Genel" };
  const statusLabels = { draft: "Onay Bekliyor", active: "Etkin", inactive: "Duraklatıldı", disabled: "Kapalı" };

  if (!state.userSkills.length) {
    skList.appendChild(el("p", { className: "muted", textContent: "Henüz bir beceri eklemediniz. Yukarıdaki hazır şablonlardan birini deneyebilirsiniz." }));
  } else {
    for (const sk of state.userSkills) {
      const btns = el("div", { className: "btn-group" });
      if (sk.status === "draft") {
        btns.appendChild(
          el("button", {
            type: "button",
            className: "btn btn-primary btn-sm",
            onClick: () =>
              openConfirmModal("Beceriyi Etkinleştir", sk.preview_summary || sk.description || sk.name, async () => {
                await requestChallengeAndMutate(
                  "skill_builder_approve",
                  sk.skill_id,
                  `/api/v1/skill-builder/skills/${encodeURIComponent(sk.skill_id)}/approve`,
                  {}
                );
                showToast(`${sk.name} etkinleştirildi`);
                await navigate("skills");
              }),
            textContent: "Onayla",
          })
        );
      } else {
        if (sk.status === "active") {
          btns.appendChild(
            el("button", {
              type: "button",
              className: "btn btn-primary btn-sm",
              onClick: async () => {
                state.activeMode = `skill:${sk.skill_id}`;
                showToast(`Aktif Mod: Beceri — ${sk.name}`);
                await navigate("chat");
                document.getElementById("dock-input")?.focus();
              },
              textContent: "Modda Kullan",
            })
          );
        }
        btns.appendChild(
          el("button", {
            type: "button",
            className: "btn btn-sm",
            onClick: async () => {
              try {
                const nextSt = sk.status === "active" ? "inactive" : "active";
                await apiFetch(`/api/v1/skill-builder/skills/${encodeURIComponent(sk.skill_id)}/status`, {
                  method: "POST",
                  body: { status: nextSt },
                });
                if (nextSt !== "active" && state.activeMode === `skill:${sk.skill_id}`) {
                  state.activeMode = "general";
                }
                showToast(`${sk.name}: ${statusLabels[nextSt] || nextSt}`);
                await navigate("skills");
              } catch (err) {
                showToast(err.message);
              }
            },
            textContent: sk.status === "active" ? "Duraklat" : "Etkinleştir",
          })
        );
      }
      btns.append(
        el("button", {
          type: "button",
          className: "btn btn-sm",
          onClick: () => openEditSkillModal(sk),
          textContent: "Düzenle",
        }),
        el("button", {
          type: "button",
          className: "btn btn-danger btn-sm",
          onClick: () =>
            openConfirmModal("Beceriyi Sil", `'${sk.name}' becerisi kalıcı olarak silinecek. Onaylıyor musunuz?`, async () => {
              await requestChallengeAndMutate(
                "skill_builder_delete",
                sk.skill_id,
                `/api/v1/skill-builder/skills/${encodeURIComponent(sk.skill_id)}`,
                {},
                "DELETE"
              );
              showToast("Beceri silindi");
              await navigate("skills");
            }),
          textContent: "Sil",
        })
      );
      skList.appendChild(
        el(
          "div",
          { className: "row-item" },
          el(
            "div",
            {},
            el("strong", { textContent: `${sk.name} · ${clsLabels[sk.classification] || sk.classification} (${statusLabels[sk.status] || sk.status})` }),
            el("div", { className: "muted", textContent: sk.preview_summary || sk.description || "" })
          ),
          btns
        )
      );
    }
  }
  skCard.appendChild(skList);
  root.appendChild(skCard);

  const prof = state.profProfile || {};
  const profIn = el("input", { className: "input", type: "text", value: prof.profession || "", placeholder: "Örn: Avukat, Mali Müşavir, Öğretmen, Mühendis" });
  const titleIn = el("input", { className: "input", type: "text", value: prof.display_title || "", placeholder: "Örn: Kıdemli Danışman" });
  const rulesIn = el("textarea", {
    className: "textarea",
    value: (prof.working_rules || []).join("\n"),
    placeholder: "Her satıra bir çalışma kuralı yazın (örn: Her zaman kaynak belirt)",
  });
  const outPrefIn = el("input", {
    className: "input",
    type: "text",
    value: prof.output_preferences || "",
    placeholder: "Örn: Madde işaretli, kısa ve anlaşılır Türkçe",
  });

  root.appendChild(
    el(
      "section",
      { className: "card" },
      el("div", { className: "card-head" }, el("h2", { className: "card-title", textContent: "Çalışma Profilim" })),
      el(
        "div",
        { className: "form-row" },
        el("div", { className: "field" }, el("label", { className: "field-label", textContent: "Meslek / Alan" }), profIn),
        el("div", { className: "field" }, el("label", { className: "field-label", textContent: "Ünvan" }), titleIn)
      ),
      el("div", { className: "field" }, el("label", { className: "field-label", textContent: "Genel Çalışma Kuralları" }), rulesIn),
      el("div", { className: "field" }, el("label", { className: "field-label", textContent: "Yanıt Tercihi" }), outPrefIn),
      el("button", {
        type: "button",
        className: "btn btn-primary btn-sm mt-3",
        onClick: async () => {
          try {
            await apiFetch("/api/v1/knowledge/profiles", {
              method: "POST",
              body: {
                profession: profIn.value.trim(),
                display_title: titleIn.value.trim(),
                working_rules: rulesIn.value.split("\n").map((s) => s.trim()).filter(Boolean),
                output_preferences: outPrefIn.value.trim(),
                default_scope: "professional",
              },
            });
            showToast("Çalışma profiliniz kaydedildi");
            await navigate("skills");
          } catch (err) {
            showToast(err.message);
          }
        },
        textContent: "Profili Kaydet",
      })
    )
  );
}

// =========================================================================
// Screen 4: Ayarlar & Gizlilik
// =========================================================================
function renderSettings(root) {
  const prefs = getPrefs();
  const sec = state.securityData || {};
  const intel = state.intelligenceData || { mode: "LOCAL", providers: [] };
  const currentMode = intel.mode || "LOCAL";
  const vaultKeys = state.providersData?.vault?.configured_keys || [];

  root.append(
    el(
      "div",
      { className: "greet-row" },
      el(
        "div",
        {},
        el("h1", { className: "greet-title", textContent: "Ayarlar & Gizlilik" }),
        el("p", {
          className: "greet-sub",
          textContent: "Veri gizliliği, yerel model bağlantısı, güvenlik kontrolleri ve görünüm tercihleri.",
        })
      )
    )
  );

  root.appendChild(
    el(
      "section",
      { className: "card" },
      el(
        "div",
        { className: "card-head" },
        el("h2", { className: "card-title", textContent: "Gizlilik ve Çalışma Modu" }),
        el("span", {
          className: `chip ${currentMode === "LOCAL" ? "chip-botanical" : "chip-warn"}`,
          textContent: currentMode === "LOCAL" ? "Yalnızca Yerel" : "Hibrit",
        })
      ),
      el("p", {
        className: "muted",
        textContent: "Yalnızca Yerel modda belgeleriniz ve sohbetleriniz bilgisayarınızdan asla dışarı çıkmaz.",
      }),
      el(
        "div",
        { className: "btn-group mt-3" },
        el("button", {
          type: "button",
          className: `btn btn-sm ${currentMode === "LOCAL" ? "btn-primary" : ""}`,
          onClick: () =>
            openConfirmModal("Yalnızca Yerel Mod", "Tüm işlemler yalnızca bilgisayarınızda çalıştırılacak. Onaylıyor musunuz?", async () => {
              await requestChallengeAndMutate("operating_mode_change", "LOCAL", "/api/v1/intelligence/mode", { mode: "LOCAL" });
              showToast("Yalnızca Yerel moda geçildi");
              await navigate("settings");
            }),
          textContent: "Yalnızca Yerel",
        }),
        el("button", {
          type: "button",
          className: `btn btn-sm ${currentMode === "HYBRID" ? "btn-primary" : ""}`,
          onClick: () =>
            openConfirmModal("Hibrit Mod", "Hassas belgeler yerel kalmaya devam ederken genel sorularda tanımlı dış modellerden yararlanılabilir. Onaylıyor musunuz?", async () => {
              await requestChallengeAndMutate("operating_mode_change", "HYBRID", "/api/v1/intelligence/mode", { mode: "HYBRID" });
              showToast("Hibrit moda geçildi");
              await navigate("settings");
            }),
          textContent: "Hibrit (Onaylı)",
        }),
        el("button", {
          type: "button",
          className: "btn btn-sm",
          onClick: async () => {
            try {
              const r = await apiFetch("/api/v1/intelligence/reconnect", { method: "POST", body: {} });
              showToast(r.message || "Bağlantı yenilendi");
              await navigate("settings");
            } catch (err) {
              showToast(err.message);
            }
          },
          textContent: "Yerel Modeli Yenile",
        }),
        el("button", {
          type: "button",
          className: "btn btn-primary btn-sm",
          onClick: () => openModelsAdvisorModal({ refresh: true }),
          textContent: "Modeller / Sistem Tarama",
        })
      )
    )
  );

  const pcCtrl = sec.pc_control || { configured_mode: "approved_full", effective_mode: "approved_full" };
  const pcModes = [
    {
      id: "off",
      label: "Kapalı",
      desc: "Tüm PC dosya, sistem ve komut araçları kapalıdır.",
    },
    {
      id: "read_only",
      label: "Yalnızca Okuma",
      desc: "R0/R1 salt-okunur dosya listeleme, okuma ve sistem sorgusu izinli; yazma/komut kapalı.",
    },
    {
      id: "approved_full",
      label: "Onaylı Tam Kontrol",
      desc: "R0/R1 otomatik çalışır; R2/R3 dosya yazma, uygulama açma ve Sandbox komutları için tek kullanımlık onay kartı gerekir.",
    },
  ];
  const pcFieldset = el(
    "fieldset",
    { className: "pc-control-fieldset", id: "pc-control-fieldset" },
    el("legend", { className: "visually-hidden", textContent: "Bilgisayar Kullanım İzni (PC Control) Kipi" }),
    ...pcModes.map((opt) => {
      const isSelected = pcCtrl.configured_mode === opt.id;
      const inputId = `pc-control-mode-${opt.id}`;
      return el(
        "label",
        { className: `pc-control-option${isSelected ? " is-selected" : ""}`, for: inputId },
        el(
          "span",
          { className: "pc-control-option-head" },
          el("input", {
            type: "radio",
            id: inputId,
            name: "pc-control-mode",
            value: opt.id,
            checked: isSelected,
            onChange: async () => {
              try {
                const updated = await apiFetch("/api/v1/security/pc-control", {
                  method: "POST",
                  body: { mode: opt.id },
                });
                if (state.securityData) state.securityData.pc_control = updated;
                showToast(`Bilgisayar Kullanım İzni: ${opt.label}`);
                renderActiveScreen();
              } catch (err) {
                showToast(err.message);
                renderActiveScreen();
              }
            },
          }),
          el("span", { textContent: opt.label })
        ),
        el("span", { className: "muted", textContent: opt.desc })
      );
    })
  );

  root.appendChild(
    el(
      "section",
      { className: "card", id: "pc-control-settings-card" },
      el(
        "div",
        { className: "card-head" },
        el("h2", { className: "card-title", textContent: "Bilgisayar Kullanım İzni (PC Control)" }),
        el("span", {
          id: "pc-control-status-chip",
          className: `chip ${pcCtrl.effective_mode === "off" ? "chip-warn" : "chip-botanical"}`,
          textContent:
            pcCtrl.effective_mode === "off"
              ? "Kapalı"
              : pcCtrl.effective_mode === "read_only"
                ? "Yalnızca Okuma"
                : "Onaylı Tam Kontrol",
        })
      ),
      el("p", {
        className: "muted",
        textContent:
          "Kritik sistem klasörleri (C:\\Windows, Program Files), kayıt defteri anahtarları ve .env/kimlik dosyaları tüm kiplerde kesin olarak yasaklıdır.",
      }),
      pcFieldset
    )
  );

  root.appendChild(
    el(
      "section",
      { className: "card" },
      el("div", { className: "card-head" }, el("h2", { className: "card-title", textContent: "Güvenlik Kontrolleri" })),
      el(
        "div",
        { className: "row-item" },
        el(
          "div",
          {},
          el("strong", { textContent: "Salt-Okunur Kip" }),
          el("div", { className: "muted", textContent: sec.read_only_mode ? "Aktif — belge ekleme ve ayar değişikliği geçici olarak kilitli." : "Kapalı — normal kullanım." })
        ),
        el("button", {
          type: "button",
          className: `btn btn-sm ${sec.read_only_mode ? "btn-primary" : ""}`,
          onClick: async () => {
            try {
              if (sec.read_only_mode) {
                await requestChallengeAndMutate("read_only_disable", "", "/api/v1/security/read-only", { enabled: false });
                showToast("Salt-okunur kip kapatıldı");
              } else {
                await apiFetch("/api/v1/security/read-only", { method: "POST", body: { enabled: true, reason: "Kullanıcı tercihi" } });
                showToast("Salt-okunur kip etkinleştirildi");
              }
              await navigate("settings");
            } catch (err) {
              showToast(err.message);
            }
          },
          textContent: sec.read_only_mode ? "Kapat" : "Etkinleştir",
        })
      ),
      el(
        "div",
        { className: "row-item" },
        el(
          "div",
          {},
          el("strong", { textContent: "Acil Durdurma" }),
          el("div", { className: "muted", textContent: sec.kill_switch_active ? "Aktif — tüm asistan işlemleri durduruldu." : "Kapalı — sistem hazır." })
        ),
        el("button", {
          type: "button",
          className: `btn btn-sm ${sec.kill_switch_active ? "btn-primary" : "btn-danger"}`,
          onClick: async () => {
            try {
              if (sec.kill_switch_active) {
                await requestChallengeAndMutate("kill_switch_disable", "", "/api/v1/security/kill-switch", { enabled: false });
                showToast("Acil durdurma kaldırıldı");
              } else {
                await apiFetch("/api/v1/security/kill-switch", { method: "POST", body: { enabled: true, reason: "Kullanıcı acil durdurma" } });
                showToast("Acil durdurma etkinleştirildi");
              }
              await navigate("settings");
            } catch (err) {
              showToast(err.message);
            }
          },
          textContent: sec.kill_switch_active ? "Durdurmayı Kaldır" : "Acil Durdur",
        })
      )
    )
  );

  root.appendChild(
    el(
      "section",
      { className: "card", id: "settings-appearance-card" },
      el("div", { className: "card-head" }, el("h2", { className: "card-title", textContent: "Görünüm & Vurgu Rengi" })),
      el(
        "div",
        { className: "settings-appearance-row" },
        el("span", { className: "settings-appearance-label", textContent: "Tema" }),
        el(
          "div",
          { className: "seg", role: "group", "aria-label": "Tema Seçimi" },
          el("button", {
            type: "button",
            className: prefs.theme === "light" ? "active" : "",
            "aria-pressed": prefs.theme === "light" ? "true" : "false",
            onClick: () => savePreferences({ theme: "light" }),
            textContent: "Açık Tema",
          }),
          el("button", {
            type: "button",
            className: prefs.theme === "dark" ? "active" : "",
            "aria-pressed": prefs.theme === "dark" ? "true" : "false",
            onClick: () => savePreferences({ theme: "dark" }),
            textContent: "Koyu Tema",
          })
        )
      ),
      el(
        "div",
        { className: "settings-appearance-row" },
        el("span", { className: "settings-appearance-label", textContent: "Vurgu Rengi" }),
        el(
          "div",
          { className: "seg", id: "accent-segmented-control", role: "group", "aria-label": "Vurgu Rengi Seçimi" },
          ...ACCENT_PRESETS.map((preset) =>
            el(
              "button",
              {
                type: "button",
                className: state.accentColor === preset.id ? "active" : "",
                "data-accent-choice": preset.id,
                "aria-pressed": state.accentColor === preset.id ? "true" : "false",
                onClick: () => setAccentColor(preset.id),
              },
              el("span", { className: `accent-dot ${preset.dotClass}`, "aria-hidden": "true" }),
              el("span", { textContent: preset.label })
            )
          )
        )
      )
    )
  );

  // Local Persistent Memory Panel (SQLite, owner-isolated)
  const memInput = el("input", {
    id: "local-memory-input",
    className: "input",
    type: "text",
    placeholder: "Örn: Yanıtları kısa tut, Python örneklerinde tip belirtisi (type hints) kullan...",
    "aria-label": "Yeni yerel hafıza kuralı",
  });
  const memories = Array.isArray(state.userMemories) ? state.userMemories : [];
  const memList = el("div", { className: "list-compact", id: "local-memory-list" });
  if (!memories.length) {
    memList.appendChild(
      el("p", {
        className: "muted",
        textContent: "Henüz yerel hafıza kuralı eklenmedi. Eklediğiniz aktif kurallar tüm sohbetlerde otomatik bağlam olarak kullanılır.",
      })
    );
  } else {
    for (const m of memories) {
      memList.appendChild(
        el(
          "div",
          { className: "row-item memory-list-item", "data-memory-id": m.id },
          el(
            "label",
            { className: "check-row" },
            el("input", {
              type: "checkbox",
              checked: Boolean(m.enabled),
              "aria-label": `${m.content} hafıza kuralını aç/kapat`,
              onChange: async (ev) => {
                try {
                  await apiFetch(`/api/v1/memory/${encodeURIComponent(m.id)}`, {
                    method: "PATCH",
                    body: { enabled: Boolean(ev.target.checked) },
                  });
                  await navigate("settings");
                } catch (err) {
                  showToast(err.message);
                  await navigate("settings");
                }
              },
            }),
            el("span", {
              className: `memory-item-text${m.enabled ? "" : " is-disabled"}`,
              textContent: m.content,
            })
          ),
          el("button", {
            type: "button",
            className: "btn btn-danger btn-sm",
            onClick: async () => {
              try {
                await apiFetch(`/api/v1/memory/${encodeURIComponent(m.id)}`, {
                  method: "DELETE",
                  body: {},
                });
                showToast("Hafıza kaydı silindi");
                await navigate("settings");
              } catch (err) {
                showToast(err.message);
              }
            },
            textContent: "Sil",
          })
        )
      );
    }
  }

  root.appendChild(
    el(
      "section",
      { className: "card", id: "settings-memory-card" },
      el(
        "div",
        { className: "card-head" },
        el("h2", { className: "card-title", textContent: `Yerel Hafıza (${memories.length})` }),
        el("span", { className: "chip chip-botanical", textContent: "SQLite · Yalnızca Yerel" })
      ),
      el("p", {
        className: "muted",
        textContent: "Etkin hafıza kuralları her sohbet isteğinde sistem istemine kısa bir tercih bloğu olarak eklenir.",
      }),
      el(
        "div",
        { className: "inline-add-row" },
        memInput,
        el("button", {
          id: "btn-add-local-memory",
          type: "button",
          className: "btn btn-primary btn-sm",
          onClick: async () => {
            const content = memInput.value.trim();
            if (!content) {
              showToast("Lütfen bir hafıza kuralı yazın.");
              return;
            }
            try {
              await apiFetch("/api/v1/memory", {
                method: "POST",
                body: { content, enabled: true },
              });
              memInput.value = "";
              showToast("Yerel hafızaya eklendi");
              await navigate("settings");
            } catch (err) {
              showToast(err.message);
            }
          },
          textContent: "Ekle",
        })
      ),
      memList
    )
  );

  const keyNameSel = el(
    "select",
    { className: "select" },
    el("option", { value: "openai_api_key", textContent: "OpenAI Anahtarı" }),
    el("option", { value: "anthropic_api_key", textContent: "Anthropic Anahtarı" }),
    el("option", { value: "gemini_api_key", textContent: "Google Gemini Anahtarı" })
  );
  const keyValIn = el("input", {
    className: "input",
    type: "password",
    autocomplete: "off",
    placeholder: "İsteğe bağlı erişim anahtarı (şifreli yerel kasada saklanır)",
  });

  root.appendChild(
    el(
      "section",
      { className: "card" },
      el("div", { className: "card-head" }, el("h2", { className: "card-title", textContent: "Harici Model Anahtarları (İsteğe Bağlı)" })),
      el("p", {
        className: "muted",
        textContent: vaultKeys.length ? `Kayıtlı anahtarlar: ${vaultKeys.join(", ")}` : "Henüz harici anahtar tanımlı değil. Yalnızca yerel kullanım için anahtar gerekmez.",
      }),
      el(
        "div",
        { className: "form-row mt-2" },
        el("div", { className: "field" }, keyNameSel),
        el("div", { className: "field" }, keyValIn)
      ),
      el(
        "div",
        { className: "btn-group mt-3" },
        el("button", {
          type: "button",
          className: "btn btn-primary btn-sm",
          onClick: async () => {
            if (!keyValIn.value.trim()) {
              showToast("Lütfen bir anahtar girin.");
              return;
            }
            try {
              await requestChallengeAndMutate("provider_key_change", keyNameSel.value, "/api/v1/settings/providers/key", {
                key_name: keyNameSel.value,
                api_key: keyValIn.value.trim(),
              });
              keyValIn.value = "";
              showToast("Anahtar şifreli yerel kasaya kaydedildi");
              await navigate("settings");
            } catch (err) {
              showToast(err.message);
            }
          },
          textContent: "Kaydet",
        }),
        el("button", {
          type: "button",
          className: "btn btn-danger btn-sm",
          onClick: async () => {
            try {
              await requestChallengeAndMutate("provider_key_change", keyNameSel.value, "/api/v1/settings/providers/key", {
                key_name: keyNameSel.value,
                delete: true,
              });
              showToast("Anahtar silindi");
              await navigate("settings");
            } catch (err) {
              showToast(err.message);
            }
          },
          textContent: "Sil",
        })
      )
    )
  );
}

// =========================================================================
// Boot & Global Controls
// =========================================================================
function hasDraggedFiles(ev) {
  const types = ev?.dataTransfer?.types;
  if (!types) return false;
  return Array.from(types).includes("Files");
}

function wireChatDragAndDrop() {
  const chatView = document.getElementById("chat-view");
  const overlay = document.getElementById("chat-drop-overlay");
  const overlayIcon = document.getElementById("chat-drop-overlay-icon");
  if (overlayIcon) {
    overlayIcon.replaceChildren(createIcon("upload", 34));
  }
  if (!chatView || !overlay) return;

  let dragDepth = 0;
  const setOverlayVisible = (visible) => {
    overlay.hidden = !visible;
    chatView.classList.toggle("is-drag-active", visible);
  };

  // Prevent accidental browser navigation when dropping files anywhere outside the drop target
  window.addEventListener("dragover", (ev) => {
    if (hasDraggedFiles(ev)) ev.preventDefault();
  });
  window.addEventListener("drop", (ev) => {
    if (hasDraggedFiles(ev)) {
      ev.preventDefault();
      dragDepth = 0;
      setOverlayVisible(false);
    }
  });

  chatView.addEventListener("dragenter", (ev) => {
    if (state.screen !== "chat" || state.modelsModalOpen || !hasDraggedFiles(ev)) return;
    ev.preventDefault();
    dragDepth += 1;
    setOverlayVisible(true);
  });

  chatView.addEventListener("dragover", (ev) => {
    if (state.screen !== "chat" || state.modelsModalOpen || !hasDraggedFiles(ev)) return;
    ev.preventDefault();
    if (ev.dataTransfer) ev.dataTransfer.dropEffect = "copy";
    if (overlay.hidden) setOverlayVisible(true);
  });

  chatView.addEventListener("dragleave", (ev) => {
    if (state.screen !== "chat" || !hasDraggedFiles(ev)) return;
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) {
      setOverlayVisible(false);
    }
  });

  chatView.addEventListener("drop", async (ev) => {
    if (state.screen !== "chat" || state.modelsModalOpen || !hasDraggedFiles(ev)) return;
    ev.preventDefault();
    ev.stopPropagation();
    dragDepth = 0;
    setOverlayVisible(false);
    const dropped = ev.dataTransfer?.files;
    if (dropped && dropped.length) {
      await addFilesToDock(dropped);
      document.getElementById("dock-input")?.focus();
    }
  });

  window.addEventListener("dragend", () => {
    dragDepth = 0;
    setOverlayVisible(false);
  });
}

// =========================================================================
// Feature 3: Native <dialog> Ctrl+K Quick Command Palette (Zero innerHTML)
// =========================================================================
function buildBaseCommandPaletteActions() {
  const isDark = getPrefs().theme === "dark";
  const llamaActive = isEmbeddedLlamaServerActive();
  const curModeInfo = getActiveModeInfo();
  const nextModeIdx = (BUILTIN_MODES.findIndex((m) => m.id === curModeInfo.id) + 1) % BUILTIN_MODES.length;
  const nextMode = BUILTIN_MODES[nextModeIdx] || BUILTIN_MODES[0];
  const nextAccentIdx = (ACCENT_PRESETS.findIndex((a) => a.id === state.accentColor) + 1) % ACCENT_PRESETS.length;
  const nextAccent = ACCENT_PRESETS[nextAccentIdx] || ACCENT_PRESETS[0];

  const base = [
    {
      id: "cmd-new-chat",
      group: "Hızlı Komutlar",
      icon: "plus",
      title: "Yeni Sohbet",
      desc: "Temiz bir sohbet oturumu başlat",
      shortcut: "Yeni",
      keywords: "yeni sohbet new chat temizle sifirla",
      run: () => {
        startFreshChatThread();
        showToast("Yeni sohbet başlatıldı");
      },
    },
    {
      id: "cmd-models",
      group: "Hızlı Komutlar",
      icon: "settings",
      title: "Model Değiştir / Modelleri Aç",
      desc: "Yerel GGUF modelleri, Hugging Face araması ve ayarlar",
      shortcut: "Modeller",
      keywords: "model degistir modelleri ac gguf llama indir sistem tarama",
      run: () => {
        openModelsAdvisorModal({ refresh: true });
      },
    },
    {
      id: "cmd-vram-release",
      group: "Hızlı Komutlar",
      icon: "refresh",
      title: "VRAM Boşalt",
      desc: llamaActive
        ? "Gömülü llama-server'ı durdur ve GPU belleğini serbest bırak"
        : "Gömülü llama-server şu anda kapalı",
      shortcut: "GPU",
      keywords: "vram bosalt gpu bellek durdur llama server stop",
      run: () => {
        stopLlamaRuntimeQuick();
      },
    },
    {
      id: "cmd-telemetry-toggle",
      group: "Hızlı Komutlar",
      icon: "health",
      title: "Sistem Şeridini Aç/Kapat",
      desc: state.telemetryStripOpen
        ? "Canlı donanım telemetri şeridini gizle"
        : "Üst çubuk altında canlı GPU/VRAM/CPU/RAM şeridini göster",
      shortcut: "⚡",
      keywords: "sistem seridi telemetri gpu cpu ram sicaklik ac kapat",
      run: () => {
        toggleLiveTelemetryStrip();
        showToast(state.telemetryStripOpen ? "Canlı sistem şeridi açıldı" : "Canlı sistem şeridi gizlendi");
      },
    },
    {
      id: "cmd-theme-toggle",
      group: "Hızlı Komutlar",
      icon: "widgets",
      title: `Tema Değiştir (${isDark ? "Açık" : "Koyu"} Tema)`,
      desc: "Açık ve koyu görünüm teması arasında geçiş yap",
      shortcut: isDark ? "Açık" : "Koyu",
      keywords: "tema degistir acik koyu dark light gorunum mod",
      run: () => {
        savePreferences({ theme: isDark ? "light" : "dark" });
      },
    },
    {
      id: "cmd-accent-cycle",
      group: "Hızlı Komutlar",
      icon: "widgets",
      title: `Vurgu Rengi Değiştir (${nextAccent.label})`,
      desc: "Mor Reyhan · Safir Mavi · Grafit arasında geçiş yap",
      shortcut: nextAccent.label,
      keywords: "vurgu rengi accent mor reyhan safir mavi grafit renk",
      run: () => {
        setAccentColor(nextAccent.id);
      },
    },
    {
      id: "cmd-compact-context",
      group: "Hızlı Komutlar",
      icon: "summary",
      title: "Bağlamı Sıkıştır (Özetle)",
      desc: "Eski sohbet mesajlarını kompakt bir özet bloğuna dönüştür",
      shortcut: "Sıkıştır",
      keywords: "baglam sikistir compact ozetle bellek temizle token",
      run: () => {
        compactCurrentSession();
      },
    },
    {
      id: "cmd-export-markdown",
      group: "Hızlı Komutlar",
      icon: "download",
      title: "Sohbeti Markdown (.md) Olarak İndir",
      desc: "Aktif sohbeti başlık, tarih ve mesaj bloklarıyla .md olarak kaydet",
      shortcut: ".md",
      keywords: "sohbeti markdown indir export disa aktar md kaydet",
      run: () => {
        exportChatSessionAsMarkdown();
      },
    },
    {
      id: "cmd-mode-cycle",
      group: "Hızlı Komutlar",
      icon: "skills",
      title: `Mod Değiştir (${nextMode.label})`,
      desc: `Aktif: ${curModeInfo.label} → ${nextMode.label}`,
      shortcut: "Mod",
      keywords: "mod degistir sohbet modu genel belge uzmani ozetci kod asistani",
      run: () => {
        setActiveMode(nextMode.id);
      },
    },
    {
      id: "cmd-search-sessions",
      group: "Hızlı Komutlar",
      icon: "chat",
      title: "Eski Sohbetlerde Ara",
      desc: "Kayıtlı sohbet geçmişinde ara ve anında aç",
      shortcut: "Geçmiş",
      keywords: "eski sohbetlerde ara gecmis oturum bul",
      keepOpen: true,
      run: async () => {
        state.cmdPaletteMode = "sessions";
        state.cmdPaletteQuery = "";
        state.cmdPaletteActiveIdx = 0;
        const inp = document.getElementById("cmd-palette-input");
        if (inp) {
          inp.value = "";
          inp.placeholder = "Eski sohbet başlığı veya içeriğinde ara...";
          inp.focus();
        }
        await refreshChatSessions("");
        renderCommandPaletteList();
      },
    },
  ];

  // Also allow direct quick-switch to any built-in chat mode when filtering
  for (const m of BUILTIN_MODES) {
    base.push({
      id: `cmd-mode-${m.id}`,
      group: "Sohbet Modları",
      icon: m.icon || "chat",
      title: `Mod: ${m.label}`,
      desc: m.shortDesc,
      keywords: `mod ${m.id} ${m.label} ${m.shortDesc}`.toLowerCase(),
      onlyWhenQuery: true,
      run: () => setActiveMode(m.id),
    });
  }
  return base;
}

function getFilteredCommandPaletteItems() {
  const q = String(state.cmdPaletteQuery || "").trim().toLowerCase();
  const sessions = Array.isArray(state.chatSessions) ? state.chatSessions : [];

  if (state.cmdPaletteMode === "sessions") {
    const out = [
      {
        id: "cmd-back-to-commands",
        group: "Gezinme",
        icon: "arrowRight",
        title: "← Komutlara Dön",
        desc: "Hızlı komut listesine geri dön",
        keepOpen: true,
        run: () => {
          state.cmdPaletteMode = "commands";
          state.cmdPaletteQuery = "";
          state.cmdPaletteActiveIdx = 0;
          const inp = document.getElementById("cmd-palette-input");
          if (inp) {
            inp.value = "";
            inp.placeholder = "Komut yazın veya eski sohbet arayın...";
            inp.focus();
          }
          renderCommandPaletteList();
        },
      },
    ];
    for (const s of sessions) {
      const title = String(s.title || "Yeni Sohbet");
      const preview = String(s.preview || "");
      if (q && !title.toLowerCase().includes(q) && !preview.toLowerCase().includes(q)) continue;
      out.push({
        id: `session-${s.session_id}`,
        group: "Eski Sohbetler",
        icon: "chat",
        title,
        desc: preview || `${Number(s.message_count || 0)} mesaj`,
        run: () => openSavedChatSession(s.session_id),
      });
    }
    return out;
  }

  const actions = buildBaseCommandPaletteActions().filter((item) => {
    if (!q) return !item.onlyWhenQuery;
    const hay = `${item.title} ${item.desc} ${item.keywords || ""}`.toLowerCase();
    return hay.includes(q);
  });

  if (q && sessions.length) {
    let added = 0;
    for (const s of sessions) {
      if (added >= 6) break;
      const title = String(s.title || "Yeni Sohbet");
      const preview = String(s.preview || "");
      if (!title.toLowerCase().includes(q) && !preview.toLowerCase().includes(q)) continue;
      actions.push({
        id: `session-${s.session_id}`,
        group: "Eski Sohbetler",
        icon: "chat",
        title,
        desc: preview || `${Number(s.message_count || 0)} mesaj`,
        run: () => openSavedChatSession(s.session_id),
      });
      added += 1;
    }
  }
  return actions;
}

function renderCommandPaletteList() {
  const list = document.getElementById("cmd-palette-list");
  const input = document.getElementById("cmd-palette-input");
  const hint = document.getElementById("cmd-palette-mode-hint");
  if (!list) return;

  const items = getFilteredCommandPaletteItems();
  state.cmdPaletteItems = items;
  if (state.cmdPaletteActiveIdx >= items.length) {
    state.cmdPaletteActiveIdx = Math.max(0, items.length - 1);
  }
  if (hint) {
    hint.textContent = state.cmdPaletteMode === "sessions" ? "Eski Sohbetlerde Ara" : "Komutlar";
  }

  if (!items.length) {
    if (input) input.removeAttribute("aria-activedescendant");
    list.replaceChildren(
      el("div", {
        className: "cmd-palette-empty",
        textContent:
          state.cmdPaletteMode === "sessions"
            ? "Eşleşen eski sohbet bulunamadı."
            : "Eşleşen komut bulunamadı.",
      })
    );
    return;
  }

  const nodes = [];
  let lastGroup = "";
  items.forEach((item, idx) => {
    if (item.group && item.group !== lastGroup) {
      lastGroup = item.group;
      nodes.push(el("div", { className: "cmd-palette-group-label", textContent: item.group }));
    }
    const isAct = idx === state.cmdPaletteActiveIdx;
    const optId = `cmd-opt-${idx}`;
    const btn = el(
      "button",
      {
        id: optId,
        type: "button",
        role: "option",
        "aria-selected": isAct ? "true" : "false",
        className: `cmd-palette-item${isAct ? " is-active" : ""}`,
        onMouseenter: () => {
          if (state.cmdPaletteActiveIdx !== idx) {
            state.cmdPaletteActiveIdx = idx;
            syncCommandPaletteActiveOption();
          }
        },
        onClick: () => executeCommandPaletteItem(item),
      },
      el(
        "span",
        { className: "cmd-palette-item-main" },
        createIcon(item.icon || "chat", 16),
        el(
          "span",
          {},
          el("div", { className: "cmd-palette-item-title", textContent: item.title }),
          item.desc ? el("div", { className: "cmd-palette-item-desc", textContent: item.desc }) : null
        )
      ),
      item.shortcut ? el("kbd", { className: "cmd-palette-kbd", textContent: item.shortcut }) : null
    );
    nodes.push(btn);
  });

  list.replaceChildren(...nodes);
  syncCommandPaletteActiveOption();
}

function syncCommandPaletteActiveOption() {
  const list = document.getElementById("cmd-palette-list");
  const input = document.getElementById("cmd-palette-input");
  if (!list) return;
  const opts = Array.from(list.querySelectorAll('[role="option"]'));
  opts.forEach((opt, idx) => {
    const active = idx === state.cmdPaletteActiveIdx;
    opt.classList.toggle("is-active", active);
    opt.setAttribute("aria-selected", active ? "true" : "false");
    if (active) {
      if (input) input.setAttribute("aria-activedescendant", opt.id);
      if (typeof opt.scrollIntoView === "function") {
        opt.scrollIntoView({ block: "nearest" });
      }
    }
  });
}

function closeCommandPalette() {
  const dlg = document.getElementById("cmd-palette-dialog");
  if (dlg && dlg.open) {
    dlg.close();
  }
}

function executeCommandPaletteItem(item) {
  if (!item || typeof item.run !== "function") return;
  if (!item.keepOpen) {
    closeCommandPalette();
  }
  Promise.resolve(item.run()).catch((err) => {
    if (err?.message) showToast(err.message);
  });
}

function openCommandPalette({ mode = "commands" } = {}) {
  const dlg = document.getElementById("cmd-palette-dialog");
  const input = document.getElementById("cmd-palette-input");
  if (!dlg) return;
  if (!document.getElementById("modal-backdrop")?.hidden) {
    closeModal();
  }
  state.cmdPaletteMode = mode;
  state.cmdPaletteQuery = "";
  state.cmdPaletteActiveIdx = 0;
  if (input) {
    input.value = "";
    input.placeholder =
      mode === "sessions"
        ? "Eski sohbet başlığı veya içeriğinde ara..."
        : "Komut yazın veya eski sohbet arayın...";
  }
  renderCommandPaletteList();
  if (!dlg.open) {
    if (typeof dlg.showModal === "function") {
      dlg.showModal();
    } else {
      dlg.setAttribute("open", "");
    }
  }
  input?.focus();
}

function wireCommandPalette() {
  const dlg = document.getElementById("cmd-palette-dialog");
  const input = document.getElementById("cmd-palette-input");
  if (!dlg || !input) return;

  // Progressive fallback for closedby="any" light dismiss when browser lacks native support
  if (!("closedBy" in HTMLDialogElement.prototype)) {
    const isOutside = (ev) => {
      const r = dlg.getBoundingClientRect();
      return ev.clientX < r.left || ev.clientX > r.right || ev.clientY < r.top || ev.clientY > r.bottom;
    };
    let pressedOutside = false;
    dlg.addEventListener("pointerdown", (ev) => {
      pressedOutside = isOutside(ev);
    });
    dlg.addEventListener("pointerup", (ev) => {
      if (pressedOutside && isOutside(ev)) dlg.close();
    });
  }

  dlg.addEventListener("close", () => {
    dlg.returnValue = "";
    state.cmdPaletteMode = "commands";
    state.cmdPaletteQuery = "";
    state.cmdPaletteActiveIdx = 0;
  });

  input.addEventListener("input", () => {
    state.cmdPaletteQuery = input.value;
    state.cmdPaletteActiveIdx = 0;
    renderCommandPaletteList();
  });

  input.addEventListener("keydown", (ev) => {
    const items = state.cmdPaletteItems || [];
    if (ev.key === "ArrowDown") {
      ev.preventDefault();
      if (!items.length) return;
      state.cmdPaletteActiveIdx = (state.cmdPaletteActiveIdx + 1) % items.length;
      syncCommandPaletteActiveOption();
    } else if (ev.key === "ArrowUp") {
      ev.preventDefault();
      if (!items.length) return;
      state.cmdPaletteActiveIdx = (state.cmdPaletteActiveIdx - 1 + items.length) % items.length;
      syncCommandPaletteActiveOption();
    } else if (ev.key === "Home") {
      ev.preventDefault();
      if (!items.length) return;
      state.cmdPaletteActiveIdx = 0;
      syncCommandPaletteActiveOption();
    } else if (ev.key === "End") {
      ev.preventDefault();
      if (!items.length) return;
      state.cmdPaletteActiveIdx = items.length - 1;
      syncCommandPaletteActiveOption();
    } else if (ev.key === "Enter") {
      ev.preventDefault();
      if (ev.isComposing || ev.keyCode === 229) return;
      const chosen = items[state.cmdPaletteActiveIdx];
      if (chosen) executeCommandPaletteItem(chosen);
    }
  });
}

function wireGlobalControls() {
  const closeBtn = document.getElementById("btn-modal-close");
  if (closeBtn) {
    closeBtn.replaceChildren(createIcon("close", 16));
    closeBtn.addEventListener("click", closeModal);
  }
  const backdrop = document.getElementById("modal-backdrop");
  if (backdrop) {
    backdrop.addEventListener("click", (ev) => {
      if (ev.target === backdrop) closeModal();
    });
  }

  document.getElementById("btn-skip-splash")?.addEventListener("click", () => {
    const ov = document.getElementById("splash-overlay");
    if (ov) ov.hidden = true;
  });

  document.getElementById("btn-mobile-nav")?.addEventListener("click", () => {
    document.body.classList.toggle("nav-open");
  });

  document.getElementById("top-model-pill")?.addEventListener("click", () => {
    openModelsAdvisorModal({ refresh: true });
  });

  document.getElementById("btn-top-vram-release")?.addEventListener("click", () => {
    stopLlamaRuntimeQuick();
  });

  document.getElementById("btn-telemetry-toggle")?.addEventListener("click", () => {
    toggleLiveTelemetryStrip();
  });

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      stopTelemetryPolling();
    } else if (state.telemetryStripOpen) {
      syncTelemetryPolling();
    }
  });

  wireCommandPalette();

  document.getElementById("btn-theme-toggle")?.addEventListener("click", () => {
    const next = getPrefs().theme === "dark" ? "light" : "dark";
    savePreferences({ theme: next });
  });

  document.getElementById("screen-mount")?.addEventListener(
    "scroll",
    () => {
      hideSelectionAskButton();
      if (state.screen === "chat") {
        state.chatAutoScrollPinned = isNearChatBottom(96);
      }
    },
    { passive: true }
  );

  // Select & Ask ("Seç ve Sor") listeners
  const selAskBtn = document.getElementById("selection-ask-btn");
  selAskBtn?.addEventListener("mousedown", (ev) => {
    ev.preventDefault();
  });
  selAskBtn?.addEventListener("click", () => {
    const txt = selAskBtn.dataset.selectedText || String(window.getSelection?.() || "").trim();
    if (txt.length >= 3) {
      setQuotedSelection(txt);
    }
  });
  document.addEventListener("mouseup", () => {
    setTimeout(updateSelectionAskButton, 0);
  });
  document.addEventListener("selectionchange", () => {
    const sel = typeof window.getSelection === "function" ? window.getSelection() : null;
    if (!sel || sel.isCollapsed || String(sel.toString() || "").trim().length < 3) {
      hideSelectionAskButton();
    }
  });
  document.addEventListener("mousedown", (ev) => {
    const target = ev.target;
    if (selAskBtn && !selAskBtn.hidden && target !== selAskBtn && !selAskBtn.contains(target)) {
      hideSelectionAskButton();
    }
    const modePop = document.getElementById("mode-popover");
    const modePill = document.getElementById("dock-mode-pill");
    if (
      state.modePopoverOpen &&
      modePop &&
      !modePop.contains(target) &&
      modePill &&
      !modePill.contains(target)
    ) {
      closeModePopover();
    }
    const slashPop = document.getElementById("slash-cmd-popover");
    const dockIn = document.getElementById("dock-input");
    if (
      state.slashPopoverOpen &&
      slashPop &&
      !slashPop.contains(target) &&
      target !== dockIn
    ) {
      closeSlashPopover();
    }
  });

  const dockEmblem = document.getElementById("dock-emblem");
  if (dockEmblem) dockEmblem.replaceChildren(createReyhanFiliziMark(18));
  document.getElementById("dock-mode-pill")?.addEventListener("click", () => {
    toggleModePopover();
  });
  document.getElementById("btn-compact-context")?.addEventListener("click", () => {
    compactCurrentSession();
  });
  document.getElementById("dock-reasoning-pill")?.addEventListener("click", () => {
    const idx = REASONING_LEVELS.findIndex((r) => r.id === state.reasoningEffort);
    const next = REASONING_LEVELS[(idx + 1) % REASONING_LEVELS.length];
    setReasoningEffort(next.id);
  });
  syncDockReasoningPill();
  renderModeSwitcher();

  const snipBtn = document.getElementById("btn-dock-screen-snip");
  if (snipBtn) {
    snipBtn.replaceChildren(createIcon("crop", 14));
    snipBtn.addEventListener("click", () => {
      triggerScreenSnip();
    });
  }

  const dockImageIn = document.getElementById("dock-image-input");
  document.getElementById("btn-dock-attach-image")?.addEventListener("click", () => {
    dockImageIn?.click();
  });
  dockImageIn?.addEventListener("change", async () => {
    if (dockImageIn.files && dockImageIn.files.length) {
      await addFilesToDock(dockImageIn.files);
      dockImageIn.value = "";
    }
  });
  document.addEventListener("paste", async (ev) => {
    if (state.screen !== "chat" || state.modelsModalOpen) return;
    const items = Array.from(ev.clipboardData?.items || []);
    const pastedFiles = [];
    for (const it of items) {
      if (it.kind === "file") {
        const f = it.getAsFile();
        if (f) pastedFiles.push(f);
      }
    }
    if (pastedFiles.length) {
      ev.preventDefault();
      await addFilesToDock(pastedFiles);
    }
  });
  wireChatDragAndDrop();

  const dockInput = document.getElementById("dock-input");
  const sendDock = () => {
    if (state.chatBusy) {
      stopActiveChatStream();
      return;
    }
    if (!dockInput) return;
    const val = dockInput.value;
    dockInput.value = "";
    closeSlashPopover();
    sendChatMessage(val);
  };
  document.getElementById("btn-dock-send")?.addEventListener("click", sendDock);
  dockInput?.addEventListener("input", () => {
    updateSlashPopoverForInput(dockInput.value);
  });
  dockInput?.addEventListener("keydown", (ev) => {
    if (state.slashPopoverOpen && state.slashFiltered.length) {
      if (ev.key === "ArrowDown") {
        ev.preventDefault();
        state.slashActiveIdx = (state.slashActiveIdx + 1) % state.slashFiltered.length;
        renderSlashPopover();
        return;
      }
      if (ev.key === "ArrowUp") {
        ev.preventDefault();
        state.slashActiveIdx = (state.slashActiveIdx - 1 + state.slashFiltered.length) % state.slashFiltered.length;
        renderSlashPopover();
        return;
      }
      if (ev.key === "Enter" || ev.key === "Tab") {
        ev.preventDefault();
        if (ev.isComposing || ev.keyCode === 229) return;
        applySlashCommand(state.slashFiltered[state.slashActiveIdx]);
        return;
      }
      if (ev.key === "Escape") {
        ev.preventDefault();
        closeSlashPopover();
        return;
      }
    }
    if (ev.key === "Enter" && !ev.shiftKey) {
      ev.preventDefault();
      if (ev.isComposing || ev.keyCode === 229) return;
      if (!state.chatBusy) sendDock();
    }
  });

  document.addEventListener("keydown", (ev) => {
    if ((ev.ctrlKey || ev.metaKey) && ev.shiftKey && String(ev.key || "").toLowerCase() === "s") {
      ev.preventDefault();
      triggerScreenSnip();
      return;
    }
    if ((ev.ctrlKey || ev.metaKey) && String(ev.key || "").toLowerCase() === "k") {
      ev.preventDefault();
      const dlg = document.getElementById("cmd-palette-dialog");
      if (dlg && dlg.open) {
        closeCommandPalette();
      } else {
        openCommandPalette();
      }
      return;
    }
    const cmdDlg = document.getElementById("cmd-palette-dialog");
    if (cmdDlg && cmdDlg.open) return;
    if (ev.key === "Escape") {
      hideSelectionAskButton();
      if (state.slashPopoverOpen) {
        closeSlashPopover();
        return;
      }
      if (state.modePopoverOpen) {
        closeModePopover();
        return;
      }
      if (state.editingMessageIdx !== null) {
        state.editingMessageIdx = null;
        renderActiveScreen();
        return;
      }
      closeModal();
      return;
    }
    const tag = (document.activeElement?.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select") return;
    const idx = Number(ev.key) - 1;
    if (idx >= 0 && idx < SCREENS.length) {
      navigate(SCREENS[idx].id);
    }
  });
}

function watchInitialAutoStart() {
  if (state.intelligenceData?.auto_start?.status !== "loading") return;
  let attempts = 0;
  const iv = setInterval(async () => {
    attempts += 1;
    if (attempts > 55) {
      clearInterval(iv);
      return;
    }
    const intel = await apiFetch("/api/v1/intelligence/status").catch(() => null);
    if (!intel) return;
    state.intelligenceData = intel;
    updateSessionBadge();
    if (intel.auto_start?.status !== "loading") {
      clearInterval(iv);
      if (intel.auto_start?.status === "ready") {
        state.chatOfflineInfo = null;
        showToast(`${intel.auto_start.filename || intel.auto_start.model || "Yerel model"} otomatik hazır hale getirildi`);
      }
      if (state.screen === "chat") renderActiveScreen();
    }
  }, 2500);
}

async function boot() {
  const blossom = document.getElementById("splash-blossom");
  if (blossom) blossom.replaceChildren(createReyhanBlossomMotif(48));
  wireGlobalControls();
  renderSidebar();
  await ensureSecuritySession();
  await refreshCoreStatus();
  await refreshChatSessions();
  await navigate("chat");
  updateContextIndicator();
  syncTelemetryPolling();
  watchInitialAutoStart();
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("./sw.js").catch(() => {});
  }
}

boot();
