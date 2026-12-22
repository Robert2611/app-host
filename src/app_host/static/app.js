// Frontend of app-host: overview, one page per app, adding an app.
//
// Every value from the server is put into the page as text (textContent,
// element properties), never as HTML. There is no innerHTML in this file.
"use strict";

const REFRESH_MS = 15000;
const JOB_POLL_MS = 1000;
let refreshTimer = null;

// --- small helpers

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node) node[key] = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function formatTime(text) {
  if (!text) return "–";
  const date = new Date(text);
  return isNaN(date) ? text : date.toLocaleString("de-DE");
}

function formatSize(bytes) {
  if (bytes === null || bytes === undefined) return "–";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function ruleText(rule) {
  if (!rule) return "unbekannt";
  if (rule.schedule === "on_change") return `Bei Änderung (Ruhe ${rule.quiet}, spätestens nach ${rule.max_delay})`;
  if (rule.schedule === "daily") return `Täglich um ${rule.time} Uhr, wenn sich etwas geändert hat`;
  if (rule.schedule === "manual") return "Nur von Hand";
  return rule.schedule;
}

const REASONS = { on_change: "Änderung", daily: "täglich", retry: "neuer Versuch", manual: "von Hand", update: "vor Update" };

class ApiError extends Error {}

async function api(method, path, body) {
  const options = { method, headers: {} };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  const type = response.headers.get("Content-Type") || "";
  const data = type.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) {
    const message = data && data.error ? data.error : `Fehler ${response.status}`;
    throw new ApiError(typeof message === "string" ? message : JSON.stringify(message));
  }
  return data;
}

function showError(container, error) {
  container.replaceChildren(el("div", { class: "problem", role: "alert", text: error.message || String(error) }));
}

// --- jobs: start, then poll and show the progress

async function runJob(container, start, onDone) {
  container.replaceChildren();
  let job;
  try {
    job = await start();
  } catch (error) {
    showError(container, error);
    return null;
  }
  while (true) {
    renderJob(container, job);
    if (job.status !== "running") break;
    await new Promise((resolve) => setTimeout(resolve, JOB_POLL_MS));
    try {
      job = await api("GET", `/api/jobs/${encodeURIComponent(job.id)}`);
    } catch (error) {
      showError(container, error);
      return null;
    }
  }
  if (onDone) onDone(job);
  return job;
}

function renderJob(container, job) {
  const box = el("div", { class: "job", "data-job-status": job.status });
  const title = job.status === "running" ? "Läuft …" : job.status === "done" ? "Fertig" : "Fehlgeschlagen";
  box.append(el("strong", { class: job.status === "failed" ? "bad" : job.status === "done" ? "ok" : "", text: title }));
  if (job.steps.length) box.append(el("ol", {}, job.steps.map((step) => el("li", { text: step }))));
  if (job.error) box.append(el("div", { class: "problem", role: "alert", text: job.error }));
  if (job.result && job.result.message) box.append(el("p", { text: job.result.message }));
  const output = job.output || (job.result && job.result.log);
  if (output) box.append(el("details", {}, el("summary", { text: "Ausgabe" }), el("pre", { text: output })));
  container.replaceChildren(box);
}

// --- routing: the server returns the same page for /, /add and /apps/<name>

function navigate(path) {
  history.pushState(null, "", path);
  route();
}

document.addEventListener("click", (event) => {
  const link = event.target.closest("a[data-link]");
  if (link && !event.ctrlKey && !event.metaKey) {
    event.preventDefault();
    navigate(link.getAttribute("href"));
  }
});
window.addEventListener("popstate", route);

function route() {
  clearInterval(refreshTimer);
  const view = document.getElementById("view");
  const path = location.pathname;
  const appMatch = path.match(/^\/apps\/([a-z][a-z0-9-]*)$/);
  if (path === "/add") showAdd(view);
  else if (appMatch) showApp(view, appMatch[1]);
  else showOverview(view);
  loadStatus();
}

