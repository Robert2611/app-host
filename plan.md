# app-host: Umsetzungsplan

Reihenfolge der Umsetzung von [`specification.md`](specification.md) nach [`architecture.md`](architecture.md).

Jeder Schritt endet mit grünen Tests in der CI und lässt sich einzeln prüfen. Ein Schritt gilt als erledigt, wenn sein „Fertig, wenn“ erfüllt ist. Erledigte Schritte werden hier abgehakt.

Die Schnittstelle zu den Apps (Schritt 2) kommt früh, damit die Brau-App parallel dagegen gebaut werden kann.

---

## 1. Gerüst

- [x] `pyproject.toml` für `app-host` (`src/app_host`) und `client/pyproject.toml` für `app-host-client`, Version aus git (setuptools-scm)
- [x] CI: pytest auf Python 3.13, beide Wheels bauen
- [x] `CLAUDE.md` mit Aufbau, Konventionen (Code englisch, Oberfläche deutsch, Conventional Commits) und Verweis auf diesen Plan

**Fertig, wenn:** die CI auf einem leeren Test grün ist und beide Wheels baut.

## 2. Schnittstelle zu den Apps

- [x] `app.schema.json` und `status.schema.json` (`format_version: 1`) im Client-Paket
- [x] Der Dienst hängt vom Client-Paket ab und nutzt dessen Schemas und Modelle, statt eigene zu pflegen
- [x] `app_host_client.validate` mit dem Befehl `app-host-validate <app.yaml>`: verständliche Meldung mit Feld und Grund
- [x] `app_host_client.status`: Statusdatei lesen, Alter prüfen, Zustand für die Anzeige (ok, Sicherung fehlgeschlagen, NAS nicht eingebunden, neuere Version, `app-host` nicht erreichbar)
- [x] Tests mit gültigen und ungültigen Beispielen, auch den Beispielen aus `architecture.md`

**Fertig, wenn:** eine App das Client-Wheel installieren, ihre `app.yaml` in der CI prüfen und eine Statusdatei auswerten kann.

## 3. Konfiguration und Zustand

- [x] `config.json` und `state.json` laden und speichern, `secrets.env` laden (geschrieben wird sie nur von `install.sh`)
- [x] Schreiben immer über temporäre Datei und Umbenennen
- [x] Zugangsdaten nie in `config.json`

**Fertig, wenn:** Tests zeigen, dass ein Abbruch beim Schreiben die alte Datei unversehrt lässt.

## 4. Docker und Registry

- [x] `docker.py`: pull, Dateien aus dem Image entnehmen, `compose up`, exec, Status. Befehle nur als Argumentliste
- [x] `registry.py`: Tags von ghcr.io (nur `v<x.y.z>`, absteigend), Releases von GitHub
- [x] Fälschungen beider Schnittstellen für die Unit-Tests
- [x] `tests/test-app`: winzige App mit SQLite, Health-Check, Export-Befehl, `app.yaml` und `compose.yml`

- [x] Eigener CI-Job „Integration tests“ (`python -m pytest -m integration`), der ohne Docker fehlschlägt statt zu überspringen

**Fertig, wenn:** ein Integrationstest in der CI die Test-App mit echtem Docker startet und ihren Health-Check erreicht.

## 5. App aufnehmen

