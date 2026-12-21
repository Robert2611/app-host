// Warning component of app-host for the web pages of apps.
//
//   <script src="/app-host-warning.js" defer></script>
//   <app-host-warning src="/api/app-host-status"></app-host-warning>
//
// src is an endpoint of the app that returns StatusView.to_dict() of
// app_host_client.status.read_status() as JSON. The component asks it every
// minute and shows nothing while everything is fine. Apps without Python
// return the same fields.
//
// Every value is shown as text (textContent), never as HTML.
(() => {
  "use strict";

  const INTERVAL_MS = 60 * 1000;

  const MESSAGES = {
    app_host_unreachable:
      "app-host ist nicht erreichbar. Sicherungen und Updates dieser App laufen gerade nicht.",
    backup_failed: "Die letzte Sicherung ist fehlgeschlagen.",
    nas_not_mounted: "Das NAS ist nicht eingebunden. Es werden keine Sicherungen angelegt.",
  };

  const STYLE = `
    :host { display: block; font: inherit; }
    .box { border-radius: 6px; padding: 0.6em 0.9em; margin: 0.5em 0; }
    .warning { background: #fdecea; border: 2px solid #c62828; color: #5f1111; }
    .info { background: #e8f0fe; border: 1px solid #5b7fc7; color: #1a2f5a; }
    p { margin: 0.2em 0; }
    .detail { font-family: monospace; white-space: pre-wrap; }
    a { color: inherit; font-weight: bold; }
  `;

  function formatTime(text) {
    const date = new Date(text);
    return isNaN(date) ? text : date.toLocaleString("de-DE");
  }

  function safeUrl(url) {
    return typeof url === "string" && /^https?:\/\//.test(url) ? url : null;
  }

  function paragraph(text, className) {
    const p = document.createElement("p");
    p.textContent = text;
    if (className) p.className = className;
    return p;
  }

  function link(url, text) {
    const p = document.createElement("p");
    const a = document.createElement("a");
    a.href = url;
    a.textContent = text;
    a.target = "_blank";
    a.rel = "noopener";
    p.append(a);
    return p;
  }

  // the elements to show for a status; empty when everything is fine
  function render(status) {
    const boxes = [];
    const url = safeUrl(status.app_host_url);
    const problems = Array.isArray(status.problems) ? status.problems : [];
    if (problems.length > 0) {
      const box = document.createElement("div");
      box.className = "box warning";
      box.setAttribute("role", "alert");
      for (const problem of problems) {
        box.append(paragraph(MESSAGES[problem] || "app-host meldet ein Problem."));
        if (problem === "backup_failed" && status.backup_error) {
          box.append(paragraph(status.backup_error, "detail"));
        }
      }
      if (status.last_backup_at) {
        box.append(paragraph("Letzte erfolgreiche Sicherung: " + formatTime(status.last_backup_at)));
      } else {
        box.append(paragraph("Es gibt noch keine erfolgreiche Sicherung."));
      }
      if (url) box.append(link(url, "app-host öffnen"));
      boxes.push(box);
    }
    if (status.update_available && status.latest_version) {
      const box = document.createElement("div");
      box.className = "box info";
      box.append(paragraph(
        "Version " + status.latest_version + " ist verfügbar (installiert: " +
        (status.installed_version || "unbekannt") + ")."));
      if (url) box.append(link(url, "In app-host aktualisieren"));
      boxes.push(box);
    }
    return boxes;
  }

  class AppHostWarning extends HTMLElement {
    connectedCallback() {
      if (!this.shadowRoot) {
        const root = this.attachShadow({ mode: "open" });
        const style = document.createElement("style");
        style.textContent = STYLE;
        this._content = document.createElement("div");
        root.append(style, this._content);
      }
      this.refresh();
      this._timer = setInterval(() => this.refresh(), INTERVAL_MS);
    }

    disconnectedCallback() {
      clearInterval(this._timer);
    }

    async refresh() {
      const src = this.getAttribute("src");
      if (!src) return;
      let status;
      try {
        const response = await fetch(src, { cache: "no-store" });
        if (!response.ok) return; // the app itself has a problem: keep what is shown
        status = await response.json();
      } catch (error) {
        return;
      }
      this.show(status);
    }

    // also for apps that already have the status at hand
    show(status) {
      this._content.replaceChildren(...render(status || {}));
      this.toggleAttribute("ok", this._content.childElementCount === 0);
    }
  }

  if (!customElements.get("app-host-warning")) {
    customElements.define("app-host-warning", AppHostWarning);
  }
})();