async function loadStatus() {
  const warning = document.getElementById("global-warning");
  try {
    const status = await api("GET", "/api/status");
    document.getElementById("own-version").textContent = status.version ? `Version ${status.version}` : "";
    warning.replaceChildren(
      status.nas_mounted ? "" : el("div", {
        class: "problem", role: "alert",
        text: "Das NAS ist nicht eingebunden. Es werden keine Sicherungen angelegt.",
      }),
      status.nas_mounted && status.config_backup_error ? el("div", {
        class: "problem", role: "alert",
        text: `Sicherung der Konfiguration fehlgeschlagen: ${status.config_backup_error}`,
      }) : "",
    );
  } catch (error) {
    showError(warning, error);
  }
}

// --- overview

async function showOverview(view) {
  document.title = "app-host";
  const table = el("div", {}, el("p", { class: "muted", text: "Lädt …" }));
  view.replaceChildren(
    el("div", { class: "row" }, el("h1", { text: "Apps" }), el("a", { href: "/add", "data-link": true }, el("button", { class: "primary", text: "App aufnehmen" }))),
    table,
    renderSelf(),
  );
  const load = async () => {
    try {
      renderOverview(table, await api("GET", "/api/apps"));
    } catch (error) {
      showError(table, error);
    }
  };
  await load();
  refreshTimer = setInterval(load, REFRESH_MS);
}

// --- app-host itself

const RESTART_POLL_MS = 2000;
const RESTART_TIMEOUT_MS = 300000;

function renderSelf() {
  const section = el("section", { id: "self" }, el("h2", { text: "app-host" }));
  const info = el("div", {}, el("p", { class: "muted", text: "Lädt …" }));
  const job = el("div");
  section.append(info, job);
  const show = async () => {
    let state;
    try {
      state = await api("GET", "/api/self");
    } catch (error) {
      showError(info, error);
      return;
    }
    const latest = el("div");
    const buttons = el("div", { class: "row" });
    info.replaceChildren(el("p", { text: `Installiert: Version ${state.version || "unbekannt"}` }), latest, buttons);
    if (state.editable) {
      latest.append(el("p", { class: "muted", text: "Aus einem Checkout installiert: Updates kommen über git." }));
      return;
    }
    const start = (previous) => runJob(job, () => api("POST", "/api/self/update", { previous }), (done) => {
      if (done.status === "done") waitForRestart(job, done.result.version);
    });
    const search = el("button", { text: "Nach Update suchen", onclick: async () => {
      search.disabled = true;
      try {
        const release = await api("GET", "/api/self/latest");
        if (!release.newer) {
          latest.replaceChildren(el("p", { class: "ok", text: `Version ${release.version} ist die neueste.` }));
          return;
        }
        latest.replaceChildren(el("p", {}, `Version ${release.version} verfügbar. `,
          el("button", { class: "primary", text: `Version ${release.version} installieren`, onclick: () => start(false) })));
      } catch (error) {
        showError(latest, error);
      } finally {
        search.disabled = false;
      }
    } });
    buttons.append(search);
    if (state.previous_version) {
      buttons.append(el("button", { text: `Version ${state.previous_version} wiederherstellen`, onclick: () => {
        if (confirm(`Zurück zu Version ${state.previous_version}?`)) start(true);
      } }));
    }
  };
  show();
  return section;
}

async function waitForRestart(container, version) {
  const note = el("p", { class: "muted", text: `app-host startet mit Version ${version} neu …` });
  container.append(note);
  const until = Date.now() + RESTART_TIMEOUT_MS;
  while (Date.now() < until) {
    await new Promise((resolve) => setTimeout(resolve, RESTART_POLL_MS));
    try {
      const status = await api("GET", "/api/status");
      if (status.version === version) {
        location.reload();
        return;
      }
    } catch (error) {
      // not up again yet
    }
  }
  note.replaceChildren(el("span", { class: "bad", text: "app-host meldet sich nicht mit der neuen Version. Bitte den Dienst prüfen (systemctl status app-host)." }));
}

