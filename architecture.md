# app-host: Architektur

Wie `app-host` die Anforderungen aus [`specification.md`](specification.md) umsetzt.

---

# Technik

- **Python 3.13**, das Python von Debian 13. Auch das gemeinsame Paket setzt 3.13 voraus; Apps, die es nutzen, bauen ihr Image mit Python 3.13 oder neuer.
- **Backend:** FastAPI mit uvicorn. Pydantic beschreibt Konfiguration und API.
- **Formate:** Beschreibungsdatei und Statusdatei sind als JSON Schema beschrieben und werden mit `jsonschema` geprüft. Code und Schemas dazu liegen nur im gemeinsamen Paket `app-host-client`; der Dienst hängt davon ab und nutzt sie. So gibt es den Vertrag nur einmal.
- **Frontend:** statisches HTML und JavaScript ohne Framework und ohne Build-Schritt, wie bei der Finanzprognose. Das Backend liefert es mit aus.
- **Sprache:** Code, Kommentare, Datei-, Feld- und Befehlsnamen sind englisch. Nur die Texte der Oberfläche sind deutsch.
- **Docker:** Die Container steuert `app-host` über die CLI `docker compose`, nicht über ein SDK. Jeder Schritt lässt sich bei der Fehlersuche genauso von Hand ausführen.
- **Versionen:** Die verfügbaren Versionen liest `app-host` über die Registry-API von ghcr.io (`/v2/<image>/tags/list`). Berücksichtigt werden nur Tags der Form `v<x.y.z>`, absteigend sortiert. Den ghcr-Token braucht es dafür ohnehin.

---

# Prozess

- **Ein** systemd-Dienst `app-host.service` mit `Restart=always`.
- Er läuft als eigener Benutzer `app-host` in der Gruppe `docker`. Die Gruppe `docker` kommt Root-Rechten gleich. Bei einem Werkzeug, das Container steuert, ist das unvermeidbar. Deshalb ist die Oberfläche nur im Heimnetz erreichbar und geschützt.
- **Planer im Prozess** (`scheduler.py`): zwei asyncio-Schleifen, jede läuft einmal pro Minute in einem Hilfsthread, damit ein langes automatisches Update die Statusdateien nicht aufhält:
  - Statusdateien aller Apps schreiben (zuerst, damit sie auch bei langen Sicherungen aktuell bleiben), dann Änderungen an den Datenbanken erkennen, fällige Sicherungen ausführen und fehlgeschlagene erneut versuchen
  - pro App alle 6 Stunden nach neuen Versionen suchen und, wo eingestellt, automatisch aktualisieren
  - einmal am Tag die eigene Konfiguration sichern, wenn sie sich geändert hat

  Ein Fehler in einem Durchlauf wird protokolliert, die Schleife läuft weiter.

  Es gibt keine eigenen systemd-Timer. So liegt der ganze Zustand in einem Prozess.
- **Eine Aktion pro App gleichzeitig:** Eine Sperre pro App verhindert, dass etwa Sicherung und Update derselben App gleichzeitig laufen. Verschiedene Apps blockieren sich nicht gegenseitig.
- **Gemeinsamer Zustand** (`store.py`): Konfiguration und Zustand liegen in einem Objekt. Planer und Aktionen aus der Oberfläche übergeben ihm nur die neue Konfiguration oder den neuen Zustand *einer* App; es führt sie unter einer Sperre mit dem aktuellen Stand zusammen und speichert. So überschreibt niemand, was ein anderer inzwischen geändert hat. Wer den Zustand einer App liest, um ihn zu ändern, hält dabei die Sperre dieser App.
- Lange Aktionen (Update, Sicherung) laufen im Hintergrund. Die Oberfläche fragt ihren Fortschritt ab.

---

# Verzeichnisse auf der VM

