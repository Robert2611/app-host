# app-host: Anforderungen

Verwaltungstool für selbst gehostete Apps auf einer VM. Es installiert die Apps, spielt Updates ein und sichert ihre Daten, für alle Apps der VM gemeinsam und mit einer Weboberfläche.

---

# Rahmenbedingungen

- Einzelnutzer, keine Benutzerverwaltung
- Zugang mit Benutzername und Passwort (HTTP Basic Auth)
- Läuft auf einer **Debian-VM** (Debian 12/13) auf Proxmox, **direkt als systemd-Dienst** und nicht als Container
- Die Apps laufen als **Docker-Container** auf derselben VM; `app-host` steuert sie
- Kein Reverse-Proxy: Die Oberfläche wird direkt über IP und Port der VM aufgerufen. Sie ist nur im Heimnetz erreichbar und nicht aus dem Internet.
- Updates werden **gezogen, nicht geschoben**: `app-host` holt neue Versionen selbst ab, niemand greift von außen auf die VM zu
- Die erste App ist die Brau-App. Weitere Apps kommen voraussichtlich dazu; die Finanzprognose soll später umgestellt werden.

---

# Funktionen

## 1. Apps verwalten

- Eine App wird aus ihrem Docker-Image aufgenommen. Das Image enthält eine **Beschreibungsdatei** mit den Angaben der App, zum Beispiel:
  - Name
  - Image auf ghcr.io
  - Standard-Port
  - Datenbankdatei (SQLite)
  - Health-Check
  - optional ein Befehl, der die Daten als lesbare JSON-Datei ausgibt
- Bei der Aufnahme fragt `app-host` die Einstellungen der App ab (z. B. Port, Zugangsdaten der App) und startet sie.
- Jede App bekommt einen eigenen Datenordner auf der VM. Die Daten liegen außerhalb des Containers und überstehen Updates.
- Die Apps dürfen sich nicht gegenseitig stören: eigener Container, eigene Daten, eigener Port.
- Code für Installation, Update oder Sicherung gehört nicht in die Apps, sondern nach `app-host`.

## 2. Versionen und Updates

- `app-host` erkennt neue Versionen jeder App auf ghcr.io.
- Es gibt zwei Arten von Versionen:
  - **Release-Versionen** (z. B. `v1.4.0`), entstehen aus einem GitHub-Release
  - **Entwicklungsversionen**, die ohne Release entstehen. Nicht jede Änderung bekommt ein Release.
- Pro App gibt es in der Oberfläche eine **Auswahlliste der verfügbaren Versionen** (Releases und Entwicklungsversionen) und einen Knopf zum Installieren:
  - Der Normalfall ist ein Klick: auf die neueste Version aktualisieren, wenn eine neuere da ist.
  - Daneben lässt sich jede andere verfügbare Version auswählen und installieren, auch eine ältere oder eine Entwicklungsversion.
- Die installierte Version und ob sie ein Release oder eine Entwicklungsversion ist, sind jederzeit sichtbar.
- Pro App einstellbar: neue Release-Versionen **automatisch einspielen** oder **nur anzeigen**. Entwicklungsversionen werden nie automatisch eingespielt.
- **Vor jedem Update wird die Datenbank gesichert** (siehe Sicherung), auch beim Wechsel auf eine ältere Version.
- Wird eine **ältere Version** gewählt, weist `app-host` darauf hin, dass die ältere Version mit den Daten einer neueren Version eventuell nicht zurechtkommt.
- Nach dem Start prüft `app-host` den Health-Check und zeigt an, ob das Update geklappt hat. Ein **automatisches Zurückrollen gibt es nicht**: Klappt eine Version nicht, wird eine andere Version installiert oder eine korrigierte veröffentlicht.
- Die Ausgabe des letzten Updates ist in der Oberfläche einsehbar.

## 3. Sicherung

- Gesichert wird die SQLite-Datenbank jeder App, als **saubere Kopie auch während die App läuft**, mit Integritätsprüfung.
- **Zeitpunkt:** sobald seit **einer Stunde keine Änderung** mehr gekommen ist und es seit der letzten Sicherung Änderungen gibt. Kommen ununterbrochen Änderungen, wird spätestens einige Stunden nach der ersten ungesicherten Änderung gesichert (Vorschlag: 4 Stunden).
- Nach einem Neustart der VM, von `app-host` oder einer App gilt dieselbe Regel ab der letzten Änderung weiter.
- Zusätzlich vor jedem Update und per Knopf in der Oberfläche.
- Hat die App einen Export-Befehl, wird bei jeder Sicherung zusätzlich die lesbare JSON-Datei abgelegt.
- **Ziel:** eine gemeinsame NAS-Freigabe für alle Apps, **jede App in einem eigenen Ordner**.
- Wie bei der Finanzprognose:
  - alte Stände werden **nie gelöscht**, jede Sicherung ist eine neue Datei mit Zeitstempel
  - Dateien werden erst unter einem temporären Namen geschrieben und dann umbenannt; ein Abbruch hinterlässt keine halbe Sicherung
  - eine Liste aller Sicherungen mit Prüfsumme
  - eine **Marker-Datei** im Zielordner verhindert, dass Sicherungen bei nicht eingebundenem NAS unbemerkt auf der lokalen Platte landen
  - nach einem Fehler wird es regelmäßig erneut versucht
