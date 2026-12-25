# StableDeviceMapping v0.3.0 – experimenteller PackageManager-Kandidat

**Nicht als vollständig erprobte Produktionslösung betrachten.**
Der einmalige Test v0.2.1 auf dem Raspberry Pi hat bestätigt, dass der
originale MK2/MK3-Treiber in einem privaten Mount-Namespace funktioniert,
Instanz 288, der Name Multi und die geprüften Betriebswerte verfügbar waren
und der unveränderte Dienst nach dem Test wieder erfolgreich gestartet wurde.
Dabei lag der physische MK3 bereits auf ttyUSB0: Ein echter Wechsel auf einen
anderen physischen Port, Hotplug und Wiederinstallation nach einem OS-Update
wurden noch nicht geprüft.

## Installation

GitHub-Repository: StableDeviceMapping (Standard: Micha854:main).
Dateien auf Repository-Wurzelebene, setup als ausführbare Datei committen.
Dann im SetupHelper PackageManager das Repository hinzufügen und installieren.

SetupHelper verwaltet den einzelnen Patch für
/opt/victronenergy/mk2-dbus/start-mk2-dbus.sh und dessen Rückbau.
Der Patch ist klein und verwendet ausschließlich die vom Nutzer gelieferte
native Startscript-Struktur. Bei inkompatiblem Firmware-Script muss die
Installation abgebrochen werden. Ein Firmware-Update kann die
Kompatibilitätsprüfung erneut erforderlich machen.

Bei der Erstinstallation wird, sofern eindeutig, die Seriennummer des MK3
automatisch erkannt und dauerhaft in /data/conf/StableDeviceMapping/config.json
gespeichert. Zielinstanz 288; bewusst nur ein MK3 unterstützt.
Eine bereits vorhandene Konfiguration wird nicht überschrieben.
Die Installation fordert keinen Neustart an und aktiviert das Mapping nicht.
Die Freigabe ist an den aktuell installierten Venus-OS-Build gebunden: Nach
einem OS-Update wird ein kompatibler Hook durch SetupHelper wiederhergestellt,
aber Mapping bleibt bis zur erneuten ausdrücklichen Freigabe nativ.

    python3 /data/StableDeviceMapping/control.py status

Die Freigabe ist bewusst separat. Vor der ersten Freigabe empfohlen:
echten abweichenden ttyUSB-Port mit dem abgesicherten Fern-Test v0.2.1
im Originalzustand prüfen (bevor der PackageManager-Hook installiert ist).
Wer ausdrücklich die experimentelle Nutzung ohne diesen Nachweis akzeptiert,
kann nach Installation und vorhandener Rückfallmöglichkeit vor Ort freigeben:

    python3 /data/StableDeviceMapping/control.py enable-experimental

Der Befehl erzeugt ausschließlich die Freigabedatei. Er startet keine Dienste
und ändert keine ESS-, DVCC- oder BMS-Einstellungen. Kein erzwungener Reboot.
Bei ttyUSB0 wird immer ausschließlich der unveränderte Originaltreiber gestartet.

## Automatischer Ablauf (nur experimentell freigegeben)

* Der native Serial-Starter verwaltet den echten Port und die Dienstbehandlung
  beim Abziehen weiter.
* Nur MK3-USB, der konfigurierte Adapter, ein realer Port ungleich ttyUSB0,
  vorhandenes ttyUSB0-Zeichengerät, bekannte Netzspannung und keine
  bekannte VE.Bus-Instanz-Kollision kommen für ein Mapping infrage.
* In einem privaten Mount-Namespace wird der MK3 für den Originaltreiber
  auf /dev/ttyUSB0 gebunden. Der bestehende Treiber und die existierende
  Einstellungsdatei mkxport-ttyUSB0.settings bleiben verwendet.
* Ein Supervisor beobachtet den Start (ca. 40 Sekunden Prüfzeit). Bei drei
  erfolgreichen Prüfungen bleiben Treiber und Namespace bestehen.
  D-Bus-Instanz, Systemcalc-Auswahl, AC-Versorgung, VebusError, GridLost
  (leerer Alarmwert während Initialisierung möglich), aktiver
  Batterie-Monitor, reale Geräteidentität und Guard-Status werden geprüft.
* Bei fehlgeschlagener Vorprüfung, negativem Ergebnis oder unerwartetem
  Treiberausstieg wird der gemappte Treiber erst beendet, bevor der native
  Start erfolgt. Ein Fehlschlag sperrt weitere experimentelle Mapping-Versuche
  bis zum nächsten Boot. Bei entferntem MK3 übernimmt der Serial-Starter.
* Ist Netzstatus beim Boot noch nicht bekannt, ist ttyUSB0 nicht vorhanden
  oder besteht ein Schutzproblem, wird der native Start bevorzugt. In diesen
  Fällen KANN die Instanz wechseln: keine garantierte Stabilisierung.

Status und Logs:

    python3 /data/StableDeviceMapping/control.py status
    cat /run/StableDeviceMapping/status.json

Die Treiber-Logs verbleiben wie zuvor in /var/log/mk2_dbus.ttyUSB*/current.
status.json ist optional: bei nativem ttyUSB0-Start greift der Wrapper nicht.

## Deaktivieren / Deinstallieren

    python3 /data/StableDeviceMapping/control.py disable

Das entfernt die Freigabe für künftige Starts. Ein gerade laufender Treiber
wird absichtlich nicht unterbrochen. Deinstallation entfernt über SetupHelper
den Patch und die Freigabe; die Seriennummer-Konfiguration bleibt erhalten.
Falls aktuell ein gemappter Treiber läuft, erfolgt die Rückkehr zum nativen
Start beim nächsten kontrollierten Dienststart bzw. Boot. Keine Firmware-
Aktualisierung oder Remote-VEConfigure mit aktivem experimentellem Mapping.

## Grenzen

- Kein garantiertes Sicherheits- oder Rückfallsystem: Systemhänger,
  Kernel-/USB-Fehler, nicht beendbare Prozesse und ein fehlerhafter nativer
  Start können die Wiederherstellung verhindern. Die 40 Sekunden sind ein
  Prüfzeitraum, keine garantierte maximale Ausfallzeit.
- Externe Dienste könnten den stabilisierten VE.Bus-D-Bus-Namen mit einem realen
  USB-Gerät verwechseln. Insbesondere Firmware-Updates und Remote-VEConfigure
  sind ungetestet. Nur bei deaktiviertem und tatsächlich nativ gestartetem
  Treiber verwenden.
- Die Startprüfung ist keine vollständige Prüfung der ESS-Regelung, DVCC
  oder BMS-Sicherheit. Im Normalbetrieb nach der Startprüfung wird ein
  laufender Treiber nicht aufgrund gelegentlicher Alarmwerte neu gestartet.
- Keine Schutzgrenzen oder Leistungsparameter werden durch dieses Paket
  verändert. Bei unbekannter Lage hat native Kommunikation Vorrang vor VRM-
  Kosmetik.
- Die PackageManager-Integration wurde lokal mit einem Patch-Dry-Run und
  Softwaretests geprüft, noch nicht auf diesem Venus-OS-Gerät installiert.

Lokale Tests (ohne echten Treiber/Hardware):

    python3 -m unittest discover -s tests -v
