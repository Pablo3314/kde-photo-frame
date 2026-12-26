/* Marco de Fotos · asistente web
 * Habla solo con el servicio local (mismas rutas /api/...). Sin dependencias.
 */
"use strict";

(function () {
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const WEATHER_ICONS = {
    sun: "☀️", partly: "⛅", cloud: "☁️", fog: "🌫️",
    rain: "🌧️", snow: "❄️", showers: "🌦️", thunder: "⛈️",
  };
  const JOB_ACTIVE = new Set(["starting", "awaiting_oauth", "authorizing", "creating", "awaiting_pick", "importing"]);
  const JOB_TITLES = {
    idle: "Sin actividad",
    starting: "Iniciando conexión con Google Fotos…",
    awaiting_oauth: "Esperando autorización de Google",
    authorizing: "Autorizando…",
    creating: "Creando la selección de fotos…",
    awaiting_pick: "Elige las fotos en Google Fotos",
    importing: "Importando fotos al marco…",
    done: "Importación completada",
    error: "No se pudo completar la importación",
  };

  let cfg = null;            // último /api/config recibido
  let state = null;          // último /api/state recibido
  let previewPhoto = null;   // primera foto de la biblioteca (vista previa)
  let weatherData = null;    // último /api/weather
  let currentCorner = "topRight";

  let lastAppearanceRev = null;
  let lastWeatherRev = null;
  let lastLibraryRev = null;
  let jobLastState = "idle";
  let stateTimer = null;
  let pickerTimer = null;
  let stateErrorShown = false;
  let appearanceSaveTimer = null;
  let savedClearTimers = {};

  // ------------------------------------------------------------ utilidades
  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function clamp(value, min, max) {
    return Math.min(max, Math.max(min, value));
  }

  function iconFor(weather) {
    if (!weather) return "🌡️";
    const icon = weather.icon || "cloud";
    if (!weather.is_day && (icon === "sun" || icon === "partly")) return "🌙";
    return WEATHER_ICONS[icon] || "🌡️";
  }

  function fmtDateTime(ts) {
    if (!ts) return "nunca";
    try {
      return new Intl.DateTimeFormat("es-ES", {
        day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit",
      }).format(new Date(ts * 1000));
    } catch (e) { return "—"; }
  }

  function fmtRelative(ts) {
    if (!ts) return "nunca";
    const diff = Math.max(0, Date.now() / 1000 - Number(ts));
    if (diff < 45) return "hace un momento";
    if (diff < 3600) return `hace ${Math.round(diff / 60)} min`;
    if (diff < 86400) return `hace ${Math.round(diff / 3600)} h`;
    if (diff < 86400 * 7) return `hace ${Math.round(diff / 86400)} días`;
    return fmtDateTime(ts);
  }

  function fmtPhotoDate(ms) {
    if (!ms) return "sin fecha";
    try {
      const d = new Date(Number(ms));
      if (isNaN(d.getTime())) return "sin fecha";
      return new Intl.DateTimeFormat("es-ES", { day: "numeric", month: "short", year: "numeric" })
        .format(d).replace(/\.$/, "");
    } catch (e) { return "sin fecha"; }
  }

  function fmtDuration(minutes) {
    const m = Number(minutes) || 0;
    if (m % 1440 === 0 && m >= 1440) return m === 1440 ? "1 día" : `${m / 1440} días`;
    if (m % 60 === 0 && m >= 60) return m === 60 ? "1 hora" : `${m / 60} horas`;
    if (m === 1) return "1 minuto";
    if (m < 60) return `${m} minutos`;
    if (m < 1440) return `${Math.floor(m / 60)} h ${m % 60} min`;
    return `${Math.floor(m / 1440)} d ${Math.floor((m % 1440) / 60)} h`;
  }

  function isJobActive(jobState) {
    return JOB_ACTIVE.has(jobState);
  }

  let toastTimer = null;
  function toast(message, kind = "") {
    const el = $("#toast");
    if (!el) return;
    el.textContent = message;
    el.className = "toast" + (kind ? " is-" + kind : "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), kind === "error" ? 6500 : 4200);
  }

  async function api(path, { method = "GET", body, timeout = 25000 } = {}) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeout);
    try {
      const options = { method, signal: controller.signal, headers: { Accept: "application/json" } };
      if (body !== undefined) {
        options.headers["Content-Type"] = "application/json";
        options.body = JSON.stringify(body);
      }
      const res = await fetch(path, options);
      let data = null;
      try { data = await res.json(); } catch (e) { /* respuesta sin JSON */ }
      if (!res.ok) {
        let message = data && data.error;
        if (!message) message = res.status === 409 ? "Ya hay una operación en curso." : `Error ${res.status}`;
        const err = new Error(message);
        err.status = res.status;
        throw err;
      }
      return data;
    } catch (e) {
      if (e && e.name === "AbortError") throw new Error("El servicio local tardó demasiado en responder.");
      throw e;
    } finally {
      clearTimeout(timer);
    }
  }

  async function copyText(text, okMessage) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
      } else {
        const area = document.createElement("textarea");
        area.value = text;
        area.style.position = "fixed";
        area.style.opacity = "0";
        document.body.appendChild(area);
        area.select();
        document.execCommand("copy");
        area.remove();
      }
      toast(okMessage || "Copiado.", "ok");
    } catch (e) {
      toast("No se pudo copiar al portapapeles. Selecciona el texto manualmente.", "error");
    }
  }

  // ------------------------------------------------------------- pestañas
  function showTab(name, anchor, scroll = true) {
    const valid = $$(".tab").some((t) => t.dataset.tab === name);
    if (!valid) name = "status";
    $$(".tab").forEach((t) => {
      const on = t.dataset.tab === name;
      t.classList.toggle("is-active", on);
      t.setAttribute("aria-selected", on ? "true" : "false");
    });
    $$(".tab-panel").forEach((p) => p.classList.toggle("is-active", p.id === "tab-" + name));
    const hash = "#" + name + (anchor ? "/" + anchor : "");
    if (location.hash !== hash) history.replaceState(null, "", hash);
    if (anchor) {
      const el = document.getElementById(anchor);
      if (el) {
        if (el.tagName === "DETAILS") el.open = true;
        if (scroll) setTimeout(() => el.scrollIntoView({ behavior: "smooth", block: "start" }), 40);
      }
    } else if (scroll) {
      window.scrollTo(0, 0);
    }
    if (name === "appearance") updatePreview();
  }

  function parseHash() {
    const raw = decodeURIComponent((location.hash || "").replace(/^#/, ""));
    if (!raw) return { name: "status", anchor: null };
    const [first, second] = raw.split("/");
    if ($$(".tab").some((t) => t.dataset.tab === first)) return { name: first, anchor: second || null };
    const el = document.getElementById(first);
    if (el) {
      const panel = el.closest(".tab-panel");
      if (panel) return { name: panel.id.replace(/^tab-/, ""), anchor: first };
    }
    return { name: "status", anchor: null };
  }

  // ------------------------------------------------------- estado general
  async function refreshState() {
    try {
      const s = await api("/api/state", { timeout: 15000 });
      stateErrorShown = false;
      await applyState(s);
    } catch (e) {
      const pill = $("#pillSync");
      if (pill) { pill.textContent = "Servicio no disponible"; pill.className = "pill is-error"; }
      if (!stateErrorShown) { stateErrorShown = true; toast("No se pudo consultar el servicio local: " + e.message, "error"); }
      scheduleStatePoll(3000);
    }
  }

  function scheduleStatePoll(delay) {
    clearTimeout(stateTimer);
    const fast = (state && state.sync && state.sync.running) || isJobActive(jobLastState);
    stateTimer = setTimeout(async () => {
      if (document.hidden) { scheduleStatePoll(); return; }
      await refreshState();
    }, delay != null ? delay : (fast ? 1200 : 5000));
  }

  async function applyState(s) {
    const prev = state;
    state = s;
    if (prev == null) lastLibraryRev = s.library_revision;

    // Cambios hechos desde fuera (otra pestaña, CLI): recargamos lo que haga falta.
    if (lastAppearanceRev !== null && s.appearance_rev !== lastAppearanceRev) {
      reloadConfigFromServer();
    }
    if (lastWeatherRev !== null && s.weather_rev !== lastWeatherRev) {
      reloadConfigFromServer();
    }
    if (lastLibraryRev !== s.library_revision) {
      lastLibraryRev = s.library_revision;
      loadSlideshowPreview();
    }

    renderHeader();
    renderStatus();
    renderAlbums();
    renderPickerStatus();
    updateJob(s.picker.job || { state: "idle" });
    scheduleStatePoll();
  }

  async function reloadConfigFromServer() {
    try {
      const res = await api("/api/config");
      cfg = res;
      lastAppearanceRev = res.appearance_rev;
      lastWeatherRev = res.weather_rev;
      applyConfigToForms();
      updatePreview();
      if (state) renderStatus();
    } catch (e) { /* se reintentará en el siguiente ciclo */ }
  }

  function renderHeader() {
    if (!state) return;
    const photos = state.photos || 0;
    const pillPhotos = $("#pillPhotos");
    pillPhotos.textContent = `🖼️ ${photos} foto${photos === 1 ? "" : "s"}`;
    const pillSync = $("#pillSync");
    const sync = state.sync || {};
    if (sync.running) {
      pillSync.textContent = "↻ Sincronizando…";
      pillSync.className = "pill is-warn";
    } else if (sync.errors && Object.keys(sync.errors).length) {
      pillSync.textContent = `⚠ ${Object.keys(sync.errors).length} álbum(es) con errores`;
      pillSync.className = "pill is-error";
    } else if (state.last_sync) {
      pillSync.textContent = "✓ Sincronizado " + fmtRelative(state.last_sync);
      pillSync.className = "pill is-ok";
    } else {
      pillSync.textContent = "Sin sincronizar";
      pillSync.className = "pill pill-muted";
    }
    [["#btnSyncTop", "Sincronizar ahora"], ["#btnSync", "Sincronizar ahora"]].forEach(([sel, label]) => {
      const btn = $(sel);
      if (!btn) return;
      btn.disabled = !!sync.running;
      btn.innerHTML = sync.running ? '<span class="spinner mini-spin"></span> Sincronizando…' : label;
    });
    const version = $("#versionText");
    if (version) version.textContent = "v" + state.version;
  }

  function renderStatus() {
    if (!state) return;
    const albums = state.albums || [];
    $("#statPhotos").textContent = String(state.photos);
    $("#statPhotosHint").textContent = state.photos > 0
      ? "Listas para mostrarse en el marco"
      : "Añade fotos para empezar";
    $("#statShared").textContent = String(albums.length);
    $("#statAlbumsHint").textContent = albums.length
      ? `${state.shared_photos} foto${state.shared_photos === 1 ? "" : "s"} de álbumes compartidos`
      : "Ningún álbum añadido";
    $("#statPicker").textContent = String(state.picker_photos);
    $("#statPickerHint").textContent = state.picker && state.picker.connected
      ? "Google Fotos conectado"
      : "Copias locales en este equipo";
    $("#statLastSync").textContent = state.last_sync ? fmtRelative(state.last_sync) : "Nunca";
    const interval = (cfg && cfg.sync && cfg.sync.interval_minutes) || 360;
    $("#statSyncInterval").textContent = `Resincroniza cada ${fmtDuration(interval)}`;
    $("#welcomeCallout").classList.toggle("hidden", state.photos > 0);

    // tarjeta de sincronización
    const sync = state.sync || {};
    const badge = $("#syncBadge");
    const errors = sync.errors || {};
    const errorIds = Object.keys(errors);
    if (sync.running) {
      badge.textContent = "En curso";
      badge.className = "badge badge-info";
      $("#syncMessage").textContent = sync.message || "Sincronizando álbumes…";
    } else if (errorIds.length) {
      badge.textContent = "Con errores";
      badge.className = "badge badge-error";
      $("#syncMessage").textContent = `${errorIds.length} álbum${errorIds.length === 1 ? "" : "es"} no se pudo sincronizar. El resto de fotos sigue disponible.`;
    } else if (state.last_sync) {
      badge.textContent = "Al día";
      badge.className = "badge badge-ok";
      $("#syncMessage").textContent = `Última sincronización: ${fmtDateTime(state.last_sync)} (${fmtRelative(state.last_sync)}).`;
    } else if (!albums.length) {
      badge.textContent = "Sin álbumes";
      badge.className = "badge";
      $("#syncMessage").textContent = "Añade un álbum compartido o importa fotos con Picker para empezar.";
    } else {
      badge.textContent = "Pendiente";
      badge.className = "badge badge-warn";
      $("#syncMessage").textContent = "Los álbumes añadidos aún no se han sincronizado.";
    }
    const errorList = $("#syncErrors");
    errorList.innerHTML = errorIds.map((id) => {
      const album = albums.find((a) => a.id === id);
      const title = album ? album.title : id;
      return `<li><strong>${escapeHtml(title)}</strong>: ${escapeHtml(errors[id])}</li>`;
    }).join("");
    errorList.classList.toggle("hidden", !errorIds.length);

    // tarjeta de clima
    const wBadge = $("#weatherBadge");
    let wSummary = "";
    if (!state.weather_enabled) {
      wBadge.textContent = "Desactivado";
      wBadge.className = "badge";
      wSummary = "El clima está desactivado. Puedes activarlo y elegir tu ubicación en la pestaña Clima.";
    } else if (!state.weather_configured) {
      wBadge.textContent = "Falta ubicación";
      wBadge.className = "badge badge-warn";
      wSummary = "El clima está activado pero aún no tiene ubicación. Pulsa «Detectar mi ubicación» en la pestaña Clima.";
    } else if (weatherData && weatherData.available) {
      wBadge.textContent = `${weatherData.temperature}°`;
      wBadge.className = "badge badge-ok";
      const place = weatherData.place ? ` en ${weatherData.place}` : "";
      wSummary = `${iconFor(weatherData)} Ahora mismo hay ${weatherData.temperature}° y ${String(weatherData.description || "tiempo variable").toLowerCase()}${place}.`;
    } else if (weatherData && weatherData.error) {
      wBadge.textContent = "Sin datos";
      wBadge.className = "badge badge-warn";
      wSummary = "No se pudo obtener el clima: " + weatherData.error;
    } else {
      wBadge.textContent = "Activado";
      wBadge.className = "badge badge-info";
      wSummary = "El clima está activado; se consultará cuando el marco lo necesite.";
    }
    $("#weatherSummary").textContent = wSummary;

    $("#backendUrlText").textContent = state.backend_url;
    const advUrl = $("#advBackendUrl");
    if (advUrl) advUrl.textContent = state.backend_url;
  }

  // -------------------------------------------------------------- álbumes
  function renderAlbums() {
    if (!state) return;
    const albums = state.albums || [];
    const running = !!(state.sync && state.sync.running);
    const badge = $("#albumsBadge");
    badge.textContent = albums.length
      ? `${albums.length} álbum${albums.length === 1 ? "" : "es"} · ${state.shared_photos} foto${state.shared_photos === 1 ? "" : "s"}`
      : "Sin álbumes";
    $("#albumEmpty").classList.toggle("hidden", albums.length > 0);
    $("#btnAlbumAdd").disabled = false;
    $("#albumList").innerHTML = albums.map((a) => {
      const meta = [
        `<span>📷 ${a.photo_count} foto${a.photo_count === 1 ? "" : "s"}</span>`,
        `<span>Sincronizado: ${a.last_sync ? escapeHtml(fmtRelative(a.last_sync)) : "nunca"}</span>`,
      ];
      const cover = a.title ? escapeHtml(a.title.trim().charAt(0).toUpperCase() || "Á") : "Á";
      return `<div class="album-row" data-id="${escapeHtml(a.id)}">
        <div class="album-cover" aria-hidden="true">${cover}</div>
        <div class="album-main">
          <p class="album-title">${escapeHtml(a.title || "Álbum compartido")}</p>
          <div class="album-meta">${meta.join("")}</div>
          <span class="album-url" title="${escapeHtml(a.url)}">${escapeHtml(a.url)}</span>
        </div>
        <div class="album-actions">
          <button type="button" class="btn tiny ghost" data-album-action="sync" data-id="${escapeHtml(a.id)}" ${running ? "disabled" : ""}>${running ? '<span class="spinner mini-spin"></span> Sincronizando…' : "Sincronizar"}</button>
          <button type="button" class="btn tiny ghost danger" data-album-action="remove" data-id="${escapeHtml(a.id)}" ${running ? "disabled" : ""}>Quitar</button>
        </div>
        ${a.last_error ? `<div class="album-error">⚠️ ${escapeHtml(a.last_error)}</div>` : ""}
        ${a.warning ? `<div class="album-warning">ℹ️ ${escapeHtml(a.warning)}</div>` : ""}
      </div>`;
    }).join("");
  }

  async function onAlbumSubmit(ev) {
    ev.preventDefault();
    const input = $("#albumUrl");
    const errorEl = $("#albumError");
    const btn = $("#btnAlbumAdd");
    const url = input.value.trim();
    errorEl.classList.add("hidden");
    errorEl.textContent = "";
    if (!url) {
      errorEl.textContent = "Pega el enlace de un álbum compartido de Google Fotos.";
      errorEl.classList.remove("hidden");
      return;
    }
    btn.disabled = true;
    const original = btn.textContent;
    btn.innerHTML = '<span class="spinner mini-spin"></span> Añadiendo…';
    try {
      const res = await api("/api/albums", { method: "POST", body: { url } });
      input.value = "";
      toast("Álbum añadido. Leyendo las fotos…", "ok");
      await refreshState();
      if (res && res.album) scheduleStatePoll(800);
    } catch (e) {
      errorEl.textContent = e.message;
      errorEl.classList.remove("hidden");
      toast(e.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = original;
    }
  }

  async function onAlbumListClick(ev) {
    const btn = ev.target.closest("[data-album-action]");
    if (!btn || !state) return;
    const action = btn.dataset.albumAction;
    const id = btn.dataset.id;
    const album = (state.albums || []).find((a) => a.id === id);
    if (!album) return;
    if (action === "sync") {
      try {
        await api(`/api/albums/${encodeURIComponent(id)}/sync`, { method: "POST" });
        toast("Sincronizando «" + album.title + "»…");
        refreshState();
      } catch (e) { toast(e.message, "error"); }
    } else if (action === "remove") {
      const ok = window.confirm(
        `¿Quitar el álbum «${album.title}» del marco?\n\nSe quitarán sus ${album.photo_count} fotos de la biblioteca local. ` +
        "El álbum en Google Fotos no se modifica."
      );
      if (!ok) return;
      try {
        const res = await api(`/api/albums/${encodeURIComponent(id)}`, { method: "DELETE" });
        toast(`Álbum quitado (${res.photos_removed} fotos).`, "ok");
        await refreshState();
      } catch (e) { toast(e.message, "error"); }
    }
  }

  async function triggerSync() {
    try {
      await api("/api/sync", { method: "POST" });
      toast("Sincronizando todos los álbumes…");
    } catch (e) {
      if (e.status === 409) toast("Ya hay una sincronización en curso.");
      else toast(e.message, "error");
    }
    refreshState();
  }

  // ------------------------------------------------------------- picker
  function updateJob(job) {
    job = job || { state: "idle" };
    const wasActive = isJobActive(jobLastState);
    const activeNow = isJobActive(job.state);
    jobLastState = job.state;
    renderJob(job);
    ensurePickerPolling();
    if (wasActive && !activeNow) {
      if (job.state === "done") toast(job.message || "Importación completada.", "ok");
      else if (job.state === "error" && job.message !== "Selección cancelada.") toast(job.message || "La importación falló.", "error");
      refreshState();
    }
  }

  function renderJob(job) {
    const box = $("#pickerJob");
    if (!box) return;
    if (!job || job.state === "idle") {
      box.classList.add("hidden");
      return;
    }
    box.classList.remove("hidden");
    const active = isJobActive(job.state);
    box.classList.toggle("is-done", job.state === "done");
    box.classList.toggle("is-error", job.state === "error");
    $("#jobTitle").textContent = JOB_TITLES[job.state] || "Selección de fotos";
    $("#jobMessage").textContent = job.message || "";
    const spinner = $("#jobSpinner");
    spinner.classList.toggle("hidden", !active || job.state === "starting");
    spinner.classList.remove("is-static", "is-error");
    $("#btnPickerCancel").classList.toggle("hidden", !active);

    const showProgress = job.state === "importing" && Number(job.total) > 0;
    $("#jobProgressWrap").classList.toggle("hidden", !showProgress);
    const pct = showProgress ? Math.round((Number(job.imported) / Number(job.total)) * 100) : 0;
    $("#jobProgressBar").style.width = pct + "%";
    const pctEl = $("#jobPct");
    if (showProgress) {
      let text = `${job.imported} / ${job.total}`;
      if (job.skipped) text += ` · ${job.skipped} omitidas`;
      if (job.failures) text += ` · ${job.failures} con error`;
      pctEl.textContent = text;
    } else if (job.state === "done") {
      let text = `${job.imported} importada${job.imported === 1 ? "" : "s"}`;
      if (job.skipped) text += ` · ${job.skipped} omitida${job.skipped === 1 ? "" : "s"}`;
      if (job.failures) text += ` · ${job.failures} con error`;
      pctEl.textContent = text;
    } else {
      pctEl.textContent = "";
    }

    const links = $("#jobLinks");
    links.innerHTML = "";
    const addLink = (label, url) => {
      const row = document.createElement("div");
      row.className = "job-link-row";
      const a = document.createElement("a");
      a.className = "btn primary";
      a.href = url;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = label;
      const code = document.createElement("code");
      code.className = "url";
      code.textContent = url;
      code.title = url;
      const copy = document.createElement("button");
      copy.type = "button";
      copy.className = "btn tiny ghost";
      copy.textContent = "Copiar enlace";
      copy.addEventListener("click", () => copyText(url, "Enlace copiado."));
      row.append(a, code, copy);
      links.append(row);
    };
    if (job.state === "awaiting_oauth" && job.auth_url) addLink("Abrir autorización de Google", job.auth_url);
    else if (job.state === "awaiting_pick" && job.picker_url) addLink("Abrir selector de Google Fotos", job.picker_url);
    links.classList.toggle("hidden", links.children.length === 0);
  }

  function ensurePickerPolling() {
    const active = isJobActive(jobLastState);
    if (active && !pickerTimer) {
      pickerTimer = setInterval(pollPicker, 1000);
    } else if (!active && pickerTimer) {
      clearInterval(pickerTimer);
      pickerTimer = null;
    }
  }

  async function pollPicker() {
    try {
      const data = await api("/api/picker/status", { timeout: 10000 });
      if (state) {
        state.picker = Object.assign({}, state.picker || {}, data.picker);
        state.picker.job = data.job;
      }
      renderPickerStatus();
      updateJob(data.job);
    } catch (e) { /* reintentamos en el siguiente ciclo */ }
  }

  function renderPickerStatus() {
    if (!state || !cfg) return;
    const picker = state.picker || {};
    const job = picker.job || { state: "idle" };
    const jobActive = isJobActive(job.state);
    const hasClient = !!(cfg.picker && cfg.picker.has_client);
    const connected = !!picker.connected;

    const badge = $("#pickerConnBadge");
    if (connected) { badge.textContent = "Conectado"; badge.className = "badge badge-ok"; }
    else if (hasClient) { badge.textContent = "Credenciales guardadas"; badge.className = "badge badge-info"; }
    else { badge.textContent = "Sin configurar"; badge.className = "badge"; }

    $("#pickerCredsState").textContent = hasClient ? "· guardadas ✓" : "· pendientes";
    $("#pickerPickState").textContent = connected ? "· conectado ✓" : (hasClient ? "· falta autorizar" : "· falta el paso a");

    const secret = $("#pickerClientSecret");
    const hasSecret = !!(cfg.picker && cfg.picker.has_client_secret);
    secret.placeholder = hasSecret ? "••••••••••••  (guardado; déjalo vacío para no cambiarlo)" : "GOCSPX-…";
    $("#pickerSecretHint").textContent = hasSecret
      ? "Hay un secreto guardado en este equipo (permisos 0600). Escríbelo solo si quieres reemplazarlo."
      : "Se guarda solo en este equipo (permisos 0600).";

    const startBtn = $("#btnPickerStart");
    startBtn.disabled = !hasClient || jobActive;
    const hint = $("#pickerStartHint");
    if (!hasClient) hint.textContent = "Primero guarda el ID de cliente y el secreto del paso a.";
    else if (jobActive) hint.textContent = "Hay una selección en curso; termínala o cancélala antes de empezar otra.";
    else if (connected) hint.textContent = "Se abrirá el selector de Google Fotos con tu cuenta ya autorizada.";
    else hint.textContent = "Se abrirá el navegador para autorizar el acceso (solo la primera vez) y elegir las fotos.";

    $("#pickerImported").textContent = String(picker.imported != null ? picker.imported : state.picker_photos);
    $("#btnPickerClear").disabled = jobActive || !(picker.imported > 0);
    $("#btnPickerDisconnect").classList.toggle("hidden", !connected);
    $("#btnPickerDisconnect").disabled = jobActive;
    let accountText;
    if (connected) accountText = "Tu cuenta de Google está autorizada. Puedes repetir la selección cuando quieras.";
    else if (hasClient) accountText = "Credenciales guardadas; la cuenta se autoriza al pulsar «Seleccionar fotos».";
    else accountText = "Sin credenciales de Google Cloud. Sigue los pasos de la pestaña Ayuda.";
    $("#pickerAccountText").textContent = accountText;
  }

  async function onPickerCredsSubmit(ev) {
    ev.preventDefault();
    if (!cfg) return;
    const clientId = $("#pickerClientId").value.trim();
    const clientSecret = $("#pickerClientSecret").value.trim();
    if (!clientId) { toast("Introduce el ID de cliente de OAuth.", "error"); return; }
    if (!cfg.picker.has_client_secret && !clientSecret) { toast("Introduce también el secreto de cliente.", "error"); return; }
    if (clientId !== cfg.picker.client_id && !clientSecret) {
      toast("Al cambiar el ID de cliente debes introducir también el secreto.", "error");
      return;
    }
    const patch = { picker: { client_id: clientId } };
    if (clientSecret) patch.picker.client_secret = clientSecret;
    setSaved("#pickerCredsSaved", "saving");
    try {
      const res = await api("/api/config", { method: "PATCH", body: patch });
      cfg = res;
      $("#pickerClientSecret").value = "";
      applyPickerCredsInputs();
      setSaved("#pickerCredsSaved", "saved");
      toast("Credenciales guardadas.", "ok");
      await refreshState();
    } catch (e) {
      setSaved("#pickerCredsSaved", "error");
      toast(e.message, "error");
    }
  }

  function applyPickerCredsInputs() {
    if (!cfg) return;
    $("#pickerClientId").value = cfg.picker.client_id || "";
    $("#pickerClientSecret").value = "";
  }

  async function startPicker() {
    try {
      const res = await api("/api/picker/start", { method: "POST" });
      toast("Abriendo Google Fotos en el navegador…");
      if (state) {
        state.picker = Object.assign({}, state.picker || {}, { job: res.job });
      }
      updateJob(res.job);
      renderPickerStatus();
    } catch (e) { toast(e.message, "error"); }
  }

  async function cancelPicker() {
    try {
      const res = await api("/api/picker/cancel", { method: "POST" });
      updateJob(res.job);
    } catch (e) { toast(e.message, "error"); }
  }

  async function disconnectPicker() {
    const ok = window.confirm(
      "¿Desconectar Google Fotos?\n\nSe borrará la autorización guardada en este equipo. " +
      "Las fotos ya importadas se conservan y se pueden seguir viendo."
    );
    if (!ok) return;
    try {
      await api("/api/picker/disconnect", { method: "POST" });
      toast("Desconectado de Google Fotos.", "ok");
      await refreshState();
    } catch (e) { toast(e.message, "error"); }
  }

  async function clearPickerPhotos() {
    const n = (state && state.picker_photos) || 0;
    const ok = window.confirm(
      `¿Borrar las ${n} foto${n === 1 ? "" : "s"} importada${n === 1 ? "" : "s"} con Picker?\n\n` +
      "Se eliminarán también sus copias locales. Los álbumes compartidos no se tocan."
    );
    if (!ok) return;
    try {
      const res = await api("/api/picker/clear", { method: "POST" });
      toast(`Se borraron ${res.removed} foto${res.removed === 1 ? "" : "s"} importada${res.removed === 1 ? "" : "s"}.`, "ok");
      await refreshState();
    } catch (e) { toast(e.message, "error"); }
  }

  // ---------------------------------------------------------- vista previa
  async function loadSlideshowPreview() {
    try {
      const data = await api("/api/slideshow", { timeout: 15000 });
      const first = (data.photos && data.photos[0]) || null;
      lastLibraryRev = data.revision;
      const frame = $("#preview");
      if (first) {
        const photoChanged = !previewPhoto || previewPhoto.id !== first.id;
        previewPhoto = first;
        if (photoChanged) {
          const url = `${state ? state.backend_url : ""}${first.path}?w=1280`;
          const img = $("#previewImg");
          const blur = $("#previewBlur");
          const done = () => frame.classList.add("has-photo");
          const fail = () => { frame.classList.remove("has-photo"); previewPhoto = null; updatePreview(); };
          img.onload = done;
          img.onerror = fail;
          img.src = url;
          blur.src = url;
          if (img.complete && img.naturalWidth > 0) done();
        }
      } else {
        previewPhoto = null;
        frame.classList.remove("has-photo");
        $("#previewImg").removeAttribute("src");
        $("#previewBlur").removeAttribute("src");
      }
    } catch (e) { /* la vista previa no es crítica */ }
    updatePreview();
  }

  function collectAppearance() {
    const interval = parseInt($("#apInterval").value, 10);
    const dim = parseFloat($("#apDim").value);
    return {
      slide_interval: Number.isFinite(interval) ? clamp(interval, 5, 3600) : 20,
      transition: $("#apTransition").value,
      fit_mode: $("#apFit").value,
      show_clock: $("#apShowClock").checked,
      show_date: $("#apShowDate").checked,
      show_weather: $("#apShowWeather").checked,
      show_photo_info: $("#apShowPhotoInfo").checked,
      use_24h: $("#apUse24h").checked,
      clock_corner: currentCorner,
      shuffle: $("#apShuffle").checked,
      dim: Number.isFinite(dim) ? dim : 0.35,
    };
  }

  function updateRangeFill(el) {
    const min = Number(el.min) || 0;
    const max = Number(el.max) || 100;
    const pct = clamp(((Number(el.value) - min) / (max - min)) * 100, 0, 100);
    el.style.setProperty("--fill", pct + "%");
  }

  function updatePreview() {
    if (!cfg) return;
    const a = collectAppearance();
    const frame = $("#preview");
    const img = $("#previewImg");

    let mode = a.fit_mode;
    if (mode === "auto") {
      const pw = previewPhoto && previewPhoto.width;
      const ph = previewPhoto && previewPhoto.height;
      if (pw && ph && frame.clientWidth > 0 && frame.clientHeight > 0) {
        const photoAspect = pw / ph;
        const frameAspect = frame.clientWidth / frame.clientHeight;
        mode = Math.abs(photoAspect - frameAspect) / frameAspect < 0.08 ? "cover" : "contain";
      } else {
        mode = "cover";
      }
    }
    const contain = mode === "contain";
    frame.classList.toggle("show-blur", contain && !!previewPhoto);
    frame.classList.toggle("no-blur", !contain && !!previewPhoto);
    img.classList.toggle("is-contain", contain);
    $("#previewDim").style.opacity = String(a.dim);

    const clock = $("#previewClock");
    clock.className = "preview-clock corner-" + a.clock_corner;
    const showWeather = a.show_weather && cfg.weather.enabled;
    const anyClock = a.show_clock || a.show_date || showWeather;
    if (anyClock) {
      $("#previewTime").style.display = a.show_clock ? "" : "none";
      $("#previewDate").style.display = a.show_date ? "" : "none";
      $("#previewWeather").style.display = showWeather ? "" : "none";
      if (showWeather) {
        if (weatherData && weatherData.available) {
          $("#previewWeather").textContent =
            `${iconFor(weatherData)} ${Math.round(weatherData.temperature)}° ${weatherData.description}`;
        } else {
          $("#previewWeather").textContent = "🌡️ Clima";
        }
      }
    }
    clock.style.display = anyClock ? "" : "none";

    const info = $("#previewInfo");
    info.style.display = a.show_photo_info ? "" : "none";
    if (previewPhoto) {
      const album = previewPhoto.album || (previewPhoto.provider === "picker" ? "Google Fotos" : "Marco de Fotos");
      info.textContent = `${album} · ${fmtPhotoDate(previewPhoto.date)}`;
    } else {
      info.textContent = "Mi álbum · 25 dic 2026";
    }

    const weatherHint = $("#apWeatherHint");
    if (cfg.weather.enabled) {
      const place = cfg.weather.place || ((cfg.weather.latitude != null) ? "ubicación configurada" : "sin ubicación");
      weatherHint.textContent = `Clima activado (${place}).`;
    } else {
      weatherHint.textContent = "Requiere activarlo en la pestaña Clima.";
    }
    tickClock();
  }

  function tickClock() {
    if (!cfg) return;
    const a = {
      use_24h: $("#apUse24h") ? $("#apUse24h").checked : cfg.appearance.use_24h,
    };
    const now = new Date();
    let time;
    try {
      time = new Intl.DateTimeFormat("es-ES", a.use_24h
        ? { hour: "2-digit", minute: "2-digit", hourCycle: "h23" }
        : { hour: "numeric", minute: "2-digit", hour12: true }).format(now);
    } catch (e) { time = now.toTimeString().slice(0, 5); }
    const date = new Intl.DateTimeFormat("es-ES", { weekday: "long", day: "numeric", month: "long" }).format(now);
    const timeEl = $("#previewTime");
    const dateEl = $("#previewDate");
    if (timeEl) timeEl.textContent = time;
    if (dateEl) dateEl.textContent = date.charAt(0).toUpperCase() + date.slice(1);
  }

  function applyAppearanceInputs() {
    const a = cfg.appearance;
    currentCorner = a.clock_corner;
    const range = $("#apIntervalRange");
    const number = $("#apInterval");
    number.value = String(a.slide_interval);
    range.value = String(Math.min(Math.max(a.slide_interval, 5), 300));
    updateRangeFill(range);
    $("#apTransition").value = a.transition;
    $("#apFit").value = a.fit_mode;
    $("#apShowClock").checked = a.show_clock;
    $("#apShowDate").checked = a.show_date;
    $("#apShowWeather").checked = a.show_weather;
    $("#apShowPhotoInfo").checked = a.show_photo_info;
    $("#apUse24h").checked = a.use_24h;
    $("#apShuffle").checked = a.shuffle;
    const dim = $("#apDim");
    dim.value = String(a.dim);
    updateRangeFill(dim);
    $("#apDimOut").textContent = Math.round(a.dim * 100) + " %";
    $$(".corner-btn").forEach((b) => b.classList.toggle("is-active", b.dataset.corner === a.clock_corner));
  }

  function onAppearanceChanged() {
    const range = $("#apIntervalRange");
    const number = $("#apInterval");
    const dim = $("#apDim");
    updateRangeFill(range);
    updateRangeFill(dim);
    $("#apDimOut").textContent = Math.round(parseFloat(dim.value) * 100) + " %";
    updatePreview();
    setSaved("#apSaved", "saving");
    clearTimeout(appearanceSaveTimer);
    appearanceSaveTimer = setTimeout(saveAppearance, 350);
  }

  async function saveAppearance() {
    if (!cfg) return;
    const patch = collectAppearance();
    try {
      const res = await api("/api/config", { method: "PATCH", body: { appearance: patch } });
      cfg = res;
      lastAppearanceRev = res.appearance_rev;
      if (state) { state.appearance = res.appearance; state.appearance_rev = res.appearance_rev; }
      setSaved("#apSaved", "saved");
    } catch (e) {
      setSaved("#apSaved", "error");
      toast("No se pudo guardar la apariencia: " + e.message, "error");
    }
  }

  // ---------------------------------------------------------------- clima
  function applyWeatherInputs() {
    const w = cfg.weather;
    $("#weatherEnabled").checked = !!w.enabled;
    $("#weatherLat").value = w.latitude != null ? String(w.latitude) : "";
    $("#weatherLon").value = w.longitude != null ? String(w.longitude) : "";
    $("#weatherPlace").value = w.place || "";
  }

  async function loadWeather(force = false) {
    try {
      weatherData = await api("/api/weather" + (force ? "?force=1" : ""), { timeout: 20000 });
    } catch (e) {
      weatherData = { enabled: !!(cfg && cfg.weather.enabled), available: false, error: e.message };
    }
    renderWeatherNow();
    updatePreview();
    if (state) renderStatus();
  }

  function renderWeatherNow() {
    const box = $("#weatherNow");
    if (!box || !cfg) return;
    if (!cfg.weather.enabled) {
      box.innerHTML = '<div class="weather-placeholder">El clima está desactivado. Actívalo a la izquierda y elige una ubicación para ver el tiempo actual.</div>';
      return;
    }
    if (weatherData && weatherData.available) {
      const place = weatherData.place || cfg.weather.place || "";
      const sub = [];
      if (weatherData.apparent != null) sub.push(`Sensación de ${Math.round(weatherData.apparent)}°`);
      if (weatherData.updated) sub.push("Actualizado " + new Intl.DateTimeFormat("es-ES", { hour: "2-digit", minute: "2-digit" }).format(new Date(weatherData.updated * 1000)));
      box.innerHTML = `<div class="weather-card">
        <div class="weather-icon" aria-hidden="true">${iconFor(weatherData)}</div>
        <div>
          <div class="weather-temp">${Math.round(weatherData.temperature)}°</div>
          <div class="weather-desc">${escapeHtml(weatherData.description || "Tiempo variable")}</div>
          <div class="weather-sub">${escapeHtml(place)}${sub.length ? " · " + escapeHtml(sub.join(" · ")) : ""}</div>
        </div>
      </div>`;
      return;
    }
    const msg = (weatherData && weatherData.error) || "Sin datos del clima.";
    const noCoords = cfg.weather.latitude == null || cfg.weather.longitude == null;
    const extra = noCoords
      ? " Pulsa «Detectar mi ubicación» o escribe las coordenadas y guarda."
      : "";
    box.innerHTML = `<div class="weather-error">No se pudo obtener el clima: ${escapeHtml(msg)}.${extra}</div>`;
  }

  async function saveWeather() {
    if (!cfg) return;
    const latRaw = $("#weatherLat").value.trim();
    const lonRaw = $("#weatherLon").value.trim();
    const lat = latRaw === "" ? null : Number(latRaw);
    const lon = lonRaw === "" ? null : Number(lonRaw);
    if ((lat === null) !== (lon === null)) { toast("Indica latitud y longitud, o deja ambas vacías.", "error"); return; }
    if (lat !== null && (!Number.isFinite(lat) || lat < -90 || lat > 90)) { toast("La latitud debe estar entre -90 y 90.", "error"); return; }
    if (lon !== null && (!Number.isFinite(lon) || lon < -180 || lon > 180)) { toast("La longitud debe estar entre -180 y 180.", "error"); return; }
    const enabled = $("#weatherEnabled").checked;
    if (enabled && lat === null) {
      toast("Para mostrar el clima pulsa «Detectar mi ubicación» o escribe las coordenadas.", "error");
      return;
    }
    const weather = {
      enabled,
      latitude: lat,
      longitude: lon,
      place: $("#weatherPlace").value.trim().slice(0, 120),
    };
    setSaved("#weatherSaved", "saving");
    try {
      const res = await api("/api/config", { method: "PATCH", body: { weather } });
      cfg = res;
      lastWeatherRev = res.weather_rev;
      if (state) {
        state.weather_enabled = !!res.weather.enabled;
        state.weather_rev = res.weather_rev;
        state.weather_configured = !!(res.weather.enabled && res.weather.latitude != null && res.weather.longitude != null);
      }
      setSaved("#weatherSaved", "saved");
      updatePreview();
      await loadWeather(enabled && lat !== null);
      if (!enabled) toast("Clima desactivado.");
      else toast("Preferencias del clima guardadas.", "ok");
    } catch (e) {
      setSaved("#weatherSaved", "error");
      toast(e.message, "error");
    }
  }

  async function locateWeather() {
    const btn = $("#btnWeatherLocate");
    const hint = $("#weatherLocateHint");
    const original = btn.textContent;
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner mini-spin"></span> Detectando…';
    hint.textContent = "Consultando tu ubicación aproximada…";
    try {
      const r = await api("/api/weather/locate", { method: "POST", timeout: 25000 });
      $("#weatherLat").value = Number(r.latitude).toFixed(4);
      $("#weatherLon").value = Number(r.longitude).toFixed(4);
      $("#weatherPlace").value = r.place || "";
      $("#weatherEnabled").checked = true;
      hint.textContent = "Ubicación estimada por IP. Puedes ajustar las coordenadas a mano.";
      toast(`Ubicación estimada: ${r.place || "coordenadas obtenidas"}.`, "ok");
      await saveWeather();
    } catch (e) {
      hint.textContent = "No se pudo detectar la ubicación. Escribe las coordenadas a mano.";
      toast(e.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = original;
    }
  }

  // ------------------------------------------------------------- avanzado
  function applyAdvancedInputs() {
    $("#advSyncInterval").value = String(cfg.sync.interval_minutes);
    $("#advCacheMb").value = String(cfg.cache.max_mb);
  }

  async function saveAdvanced(kind) {
    if (!cfg) return;
    let patch;
    if (kind === "sync") {
      const value = parseInt($("#advSyncInterval").value, 10);
      if (!Number.isFinite(value) || value < 5 || value > 10080) {
        toast("El intervalo debe estar entre 5 y 10080 minutos.", "error");
        applyAdvancedInputs();
        return;
      }
      patch = { sync: { interval_minutes: value } };
    } else {
      const value = parseInt($("#advCacheMb").value, 10);
      if (!Number.isFinite(value) || value < 64 || value > 102400) {
        toast("La caché debe estar entre 64 y 102400 MB.", "error");
        applyAdvancedInputs();
        return;
      }
      patch = { cache: { max_mb: value } };
    }
    setSaved("#advSaved", "saving");
    try {
      const res = await api("/api/config", { method: "PATCH", body: patch });
      cfg = res;
      applyAdvancedInputs();
      setSaved("#advSaved", "saved");
      toast(kind === "sync" ? "Intervalo de sincronización guardado." : "Tamaño de caché guardado.", "ok");
      refreshState();
    } catch (e) {
      setSaved("#advSaved", "error");
      toast(e.message, "error");
      applyAdvancedInputs();
    }
  }

  // ------------------------------------------------------------ guardado
  function setSaved(selector, kind) {
    const el = $(selector);
    if (!el) return;
    clearTimeout(savedClearTimers[selector]);
    el.classList.remove("is-saving", "is-saved", "is-error");
    if (kind === "saving") { el.textContent = "Guardando…"; el.classList.add("is-saving"); }
    else if (kind === "saved") {
      el.textContent = "Guardado ✓";
      el.classList.add("is-saved");
      savedClearTimers[selector] = setTimeout(() => { el.textContent = ""; el.classList.remove("is-saved"); }, 2600);
    } else if (kind === "error") { el.textContent = "No se pudo guardar"; el.classList.add("is-error"); }
    else { el.textContent = ""; }
  }

  function applyConfigToForms() {
    if (!cfg) return;
    applyPickerCredsInputs();
    applyAppearanceInputs();
    applyWeatherInputs();
    applyAdvancedInputs();
  }

  // ------------------------------------------------------------- acciones
  async function openFrame(fullscreen) {
    try {
      await api("/api/frame/open", { method: "POST", body: { fullscreen: !!fullscreen } });
      toast("Abriendo el marco" + (fullscreen ? " a pantalla completa" : " en una ventana") + "…", "ok");
    } catch (e) {
      toast("No se pudo abrir el marco: " + e.message, "error");
    }
  }

  function bindEvents() {
    // pestañas y navegación interna
    $$(".tab").forEach((t) => t.addEventListener("click", () => showTab(t.dataset.tab)));
    document.addEventListener("click", (ev) => {
      const go = ev.target.closest("[data-goto]");
      if (go) { showTab(go.dataset.goto, go.dataset.anchor || null); }
    });
    window.addEventListener("hashchange", () => {
      const t = parseHash();
      showTab(t.name, t.anchor, false);
      if (t.anchor) {
        const el = document.getElementById(t.anchor);
        if (el) { if (el.tagName === "DETAILS") el.open = true; el.scrollIntoView({ behavior: "smooth", block: "start" }); }
      }
    });

    // cabecera
    $("#btnSyncTop").addEventListener("click", triggerSync);
    $("#btnSync").addEventListener("click", triggerSync);
    $("#btnOpenFrameTop").addEventListener("click", () => openFrame(true));
    $("#btnOpenFrame").addEventListener("click", () => openFrame(true));
    $("#btnOpenWindow").addEventListener("click", () => openFrame(false));
    $("#btnPreviewOpen").addEventListener("click", () => openFrame(true));

    // álbumes
    $("#albumForm").addEventListener("submit", onAlbumSubmit);
    $("#albumList").addEventListener("click", onAlbumListClick);

    // picker
    $("#pickerCredsForm").addEventListener("submit", onPickerCredsSubmit);
    $("#btnCopyRedirect").addEventListener("click", () => {
      const uri = (state && state.backend_url ? state.backend_url : "http://127.0.0.1:8765") + "/oauth/callback";
      copyText(uri, "URI copiada.");
    });
    $("#btnPickerStart").addEventListener("click", startPicker);
    $("#btnPickerCancel").addEventListener("click", cancelPicker);
    $("#btnPickerDisconnect").addEventListener("click", disconnectPicker);
    $("#btnPickerClear").addEventListener("click", clearPickerPhotos);

    // apariencia
    const range = $("#apIntervalRange");
    const number = $("#apInterval");
    range.addEventListener("input", () => {
      number.value = range.value;
      onAppearanceChanged();
    });
    number.addEventListener("change", () => {
      const value = clamp(parseInt(number.value, 10) || 20, 5, 3600);
      number.value = String(value);
      range.value = String(Math.min(value, 300));
      onAppearanceChanged();
    });
    ["#apTransition", "#apFit", "#apShowClock", "#apShowDate", "#apShowWeather",
      "#apShowPhotoInfo", "#apUse24h", "#apShuffle"].forEach((sel) => {
      $(sel).addEventListener("change", onAppearanceChanged);
    });
    $("#apDim").addEventListener("input", onAppearanceChanged);
    $$(".corner-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        currentCorner = btn.dataset.corner;
        $$(".corner-btn").forEach((b) => b.classList.toggle("is-active", b === btn));
        onAppearanceChanged();
      });
    });

    // clima
    $("#weatherEnabled").addEventListener("change", saveWeather);
    $("#btnWeatherSave").addEventListener("click", saveWeather);
    $("#btnWeatherLocate").addEventListener("click", locateWeather);
    $("#btnWeatherRefresh").addEventListener("click", async () => {
      if (!cfg.weather.enabled) { toast("El clima está desactivado.", "error"); return; }
      if (cfg.weather.latitude == null || cfg.weather.longitude == null) { toast("Primero elige una ubicación.", "error"); return; }
      await loadWeather(true);
      toast("Clima actualizado.");
    });

    // avanzado
    $("#advSyncInterval").addEventListener("change", () => saveAdvanced("sync"));
    $("#advCacheMb").addEventListener("change", () => saveAdvanced("cache"));

    // teclado: Esc dentro de inputs numéricos revierte al valor guardado
    window.addEventListener("resize", () => { if (cfg) updatePreview(); });
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) refreshState();
    });
  }

  // ------------------------------------------------------------------ init
  async function init() {
    bindEvents();
    const tab = parseHash();
    try {
      cfg = await api("/api/config");
      lastAppearanceRev = cfg.appearance_rev;
      lastWeatherRev = cfg.weather_rev;
      applyConfigToForms();
      updatePreview();
      await Promise.all([loadSlideshowPreview(), refreshState(), loadWeather()]);
      updatePreview();
      tickClock();
    } catch (e) {
      toast("No se pudo cargar la configuración del servicio: " + e.message, "error");
    }
    setInterval(() => { if (!document.hidden) tickClock(); }, 1000);
    showTab(tab.name, tab.anchor, false);
    if (tab.anchor) {
      const el = document.getElementById(tab.anchor);
      if (el) { if (el.tagName === "DETAILS") el.open = true; setTimeout(() => el.scrollIntoView({ block: "start" }), 120); }
    }
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
