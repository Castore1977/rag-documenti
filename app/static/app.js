// RAG Documenti SPA — Vanilla ES6+

const state = {
  categories: [],
  documents: [],
  scanRunning: false,
  lastHealthRefresh: 0,
  previewDoc: null,
  eventSource: null,
  reconnectTimer: null,
  searchDebounce: null,
};

function formatFileSize(bytes) {
  const b = Number(bytes || 0);
  if (!b) return "0 B";
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
  return `${(b / (1024 * 1024)).toFixed(2)} MB`;
}

// Utility DOM & API
const $ = (id) => document.getElementById(id);

function escapeHtml(value) {
  if (value === null || value === undefined) return "";
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function formatCurrency(amount, currency = "EUR") {
  if (amount === null || amount === undefined || amount === "") return "—";
  const num = Number(amount);
  if (Number.isNaN(num)) return String(amount);
  return `${num.toFixed(2)} ${currency || "EUR"}`;
}

function formatDateIT(val) {
  if (!val) return "";
  const s = String(val).trim();
  const isoMatch = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s);
  if (isoMatch) {
    return `${isoMatch[3]}/${isoMatch[2]}/${isoMatch[1]}`;
  }
  return s;
}

function parseDateInputToISO(val) {
  const s = (val || "").trim();
  if (!s) return { ok: true, value: null };
  if (/^\d{4}$/.test(s)) return { ok: true, value: s };

  const itMatch = /^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})$/.exec(s);
  if (itMatch) {
    const day = Number(itMatch[1]);
    const month = Number(itMatch[2]);
    const year = Number(itMatch[3]);
    if (month < 1 || month > 12 || day < 1 || day > 31) {
      return { ok: false, error: "Data non valida. Controlla giorno e mese (GG/MM/AAAA)." };
    }
    const mm = String(month).padStart(2, "0");
    const dd = String(day).padStart(2, "0");
    return { ok: true, value: `${year}-${mm}-${dd}` };
  }

  const isoMatch = /^(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})$/.exec(s);
  if (isoMatch) {
    const year = Number(isoMatch[1]);
    const month = Number(isoMatch[2]);
    const day = Number(isoMatch[3]);
    if (month < 1 || month > 12 || day < 1 || day > 31) {
      return { ok: false, error: "Data non valida. Controlla giorno e mese." };
    }
    const mm = String(month).padStart(2, "0");
    const dd = String(day).padStart(2, "0");
    return { ok: true, value: `${year}-${mm}-${dd}` };
  }

  return {
    ok: false,
    error: "Formato data non valido. Usa GG/MM/AAAA oppure solo l'anno (AAAA).",
  };
}

function formatEta(seconds) {
  if (seconds === null || seconds === undefined || seconds < 0) return "--";
  if (seconds < 60) return `${seconds}s`;
  const mins = Math.floor(seconds / 60);
  const secs = seconds % 60;
  return `${mins}m ${secs}s`;
}

function showToast(message, type = "info") {
  const container = $("toast-container");
  const toast = document.createElement("div");
  toast.className = `toast ${type}`;
  toast.textContent = message;
  container.appendChild(toast);
  setTimeout(() => toast.remove(), 3500);
}

async function apiFetch(url, options = {}) {
  const opts = {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  };
  const res = await fetch(url, opts);
  if (!res.ok) {
    let detail = `Errore HTTP ${res.status}`;
    try {
      const errData = await res.json();
      if (errData.detail) detail = errData.detail;
    } catch {
      // ignora parse error
    }
    throw new Error(detail);
  }
  return res.json();
}

// =========================================================================
// Navigazione Tab
// =========================================================================
function initTabs() {
  const buttons = document.querySelectorAll(".tab-btn");
  const panels = document.querySelectorAll(".tab-panel");

  buttons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.tab;
      buttons.forEach((b) => b.classList.remove("active"));
      panels.forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $(`tab-${target}`).classList.add("active");

      if (target === "archive") loadDocuments();
      if (target === "maintenance") {
        loadExpiring();
        loadDuplicates();
      }
      if (target === "settings") {
        loadSettings();
        loadHardware();
      }
    });
  });
}

// =========================================================================
// Scansione Live (SSE + Controlli)
// =========================================================================
function mapStageLabel(stage) {
  const s = (stage || "").toLowerCase();
  if (s === "avvio") return "Avvio scansione...";
  if (s === "paused") return "Sospesa";
  if (s.includes("ocr")) return "OCR (riconoscimento testo)";
  if (s.includes("estraz")) return "Estrazione testo";
  if (s.includes("llm") || s.includes("analis")) return "Analisi AI (LLM)";
  if (s.includes("indiciz") || s.includes("embed")) return "Indicizzazione";
  if (s.includes("scan") || s.includes("discover")) return "Scansione cartella";
  return stage || "Elaborazione";
}

