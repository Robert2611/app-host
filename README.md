# app-host

Verwaltet selbst gehostete Docker-Apps auf einer Debian-VM: Installation, Updates, Sicherung der SQLite-Datenbanken aufs NAS, mit einer Weboberfläche auf Port 8090.

- Was es können soll: [`specification.md`](specification.md)
- Wie es gebaut ist: [`architecture.md`](architecture.md)
- Wiederherstellen nach einem Ausfall: [`docs/restore.md`](docs/restore.md)

## Installieren

Voraussetzung: eine VM mit Debian 13. Docker, Python und alles Weitere installiert das Skript selbst. Ohne `sudo` (Debian installiert es nicht, wenn bei der Installation ein root-Passwort vergeben wurde) die Befehle mit `su -` als root ausführen und `sudo` weglassen.

Auf der VM das Installationsskript des neuesten Release laden und ausführen:

```bash
wget https://github.com/Robert2611/app-host/releases/latest/download/install.sh
sudo bash install.sh
```

(`wget` ist bei Debian dabei, `curl` oft nicht. Mit curl: `curl -fLO <dieselbe Adresse>`.)

Das Skript lädt das passende Programm aus demselben Release und fragt nach:

| Frage | Hinweis |
| --- | --- |
| Benutzer und Passwort der Oberfläche | frei wählbar |
| Port der Oberfläche | Standard 8090 |
| Zugang zu ghcr.io | nur für private Images; sonst `none` |
| NAS-Freigabe (`//host/freigabe`), Benutzer, Passwort | Ziel der Sicherungen; wird unter `/mnt/app-backup` eingebunden |

Die Zugangsdaten gehören in den Passwort-Manager: Auf dem NAS liegen sie nicht, und beim Neuaufbau werden sie wieder gebraucht.

Danach läuft die Oberfläche unter `http://<vm>:8090`.

Eine bestimmte Version: `sudo bash install.sh --version v0.2.0`. Alle Einstellungen neu abfragen: `sudo bash install.sh --reconfigure`. Das Skript lässt sich gefahrlos erneut ausführen; vorhandene Einstellungen bleiben.

## Aktualisieren

In der Oberfläche oben „Nach Update suchen“. `app-host` installiert die neue Version, prüft, dass sie startet, und startet sich neu. Klappt das nicht, bleibt die bisherige Version. Die vorherige Version lässt sich dort auch wiederherstellen.

Auf der Kommandozeile geht dasselbe mit `sudo -u app-host /opt/app-host/venv/bin/app-host-update` (`--check` nur nachsehen, `--previous` zurück).

## Entwicklung

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]' -e client
python -m pytest              # ohne Docker
python -m pytest -m integration   # mit Docker
```

Wie Pull Requests, Review und Releases ablaufen, steht in [`CLAUDE.md`](CLAUDE.md).