function runningText(running) {
  if (running === true) return el("span", { class: "ok", text: "läuft" });
  if (running === false) return el("span", { class: "bad", text: "gestoppt" });
  return el("span", { class: "muted", text: "unbekannt" });
}

function renderOverview(container, apps) {
  if (!apps.length) {
    container.replaceChildren(el("p", { text: "Noch keine App aufgenommen." }));
    return;
  }
  const rows = apps.map((app) => el("tr", { "data-app": app.name },
    el("td", {}, el("a", { href: `/apps/${app.name}`, "data-link": true, text: app.title }), el("div", { class: "muted", text: app.name })),
    el("td", {}, runningText(app.running)),
    el("td", {}, app.installed_version, app.update_available ? [" ", el("span", { class: "badge", text: `${app.latest_version} verfügbar` })] : ""),
    el("td", {}, formatTime(app.last_backup_at), el("div", { class: "muted", text: app.backup_rule_source === "custom" ? "eigene Regel" : "Standard der App" })),
    el("td", {}, app.problems.length
      ? el("ul", { class: "problems-inline" }, app.problems.map((p) => el("li", { text: p.message })))
      : el("span", { class: "ok", text: "keine" })),
  ));
  container.replaceChildren(el("section", {}, el("table", {},
    el("thead", {}, el("tr", {}, ["App", "Status", "Version", "Letzte Sicherung", "Fehler"].map((h) => el("th", { text: h })))),
    el("tbody", {}, rows))));
}

// --- one app

async function showApp(view, name) {
  let details;
  try {
    details = await api("GET", `/api/apps/${name}`);
  } catch (error) {
    showError(view, error);
    return;
  }
  document.title = `${details.title} – app-host`;
  const parts = {
    head: el("div"), problems: el("div"), version: el("section"), backup: el("section"), log: el("section"),
  };
  view.replaceChildren(parts.head, parts.problems, parts.version, parts.backup, parts.log);
  const reload = async () => {
    // the same object: the sections keep a reference to it
    Object.assign(details, await api("GET", `/api/apps/${name}`));
    renderHead(parts, details);
    renderBackups(parts.backup.querySelector("[data-backups]"), details, name);
    await renderLog(parts.log, name);
  };
  renderHead(parts, details);
  renderVersion(parts.version, details, name, reload);
  renderBackup(parts.backup, details, name, reload);
  renderLog(parts.log, name);
  refreshTimer = setInterval(() => reload().catch(() => {}), REFRESH_MS);
}

function renderHead(parts, details) {
  const appUrl = `${location.protocol}//${location.hostname}:${details.port}/`;
  parts.head.replaceChildren(
    el("h1", { text: details.title }),
    el("div", { class: "row" },
      runningText(details.running),
      el("span", { text: `Version ${details.installed_version}` }),
      details.update_available ? el("span", { class: "badge", text: `${details.latest_version} verfügbar` }) : "",
      el("a", { href: appUrl, target: "_blank", rel: "noopener", text: `App öffnen (Port ${details.port})` })),
  );
  parts.problems.replaceChildren(...details.problems.map((p) => el("div", { class: "problem", role: "alert", "data-problem": p.kind, text: p.message })));
}

function settingsFields(settings) {
  return settings.map((setting) => el("div", {},
    el("label", { for: `setting-${setting.name}`, text: setting.label }),
    el("input", { id: `setting-${setting.name}`, name: setting.name, type: setting.secret ? "password" : "text", autocomplete: "off", required: true })));
}

function collectValues(container) {
  const values = {};
  for (const input of container.querySelectorAll("input[name]")) values[input.name] = input.value;
  return values;
}