- [x] Ablauf „App aufnehmen“ aus `architecture.md`: Image ziehen, `app.yaml` und `compose.yml` entnehmen und prüfen, Einstellungen in `.env`, Ordner mit den richtigen Rechten, starten, Health-Check
- [x] Ungültige Beschreibungsdatei oder unbekannte `format_version` wird abgelehnt
- [x] `AppConfig` entsteht nur über eine Fabrik aus Beschreibungsdatei und Werten, die `public_settings()` immer anwendet (Nit aus #3)
- [x] Rechte des Datenordners nach `architecture.md`: Container laufen als Benutzer `app-host`, das Feld `user` in `app.yaml` entfällt

**Fertig, wenn:** der Integrationstest die Test-App über `app-host` aufnimmt und sie läuft.

## 6. Sicherung

- [x] Änderungen erkennen (Änderungszeit und Größe von `<db>` und `<db>-wal`)
- [x] Regeln `on_change`, `daily`, `manual`; Überschreibung aus `config.json`; mit simulierter Uhr getestet, auch über einen Neustart hinweg
- [x] Kopie mit der Online-Backup-API, `integrity_check`, SHA-256, keine Ablage bei gleicher Prüfsumme
- [x] Marker-Datei, temporäre Datei und Umbenennen, `backups.log`, nie löschen
- [x] Export-Befehl, falls vorhanden
- [x] Erneuter Versuch nach Fehlern, Fehler im Zustand
- [x] Sicherung prüfen, ohne etwas zu verändern
- [x] Vorlage: `app/backup.py` und `app/backup_verify.py` der Finanzprognose

**Fertig, wenn:** der Integrationstest in die laufende Test-App schreibt, die Sicherung nach der Regel entsteht und die Prüfung sie als gültig meldet. Ein fehlender Marker erzeugt einen Fehler und keine Datei.

## 7. Updates

- [x] Liste der verfügbaren Versionen pro App
- [x] Ablauf „Update“: Sperre, Sicherung (Abbruch bei Fehler), pull, prüfen, neue Einstellungen abfragen, starten, Health-Check, `last-update.log`
- [x] Hinweis bei älterer Version
- [x] Automatisches Update alle 6 Stunden, pro App einstellbar

**Fertig, wenn:** der Integrationstest die Test-App von einer ersten auf eine zweite Version aktualisiert, die Sicherung davor im NAS-Ordner liegt und das Protokoll das Ergebnis zeigt.

## 8. Statusdatei und Warnung

- [x] Planer-Schleife: `backup_tick` jede Minute, `update_tick` regelmäßig. Konfiguration und Zustand liegen in einem gemeinsamen Objekt mit Sperre, damit Planer und Aktionen aus der Oberfläche (Update, Sichern per Knopf) sich nichts überschreiben
- [x] Planer: jede Minute `status/status.json` pro App
- [x] `warning.js` im Client-Wheel, mit Beispielseite
- [x] Ältere Formatversionen weiter schreiben (Mechanismus vorhanden, auch wenn es nur Version 1 gibt)

**Fertig, wenn:** die Test-App die Statusdatei liest und die Warnung anzeigt, sobald `app-host` gestoppt ist und der Zeitstempel veraltet.

## 9. Oberfläche

- [x] Basic Auth mit Passwort-Hash, Prüfung des `Origin`-Headers bei ändernden Anfragen
- [x] Übersicht: läuft, Version, neuere Version, letzte Sicherung, letzter Fehler; Fehler deutlich sichtbar
- [x] Pro App: Auswahlliste der Versionen mit Installieren-Knopf, automatisches Update ein/aus, Sicherungsregel (Standard der App oder eigene), Sichern per Knopf, Sicherungen prüfen, Protokoll des letzten Updates
- [x] App aufnehmen mit Abfrage der Einstellungen
- [x] Fortschritt langer Aktionen
- [x] Werte nur als Text ausgeben, nie als HTML

**Fertig, wenn:** alle Funktionen aus Spezifikation §1–§5 in der Oberfläche bedienbar sind, durch Browser-Tests abgedeckt.

## 10. Installation, Selbst-Update und Release

- [x] `deploy/install.sh`: Docker, Benutzer `app-host`, venv, ghcr-Login, NAS in `/etc/fstab` mit Marker, Zugangsdaten, Port, systemd-Dienst. Erneut ausführbar
- [x] `deploy/app-host.service` mit `Restart=always`
- [x] Selbst-Update: Wheel installieren, `--check-start`, Neustart über systemd, sonst vorheriges Wheel
- [x] `--check-start` prüft, dass `app-host-client` dieselbe Version hat wie der Dienst (die Abhängigkeit ist nicht fest gebunden)
- [x] Release-Workflow: Tag `v<x.y.z>` hängt beide Wheels und `install.sh` an das Release

**Fertig, wenn:** auf einer frischen Debian-VM `install.sh` aus dem Release `app-host` einrichtet, die Oberfläche auf Port 8090 erreichbar ist und ein Selbst-Update auf ein zweites Release klappt.

**Ab hier ist `app-host` nutzbar.**

## 11. Konfiguration sichern und Wiederherstellen

- [x] Tägliche Sicherung von `config.json` aufs NAS, wenn sie sich geändert hat
- [x] `docs/restore.md`: Schritt-für-Schritt-Anleitung für Neuaufbau und kaputte Datenbank; aktuelle Datenbank wird beiseitegelegt
- [ ] Anleitung einmal auf einer frischen VM durchgespielt (von Hand)
  - Teilweise erledigt durch den Umzug der Finanzprognose (Schritt 12): Datenbank vorher in den Datenordner legen, App aufnehmen und prüfen hat auf der VM geklappt. Noch nicht durchgespielt: Teil A (Neuaufbau mit `config.json` vom NAS) und Teil B (kaputte Datenbank aus einer Sicherung zurückspielen).

**Fertig, wenn:** die Brau-App nach der Anleitung auf einer frischen VM mit ihren Daten vom NAS wieder läuft.

## 12. Finanzprognose umstellen

Die Finanzprognose läuft schon auf derselben VM, mit eigener Sicherung, eigenem Updater und eigenem `install.sh` (`/opt/finanzprognose`, Port 8080, NAS unter `/mnt/nas-finanzen`). Sie wird zur zweiten App von `app-host`. Ihre Daten bleiben erhalten, die alten Sicherungen bleiben auf dem NAS lesbar.

`app-host` kann schon vorher neben der alten Finanzprognose installiert werden: anderer Port (8090), anderer NAS-Ordner (`/mnt/app-backup`), eigene fstab-Zeile. Docker bringt die alte Installation schon mit.

Im Repository `finanzprognose` (eigene CI, eigenes Review):

- [x] `/app-host/app.yaml` und `/app-host/compose.yml` im Image: Datenbank `finanzen.sqlite`, Health-Check `/healthz`, Sicherung täglich um 03:00, Einstellungen für Benutzer und Passwort (geheim)
- [x] Der Login-Benutzer heißt nicht mehr `APP_USER`: Diesen Namen setzt `app-host` für den Benutzer, unter dem der Container läuft
- [x] Datenbank in `APP_DATA_DIR`; der Container läuft als Benutzer `app-host`, nicht als root
- [x] Warnung aus dem Client-Wheel in der Oberfläche; `app.yaml` wird in der CI geprüft
- [x] Entfernt, weil `app-host` es übernimmt: eigene Sicherung samt Zeitplan und Prüfung, eigener Updater mit systemd-Units, `install.sh`, `update.sh`
- [x] Export-Befehl, falls die App einen lesbaren Export hat
- [x] Release der neuen Version auf ghcr.io

Auf der VM (von Hand, nach einer Anleitung `docs/migrate-finanzprognose.md` im Repository `finanzprognose`):

- [x] letzte Sicherung mit der alten Version, Prüfsumme notiert
- [x] alte Installation gestoppt (`docker compose down`, Update-Timer und Path-Unit abgeschaltet); vorher ist der Compose-Projektname `finanzprognose` belegt
- [x] `finanzen.sqlite` als Benutzer `app-host` in den Datenordner der App gelegt, Prüfsumme verglichen
- [x] neue Version in `app-host` aufgenommen, Port 8080
- [ ] alte Dateien unter `/opt/finanzprognose` und die alte fstab-Zeile erst nach einigen Tagen entfernt

**Fertig, wenn:** die Finanzprognose unter `app-host` auf Port 8080 mit allen bisherigen Daten läuft, ihre erste Sicherung unter `/mnt/app-backup/finanzprognose/` liegt und die Oberfläche von `app-host` keinen Fehler zeigt. Dieser Umzug zählt auch als Durchlauf von `docs/restore.md` aus Schritt 11 (Datenbank einspielen, App aufnehmen, prüfen).
