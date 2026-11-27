# Jam Recorder 0.1.1-beta.1 – Hardware-Beta (Quellprojekt)

Ein headless, lokaler musikalischer Flugschreiber für den Raspberry Pi 2B (32 Bit), USB-Audio und USB-/ALSA-MIDI. Ziel: Strom ein, Musik machen, nichts bedienen. Dieses Projekt enthält die Anwendung, die Systemintegration und einen automatisierten SD-Image-Builder. **Es ist noch kein gebautes oder auf einem Pi gestartetes Image.** Die Hardware-Abnahme steht aus.

## Verhalten ab Werk

- **Daueraufnahme**, ohne Audioschwelle, ohne MIDI-Pflicht und ohne Netzwerk. Bei Anschluss eines unterstützten USB-Audiogeräts beginnt die Aufnahme automatisch.
- Standard: **48 kHz, 24 Bit PCM WAV**, ohne Effekte oder Normalisierung. Das Gerät muss einen unterstützten nativen ALSA-Modus bereitstellen. Bei abweichender nativer Rate wird diese angezeigt; keine heimliche Resampling-Stufe. 16-Bit-Quellen werden verlustfrei auf 24-Bit-WAV aufgefüllt; das erhöht nicht deren Auflösung. 32-Bit-Integer wird auf 24 Bit reduziert.
- 4 Eingänge: zwei separate, exakt synchronisierte Stereo-WAVs pro Abschnitt: 1=L/2=R, 3=L/4=R. 2 Eingänge: eine Stereo-WAV. Bei weiteren Eingängen werden Paare und gegebenenfalls ein verbleibender Mono-Kanal angelegt. Bis 32 Eingänge werden softwareseitig unterstützt; der Pi 2 hat reale USB-/CPU-Grenzen.
- Alle 900 Sekunden bzw. nach genau **43.200.000 Frames bei 48 kHz** wird ein neuer Abschnitt angelegt. Der Audiostream bleibt offen; die Capture-Thread puffert während des Dateiwechsels. Identische Stream-ID und fortlaufender Frame-Offset kennzeichnen zusammenhängende Abschnitte. Bei Gerätefehlern/Überläufen wird ein neuer Stream begonnen und die Unterbrechung angezeigt, niemals durch künstliche Stille kaschiert.
- Ringspeicher: Bei >= 90 % Belegung werden die ältesten abgeschlossenen, nicht geschützten Abschnitte paarweise gelöscht, bis <= 85 % erreicht sind oder keine geeigneten Abschnitte mehr vorhanden sind. Keine Alterslöschung standardmäßig. Optional konfigurierbar. Fremde Dateien und laufende Aufnahmen werden nicht gelöscht. Kann die Belegung nicht unter die obere Schwelle gesenkt werden, wird ein Speicherfehler gemeldet statt Favoriten zu löschen.
- Die drei Modi Daueraufnahme, MIDI Start/Stop/Continue und manuell sind im Web einstellbar. Manuelles Start/Stop ist in jedem Modus möglich. In der Daueraufnahme startet ein Neustart wieder automatisch. MIDI ist auf Audio-Block-Ebene, nicht samplegenau zum externen Transport synchron; kein Pre-Roll und keine Stilleerkennung in dieser Version.
- Dauerhaft gespeicherte Einstellungen: Modus, native Wunschrate, Dateiintervall, USB-Gerät, MIDI-Quelle, Eingangszahl, Stereonamen, Paare aktiv/inaktiv, Speichergrenzen, optionales Höchstalter.
- ALSA direkt, Capture und Webserver getrennt, systemd Neustart und Watchdog. USB-Audio wird automatisch wiedererkannt. MIDI-Gerät wird regelmäßig neu gesucht.
- Schreibgeschützte Basis des Betriebssystems mit RAM-Overlay; separater persistenter ext4-Datenbereich auf der SD. Aufnahme-Checkpoints nach dem ersten geschriebenen Block und danach ca. alle 3 s. Beide Spuren und die Metadaten werden synchronisiert. Beim Neustart werden unterbrochene Dateien auf den letzten gemeinsam bestätigten Sample-Stand repariert. Physische SD-/USB-Flash-Fehler, Controller-Cache oder eine längere Blockade sind nicht vollständig vermeidbar. Nicht sicher reparierbare Reste bleiben erhalten und werden im Status gemeldet.