function renderVersion(section, details, name, reload) {
  const select = el("select", { id: "version-select", "aria-label": "Version" }, el("option", { text: "Lädt …" }));
  const button = el("button", { class: "primary", text: "Installieren", disabled: true });
  const extra = el("div");
  const progress = el("div");
  const auto = el("input", { type: "checkbox", id: "auto-update", checked: details.auto_update });
  let versions = [];

  const install = async (values = {}) => {
    const chosen = versions.find((v) => v.version === select.value);
    if (!chosen) return;
    if (chosen.older && !confirm(
      `Version ${chosen.version} ist älter als die installierte Version ${details.installed_version}. ` +
      "Die ältere Version kommt mit den Daten der neueren eventuell nicht zurecht. Trotzdem installieren?")) return;
    button.disabled = true;
    extra.replaceChildren();
    await runJob(progress, () => api("POST", `/api/apps/${name}/update`, { version: chosen.version, values }), async (job) => {
      button.disabled = false;
      if (job.result && job.result.needs_settings) {
        const fields = el("div", {}, el("p", { text: `Version ${chosen.version} braucht neue Einstellungen:` }), settingsFields(job.result.needs_settings));
        extra.replaceChildren(fields, el("button", { class: "primary", text: "Mit diesen Einstellungen installieren", onclick: () => install(collectValues(fields)) }));
      }
      await reload().catch(() => {});
      await loadVersions();
    });
  };

  const loadVersions = async () => {
    try {
      const data = await api("GET", `/api/apps/${name}/versions`);
      versions = data.versions;
      select.replaceChildren(...versions.map((v) => el("option", {
        value: v.version,
        text: v.version + (v.installed ? " (installiert)" : v.older ? " (älter)" : ""),
      })));
      const newest = versions[0];
      if (newest) select.value = newest.version;
      button.disabled = versions.length === 0;
    } catch (error) {
      select.replaceChildren(el("option", { text: "nicht verfügbar" }));
      showError(extra, error);
    }
  };

  auto.addEventListener("change", async () => {
    try {
      await api("PUT", `/api/apps/${name}/settings`, { auto_update: auto.checked, backup_override: details.backup_override });
      details.auto_update = auto.checked;
    } catch (error) {
      auto.checked = !auto.checked;
      showError(progress, error);
    }
  });

  button.addEventListener("click", () => install());
  section.replaceChildren(
    el("h2", { text: "Version" }),
    el("p", { text: `Installiert: ${details.installed_version}` }),
    el("div", { class: "row" }, select, button),
    el("div", { class: "row" }, auto, el("label", { for: "auto-update", text: "Neue Versionen automatisch einspielen" })),
    extra, progress,
  );
  loadVersions();
}

function renderBackup(section, details, name, reload) {
  const progress = el("div");
  const ruleForm = el("div");
  const backups = el("div", { "data-backups": true });
  const now = el("button", { text: "Jetzt sichern" });
  now.addEventListener("click", async () => {
    now.disabled = true;
    await runJob(progress, () => api("POST", `/api/apps/${name}/backup`), async () => {
      now.disabled = false;
      await reload().catch(() => {});
    });
  });
  section.replaceChildren(
    el("h2", { text: "Sicherung" }), ruleForm,
    el("div", { class: "row" }, now), progress,
    el("h2", { text: "Sicherungen auf dem NAS" }), backups,
  );
  renderRuleForm(ruleForm, details, name, reload);
  renderBackups(backups, details, name);
}