```
/opt/app-host/                      gehört app-host, damit das Selbst-Update ohne sudo auskommt
  venv/                             Programm, installiert aus den Wheels des Release
  wheels/<version>/                 beide Wheels der aktuellen und der vorherigen Version (für das Selbst-Update)
/etc/app-host/
  secrets.env                       Benutzer und Passwort-Hash der Oberfläche, ghcr-Zugang (root:app-host, 0640)
  service.env                       Port der Oberfläche (APP_HOST_PORT), für die systemd-Unit
  nas.credentials                   Zugang zum NAS für mount.cifs (root, 0600)
/var/lib/app-host/
  config.json                       Apps, Versionen, Einstellungen, Überschreibungen der Sicherungsregel
  state.json                        Laufzeitzustand (siehe unten)
  apps/<app>/
    app.yaml                        Beschreibungsdatei der installierten Version
    compose.yml                     aus dem Image der App entnommen
    .env                            Einstellungen der App (Port, Zugangsdaten der App)
    data/                           Datenordner, im Container eingebunden
    status/status.json              Statusdatei, im Container nur lesend eingebunden
    last-update.log                 Ausgabe des letzten Updates
/mnt/app-backup/                    NAS-Freigabe (CIFS, eingebunden über /etc/fstab)
  .nas-marker
  <app>/
    <timestamp>_<version>.sqlite3   z. B. 20261221T120000Z_v1.2.0.sqlite3 (UTC)
    <timestamp>_<version>.json      nur wenn die App einen Export-Befehl hat
    backups.log                     JSON Lines: Datei, SHA-256, Größe, Version, Image, Digest, Zeitpunkt, Anlass
  app-host/
    <timestamp>_config.json
    backups.log
```

- `config.json` ist alles, was nach einem Neuaufbau gebraucht wird. Es wird aufs NAS gesichert. Zugangsdaten stehen nicht darin.
- Die Sicherung von `config.json` (`config_backup.py`) läuft im Minutentakt mit, schreibt aber höchstens einmal am Tag (Ortszeit der VM) und nur, wenn sich der Inhalt gegenüber der neuesten Kopie auf dem NAS geändert hat (Prüfsumme in `backups.log`). Es gelten dieselben Regeln wie für die Sicherungen der Apps: nur mit Markierungsdatei, nie überschreiben. Schlägt sie fehl, zeigt die Oberfläche oben eine Warnung, und nach 15 Minuten wird es erneut versucht.
- Wie aus diesen Sicherungen wiederhergestellt wird, beschreibt `docs/restore.md`.
- `secrets.env` wird **nicht** gesichert. Beim Neuaufbau trägt das Installationsskript die Zugangsdaten neu ein (aus dem Passwort-Manager).
- `.env` einer App enthält die Zugangsdaten der App. Darum sichert `app-host` nur die Einstellungen ohne Zugangsdaten in `config.json`.
- `state.json` hält pro App die Zeitpunkte der ersten und letzten ungesicherten Änderung, die zuletzt gesehene Änderungszeit und Größe der Datenbankdateien, die Prüfsumme der letzten Sicherung und den letzten Fehler. Damit läuft die Sicherungsregel nach einem Neustart weiter.
- Alle Dateien schreibt `app-host` unter einem temporären Namen im selben Ordner und benennt sie dann um (mit `fsync` von Datei und Ordner).
- `secrets.env` schreibt nur `install.sh`; `app-host` liest sie nur. Fehlermeldungen dazu enthalten nie einen Wert.
- Den NAS-Zugang liest nur `mount.cifs`. Er steht deshalb nicht in `secrets.env`, sondern in `nas.credentials`, die nur root lesen kann. Die Zeile in `/etc/fstab` trägt den Kommentar `# app-host NAS`, damit `install.sh` sie wiederfindet.
- Ist `config.json` kaputt, startet `app-host` nicht und lässt die Datei unverändert, statt mit einer leeren Konfiguration die Apps zu vergessen.
- Ist `state.json` kaputt, wird sie als `state.json.broken-<zeit>` beiseitegelegt und `app-host` startet mit leerem Zustand. Eine App ohne Zustand gilt als ungesichert und wird bald gesichert.

---

# Beschreibungsdatei