## Geplante Inbetriebnahme (nach erfolgreichem Image-Build)

1. `jamrecorder-0.1.1-beta.1-pi2-armhf.img.xz` und `SHA256SUMS` aus GitHub Releases laden. Die Prüfsumme kontrollieren. Raspberry Pi Imager: eigenes Image wählen und auf eine SD-Karte schreiben. **Alle vorhandenen SD-Daten werden dabei gelöscht.** Keine OS-Anpassungen im Imager anwenden.
2. SD einsetzen, Ethernet anschließen, UMC404HD (oder anderes kompatibles USB-Audiogerät) anschließen, einschalten. Das Gerät erhält die IP per DHCP. Die Datenpartition wächst beim ersten Start auf die verfügbare Kartengröße. Dieser erste Start kann wesentlich länger dauern als ein normaler Start. Kein Bildschirm, keine Tastatur, kein SSH.
3. Unter `http://jamrecorder.local` im Browser ein eigenes Passwort (mindestens 12 Zeichen) setzen. Aufnahme läuft bereits unabhängig davon. Die erste Einrichtung ausschließlich in einem vertrauenswürdigen Heimnetz durchführen. Falls mDNS nicht funktioniert: IP-Adresse im Router nachsehen.
4. In Windows Explorer `\\jamrecorder.local\recordings` (alternativ `\\<IP-Adresse>\recordings`) öffnen; Benutzer `jamrecorder`, dasselbe Passwort. Das Share ist absichtlich schreibgeschützt. WAVs direkt kopieren bzw. in Reaper importieren. Löschen und Favoritenverwaltung erfolgen im Web.
5. Bei MIDI-Modus den MIDI-Out des Circuit Tracks mit dem MIDI-In des UMC404HD verbinden (oder ein direktes USB-MIDI-Gerät anschließen), MIDI-Transport-Ausgabe im Instrument aktivieren, Quelle im Web auswählen. Ein leeres Circuit-Projekt kann den Recorder für freies Spielen am MiniFreak steuern.

Netzwerk ausschließlich im eigenen LAN; kein Portforwarding, kein öffentliches Internet. Web verwendet lokales HTTP, also keine verschlüsselte Übertragung des Passworts; Samba verwendet SMB2 oder höher und Benutzeranmeldung. Die Ersteinrichtung ist ein bewusstes First-Claim-Verfahren. Es gibt keine universellen Default-Passwörter und keine SSH-Anmeldung. Der Recorder selbst benötigt weder Browserlogin noch Ethernet.

## Speicher und LEDs

Empfehlung: 128 GB High-Endurance SD und geeignetes stabiles Netzteil. Bei 4 Kanälen, 48 kHz/24 Bit: 2,0736 GB pro Stunde, 518,4 MB pro 15-Minuten-Abschnitt (beide WAVs zusammen), 20,736 GB pro 10 Stunden. Tatsächlicher Ringspeicher hängt vom freien Datenbereich, Favoriten und Overhead ab. Kein automatisches Löschen nach drei Tagen, solange Platz vorhanden ist.

Optional: USB-Stick, SSD oder Festplatte vor dem Start anschließen. FAT32, exFAT, NTFS (ntfs-3g), ext2/3/4, Btrfs, XFS und F2FS werden bei verfügbarer Linux-Dateisystemunterstützung automatisch erkannt und beschreibbar eingebunden. Keine Formatierung oder spezielle Kennzeichnung nötig. Nur der Ordner `jamrecordings` wird verwendet, keine fremden Dateien gelöscht. Bei mehreren geeigneten Partitionen kann genau eine mit Label `JAMREC` bevorzugt werden; sonst sichere SD-Auswahl mit Hinweis. Unbekannte, verschlüsselte, beschädigte oder nur lesbare Dateisysteme werden nicht repariert oder formatiert. Nicht während der Aufnahme abziehen; Speicherwechsel durch Neustart. Einstellungen und Passwort bleiben auf der SD. FAT/NTFS bieten weniger Schutz bei Stromausfall als ext4. Die Unterstützung ist auf echten Medien noch zu testen.