- Eine Sicherung lässt sich in der Oberfläche **prüfen** (Integrität, Prüfsumme), ohne die Sicherung oder die laufende Datenbank zu verändern.
- Jede Sicherung hält fest, **zu welcher App-Version** sie gehört (Version und Image), damit sie später zur passenden Version zurückgespielt werden kann.

## 4. Wiederherstellen

Wiederherstellen kommt selten vor, muss dann aber zuverlässig klappen. Gesichert werden **nur die Daten der Apps**, kein Abbild der VM: Die Apps selbst lassen sich jederzeit neu installieren.

Zwei Fälle:

- **Neuaufbau:** Die VM oder der Server ist kaputt. Eine neue Debian-VM wird aufgesetzt, `app-host` installiert, die Apps neu installiert und ihre Datenbanken vom NAS zurückgespielt.
- **Kaputte Datenbank:** Eine fehlerhafte Version hat die Datenbank einer App unbrauchbar gemacht. Eine ältere Sicherung wird zurückgespielt.

Anforderungen:

- **Versionen passen zusammen:** Eine Sicherung wird mit der App-Version zurückgespielt, zu der sie gehört, oder mit einer neueren. Jede neuere Version einer App muss die Datenbank älterer Versionen übernehmen können (Anforderung an die Apps). Eine ältere Version mit einer neueren Datenbank wird nicht unterstützt.
- **Images bleiben verfügbar:** Release-Images auf ghcr.io werden nie gelöscht, damit es zu jeder Sicherung eine passende Version gibt. Für Entwicklungsversionen siehe offene Punkte.
- **Konfiguration mitsichern:** Neben den Datenbanken sichert `app-host` seine eigene Konfiguration aufs NAS: welche Apps installiert sind, in welcher Version, mit welchen Einstellungen (Port, automatisches Update usw.). Damit lässt sich nach einem Neuaufbau der alte Stand herstellen, ohne sich an die Einstellungen erinnern zu müssen.
- **Zugangsdaten** (NAS, ghcr.io, Passwörter) liegen nicht im Klartext auf dem NAS. Sie müssen beim Neuaufbau zur Hand sein (z. B. im Passwort-Manager); die Installationsanleitung weist darauf hin.
- **Vor dem Zurückspielen** wird die aktuelle Datenbank der App beiseitegelegt, nicht überschrieben.
- Der Ablauf für beide Fälle ist **dokumentiert** und wurde mindestens einmal auf einer frischen VM durchgespielt.

## 5. Übersicht und Fehler

- Eine Übersicht zeigt für jede App: läuft sie, installierte Version, verfügbare neuere Version, letzte Sicherung, letzter Fehler.
- Fehler (fehlgeschlagene Sicherung, NAS nicht eingebunden, Update nicht gesund, neue Versionen nicht abrufbar) werden **deutlich** angezeigt, nicht nur in einem Protokoll.
- Fällt `app-host` selbst aus, gibt es weder Updates noch Sicherungen. Das muss auffallen (wie genau, siehe offene Punkte).

## 6. Installation und Update von `app-host` selbst

- Einrichtung auf einer frischen Debian-VM mit **einem Skript** aus dem GitHub-Release: Docker, Login bei ghcr.io, NAS-Freigabe, Zugangsdaten und Port von `app-host`.
- Das Skript kann erneut ausgeführt werden, um Einstellungen zu ändern.
- `app-host` aktualisiert sich selbst aus seinen GitHub-Releases, auch per Knopf in der Oberfläche. Vor dem Neustart wird geprüft, ob die neue Version startet.

---

# Spätere Erweiterungen

- Umstellung der Finanzprognose auf `app-host`
- Benachrichtigungen außerhalb der Oberfläche (E-Mail, Push)
- Zurückspielen einer Sicherung per Knopf

---

# Offene Punkte

- **Entwicklungsversionen:** Wie entstehen sie? Zum Beispiel automatisch bei jedem Push auf `main` der App, oder von Hand angestoßen wie der `dev`-Build bei BarBot4. Wie viele bleiben in der Auswahl sichtbar?
- **Port von `app-host`:** Vorschlag 8090.
- **Ausfall von `app-host`:** Wie fällt er auf, solange es keine Benachrichtigungen gibt?
- **Höchstwartezeit der Sicherung:** 4 Stunden bestätigen.
- **Wiederherstellen in der Oberfläche oder von Hand?** Vorschlag: geführt in `app-host` (Sicherung wählen, passende Version wird installiert, Datenbank wird eingespielt), weil der Ablauf selten ist und von Hand leicht ein Schritt vergessen wird. Nach einem Neuaufbau erkennt `app-host` die Sicherungen auf dem NAS und bietet an, die Apps im alten Stand wiederherzustellen.
- **Sicherungen von Entwicklungsversionen:** Werden alte Entwicklungs-Images aufgeräumt, fehlt zu deren Sicherungen die genaue Version. Dann muss die nächste neuere Version die Datenbank übernehmen. Entwicklungs-Images nie löschen, oder das so akzeptieren?