function renderRuleForm(container, details, name, reload) {
  const custom = details.backup_override;
  const own = el("input", { type: "radio", name: "rule-source", id: "rule-app", checked: !custom });
  const other = el("input", { type: "radio", name: "rule-source", id: "rule-custom", checked: !!custom });
  const start = custom || details.backup_rule_of_app || { schedule: "on_change", quiet: "1h", max_delay: "4h" };
  const schedule = el("select", { id: "rule-schedule", "aria-label": "Art" },
    el("option", { value: "on_change", text: "Bei Änderung" }),
    el("option", { value: "daily", text: "Täglich" }),
    el("option", { value: "manual", text: "Nur von Hand" }));
  schedule.value = start.schedule;
  const quiet = el("input", { id: "rule-quiet", value: start.quiet || "1h", size: 5 });
  const maxDelay = el("input", { id: "rule-max-delay", value: start.max_delay || "4h", size: 5 });
  const time = el("input", { id: "rule-time", type: "time", value: start.time || "03:00" });
  const fields = el("div");
  const message = el("div");
  const showFields = () => {
    const parts = [el("div", { class: "row" }, el("label", { for: "rule-schedule", text: "Art" }), schedule)];
    if (schedule.value === "on_change") parts.push(el("div", { class: "row" },
      el("label", { for: "rule-quiet", text: "Ruhezeit" }), quiet,
      el("label", { for: "rule-max-delay", text: "spätestens nach" }), maxDelay,
      el("span", { class: "muted", text: "z. B. 30m, 1h, 1d" })));
    if (schedule.value === "daily") parts.push(el("div", { class: "row" }, el("label", { for: "rule-time", text: "Uhrzeit" }), time));
    fields.replaceChildren(...(other.checked ? parts : []));
  };
  for (const input of [own, other, schedule]) input.addEventListener("change", showFields);
  const save = el("button", { text: "Regel speichern" });
  save.addEventListener("click", async () => {
    let override = null;
    if (other.checked) {
      override = { schedule: schedule.value };
      if (schedule.value === "on_change") Object.assign(override, { quiet: quiet.value, max_delay: maxDelay.value });
      if (schedule.value === "daily") override.time = time.value;
    }
    try {
      await api("PUT", `/api/apps/${name}/settings`, { auto_update: details.auto_update, backup_override: override });
      details.backup_override = override;
      await reload().catch(() => {});
      // only now: "Gespeichert." and the rule shown must match
      current.textContent = currentText();
      message.replaceChildren(el("p", { class: "ok", text: "Gespeichert." }));
    } catch (error) {
      showError(message, error);
    }
  });
  const currentText = () => `Es gilt: ${ruleText(details.backup_rule)} (${details.backup_rule_source === "custom" ? "eigene Regel" : "Standard der App"})`;
  const current = el("p", { id: "rule-current", text: currentText() });
  container.replaceChildren(
    current,
    el("div", { class: "row" }, own, el("label", { for: "rule-app", text: `Standard der App: ${ruleText(details.backup_rule_of_app)}` })),
    el("div", { class: "row" }, other, el("label", { for: "rule-custom", text: "Eigene Regel" })),
    fields, el("div", { class: "row" }, save), message,
  );
  showFields();
}

function renderBackups(container, details, name) {
  if (!details.backups.length) {
    container.replaceChildren(el("p", { class: "muted", text: "Noch keine Sicherung." }));
    return;
  }
  const rows = details.backups.map((backup) => {
    const result = el("td");
    const check = el("button", { text: "Prüfen" });
    check.addEventListener("click", async () => {
      check.disabled = true;
      result.replaceChildren(el("span", { class: "muted", text: "prüft …" }));
      try {
        const r = await api("POST", `/api/apps/${name}/backups/${encodeURIComponent(backup.file)}/verify`);
        result.replaceChildren(r.ok
          ? el("span", { class: "ok", text: "in Ordnung" })
          : el("ul", { class: "problems-inline" }, r.problems.map((p) => el("li", { text: p }))));
      } catch (error) {
        showError(result, error);
      }
      check.disabled = false;
    });
    return el("tr", { "data-file": backup.file },
      el("td", { text: formatTime(backup.created_at) }),
      el("td", { text: backup.version }),
      el("td", { text: REASONS[backup.reason] || backup.reason }),
      el("td", { text: formatSize(backup.size) }),
      el("td", {}, el("code", { text: backup.file }), backup.export_file ? el("div", { class: "muted", text: "mit JSON-Export" }) : ""),
      el("td", {}, check), result);
  });
  container.replaceChildren(el("table", {},
    el("thead", {}, el("tr", {}, ["Zeit", "Version", "Anlass", "Größe", "Datei", "", "Prüfung"].map((h) => el("th", { text: h })))),
    el("tbody", {}, rows)));
}