| LED | Zielzustand |
|---|---|
| Grün blinkt langsam | Bootet oder bereit im MIDI/manuellen Modus |
| Grün dauerhaft | Aufnahme schreibt tatsächlich Audiodaten |
| Rot dauerhaft | Kein Audiointerface bzw. nicht bereit |
| Rot blinkt | Fehler, auch Unterspannung falls auslesbar |
| Beide aus | Ausgeschaltet |

Die rote LED ist nicht auf jeder Hardware-Revision in gleicher Weise softwaresteuerbar. Das muss am konkreten Pi 2 getestet werden. Die Weboberfläche meldet fehlende LED-Steuerbarkeit. Aktuelle Unterspannung wird über `vcgencmd get_throttled` geprüft, sofern verfügbar. Die rote PWR-LED kann vor dem Start des LED-Dienstes ihr originales Verhalten zeigen.

Der Pi 2 hat keine batteriegepufferte Echtzeituhr. Die letzte bekannte Uhrzeit wird gespeichert, exakte Uhrzeit nach Stromausfall ohne NTP kann aber nicht garantiert werden. Die Reihenfolge und Sample-Offsets der Abschnitte hängen nicht von einer korrekt laufenden Uhr ab.

## Dateistruktur und Reaper

Pro Abschnitt gibt es einen Ordner mit UTC-Zeitstempel, zufälliger Stream-ID und Segmentnummer, zum Beispiel:

```
recordings/
  20261127T100000Z-a1b2c3d4e5f6-000001/
    20261127T100000Z-a1b2c3d4e5f6-000001_01_Circuit.wav
    20261127T100000Z-a1b2c3d4e5f6-000001_02_MiniFreak.wav
    session.json
```

In `session.json` stehen u.a. `stream`, `segment`, `offset`, `frames`, `rate`, `files` und ggf. `recovered`. Innerhalb derselben Stream-ID gilt bei nahtloser Aufnahme: `offset` des nächsten Abschnitts = `offset + frames` des vorherigen. In Reaper beide Spuren pro Abschnitt am gleichen Startpunkt importieren, zeitlich an den vorherigen Abschnitt anschließen; Sample-Raster bzw. exakte Item-Längen verwenden, keine automatische Überblendung. Nach einem Gerätefehler, Neustart oder Formatwechsel nicht einfach eine nahtlose Fortsetzung annehmen. Favoriten schützen beide WAVs eines Abschnitts; Daten regelmäßig auf den PC kopieren. Favoriten sind kein Backup.

## Entwicklungs- und Release-Workflow

Das ZIP enthält den Inhalt eines neuen, eigenen GitHub-Repositories. Nicht in das Onkyo-Projekt mischen. Entpackten Inhalt einschließlich `.github/workflows/build.yml` in ein leeres Repo mit Branch `main` übernehmen. Der Workflow startet bei Push, bei Pull Requests laufen nur Tests. Bei `main`-Push oder manuellem Workflow-Start wird ein Image als Actions-Artefakt gebaut. Ein erfolgreicher Main-Build veröffentlicht Beta-Versionen automatisch als Prerelease mit SHA256SUMS. Kein externer Zugriffstoken nötig, der GitHub-Workflow verwendet sein eingebautes Token.

Der Builder verwendet ein offizielles, 32-Bit Raspberry Pi OS Lite (Bookworm, 2026-10-06) mit fester Downloadadresse und veröffentlichter SHA-256-Prüfsumme. Es erweitert die Partitionen im Image, installiert die ARM-Pakete im emulierten Chroot und integriert die Systemdienste sowie ein ARMv7-initramfs. Der Prozess braucht Netzwerkzugriff, Root-Rechte, loop devices und QEMU-arm/binfmt. Basis: <https://www.raspberrypi.com/software/operating-systems/>. Debian-Paketstände bleiben durch Sicherheitsupdates veränderlich; der Build ist nicht byteidentisch reproduzierbar.