Liegt im Image der App unter `/app-host/app.yaml`. Beispiel:

```yaml
format_version: 1
name: brau-app
title: Brau-App              # Anzeigename in der Oberfläche
image: ghcr.io/robert2611/brau-app
default_port: 8081
database: data/brau.sqlite3  # relativ zum Datenordner
health_check:
  path: /health
  timeout: 60s
export_command: ["python", "-m", "app.export"]   # optional, gibt JSON auf stdout aus
settings:                    # wird bei der Aufnahme abgefragt und in .env geschrieben
  - name: BASIC_AUTH_USER
    label: Benutzername
  - name: BASIC_AUTH_PASSWORD
    label: Passwort
    secret: true
backup:                      # optional, Standard: on_change, 1h, 4h
  schedule: on_change
  quiet: 1h
  max_delay: 4h
```

- Statt `on_change` geht auch `schedule: daily` mit `time: "03:00"` oder `schedule: manual`. Uhrzeiten in Anführungszeichen schreiben: YAML liest `3:30` sonst als Zahl.
- Das JSON Schema dazu liegt in `client/app_host_client/schemas/app.schema.json`. Es ist der Vertrag und gilt unabhängig von der Sprache der App.
- Unbekannte Felder sind ein Fehler, damit Tippfehler auffallen. Namen in `settings` dürfen nicht mit `APP_` beginnen, die sind für `app-host` reserviert. `database` muss im Datenordner bleiben.
- `compose.yml` liegt im Image unter `/app-host/compose.yml`. Es definiert genau einen Dienst namens `app`; darin führt `app-host` den Export-Befehl aus. Es nutzt die Variablen `APP_PORT`, `APP_DATA_DIR`, `APP_STATUS_DIR`, `APP_IMAGE` und `APP_USER`, die `app-host` setzt.
- `app-host` lehnt eine Beschreibungsdatei mit unbekannter `format_version` oder Fehlern gegen das Schema verständlich ab, mit Feld und Grund.

---

# Abläufe

## App aufnehmen

Zwei Schritte, weil die abzufragenden Einstellungen erst in der Beschreibungsdatei im Image stehen (`apps.py`):

1. **Image ansehen** (`inspect_image`): Image und Version auswählen (Standard: neueste), `docker pull`, dann `app.yaml` und `compose.yml` mit `docker create` und `docker cp` entnehmen und prüfen. Die Beschreibungsdatei muss dasselbe Image nennen.
2. **Aufnehmen** (`add_app`), sobald die Einstellungen ausgefüllt sind:
   1. Prüfen, bevor etwas geschrieben wird: Name noch nicht vergeben, Port frei (in `config.json` und auf der VM), alle Einstellungen aus `settings` vorhanden, keine unbekannten, keine Zeilenumbrüche und kein `'` in den Werten.
   2. Ordner anlegen (siehe Dateirechte), `app.yaml`, `compose.yml` und `.env` schreiben. In `.env` stehen die Werte in einfachen Anführungszeichen, die `docker compose` wörtlich nimmt (kein `${…}`).
   3. `docker compose up -d`. Schlägt das fehl, werden die Container wieder entfernt, und die App wird nicht eingetragen.
   4. Health-Check abwarten.
   5. App in `config.json` eintragen, auch wenn sie nicht gesund ist, damit sie verwaltet bleibt. Das Ergebnis steht in `last-update.log`.

Meldungen an den Nutzer (`AddAppError`) sind deutsch, weil die Oberfläche sie anzeigt; die Ausgabe des fehlgeschlagenen Befehls hängt daran.

## Änderungen erkennen

- Jede Minute vergleicht `app-host` Änderungszeit und Größe von `<db>` und `<db>-wal` mit dem letzten Stand in `state.json`. Reines Lesen ändert beides nicht. Eine leere WAL-Datei zählt als nicht vorhanden, denn schon das Öffnen der Datenbank kann sie anlegen.
- Hat `app-host` noch nie hingesehen (neu gestartet ohne Zustand), zählt das als Änderung.
- Die erste Änderung nach einer Sicherung setzt „erste ungesicherte Änderung“. Jede Änderung setzt „letzte Änderung“.
- Die App muss dafür nichts tun.

