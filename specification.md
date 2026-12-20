# app-host: Anforderungen

Verwaltungstool für selbst gehostete Apps auf einer VM. Es installiert die Apps, spielt Updates ein und sichert ihre Daten, für alle Apps der VM gemeinsam und mit einer Weboberfläche.

---

# Rahmenbedingungen

- Einzelnutzer, keine Benutzerverwaltung
- Zugang mit Benutzername und Passwort (HTTP Basic Auth)
- Läuft auf einer **Debian-VM** (Debian 12/13) auf Proxmox, **direkt als systemd-Dienst** und nicht als Container
- Die Apps laufen als **Docker-Container** auf derselben VM; `app-host` steuert sie
- Kein Reverse-Proxy: Die Oberfläche wird direkt über IP und Port der VM aufgerufen, Standard-Port **8090**. Sie ist nur im Heimnetz erreichbar und nicht aus dem Internet.
- Updates werden **gezogen, nicht geschoben**: `app-host` holt neue Versionen selbst ab, niemand greift von außen auf die VM zu
- **Sprache:** Code, Kommentare, Datei-, Feld- und Befehlsnamen sind englisch, auch in der Beschreibungsdatei und der Statusdatei. Nur die Oberfläche (Texte, die der Nutzer sieht) ist deutsch.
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
  - optional die Regel für die Sicherung (siehe Sicherung)
- Bei der Aufnahme fragt `app-host` die Einstellungen der App ab (z. B. Port, Zugangsdaten der App) und startet sie.
- Jede App bekommt einen eigenen Datenordner auf der VM. Die Daten liegen außerhalb des Containers und überstehen Updates.
- Die Apps dürfen sich nicht gegenseitig stören: eigener Container, eigene Daten, eigener Port.
- Code für Installation, Update oder Sicherung gehört nicht in die Apps, sondern nach `app-host`.

## 2. Versionen und Updates

- `app-host` erkennt neue Versionen jeder App auf ghcr.io.
- Jede Version einer App ist ein **GitHub-Release** (z. B. `v1.4.0`). Es gibt keine getrennten Entwicklungsversionen: Jede neue Version wird als Release veröffentlicht.
- Pro App gibt es in der Oberfläche eine **Auswahlliste der verfügbaren Versionen** und einen Knopf zum Installieren:
  - Der Normalfall ist ein Klick: auf die neueste Version aktualisieren, wenn eine neuere da ist.
  - Daneben lässt sich jede andere verfügbare Version auswählen und installieren, auch eine ältere.
- Die installierte Version ist jederzeit sichtbar.
- Pro App einstellbar: neue Versionen **automatisch einspielen** oder **nur anzeigen**.
- **Vor jedem Update wird die Datenbank gesichert** (siehe Sicherung), auch beim Wechsel auf eine ältere Version.
- Wird eine **ältere Version** gewählt, weist `app-host` darauf hin, dass die ältere Version mit den Daten einer neueren Version eventuell nicht zurechtkommt.
- Nach dem Start prüft `app-host` den Health-Check und zeigt an, ob das Update geklappt hat. Ein **automatisches Zurückrollen gibt es nicht**: Klappt eine Version nicht, wird eine andere Version installiert oder eine korrigierte veröffentlicht.
- Die Ausgabe des letzten Updates ist in der Oberfläche einsehbar.

## 3. Sicherung

- Gesichert wird die SQLite-Datenbank jeder App, als **saubere Kopie auch während die App läuft**, mit Integritätsprüfung.
- **Zeitpunkt:** Jede App hat eine Regel für die geplante Sicherung. Es gibt drei Arten:
  - `on_change` (Standard): sobald seit einer Ruhezeit keine Änderung mehr gekommen ist und es seit der letzten Sicherung Änderungen gibt. Kommen ununterbrochen Änderungen, wird spätestens nach einer Höchstzeit ab der ersten ungesicherten Änderung gesichert. Standardwerte: **1 Stunde** Ruhe, spätestens **4 Stunden**. Passt für Apps, in denen ab und zu etwas eingetragen wird.
  - `daily`: einmal am Tag zu einer festen Uhrzeit, nur wenn sich seit der letzten Sicherung etwas geändert hat. Passt für Apps, die oft oder ständig schreiben.
  - `manual`: keine geplante Sicherung.