function updateScanUI(progress) {
  const bar = $("scan-live-bar");
  const running = Boolean(progress.running);
  const wasRunning = state.scanRunning;
  state.scanRunning = running;

  $("btn-scan-start").disabled = running;
  $("btn-scan-retry").disabled = running;
  $("btn-scan-force").disabled = running;
  $("btn-archive-reset").disabled = running;
  $("btn-scan-pause").classList.toggle("hidden", !running);
  $("btn-scan-pause").disabled = !running || Boolean(progress.paused);

  if (!running) {
    bar.classList.add("hidden");
    if (wasRunning) {
      refreshHealth();
      if ($("tab-archive").classList.contains("active")) loadDocuments();
      if (progress.paused) {
        showToast("Scansione sospesa: riprenderà dal punto raggiunto al prossimo avvio.", "info");
      } else {
        showToast("Scansione completata", "success");
        const newReview = progress.session_needs_review || 0;
        if (newReview > 0) {
          $("scan-review-banner-msg").textContent =
            `Scansione completata: ${newReview} nuovi documenti richiedono verifica.`;
          $("scan-review-banner").classList.remove("hidden");
        }
      }
    }
    return;
  }

  bar.classList.remove("hidden");
  const total = progress.total_files || 0;
  const processed = progress.processed_files || 0;
  const skipped = progress.skipped_files || 0;
  const errors = progress.error_files || 0;
  const doneCount = processed + skipped + errors;
  const pct = total > 0 ? Math.min(100, Math.round((doneCount / total) * 100)) : 0;

  $("scan-stage-badge").textContent = mapStageLabel(progress.current_stage);
  $("scan-current-file").textContent = progress.current_file || "Preparazione...";
  $("scan-current-file").title = progress.current_file || "";
  $("scan-counts").textContent = `Nuovi: ${processed} • Avanzamento: ${doneCount} / ${total}`;
  $("scan-eta").textContent =
    progress.eta_seconds !== null && progress.eta_seconds !== undefined
      ? `ETA: ${formatEta(progress.eta_seconds)}`
      : "ETA: calcolo...";
  $("scan-progress-fill").style.width = `${pct}%`;
  $("scan-percent").textContent = `${pct}%`;
  $("scan-extra-stats").textContent = `Già indicizzati/Saltati: ${skipped} • Errori: ${errors} • Da verificare: ${progress.session_needs_review || 0}`;

  const now = Date.now();
  if (now - state.lastHealthRefresh > 3000) {
    state.lastHealthRefresh = now;
    refreshHealth();
  }
}

function connectScanEvents() {
  if (state.eventSource) {
    state.eventSource.close();
  }
  const es = new EventSource("/api/scan/events");
  state.eventSource = es;

  es.onmessage = (event) => {
    if (!event.data) return;
    try {
      const progress = JSON.parse(event.data);
      updateScanUI(progress);
    } catch {
      // ignora eventi non JSON
    }
  };

  es.onerror = () => {
    es.close();
    clearTimeout(state.reconnectTimer);
    state.reconnectTimer = setTimeout(connectScanEvents, 3000);
  };
}

async function startScan(options = {}) {
  const { force = false, retryNeedsReview = false } = options;
  try {
    const res = await apiFetch("/api/scan/start", {
      method: "POST",
      body: JSON.stringify({ force, retry_needs_review: retryNeedsReview }),
    });
    if (res.status === "started") {
      showToast(
        retryNeedsReview
          ? "Rianalisi documenti Da verificare avviata"
          : force
            ? "Riscansione forzata avviata"
            : "Scansione avviata",
        "success"
      );
    } else {
      showToast("Scansione già in corso", "info");
    }
    const status = await apiFetch("/api/scan/status");
    updateScanUI(status);
  } catch (err) {
    showToast(`Impossibile avviare scansione: ${err.message}`, "error");
  }
}

async function pauseScan() {
  try {
    const res = await apiFetch("/api/scan/pause", { method: "POST" });
    if (res.status === "pausing") {
      $("btn-scan-pause").disabled = true;
      showToast("Sospensione richiesta: attesa completamento file corrente...", "info");
    }
  } catch (err) {
    showToast(`Errore pausa scansione: ${err.message}`, "error");
  }
}

async function refreshHealth() {
  try {
    const data = await apiFetch("/api/health");
    const c = data.counts || {};
    const total = c.total ?? data.total_docs ?? 0;
    const ok = c.ok ?? total;
    const rev = c.needs_review ?? 0;
    const err = c.error ?? 0;
    $("total-docs-badge").textContent = `${total} documenti`;
    if ($("kpi-ok-count")) $("kpi-ok-count").textContent = ok;
    if ($("kpi-review-count")) $("kpi-review-count").textContent = rev;
    if ($("kpi-error-count")) $("kpi-error-count").textContent = err;
  } catch {
    // silenzioso
  }
}

// =========================================================================
// Tab 1: Chat & Ricerca
// =========================================================================
function modeBadgeClass(mode) {
  if (mode === "sql") return "badge badge-ok";
  if (mode === "hybrid") return "badge badge-info";
  return "badge badge-indigo";
}