## Sicherung

**Wann** (pro App nach ihrer Regel, Überschreibung aus `config.json` vor Standard aus `app.yaml`):
- `on_change`: wenn „letzte Änderung“ länger als `quiet` her ist oder „erste ungesicherte Änderung“ länger als `max_delay`.
- `daily`: zur eingestellten Uhrzeit (Ortszeit der VM), wenn es eine ungesicherte Änderung gibt. Der Lauf des Tages gilt auch ohne Änderung als erledigt; eine spätere Änderung wartet bis zum nächsten Tag. War die VM zur Uhrzeit aus, wird der Lauf am selben Tag nachgeholt.
- `manual`: nie geplant.
- Immer: vor jedem Update und per Knopf.

**Wie:**
1. Marker-Datei auf dem NAS prüfen. Fehlt sie, Fehler „NAS nicht eingebunden“ und Abbruch.
2. Kopie mit der Online-Backup-API von SQLite (`sqlite3.Connection.backup`) direkt auf dem Host in eine temporäre lokale Datei im Ordner der App (nicht im Datenordner). Das ist sicher, während der Container schreibt, weil beide auf derselben lokalen Platte arbeiten. Die Verbindung ist `query_only` und macht beim Schließen keinen Checkpoint: `app-host` verändert die laufende Datenbank nicht. SQLite öffnet nie eine Datei auf dem NAS.
3. `PRAGMA integrity_check` auf der Kopie.
4. SHA-256 der Kopie. Ist sie gleich wie bei der letzten Sicherung, wird nichts abgelegt, und der Zustand gilt als gesichert. Das fängt Schreibzugriffe ohne Datenänderung ab, etwa einen Checkpoint.
5. Wenn `export_command` gesetzt ist: mit `docker exec` ausführen und die Ausgabe als JSON prüfen. Schlägt der Export fehl, wird die Datenbank trotzdem gesichert und der Fehler angezeigt. Der Exportfehler steht getrennt vom Sicherungsfehler: Die Sicherung ist gelungen, also gilt für spätere Änderungen weiter die Regel der App und kein neuer Versuch nach 15 Minuten.
6. Dateien unter temporärem Namen aufs NAS schreiben, `fsync`, danach umbenennen. Ein vorhandener Name wird nie überschrieben (dann `_2`, `_3` …). Zum Schluss einen Eintrag in `backups.log`; die Datei wird dafür als Ganzes über eine temporäre Datei neu geschrieben, damit nie eine halbe Zeile entsteht.
7. Bei einem Fehler: Fehler in `state.json` und in der Statusdatei, neuer Versuch nach 15 Minuten. Bricht eine Sicherung ab, nachdem die Datei schon auf dem NAS liegt, aber bevor sie in `backups.log` steht, bleibt die Datei liegen. Sie wird nie gelöscht oder überschrieben; „Prüfen“ meldet sie als „fehlt in backups.log“, und der nächste Versuch legt eine neue Datei an.

Grundlage ist der erprobte Sicherungscode der Finanzprognose (`app/backup.py`, `app/backup_verify.py`), angepasst an mehrere Apps.

**Prüfen** (Knopf in der Oberfläche): Prüfsumme gegen `backups.log` und `integrity_check` auf einer lokalen Kopie der Sicherung. Weder die Sicherung noch die laufende Datenbank wird verändert.

## Update

Zwei Schritte wie beim Aufnehmen (`updates.py`):