async function renderLog(section, name) {
  const pre = el("pre", { id: "update-log", text: "Lädt …" });
  section.replaceChildren(el("h2", { text: "Protokoll des letzten Updates" }), pre);
  try {
    const text = await api("GET", `/api/apps/${name}/update-log`);
    pre.textContent = text || "Noch kein Update.";
  } catch (error) {
    showError(section, error);
  }
}

// --- adding an app

function showAdd(view) {
  document.title = "App aufnehmen – app-host";
  const image = el("input", { id: "add-image", size: 45, placeholder: "ghcr.io/robert2611/brau-app" });
  const loadButton = el("button", { text: "Versionen laden" });
  const version = el("select", { id: "add-version", "aria-label": "Version" });
  const next = el("button", { class: "primary", text: "Weiter", disabled: true });
  const step2 = el("div");
  const progress = el("div");

  loadButton.addEventListener("click", async () => {
    progress.replaceChildren();
    try {
      const versions = await api("GET", `/api/registry/versions?image=${encodeURIComponent(image.value.trim())}`);
      version.replaceChildren(...versions.map((v) => el("option", { value: v, text: v })));
      next.disabled = versions.length === 0;
      if (!versions.length) showError(progress, new Error("Keine Release-Version gefunden."));
    } catch (error) {
      showError(progress, error);
    }
  });

  next.addEventListener("click", async () => {
    step2.replaceChildren();
    await runJob(progress, () => api("POST", "/api/inspect", { image: image.value.trim(), version: version.value }), (job) => {
      if (job.status === "done") showAddForm(step2, progress, job.result);
    });
  });

  view.replaceChildren(
    el("h1", { text: "App aufnehmen" }),
    el("section", {},
      el("label", { for: "add-image", text: "Image auf ghcr.io" }),
      el("div", { class: "row" }, image, loadButton),
      el("label", { for: "add-version", text: "Version" }),
      el("div", { class: "row" }, version, next)),
    step2, progress,
  );
}

function showAddForm(container, progress, info) {
  if (info.already_added) {
    container.replaceChildren(el("div", { class: "problem", role: "alert", text: `Die App „${info.title}“ ist schon aufgenommen.` }));
    return;
  }
  const port = el("input", { id: "add-port", type: "number", min: 1024, max: 65535, value: info.default_port });
  const auto = el("input", { type: "checkbox", id: "add-auto-update" });
  const fields = el("div", {}, settingsFields(info.settings));
  const add = el("button", { class: "primary", text: "Aufnehmen" });
  add.addEventListener("click", async () => {
    add.disabled = true;
    const body = { image: info.image, version: info.version, port: Number(port.value), values: collectValues(fields), auto_update: auto.checked };
    await runJob(progress, () => api("POST", "/api/apps", body), (job) => {
      add.disabled = false;
      if (job.status === "done") {
        if (job.result.healthy) navigate(`/apps/${job.result.name}`);
        else progress.prepend(el("div", { class: "problem", role: "alert", text: "Die App wurde aufgenommen, ist aber nicht gesund. Siehe Ausgabe." }));
      }
    });
  });
  container.replaceChildren(el("section", {},
    el("h2", { text: `${info.title} (${info.name}) ${info.version}` }),
    el("label", { for: "add-port", text: "Port" }), port,
    fields,
    el("div", { class: "row" }, auto, el("label", { for: "add-auto-update", text: "Neue Versionen automatisch einspielen" })),
    el("div", { class: "row" }, add)));
}

route();