- **Wo die Regel steht:** Die Beschreibungsdatei der App legt den Standard fest, zum Beispiel:
  ```yaml
  backup:
    schedule: on_change
    quiet: 1h
    max_delay: 4h
  ```
  Fehlt der Eintrag, gilt `on_change` mit 1 Stunde / 4 Stunden. In der Oberfläche von `app-host` lässt sich die Regel pro App überschreiben, ohne ein neues Release der App. Die Übersicht zeigt, ob der Standard der App oder eine eigene Einstellung gilt. Die Überschreibung gehört zur Konfiguration von `app-host` und wird mitgesichert.
- Weitere Arten (z. B. stündlich, wöchentlich) können später dazukommen; das Format der Beschreibungsdatei hat dafür eine Versionsnummer.
- Nach einem Neustart der VM, von `app-host` oder einer App gilt dieselbe Regel ab der letzten Änderung weiter.
- **Unabhängig von der Regel** wird immer vor jedem Update gesichert, und jede App lässt sich per Knopf in der Oberfläche sichern.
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
- **Images bleiben verfügbar:** Images auf ghcr.io werden nie gelöscht, damit es zu jeder Sicherung eine passende Version gibt.
- **Konfiguration mitsichern:** Neben den Datenbanken sichert `app-host` seine eigene Konfiguration aufs NAS: welche Apps installiert sind, in welcher Version, mit welchen Einstellungen (Port, automatisches Update usw.). Damit lässt sich nach einem Neuaufbau der alte Stand herstellen, ohne sich an die Einstellungen erinnern zu müssen.
- **Zugangsdaten** (NAS, ghcr.io, Passwörter) liegen nicht im Klartext auf dem NAS. Sie müssen beim Neuaufbau zur Hand sein (z. B. im Passwort-Manager); die Installationsanleitung weist darauf hin.
- Wiederherstellen ist **keine Funktion der Oberfläche**, sondern eine **Anleitung** zum Abarbeiten von Hand, Schritt für Schritt für beide Fälle: welche Sicherung, welche App-Version dazu installieren, wie die Datenbank eingespielt wird. Die aktuelle Datenbank wird dabei beiseitegelegt, nicht überschrieben.
- Die Anleitung wurde mindestens einmal auf einer frischen VM durchgespielt.

## 5. Übersicht und Fehler

- Eine Übersicht zeigt für jede App: läuft sie, installierte Version, verfügbare neuere Version, letzte Sicherung, letzter Fehler.
- Fehler (fehlgeschlagene Sicherung, NAS nicht eingebunden, Update nicht gesund, neue Versionen nicht abrufbar) werden **deutlich** angezeigt, nicht nur in einem Protokoll.
- Fällt `app-host` selbst aus, gibt es weder Updates noch Sicherungen. Das muss auffallen.

### Anzeige in den Apps

- **In jeder App**, die gerade offen ist, ist sichtbar, ob `app-host` läuft und ob mit Sicherung und Updates alles in Ordnung ist. Man muss dafür nicht die Oberfläche von `app-host` öffnen.
- Die App zeigt mindestens:
  - eine deutliche Warnung, wenn `app-host` nicht läuft oder sich seit einiger Zeit nicht gemeldet hat
  - eine deutliche Warnung, wenn die letzte Sicherung dieser App fehlgeschlagen ist oder das NAS nicht eingebunden ist
  - wann diese App zuletzt gesichert wurde
  - ob eine neuere Version dieser App verfügbar ist
  - einen Link zur Oberfläche von `app-host`