1. **Vorbereiten** (ohne Sperre, ändert nichts an der App): `docker pull` der gewählten Version, `app.yaml` und `compose.yml` aus dem Image entnehmen und prüfen. Name und Image müssen zur App passen. Einstellungen, die die neue Version deklariert und die in der `.env` noch fehlen, fragt die Oberfläche ab. Ist die gewählte Version älter als die installierte, zeigt sie vorher einen Hinweis.
2. **Ausführen:**
   1. Sperre der App setzen; läuft gerade eine Sicherung, wartet das Update auf sie.
   2. Sichern (Grund `update`). Schlägt die Sicherung fehl, bricht das Update ab, und die App bleibt unverändert.
   3. `app.yaml`, `compose.yml` und `.env` der neuen Version schreiben. Vorhandene Einstellungen bleiben, neue kommen dazu. Neue Version in `config.json`; automatisches Update und eigene Sicherungsregel bleiben.
   4. `docker compose up -d`.
   5. Health-Check abfragen, bis er antwortet oder die Zeitgrenze abläuft.
   6. Ergebnis und gesamte Ausgabe in `last-update.log`, Fehler in `state.json`.

Es gibt kein Zurückrollen: Ab Schritt 3 gilt die neue Version, auch wenn sie nicht startet oder nicht gesund wird. Das Protokoll und der Fehler sagen warum; der Weg zurück ist ein Update auf die vorherige Version.

**Automatisch:** Alle 6 Stunden fragt `app-host` pro App die Versionen auf ghcr.io ab und merkt sich die neueste in `state.json`. Ist das automatische Update der App an und die neueste Version neuer als die installierte, läuft das Update. Braucht die neue Version neue Einstellungen, wartet es und zeigt einen Hinweis; die Oberfläche installiert es dann von Hand. Auf ältere Versionen geht es nie automatisch.

## Statusdatei

Jede Minute schreibt `app-host` pro App `status/status.json`:

```json
{
  "format_version": 1,
  "written_at": "2026-12-20T14:03:00Z",
  "app_host_url": "http://192.168.1.20:8090/apps/brau-app",
  "backup": {
    "last_success_at": "2026-12-20T12:41:10Z",
    "error": null,
    "nas_mounted": true
  },
  "update": {
    "installed_version": "v1.4.0",
    "latest_version": "v1.5.0"
  }
}
```

- Ist `written_at` älter als 10 Minuten oder fehlt die Datei, zeigt die App „`app-host` nicht erreichbar“.
- `backup.error` ist nur eine fehlgeschlagene Sicherung. Ein fehlgeschlagener Export steht nur in der Oberfläche von `app-host`, denn die Datenbank ist gesichert.
- `app_host_url` ist `http://<Adresse der VM>:8090/apps/<app>`. Die Adresse ist die, über die die VM ihre Standardroute verlässt.
- Ändert sich das Format, schreibt `app-host` zusätzlich die alte Version als `status.v<n>.json` weiter, bis keine App sie mehr braucht. Dafür trägt die neue Version eine Umwandlung in die alte in `OLDER_FORMATS` (`status.py`) ein.
- Die Dateien haben die Rechte 0644 und werden über temporäre Datei und Umbenennen geschrieben; die App sieht nie eine halbe Datei.

**Warnung in der App:** Die App liest die Datei mit `read_status()` aus `app-host-client` und gibt `StatusView.to_dict()` über einen eigenen Endpunkt aus. Die Komponente `warning.js` (im Wheel, `warning_js()` liefert sie) fragt diesen Endpunkt jede Minute ab:

```html
<script src="/app-host-warning.js" defer></script>
<app-host-warning src="/app-host-status"></app-host-warning>
```

Solange alles in Ordnung ist, zeigt sie nichts. Sonst eine rote Warnung mit dem Problem, der letzten erfolgreichen Sicherung und dem Link zu `app-host`; bei einer neueren Version einen blauen Hinweis. Alle Werte erscheinen nur als Text. Die Test-App (`tests/test-app`) ist das Beispiel.
- Schema: `client/app_host_client/schemas/status.schema.json`.

## Oberfläche