async function submitQuery(question) {
  const q = question.trim();
  if (!q) return;

  $("query-loading").classList.remove("hidden");
  $("query-result-card").classList.add("hidden");
  $("btn-query-submit").disabled = true;

  try {
    const scopeCat = $("query-scope-category").value || null;
    const scopeYear = $("query-scope-year").value.trim() || null;
    const scopePersona = $("query-scope-persona").value.trim() || null;
    const res = await apiFetch("/api/query", {
      method: "POST",
      body: JSON.stringify({
        question: q,
        limit: 10,
        category: scopeCat,
        year: scopeYear,
        persona: scopePersona,
      }),
    });

    $("query-answer").textContent = res.answer || "Nessuna risposta generata.";
    const badge = $("query-mode-badge");
    badge.textContent = (res.mode || "rag").toUpperCase();
    badge.className = modeBadgeClass(res.mode);

    const sqlDetails = $("query-sql-details");
    if (res.sql_used) {
      $("query-sql-code").textContent = res.sql_used;
      sqlDetails.classList.remove("hidden");
    } else {
      sqlDetails.classList.add("hidden");
    }

    const citSection = $("query-citations-section");
    const citList = $("query-citations-list");
    citList.innerHTML = "";

    if (res.citations && res.citations.length > 0) {
      citSection.classList.remove("hidden");
      res.citations.forEach((c) => {
        const card = document.createElement("div");
        card.className = "citation-card";
        card.innerHTML = `
          <div>
            <div class="citation-head">${escapeHtml(c.titolo_parlante || c.file_name)}</div>
            <div class="citation-meta">
              ${escapeHtml(c.file_name)}
              ${c.data_documento ? ` &bull; ${escapeHtml(c.data_documento)}` : ""}
              ${c.importo !== null && c.importo !== undefined ? ` &bull; ${escapeHtml(formatCurrency(c.importo))}` : ""}
            </div>
          </div>
          ${c.snippet ? `<div class="citation-snippet">${escapeHtml(c.snippet)}</div>` : ""}
          <div class="actions-cell">
            <button type="button" class="btn btn-secondary btn-sm btn-preview-doc" data-doc-id="${c.doc_id}" data-file-name="${escapeHtml(c.file_name)}">
              👁️ Anteprima
            </button>
            <button type="button" class="btn btn-secondary btn-sm btn-open-file" data-doc-id="${c.doc_id}">
              📄 Apri file
            </button>
            <button type="button" class="btn btn-secondary btn-sm btn-open-folder" data-doc-id="${c.doc_id}" title="Apri cartella contenente il file">
              📁 Cartella
            </button>
          </div>
        `;
        citList.appendChild(card);
      });
    } else {
      citSection.classList.add("hidden");
    }

    $("query-result-card").classList.remove("hidden");
  } catch (err) {
    showToast(`Errore ricerca: ${err.message}`, "error");
  } finally {
    $("query-loading").classList.add("hidden");
    $("btn-query-submit").disabled = false;
  }
}

async function openOriginalFile(docId) {
  try {
    await apiFetch(`/api/documents/${docId}/open`, { method: "POST" });
    showToast("Apertura file avviata", "success");
  } catch (err) {
    showToast(`Errore apertura file: ${err.message}`, "error");
  }
}

async function openContainingFolder(docId) {
  try {
    await apiFetch(`/api/documents/${docId}/open-folder`, { method: "POST" });
    showToast("Apertura cartella avviata", "success");
  } catch (err) {
    showToast(`Errore apertura cartella: ${err.message}`, "error");
  }
}

// =========================================================================
// Tab 2: Archivio Documenti & Modale Modifica
// =========================================================================
function statusBadge(status) {
  if (status === "ok") return '<span class="badge badge-ok">OK</span>';
  if (status === "needs_review") return '<span class="badge badge-warn">Da verificare</span>';
  if (status === "error") return '<span class="badge badge-error">Errori</span>';
  return `<span class="badge badge-category">${escapeHtml(status)}</span>`;
}

async function loadCategories() {
  try {
    const cats = await apiFetch("/api/categories");
    state.categories = cats;
    const selects = [
      $("filter-category"),
      $("export-category"),
      $("edit-categoria"),
      $("query-scope-category"),
    ];
    selects.forEach((sel) => {
      const keepFirst = sel.id !== "edit-categoria";
      sel.innerHTML = keepFirst ? '<option value="">Tutte le categorie</option>' : "";
      cats.forEach((cat) => {
        const opt = document.createElement("option");
        opt.value = cat;
        opt.textContent = cat;
        sel.appendChild(opt);
      });
    });
  } catch {
    // silenzioso
  }
}

