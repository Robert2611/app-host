# Wiederherstellen

Anleitung zum Abarbeiten von Hand. Wiederherstellen ist keine Funktion der Oberfläche: Es kommt selten vor, und dann soll jeder Schritt bewusst passieren.

Zwei Fälle:

- [A. Neuaufbau](#a-neuaufbau): Die VM oder der Server ist kaputt. Eine neue VM bekommt `app-host`, die Apps und ihre Daten vom NAS.
- [B. Kaputte Datenbank](#b-kaputte-datenbank): Eine App läuft, aber ihre Datenbank ist unbrauchbar, zum Beispiel nach einer fehlerhaften Version. Eine ältere Sicherung wird zurückgespielt.

Grundregeln für beide Fälle:

- **Versionen:** Eine Sicherung wird mit der App-Version zurückgespielt, zu der sie gehört, oder mit einer neueren. Eine ältere Version mit einer neueren Datenbank geht nicht. Die Version jeder Sicherung steht in `backups.log` und in der Oberfläche.
- **Nichts überschreiben:** Die aktuelle Datenbank wird beiseitegelegt, nie überschrieben. Sicherungen auf dem NAS werden nur gelesen.
- **Prüfsumme:** Vor dem Einspielen wird die SHA-256-Prüfsumme der Sicherung mit `backups.log` verglichen.

Pfade wie in `architecture.md`:

| Was | Wo |
| --- | --- |
| Sicherungen einer App | `/mnt/app-backup/<app>/`, dazu `backups.log` |
| Sicherungen der Konfiguration | `/mnt/app-backup/app-host/<zeit>_config.json`, dazu `backups.log` |
| Dateien einer App auf der VM | `/var/lib/app-host/apps/<app>/` (`app.yaml`, `compose.yml`, `.env`, `data/`) |

`<app>` ist der Name der App, z. B. `brau-app`. Alle Befehle laufen in einer Shell auf der VM.

---

## A. Neuaufbau

### 1. Bereitlegen

Aus dem Passwort-Manager, denn auf dem NAS liegen keine Zugangsdaten:

- Zugang zur NAS-Freigabe (Adresse `//host/freigabe`, Benutzer, Passwort)
- GitHub-Benutzer und Token mit `read:packages` für ghcr.io (nur bei privaten Images)
- die geheimen Einstellungen jeder App (in der Oberfläche als Passwortfeld, z. B. `BASIC_AUTH_PASSWORD` der Brau-App)
- Benutzer und Passwort für die Oberfläche von `app-host`. Hier geht auch ein neues Passwort.

### 2. VM aufsetzen und app-host installieren

1. Eine neue VM mit Debian 13 aufsetzen, mit Netzwerk und `sudo`.
2. `install.sh` des neuesten Release laden und ausführen:

   ```bash
   curl -fLO https://github.com/Robert2611/app-host/releases/latest/download/install.sh
   sudo bash install.sh
   ```

   Es fragt nach den Zugangsdaten aus Schritt 1 und nach dem Port der Oberfläche (bisher 8090). Gib bei der NAS-Freigabe dieselbe wie vorher an. Die Markierung `.nas-marker` ist dort schon vorhanden.
3. Prüfen, dass das NAS eingebunden ist und die Sicherungen zu sehen sind:

   ```bash
   ls /mnt/app-backup/
   ```

   Hier sollte für jede App ein Ordner stehen, dazu `app-host/` und `.nas-marker`.

### 3. Die letzte Konfiguration lesen

```bash
tail -n 1 /mnt/app-backup/app-host/backups.log
```

Die Zeile nennt die neueste Datei (`file`), ihre Prüfsumme (`sha256`) und die Version von `app-host`, die sie geschrieben hat (`app_host_version`). Das frisch installierte `app-host` muss dieselbe oder eine neuere Version haben (oben rechts in der Oberfläche).

Prüfsumme vergleichen, dann die Datei ansehen:

```bash
cd /mnt/app-backup/app-host
sha256sum <datei>          # muss gleich "sha256" aus backups.log sein
python3 -m json.tool <datei>
```

Für jede App unter `apps` stehen dort:

- `image`: das Image, z. B. `ghcr.io/robert2611/brau-app`
- `installed_version`: die zuletzt installierte Version
- `port`: der Port der App
- `auto_update`: ob automatische Updates an waren
- `backup_override`: eine eigene Sicherungsregel, oder `null` für die Regel der App
- `settings`: die Einstellungen ohne die geheimen; die geheimen kommen aus dem Passwort-Manager

Schreib dir diese Werte für jede App auf oder lass die Datei offen.

### 4. Jede App mit ihren Daten zurückholen

Für jede App aus Schritt 3 der Reihe nach:

**4.1 Sicherung wählen.** Die neueste Sicherung steht in der letzten Zeile:

```bash
tail -n 1 /mnt/app-backup/<app>/backups.log
```

Merk dir `file` (z. B. `20261221T120000Z_v1.2.0.sqlite3`), `version` und `sha256`. Die `version` der Sicherung darf nicht neuer sein als `installed_version` aus der Konfiguration. Normalerweise ist sie gleich.

**4.2 Prüfsumme vergleichen:**

```bash
sha256sum /mnt/app-backup/<app>/<file>    # muss gleich "sha256" sein
```

Stimmt sie nicht, nimm die Zeile davor (`tail -n 2`) und so weiter.

**4.3 Namen der Datenbankdatei aus dem Image lesen.** Er steht als `database` in der `app.yaml` des Images:

```bash
# HOME: dort liegt die Anmeldung bei ghcr.io, die install.sh eingerichtet hat
as_app_host() { sudo -u app-host env HOME=/var/lib/app-host "$@"; }
as_app_host docker pull <image>:<installed_version>
id=$(as_app_host docker create <image>:<installed_version>)
as_app_host docker cp "$id:/app-host/app.yaml" - | tar -xO | grep '^database:'
as_app_host docker rm "$id"
```

Beispiel: `database: brau.sqlite3`.

**4.4 Datenbank vorher hineinlegen.** `app-host` lässt einen vorhandenen Datenordner beim Aufnehmen unverändert:

```bash
sudo install -d -o app-host -g app-host -m 0750 /var/lib/app-host/apps/<app>
sudo install -d -o app-host -g app-host -m 0700 /var/lib/app-host/apps/<app>/data
sudo -u app-host cp /mnt/app-backup/<app>/<file> /var/lib/app-host/apps/<app>/data/<database>
sudo -u app-host sha256sum /var/lib/app-host/apps/<app>/data/<database>   # wieder gleich "sha256"
```

**4.5 App aufnehmen.** In der Oberfläche unter „App aufnehmen“:

- Image: `image` aus der Konfiguration
- Version: genau `installed_version`, nicht die neueste
- Port: `port`
- Einstellungen: die Werte aus `settings`, dazu die geheimen aus dem Passwort-Manager
- Automatisches Update: wie `auto_update`. Lass es zunächst aus und schalte es erst nach Schritt 4.6 ein.

`app-host` startet die App und wartet auf ihren Health-Check.

**4.6 Prüfen.** Die App im Browser öffnen: Die Daten müssen da sein. Danach auf der Seite der App:

- die eigene Sicherungsregel einstellen, falls `backup_override` nicht `null` war
- das automatische Update einschalten, falls `auto_update` an war
- „Jetzt sichern“: Die erste Sicherung der neuen VM landet neben den alten. Alte Sicherungen bleiben unverändert.

### 5. Abschluss

- In der Übersicht hat keine App einen Fehler, und oben steht keine Warnung.
- Am nächsten Tag liegt in `/mnt/app-backup/app-host/` eine neue Sicherung der Konfiguration, sobald sich die Konfiguration geändert hat. Das passiert durch das Aufnehmen.

---

## B. Kaputte Datenbank

Die App ist installiert, ihre Datenbank aber unbrauchbar. Eine ältere Sicherung wird eingespielt, die kaputte Datenbank wird beiseitegelegt.

### 1. Sicherung wählen und prüfen

1. Auf der Seite der App in der Oberfläche die Liste der Sicherungen ansehen: Zeitpunkt, Version, Anlass. Die neueste Sicherung steht oben.
2. Eine Sicherung von **vor** dem Fehler wählen. Eine Sicherung mit Anlass „vor Update“ ist der Stand direkt vor einem Update, also oft die richtige nach einer fehlerhaften Version.
3. Bei ihr auf „Prüfen“ klicken. Die Prüfung muss „in Ordnung“ melden, mit passender Prüfsumme und ohne Integritätsfehler.
4. Dateiname, Version und Prüfsumme merken (`file`, `version`, `sha256` aus `/mnt/app-backup/<app>/backups.log`).

### 2. Welche Version danach laufen soll

- **Die Sicherung gehört zur installierten Version oder zu einer älteren**, und die installierte Version ist in Ordnung: Die Version bleibt.
- **Die installierte Version ist fehlerhaft** und hat die Datenbank zerstört: Danach soll die Version der Sicherung laufen. Das ist der Rückweg in Schritt 5.

In beiden Fällen jetzt auf der Seite der App **das automatische Update ausschalten**. Sonst kann `app-host` mitten im Ablauf oder gleich danach wieder auf die fehlerhafte Version aktualisieren.

### 3. App anhalten

```bash
cd /var/lib/app-host/apps/<app>
sudo -u app-host docker compose --project-name <app> --file compose.yml --env-file .env stop
```

### 4. Kaputte Datenbank beiseitelegen, Sicherung einspielen

Den Namen der Datenbankdatei zeigt `grep '^database:' app.yaml`.

```bash
cd /var/lib/app-host/apps/<app>
aside="beiseite-$(date +%Y%m%dT%H%M%S)"
sudo -u app-host mkdir -m 0700 "$aside"
# die Datenbank mit ihren Begleitdateien, falls vorhanden
for f in <database> <database>-wal <database>-shm; do
  [ -e "data/$f" ] && sudo -u app-host mv "data/$f" "$aside/"
done
# erst unter temporärem Namen, dann umbenennen: nie eine halbe Datei
sudo -u app-host cp /mnt/app-backup/<app>/<file> data/.restore.tmp
sudo -u app-host sha256sum data/.restore.tmp      # muss gleich "sha256" sein
sudo -u app-host mv data/.restore.tmp data/<database>
```

Der Ordner `beiseite-<zeit>` liegt außerhalb von `data/`, also nicht im Container. `app-host` fasst ihn nicht an.

### 5. App wieder starten

**Version bleibt:**

```bash
cd /var/lib/app-host/apps/<app>
sudo -u app-host docker compose --project-name <app> --file compose.yml --env-file .env up -d
```

**Zurück zur Version der Sicherung:** Die App bleibt angehalten. Auf ihrer Seite in der Oberfläche die Version der Sicherung wählen. Die Seite fragt nach, weil die Version älter ist. Dann „Update“. `app-host` startet die gewählte Version und wartet auf den Health-Check.

Vor dem Update legt `app-host` wie immer eine Sicherung an („vor Update“). Sie enthält die eben eingespielte Datenbank, trägt aber die Nummer der fehlerhaften Version, von der aus aktualisiert wurde. Ihr Export fehlt, weil die App angehalten war. Diese Sicherung später nicht zum Wiederherstellen wählen, sondern die ursprüngliche Sicherung.

### 6. Prüfen und aufräumen

- Die App im Browser öffnen: Die Daten müssen dem Stand der Sicherung entsprechen.
- In der Übersicht hat die App keinen Fehler.
- „Jetzt sichern“, damit der wiederhergestellte Stand als neueste Sicherung auf dem NAS liegt.
- Das automatische Update erst wieder einschalten, wenn es eine Version mit dem Fehler behoben gibt. Sonst kommt die fehlerhafte Version zurück.
- Den Ordner `beiseite-<zeit>` nach einigen Tagen löschen, wenn alles läuft:

  ```bash
  sudo rm -r /var/lib/app-host/apps/<app>/beiseite-<zeit>
  ```