- `web.py`: JSON-API unter `/api`, dazu dieselbe Seite `index.html` für `/`, `/add` und `/apps/<app>` (der Link aus der Statusdatei). `static/app.js` zeigt je nach Pfad die Übersicht, die Seite einer App oder „App aufnehmen“, ohne Framework und ohne Build-Schritt.
- **Übersicht:** pro App läuft/gestoppt, installierte Version, neuere Version, letzte Sicherung, ob die Sicherungsregel der App oder eine eigene gilt, und alle Fehler in Rot. Fehlt das NAS, steht oben eine Warnung. Sie aktualisiert sich alle 15 Sekunden.
- **Seite einer App:** Auswahl der Versionen (neueste vorausgewählt, ältere nur nach Rückfrage), automatisches Update an/aus, Sicherungsregel (Standard der App oder eigene), „Jetzt sichern“, Liste der Sicherungen mit „Prüfen“, Protokoll des letzten Updates. Braucht eine neue Version neue Einstellungen, fragt die Seite sie ab und startet das Update erneut.
- **App aufnehmen:** Image eingeben, Versionen laden, Version wählen, dann Port und Einstellungen (geheime als Passwortfeld).
- **Lange Aktionen** (`jobs.py`): Aufnehmen, Update, Sichern und das Laden eines Images laufen als Job in einem Hintergrundthread. Die Seite fragt den Job jede Sekunde ab und zeigt seine Schritte, das Ergebnis und die Ausgabe. Jobs liegen nur im Speicher; nach einem Neustart zeigt der Zustand der App das Ergebnis.
- Einstellungen einer App (automatisches Update, Sicherungsregel) lassen sich nicht ändern, während für sie eine Aktion läuft (Antwort 409).

## Selbst-Update

Nach dem Muster von BarBot4 (`self_update.py`). In der Übersicht unter „app-host“: „Nach Update suchen“, „Version x installieren“ und „Version y wiederherstellen“. Auf der Kommandozeile dasselbe mit `app-host-update [--check] [--previous]` (als Benutzer `app-host`, danach `systemctl restart app-host`).

1. Das neueste Release, das beide Wheels trägt, von GitHub holen und die Wheels nach `wheels/<version>/` laden. Das Repository ist öffentlich, es braucht keinen Token.
2. Mit pip in das laufende venv installieren: erst beide Wheels ohne Abhängigkeiten (`--force-reinstall --no-deps`, damit auch der Weg zurück klappt), dann noch einmal mit, für neue Abhängigkeiten.
3. Probestart `python -m app_host --check-start`: dieselben Schritte wie beim Start, ohne den Port zu öffnen und ohne Planer. Er prüft, dass `app-host-client` dieselbe Version hat (die Abhängigkeit ist nicht fest gebunden), dass `secrets.env` und `config.json` lesbar sind und dass die neuen Schemas das `app.yaml` jeder App annehmen.
4. Klappt das, bleiben nur die Wheels der neuen und der vorherigen Version liegen. Der Prozess wartet, bis keine App mehr beschäftigt ist: Er nimmt die Sperren aller Apps und gibt sie nicht mehr her. Dann beendet er sich, und systemd (`Restart=always`) startet die neue Version. Dafür braucht es kein `sudo`. Die Seite wartet, bis `/api/status` die neue Version meldet, und lädt neu.
5. Klappt es nicht, werden die Wheels der vorherigen Version wieder installiert. Die fehlgeschlagene Version wird gelöscht, damit sie nie als „vorherige“ angeboten wird. Der Dienst läuft weiter, die Oberfläche zeigt den Fehler.

Nicht für eine Installation aus einem Checkout (`pip install -e`); die wird mit git aktualisiert. Alles, was `sudo` oder apt braucht, bleibt bei `install.sh`.

## Installation

`deploy/install.sh` (im Release als eine Datei, mit der systemd-Unit darin) richtet eine frische Debian-13-VM ein und aktualisiert sie beim erneuten Aufruf:

- installiert nur, was fehlt: `curl`, `python3-venv`, Docker mit `docker compose` (`docker.io`, `docker-compose`) und für das NAS `cifs-utils`
- legt den Systembenutzer `app-host` in der Gruppe `docker` an, dazu die Verzeichnisse oben
- installiert beide Wheels (neuestes Release, `--version v<x.y.z>` oder `--wheels <ordner>`) in das venv und legt sie nach `wheels/<version>/`, damit das Selbst-Update zu dieser Version zurückkann
- fragt fehlende Einstellungen ab (`--reconfigure`: alle neu): Benutzer und Passwort der Oberfläche, ghcr-Benutzer und -Token (`none`: nur öffentliche Images), Port, NAS-Freigabe (`none`: keine Sicherungen). Ohne Terminal kommen sie aus Umgebungsvariablen. Vorhandene Werte bleiben.
- meldet den Benutzer `app-host` bei ghcr.io an, trägt das NAS mit `x-systemd.automount` und `nofail` in `/etc/fstab` ein, bindet es ein und legt die Markierung `.nas-marker` an, falls sie fehlt
- installiert `app-host.service`, startet den Dienst und wartet, bis die Oberfläche antwortet

---

# Dateirechte

- Der Container jeder App läuft mit UID und GID des Benutzers `app-host` (`APP_USER`). Alle Dateien in `data/`, auch `-wal` und `-shm`, gehören damit `app-host`.
- So kann `app-host` die Datenbank sichern, ohne Root-Rechte und ohne `chown`. SQLite braucht dafür auch Schreibzugriff auf `-shm`.
- Daraus folgt eine Anforderung an die Apps: Sie laufen unter jeder UID und schreiben nur nach `/data`, nicht in Ordner ihres Images.
- `data/` hat die Rechte 0700, `status/` 0755. `status/` ist im Container nur lesend eingebunden.
- Ein vorhandener Datenordner bleibt beim Aufnehmen erhalten. So lässt sich nach einem Neuaufbau eine Datenbank vom NAS vorher hineinlegen.

---

# Sicherheit

- **Basic Auth** für die gesamte Oberfläche und API, auch die statischen Dateien. Benutzername (`APP_HOST_USER`, Standard `admin`) und Passwort-Hash (`APP_HOST_PASSWORD_HASH`, scrypt) stehen in `secrets.env`; `app-host-password` erzeugt den Hash für `install.sh`. Weil scrypt absichtlich langsam ist, merkt sich der Dienst einige bereits geprüfte Anmeldungen (als SHA-256 im Speicher).
- **CSRF:** Der Browser schickt Basic-Auth-Daten automatisch mit. Deshalb lehnt `app-host` jede ändernde Anfrage (POST, PUT, PATCH, DELETE) ab, deren Header `Origin` fehlt oder nicht zur eigenen Adresse (`Host`) passt.
- Werte aus Beschreibungsdateien, Image-Tags und Protokollen werden in der Oberfläche nur als Text ausgegeben, nie als HTML (`textContent`, kein `innerHTML`).
- Eine Content-Security-Policy erlaubt nur Skripte und Stile von `app-host` selbst, kein Inline-Code, keine Einbettung in fremde Seiten.
- Befehle an Docker werden als Argumentliste übergeben, nie als Shell-Zeichenkette.

---

# Repository

```
src/app_host/
  main.py                Start: Oberfläche und Planer in einem Prozess, --check-start
  web.py                 JSON-API und Auslieferung des Frontends
  auth.py                Basic Auth (scrypt), Origin-Prüfung, app-host-password
  jobs.py                lange Aktionen im Hintergrund mit Fortschritt
  scheduler.py           Planer
  store.py               Konfiguration und Zustand, gemeinsam für Planer und Oberfläche
  apps.py                Aufnehmen, Einstellungen
  commands.py            externe Befehle, nur als Argumentliste
  docker.py              Schnittstelle zu docker / docker compose
  health.py              Health-Check abwarten
  registry.py            Versionen von ghcr.io, Releases von GitHub
  backup_rules.py        Änderungen erkennen, wann eine Sicherung fällig ist
  backup.py              Sicherung, Prüfen, Liste der Sicherungen
  updates.py             Versionen, Update, automatisches Update
  locks.py               eine Aktion pro App gleichzeitig
  status.py              Statusdateien schreiben
  config.py              config.json
  state.py               state.json
  credentials.py         secrets.env lesen
  files.py               Dateien über temporäre Datei und Umbenennen schreiben
  paths.py               Verzeichnisse auf der VM (in Tests eigene)
  self_update.py         Selbst-Update aus den GitHub-Releases, app-host-update
  static/                Frontend (index.html, app.js, style.css)
client/
  pyproject.toml         eigenes Wheel app-host-client, ohne FastAPI
  app_host_client/
    description.py       Beschreibungsdatei lesen und prüfen
    status.py            Statusdatei schreiben/lesen, Zustand für die Anzeige
    validate.py          Prüfwerkzeug: app-host-validate <app.yaml>
    schemas/             JSON Schema von app.yaml und status.json (der Vertrag)
    static/warning.js    Warnungs-Komponente (Browser)
deploy/
  install.sh             Installation und Aktualisierung auf der VM
  app-host.service       systemd-Unit
  build_install.py       install.sh des Release, mit der Unit darin
docs/
  restore.md             Wiederherstellungsanleitung
tests/
  unit/
  integration/
  test-app/              winzige App mit SQLite für den Integrationstest
```