async function loadDocuments() {
  const params = new URLSearchParams();
  const search = $("filter-search").value.trim();
  const category = $("filter-category").value;
  const year = $("filter-year").value.trim();
  const persona = $("filter-persona").value.trim();
  const status = $("filter-status").value;

  if (search) params.set("search", search);
  if (category) params.set("category", category);
  if (year) params.set("year", year);
  if (persona) params.set("persona", persona);
  if (status) params.set("status", status);
  params.set("limit", "1000");

  const tbody = $("documents-tbody");
  tbody.innerHTML = '<tr><td colspan="8" class="empty-cell">Caricamento...</td></tr>';

  try {
    const docs = await apiFetch(`/api/documents?${params.toString()}`);
    state.documents = docs;

    if (!docs.length) {
      tbody.innerHTML = '<tr><td colspan="8" class="empty-cell">Nessun documento trovato con i filtri selezionati.</td></tr>';
      return;
    }

    tbody.innerHTML = "";
    docs.forEach((doc) => {
      const tr = document.createElement("tr");
      const tagsHtml = (doc.tags || [])
        .map((t) => `<span class="tag-pill">${escapeHtml(t)}</span>`)
        .join("");

      const confPct = doc.confidenza ? `${Math.round(doc.confidenza * 100)}%` : "";
      const subText =
        doc.status === "error" && doc.error_message
          ? `<div class="doc-error-preview">⚠️ ${escapeHtml(doc.error_message)}</div>`
          : doc.sintesi
            ? `<div class="doc-sintesi-preview" title="${escapeHtml(doc.sintesi)}">${escapeHtml(doc.sintesi)}</div>`
            : "";

      tr.innerHTML = `
        <td>
          <button type="button" class="doc-title-link btn-preview-doc" data-doc-id="${doc.id}" data-file-name="${escapeHtml(doc.file_name)}">
            ${escapeHtml(doc.titolo_parlante || doc.file_name)}
          </button>
          ${subText}
          <div class="doc-meta-line">
            <span>${escapeHtml(doc.file_name)}</span>
            <span>&bull; ${escapeHtml(formatFileSize(doc.file_size))}</span>
            ${doc.ocr_used ? '<span class="mini-pill">OCR</span>' : ""}
            ${doc.manual_override ? '<span class="mini-pill">Modificato</span>' : ""}
          </div>
        </td>
        <td>
          <span class="badge badge-category">${escapeHtml(doc.categoria)}</span>
          ${doc.persona ? `<div class="list-item-sub" style="margin-top:0.25rem;">👤 ${escapeHtml(doc.persona)}</div>` : ""}
        </td>
        <td>${tagsHtml || "—"}</td>
        <td>
          <div>${escapeHtml(formatDateIT(doc.data_documento) || "—")}</div>
          ${doc.data_scadenza ? `<div class="list-item-sub" title="Data scadenza">⏰ ${escapeHtml(formatDateIT(doc.data_scadenza))}</div>` : ""}
        </td>
        <td>${escapeHtml(formatCurrency(doc.importo, doc.valuta))}</td>
        <td>
          <div>${escapeHtml(doc.beneficiario || "—")}</div>
          ${doc.causale ? `<div class="list-item-sub">${escapeHtml(doc.causale)}</div>` : ""}
        </td>
        <td>
          ${statusBadge(doc.status)}
          ${confPct ? `<span class="conf-sub">Conf. ${escapeHtml(confPct)}</span>` : ""}
        </td>
        <td class="col-actions">
          <div class="actions-cell">
            <button type="button" class="btn btn-secondary btn-sm btn-preview-doc" data-doc-id="${doc.id}" data-file-name="${escapeHtml(doc.file_name)}" data-file-path="${escapeHtml(doc.file_path)}" title="Anteprima in-app">👁️</button>
            <button type="button" class="btn btn-secondary btn-sm btn-edit-doc" data-doc-id="${doc.id}" title="Modifica rapida">✏️</button>
            ${(doc.status === "needs_review" || doc.status === "error") ? `<button type="button" class="btn btn-secondary btn-sm btn-accept-doc" data-doc-id="${doc.id}" title="Accetta così com'è (OK)">✓</button>` : ""}
            <button type="button" class="btn btn-secondary btn-sm btn-open-file" data-doc-id="${doc.id}" title="Apri file originale">📄</button>
            <button type="button" class="btn btn-secondary btn-sm btn-open-folder" data-doc-id="${doc.id}" title="Apri cartella">📁</button>
            <button type="button" class="btn btn-danger btn-sm btn-delete-doc" data-doc-id="${doc.id}" data-file-name="${escapeHtml(doc.file_name)}" data-file-path="${escapeHtml(doc.file_path)}" title="Elimina file nel cestino">🗑️</button>
          </div>
        </td>
      `;
      tbody.appendChild(tr);
    });
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="8" class="empty-cell">Errore: ${escapeHtml(err.message)}</td></tr>`;
  }
}

function openEditModal(docId) {
  const doc = state.documents.find((d) => d.id === Number(docId));
  if (!doc) return;

  $("edit-doc-id").value = doc.id;
  $("edit-titolo").value = doc.titolo_parlante || "";
  $("edit-categoria").value = doc.categoria || (state.categories[0] || "");
  $("edit-tags").value = (doc.tags || []).join(", ");
  $("edit-data-doc").value = formatDateIT(doc.data_documento || "");
  $("edit-data-scad").value = formatDateIT(doc.data_scadenza || "");
  $("edit-data-doc-picker").value =
    doc.data_documento && /^\d{4}-\d{2}-\d{2}$/.test(doc.data_documento) ? doc.data_documento : "";
  $("edit-data-scad-picker").value =
    doc.data_scadenza && /^\d{4}-\d{2}-\d{2}$/.test(doc.data_scadenza) ? doc.data_scadenza : "";
  $("edit-importo").value = doc.importo !== null && doc.importo !== undefined ? doc.importo : "";
  $("edit-valuta").value = doc.valuta || "EUR";
  $("edit-beneficiario").value = doc.beneficiario || "";
  $("edit-persona").value = doc.persona || "";
  $("edit-causale").value = doc.causale || "";
  $("edit-sintesi").value = doc.sintesi || "";

  $("edit-modal").classList.remove("hidden");
}

function closeEditModal() {
  $("edit-modal").classList.add("hidden");
}

async function saveEditModal(e) {
  e.preventDefault();
  const docId = $("edit-doc-id").value;
  const tagsRaw = $("edit-tags").value;
  const tags = tagsRaw
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean);

  const parsedDocDate = parseDateInputToISO($("edit-data-doc").value);
  if (!parsedDocDate.ok) {
    showToast(parsedDocDate.error, "error");
    return;
  }
  const parsedScadDate = parseDateInputToISO($("edit-data-scad").value);
  if (!parsedScadDate.ok) {
    showToast(parsedScadDate.error, "error");
    return;
  }

  const importoVal = $("edit-importo").value.trim();
  const payload = {
    titolo_parlante: $("edit-titolo").value.trim(),
    categoria: $("edit-categoria").value,
    tags,
    data_documento: parsedDocDate.value,
    data_scadenza: parsedScadDate.value,
    importo: importoVal === "" ? null : Number(importoVal),
    valuta: $("edit-valuta").value.trim() || "EUR",
    beneficiario: $("edit-beneficiario").value.trim() || null,
    persona: $("edit-persona").value.trim() || null,
    causale: $("edit-causale").value.trim() || null,
    sintesi: $("edit-sintesi").value.trim(),
    status: "ok",
  };

  try {
    await apiFetch(`/api/documents/${docId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
    closeEditModal();
    showToast("Documento aggiornato", "success");
    loadDocuments();
  } catch (err) {
    showToast(`Errore salvataggio: ${err.message}`, "error");
  }
}

// =========================================================================
// Tab 3: Scadenze, Duplicati & Export
// =========================================================================
async function loadExpiring() {
  const container = $("expiring-list");
  container.innerHTML = '<p class="muted-text">Caricamento...</p>';
  try {
    const docs = await apiFetch("/api/expiring?days=60");
    if (!docs.length) {
      container.innerHTML = '<p class="muted-text">Nessun documento in scadenza nei prossimi 60 giorni.</p>';
      return;
    }
    container.innerHTML = "";
    docs.forEach((doc) => {
      const item = document.createElement("div");
      item.className = "list-item-card";
      item.innerHTML = `
        <div>
          <div class="list-item-title">${escapeHtml(doc.titolo_parlante || doc.file_name)}</div>
          <div class="list-item-sub">
            Scadenza: <strong>${escapeHtml(doc.data_scadenza || "—")}</strong>
            &bull; ${escapeHtml(doc.categoria)}
            ${doc.importo !== null && doc.importo !== undefined ? ` &bull; ${escapeHtml(formatCurrency(doc.importo, doc.valuta))}` : ""}
          </div>
        </div>
        <div class="actions-cell">
          <button type="button" class="btn btn-secondary btn-sm btn-open-file" data-doc-id="${doc.id}" title="Apri file originale">📄 Apri</button>
          <button type="button" class="btn btn-secondary btn-sm btn-open-folder" data-doc-id="${doc.id}" title="Apri cartella">📁</button>
        </div>
      `;
      container.appendChild(item);
    });
  } catch (err) {
    container.innerHTML = `<p class="muted-text">Errore: ${escapeHtml(err.message)}</p>`;
  }
}

async function loadDuplicates() {
  const container = $("duplicates-list");
  container.innerHTML = '<p class="muted-text">Caricamento...</p>';
  try {
    const groups = await apiFetch("/api/duplicates");
    if (!groups.length) {
      container.innerHTML = '<p class="muted-text">Nessun duplicato rilevato.</p>';
      return;
    }
    container.innerHTML = "";
    groups.forEach((g) => {
      const files = g.files || g.documents || g.items || [];
      const hashLabel = g.file_hash ? g.file_hash.slice(0, 12) : "hash";
      const item = document.createElement("div");
      item.className = "list-item-card";
      const fileLines = files
        .map((f) => {
          const path = typeof f === "string" ? f : f.file_path || f.file_name || "";
          const name = typeof f === "string" ? f : f.file_name || path;
          const docId = typeof f === "object" ? f.id : null;
          if (!docId) return `<div>• ${escapeHtml(path)}</div>`;
          return `
            <div class="dup-file-row">
              <span title="${escapeHtml(path)}">${escapeHtml(path)}</span>
              <span class="actions-cell">
                <button type="button" class="btn btn-secondary btn-sm btn-preview-doc" data-doc-id="${docId}" data-file-name="${escapeHtml(name)}" title="Anteprima">👁️</button>
                <button type="button" class="btn btn-danger btn-sm btn-delete-doc" data-doc-id="${docId}" data-file-name="${escapeHtml(name)}" data-file-path="${escapeHtml(path)}" title="Elimina copia nel cestino">🗑️</button>
              </span>
            </div>`;
        })
        .join("");

      item.innerHTML = `
        <div style="width: 100%;">
          <div class="list-item-title">Gruppo duplicati (${files.length || g.count || "?"} file &bull; ${escapeHtml(hashLabel)}…)</div>
          <div class="list-item-sub">${fileLines || escapeHtml(JSON.stringify(g))}</div>
        </div>
      `;
      container.appendChild(item);
    });
  } catch (err) {
    container.innerHTML = `<p class="muted-text">Errore: ${escapeHtml(err.message)}</p>`;
  }
}

function handleExportCsv(e) {
  e.preventDefault();
  const params = new URLSearchParams();
  const year = $("export-year").value.trim();
  const category = $("export-category").value;
  if (year) params.set("year", year);
  if (category) params.set("category", category);
  window.location.href = `/api/export/csv?${params.toString()}`;
}

// =========================================================================
// Tab 4: Impostazioni & Hardware
// =========================================================================
function toggleProviderFields() {
  const provider = $("setting-provider").value;
  $("local-settings-group").classList.toggle("hidden", provider !== "local");
  $("gemini-settings-group").classList.toggle("hidden", provider !== "gemini");
}

async function loadSettings() {
  try {
    const s = await apiFetch("/api/settings");
    $("setting-provider").value = s.llm_provider || "local";
    $("setting-source-dir").value = s.source_dir || "";
    $("setting-local-url").value = s.local_llm_url || "";
    $("setting-local-model").value = s.local_llm_model || "";
    $("setting-gemini-key").value = s.gemini_api_key || "";
    $("setting-gemini-model").value = s.gemini_model || "";
    toggleProviderFields();
  } catch (err) {
    showToast(`Errore caricamento impostazioni: ${err.message}`, "error");
  }
}

async function saveSettings(e) {
  e.preventDefault();
  const payload = {
    llm_provider: $("setting-provider").value,
    source_dir: $("setting-source-dir").value.trim(),
    local_llm_url: $("setting-local-url").value.trim(),
    local_llm_model: $("setting-local-model").value.trim(),
    gemini_api_key: $("setting-gemini-key").value.trim(),
    gemini_model: $("setting-gemini-model").value.trim(),
  };

  try {
    await apiFetch("/api/settings", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    showToast("Impostazioni salvate con successo", "success");
  } catch (err) {
    showToast(`Errore salvataggio impostazioni: ${err.message}`, "error");
  }
}

async function loadHardware() {
  const container = $("hardware-card-body");
  container.innerHTML = '<p class="muted-text">Rilevamento in corso...</p>';
  try {
    const hw = await apiFetch("/api/hardware");
    const stats = [
      { label: "Sistema Operativo", value: hw.os_name },
      { label: "CPU Core", value: hw.cpu_cores },
      { label: "RAM", value: `${hw.ram_gb} GB` },
      { label: "GPU", value: hw.gpu_name || "Nessuna / Integrata" },
      { label: "VRAM", value: hw.vram_mb ? `${hw.vram_mb} MB` : "0 MB" },
      { label: "OCR / PDF", value: `Tesseract: ${hw.has_tesseract ? "Sì" : "No"} • pdftotext: ${hw.has_pdftotext ? "Sì" : "No"}` },
      { label: "Runtime Locali", value: `llama-server: ${hw.has_llama_server ? "Sì" : "No"} • Ollama: ${hw.has_ollama ? "Sì" : "No"}` },
      { label: "Provider Consigliato", value: hw.recommended_provider },
      { label: "Modello Locale Consigliato", value: hw.recommended_local_model },
      { label: "Worker Consigliati", value: hw.recommended_workers },
    ];

    container.innerHTML = stats
      .map(
        (st) => `
        <div class="hw-stat">
          <div class="hw-label">${escapeHtml(st.label)}</div>
          <div class="hw-value">${escapeHtml(st.value)}</div>
        </div>`
      )
      .join("");
  } catch (err) {
    container.innerHTML = `<p class="muted-text">Errore rilevamento hardware: ${escapeHtml(err.message)}</p>`;
  }
}

// =========================================================================
// Bootstrap & Event Delegation
// =========================================================================
document.addEventListener("DOMContentLoaded", async () => {
  initTabs();
  await loadCategories();
  refreshHealth();

async function deletePhysicalDocument(docId, fileName, filePath) {
  const confirmed = window.confirm(
    `Vuoi spostare nel cestino il file "${fileName}"?\n\nPercorso: ${filePath}\n\nAttenzione: il file verrà rimosso dal disco e dall'archivio.`
  );
  if (!confirmed) return;

  try {
    await apiFetch(`/api/documents/${docId}`, { method: "DELETE" });
    showToast(`File "${fileName}" spostato nel cestino`, "success");
    refreshHealth();
    if ($("tab-archive").classList.contains("active")) loadDocuments();
    if ($("tab-maintenance").classList.contains("active")) loadDuplicates();
  } catch (err) {
    showToast(`Errore eliminazione: ${err.message}`, "error");
  }
}

async function acceptSingleDocument(docId) {
  try {
    await apiFetch(`/api/documents/${docId}`, {
      method: "PATCH",
      body: JSON.stringify({ status: "ok" }),
    });
    showToast("Documento confermato come OK", "success");
    refreshHealth();
    loadDocuments();
  } catch (err) {
    showToast(`Errore conferma: ${err.message}`, "error");
  }
}

async function acceptAllNeedsReview() {
  try {
    const res = await apiFetch("/api/documents/accept-needs-review", { method: "POST" });
    $("scan-review-banner").classList.add("hidden");
    showToast(`Confermati ${res.updated || 0} documenti come OK`, "success");
    refreshHealth();
    if ($("tab-archive").classList.contains("active")) loadDocuments();
  } catch (err) {
    showToast(`Errore conferma multipla: ${err.message}`, "error");
  }
}

function openPreviewModal(docId, fileName, filePath = "") {
  const doc = state.documents.find((d) => d.id === Number(docId));
  state.previewDoc = {
    id: Number(docId),
    fileName: fileName || (doc && doc.file_name) || "Documento",
    filePath: filePath || (doc && doc.file_path) || "",
  };
  $("preview-modal-title").textContent = `Anteprima: ${state.previewDoc.fileName}`;
  const body = $("preview-modal-body");
  const lower = state.previewDoc.fileName.toLowerCase();
  const url = `/api/documents/${docId}/preview`;
  if (/\.(png|jpe?g|webp|gif|bmp)$/.test(lower)) {
    body.innerHTML = `<img src="${url}" alt="${escapeHtml(state.previewDoc.fileName)}" />`;
  } else {
    body.innerHTML = `<iframe src="${url}" title="${escapeHtml(state.previewDoc.fileName)}"></iframe>`;
  }
  $("preview-modal").classList.remove("hidden");
}

function syncQuickStatusChips(statusVal) {
  document.querySelectorAll(".quick-status-chip").forEach((chip) => {
    chip.classList.toggle("active", (chip.dataset.status || "") === (statusVal || ""));
  });
}

function jumpToArchiveStatus(statusVal) {
  document.querySelector('.tab-btn[data-tab="archive"]').click();
  $("filter-status").value = statusVal || "";
  syncQuickStatusChips(statusVal || "");
  loadDocuments();
}

function closePreviewModal() {
  $("preview-modal").classList.add("hidden");
  $("preview-modal-body").innerHTML = "";
}

async function pruneArchive() {
  try {
    const res = await apiFetch("/api/archive/prune", { method: "POST" });
    showToast(`Pulizia completata: rimossi ${res.removed || 0} record orfani`, "success");
    refreshHealth();
    if ($("tab-archive").classList.contains("active")) loadDocuments();
  } catch (err) {
    showToast(`Errore pulizia: ${err.message}`, "error");
  }
}

async function resetArchive() {
  const typed = window.prompt(
    "ATTENZIONE: questa operazione cancella TUTTI i metadati e gli indici nel database (i file su disco restano intatti).\n\nDigita RESET per confermare:"
  );
  if (typed !== "RESET") {
    if (typed !== null) showToast("Azzeramento annullato: testo di conferma non valido.", "info");
    return;
  }
  try {
    await apiFetch("/api/archive/reset", { method: "POST" });
    showToast("Archivio metadati azzerato", "success");
    refreshHealth();
    if ($("tab-archive").classList.contains("active")) loadDocuments();
  } catch (err) {
    showToast(`Errore azzeramento: ${err.message}`, "error");
  }
}

  // Scansione
  $("btn-scan-start").addEventListener("click", () => startScan({ force: false }));
  $("btn-scan-pause").addEventListener("click", pauseScan);
  $("btn-scan-retry").addEventListener("click", () => startScan({ retryNeedsReview: true }));
  $("btn-scan-force").addEventListener("click", () => {
    const ok = window.confirm(
      "Forza Riscansione non cancella il database, ma rianalizza tutti i file dall'inizio (esclusi quelli modificati manualmente) e può richiedere tempo.\n\nVuoi procedere?"
    );
    if (ok) startScan({ force: true });
  });
  connectScanEvents();

  // Banner Da verificare
  $("btn-banner-review").addEventListener("click", () => {
    $("scan-review-banner").classList.add("hidden");
    document.querySelector('.tab-btn[data-tab="archive"]').click();
    $("filter-status").value = "needs_review";
    loadDocuments();
  });
  $("btn-banner-accept-all").addEventListener("click", acceptAllNeedsReview);
  $("btn-banner-dismiss").addEventListener("click", () => {
    $("scan-review-banner").classList.add("hidden");
  });
  $("btn-accept-all-review").addEventListener("click", acceptAllNeedsReview);

  // Chat & Query
  $("query-form").addEventListener("submit", (e) => {
    e.preventDefault();
    submitQuery($("query-input").value);
  });
  document.querySelectorAll(".example-query").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("query-input").value = btn.dataset.query;
      submitQuery(btn.dataset.query);
    });
  });

  // Filtri Archivio
  const triggerArchiveReload = () => {
    clearTimeout(state.searchDebounce);
    state.searchDebounce = setTimeout(loadDocuments, 250);
  };
  $("filter-search").addEventListener("input", triggerArchiveReload);
  $("filter-year").addEventListener("input", triggerArchiveReload);
  $("filter-persona").addEventListener("input", triggerArchiveReload);
  $("filter-category").addEventListener("change", loadDocuments);
  $("filter-status").addEventListener("change", () => {
    syncQuickStatusChips($("filter-status").value);
    loadDocuments();
  });
  $("btn-archive-refresh").addEventListener("click", loadDocuments);

  document.querySelectorAll(".quick-status-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const st = chip.dataset.status || "";
      $("filter-status").value = st;
      syncQuickStatusChips(st);
      loadDocuments();
    });
  });

  document.querySelectorAll(".kpi-pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      jumpToArchiveStatus(pill.dataset.kpiStatus || "");
    });
  });

  // Modale
  $("btn-modal-close").addEventListener("click", closeEditModal);
  $("btn-modal-cancel").addEventListener("click", closeEditModal);
  $("edit-doc-form").addEventListener("submit", saveEditModal);
  $("edit-data-doc-picker").addEventListener("change", (e) => {
    if (e.target.value) $("edit-data-doc").value = formatDateIT(e.target.value);
  });
  $("edit-data-scad-picker").addEventListener("change", (e) => {
    if (e.target.value) $("edit-data-scad").value = formatDateIT(e.target.value);
  });
  $("edit-modal").addEventListener("click", (e) => {
    if (e.target === $("edit-modal")) closeEditModal();
  });