Entwicklertests unter Linux:

```
JAM_FULL_TEST=1 python3 -m unittest discover -s tests -v
python3 -m compileall -q jam tests
```

Die Image-Pipeline selbst wurde in der aktuellen Entwicklungsumgebung **nicht ausgeführt**. Eine fehlende Runner-Fähigkeit, geänderte Paketquelle, Initramfs- oder Boot-Kompatibilität kann Anpassungen erfordern. Es gibt noch keinen veröffentlichten Release und kein echtes SD-Image.

## Bekannte Grenzen / bewusst nicht gebaut

- Ziel 15 s, absolute Obergrenze 30 s bei normalen Kaltstarts: nicht gemessen. Erstes Vergrößern der SD-Partition und Dateisystemreparatur können länger dauern. Kein Versprechen, dass der Pi 2 das Ziel erreicht.
- Echter UMC404HD, MIDI, weitere class-compliant Geräte, SMB von Windows, Stromabschaltungen, SD-Haltbarkeit, Audio-Dropouts bei parallelem Netzwerktransfer und LED-Verhalten sind Hardware-Abnahmepunkte. Ein Softwaretest mit Fake-USB und ALSA-null ist keine Hardware-Abnahme.
- Ziel höchstens 10 Sekunden Verlust bei Stromausfall: Checkpoint-Intervall 3 s plus Puffer/Flash-Verhalten. Nicht garantiert; reale Stromausfälle müssen getestet werden.
- Kein automatisches Fernupdate und keine A/B-Rollback-Partition in dieser Version. Betriebssystemupdates erfolgen kontrolliert über ein neues Image auf einer zweiten SD-Karte. Vorher Aufnahmen sichern. Ein Reflash derselben SD löscht auch den Datenbereich.
- Keine Wi-Fi-Einrichtung, kein AP, keine Cloud, kein Internetzugriff auf das Webinterface. Der Pi 2 hat kein integriertes WLAN. USB-Audiogeräte mit proprietären Treibern/ungewöhnlichen Formaten, Mehrgeräte-Synchronisation oder Kanalzahlen über 32 sind nicht abgedeckt.
- Fehlerbehebung bei beschädigtem Datenträger kann einen SD-Tausch oder eine separate Datenrettung erfordern. Kein Gerät kann absolute Wartungsfreiheit garantieren.

Siehe [ABNAHME.md](ABNAHME.md) für den Testplan.

## Stabilitätsrunde 0.1.1-beta.1

- Speicherpflege im Hintergrund, Aufnahmezustand an bestätigte Checkpoints gekoppelt, Unterbrechungen bleiben nach Neustart sichtbar.
- Webserver mit begrenzten gleichzeitigen Anfragen; niedrigere Priorität für Web/Samba.
- Eingebaute deutschsprachige Bedienungsanleitung, Speicherformat und Fallback-Hinweise in der Oberfläche.
- USB-Medien ohne Neuformatierung, keine automatische Umschaltung im Betrieb.

### Ringspeicher und umbenannte WAV-Dateien (Beta 0.1.2)
Die Ringbelegung ist (ungeschützte WAV-Abschnitte einschließlich aktiver Aufnahme)/(dieselben Bytes + freier Speicher). Favoriten, umbenannte Dateien/Ordner und fremde Dateien zählen nicht zur Ringbelegung. Sie verkleinern die verfügbare Kapazität. Die ursprünglichen Dateinamen werden mit SHA-256 im Manifest erfasst; Abweichungen schützen das gesamte Stereopaar. Umbenennen über Samba ist möglich; manuelles Löschen bleibt möglich. Das Web-Umbenennen schützt dauerhaft. Eine physische Reserve bleibt bestehen. Wichtige Aufnahmen zusätzlich extern sichern.