- Das gemeinsame Paket `app-host-client` ist ein eigenes, kleines Wheel. Die Apps installieren damit weder den Dienst noch FastAPI.
- Der Dienst hängt von `app-host-client` ab und nutzt dessen Schemas, `description.py` und `status.py`. Dienst und Prüfwerkzeug wenden so dieselben Regeln an. `install.sh` installiert beide Wheels desselben Release.
- `warning.js` liest die Statusdatei nicht selbst. Die App reicht den Zustand aus ihrem Backend durch, zum Beispiel über einen eigenen Endpunkt. Apps ohne Python liefern dafür dieselben Felder wie `app_host_client.status`.

---

# Tests und CI

- **Unit-Tests** mit pytest: Docker und Registry stehen hinter kleinen Schnittstellen (`docker.py`, `registry.py`), für die es in den Tests Fälschungen gibt. Planer und Sicherungsregeln laufen mit einer simulierten Uhr.
- **Integrationstest** in GitHub Actions mit echtem Docker und `tests/test-app`: aufnehmen, Änderung schreiben, Sicherung nach Regel, Update auf eine zweite Version, Health-Check, Statusdatei und Warnung im Browser.
- **Browser-Tests** mit Playwright und Chromium, für `warning.js` und später die Oberfläche.
- **Schemas:** Die Beispiele in dieser Datei und in den Tests werden gegen die Schemas geprüft.
- **Installationstest** in GitHub Actions (der Runner hat systemd und Docker wie die VM): `install.sh` des Release installiert Version 0.0.1, die Oberfläche antwortet mit Anmeldung, ein Selbst-Update über die API auf 0.0.2 läuft mit echtem pip, Probestart und Neustart durch systemd, dann ein zweiter Aufruf von `install.sh`, der die Einstellungen behält.
- **Release:** release-please hält einen Release-Pull-request offen. Die nächste Version und `CHANGELOG.md` berechnet es aus den Commit-Nachrichten (Conventional Commits): `fix:` erhöht die Patch-Version, `feat:` die Minor-Version, ein Breaking Change die Major-Version (vor 1.0 nur die Minor-Version). Mergt der Besitzer diesen Pull request, entstehen der Tag `v<x.y.z>` und das GitHub-Release. Der Tag startet `.github/workflows/release.yml`, das beide Wheels baut und zusammen mit `install.sh` an das Release hängt. Die Version kommt aus git (setuptools-scm), beide Wheels tragen dieselbe; der Workflow bricht ab, wenn sie nicht zum Tag passt.
- **Commit-Nachrichten:** Pull requests werden mit Squash gemergt, ihr Titel wird der eine Commit auf `main`. Der CI-Job „Commit messages“ prüft, dass der Titel ein Conventional Commit ist, auch nach jeder Änderung des Titels. Das Review prüft, ob der Typ zur Änderung passt. Das erste Release `v0.1.0` wurde von Hand angelegt; release-please zählt ab dort.