async function cleanupAllDuplicates() {
  const ok = window.confirm(
    "Vuoi spostare nel cestino tutti i file duplicati, mantenendo 1 sola copia per ciascun gruppo?\n\nI file verranno rimossi dal disco e dall'archivio."
  );
  if (!ok) return;
  try {
    const res = await apiFetch("/api/duplicates/cleanup", { method: "POST" });
    showToast(`Rimossi ${res.removed_count || 0} file duplicati`, "success");
    refreshHealth();
    loadDuplicates();
  } catch (err) {
    showToast(`Errore pulizia duplicati: ${err.message}`, "error");
  }
}

  // Manutenzione & Export
  $("btn-refresh-expiring").addEventListener("click", loadExpiring);
  $("btn-refresh-duplicates").addEventListener("click", loadDuplicates);
  $("btn-cleanup-duplicates").addEventListener("click", cleanupAllDuplicates);
  $("export-csv-form").addEventListener("submit", handleExportCsv);
  $("btn-archive-prune").addEventListener("click", pruneArchive);
  $("btn-archive-reset").addEventListener("click", resetArchive);

  // Modale Anteprima
  $("btn-preview-close").addEventListener("click", closePreviewModal);
  $("btn-preview-edit").addEventListener("click", () => {
    if (!state.previewDoc) return;
    const id = state.previewDoc.id;
    closePreviewModal();
    openEditModal(id);
  });
  $("btn-preview-open").addEventListener("click", () => {
    if (state.previewDoc) openOriginalFile(state.previewDoc.id);
  });
  $("btn-preview-delete").addEventListener("click", async () => {
    if (!state.previewDoc) return;
    const { id, fileName, filePath } = state.previewDoc;
    closePreviewModal();
    await deletePhysicalDocument(id, fileName, filePath);
  });
  $("preview-modal").addEventListener("click", (e) => {
    if (e.target === $("preview-modal")) closePreviewModal();
  });

  // Impostazioni & Hardware
  $("setting-provider").addEventListener("change", toggleProviderFields);
  $("settings-form").addEventListener("submit", saveSettings);
  $("btn-refresh-hardware").addEventListener("click", loadHardware);

  // Event delegation globale per bottoni "Apri file originale", "Modifica", "Anteprima", "Elimina"
  document.body.addEventListener("click", (e) => {
    const previewBtn = e.target.closest(".btn-preview-doc");
    if (previewBtn) {
      openPreviewModal(previewBtn.dataset.docId, previewBtn.dataset.fileName);
      return;
    }
    const acceptBtn = e.target.closest(".btn-accept-doc");
    if (acceptBtn) {
      acceptSingleDocument(acceptBtn.dataset.docId);
      return;
    }
    const deleteBtn = e.target.closest(".btn-delete-doc");
    if (deleteBtn) {
      deletePhysicalDocument(
        deleteBtn.dataset.docId,
        deleteBtn.dataset.fileName,
        deleteBtn.dataset.filePath
      );
      return;
    }
    const openBtn = e.target.closest(".btn-open-file");
    if (openBtn) {
      openOriginalFile(openBtn.dataset.docId);
      return;
    }
    const folderBtn = e.target.closest(".btn-open-folder");
    if (folderBtn) {
      openContainingFolder(folderBtn.dataset.docId);
      return;
    }
    const editBtn = e.target.closest(".btn-edit-doc");
    if (editBtn) {
      openEditModal(editBtn.dataset.docId);
    }
  });
});