- **Verbindung über eine Statusdatei:** `app-host` schreibt pro App regelmäßig (z. B. jede Minute) eine Statusdatei in einen Ordner, der in den Container der App eingebunden ist; die App liest sie nur. Die Datei enthält einen Zeitstempel. Fehlt die Datei oder ist der Zeitstempel zu alt (z. B. älter als 10 Minuten), zeigt die App „`app-host` nicht erreichbar“.
  - Vorteil gegenüber einer Netzwerkverbindung zwischen App und `app-host`: Die App braucht keinen Zugang zu `app-host`, keine Zugangsdaten und keine Netzwerk-Einstellungen. Gerade ein Ausfall von `app-host` fällt so zuverlässig auf, weil der Zeitstempel dann nicht mehr erneuert wird.
  - Die Apps schreiben nichts in diesen Ordner; Aktionen (Update, Sicherung per Knopf) gibt es nur in der Oberfläche von `app-host`.
- Das Format der Statusdatei ist für alle Apps gleich und gehört zur Schnittstelle zwischen `app-host` und den Apps (siehe Abschnitt 7).

## 6. Installation und Update von `app-host` selbst

- Einrichtung auf einer frischen Debian-VM mit **einem Skript** aus dem GitHub-Release: Docker, Login bei ghcr.io, NAS-Freigabe, Zugangsdaten und Port von `app-host`.
- Das Skript kann erneut ausgeführt werden, um Einstellungen zu ändern.
- `app-host` aktualisiert sich selbst aus seinen GitHub-Releases, auch per Knopf in der Oberfläche. Vor dem Neustart wird geprüft, ob die neue Version startet.

## 7. Schnittstelle zu den Apps und gemeinsames Paket

### Formate als Vertrag

- Die **Beschreibungsdatei** und die **Statusdatei** sind die Schnittstelle zwischen `app-host` und den Apps. Ihre Formate sind in diesem Repository beschrieben und für alle Apps gleich.
- Jedes Format trägt eine **Versionsnummer**. Eine App kann sich an die Formate halten, egal in welcher Sprache sie geschrieben ist.
- `app-host` und die Apps werden unabhängig voneinander aktualisiert. Ändert sich das Format der Statusdatei, schreibt `app-host` das bisherige Format weiter mit, bis alle Apps umgestellt sind. Eine noch nicht aktualisierte App darf nie fälschlich „`app-host` nicht erreichbar“ anzeigen.
- `app-host` lehnt eine App mit einer ungültigen Beschreibungsdatei oder einer Formatversion, die es nicht kennt, verständlich ab.

### Gemeinsames Paket für die Apps

Code, den mehrere Apps brauchen, liegt als **Python-Paket** in diesem Repository. Es ist eine fertige Umsetzung der Formate; Apps, die es nicht nutzen können, halten sich direkt an die Formate. Das Paket enthält:

- **Statusdatei lesen:** einlesen, Alter des Zeitstempels prüfen und daraus den Zustand für die Anzeige machen (alles in Ordnung, Sicherung fehlgeschlagen, NAS nicht eingebunden, neuere Version verfügbar, `app-host` nicht erreichbar).
- **Warnung für die Weboberfläche:** ein fertiger Baustein (kleine JavaScript-Komponente) mit dem Hinweis und dem Link zu `app-host`, damit die Anzeige in allen Apps gleich aussieht und gleich formuliert ist. Er lässt sich auch in Apps ohne Python-Backend einbinden.
- **Prüfwerkzeug für die Beschreibungsdatei:** ein Befehl, den die CI einer App aufruft, damit eine ungültige Beschreibungsdatei vor dem Release auffällt und nicht erst beim Installieren auf der VM.

Verteilung:

- Das Paket wird bei jedem Release von `app-host` als **Wheel** an das GitHub-Release angehängt. Kein PyPI.
- Eine App bindet es in einer **festen Version** direkt aus dem GitHub-Release ein und aktualisiert es bewusst.

---

# Spätere Erweiterungen

- Umstellung der Finanzprognose auf `app-host`
- Benachrichtigungen außerhalb der Oberfläche (E-Mail, Push)
