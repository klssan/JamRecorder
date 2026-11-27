# Abnahmeplan – Raspberry Pi Jam Recorder

## Automatisierte Softwaretests – lokal ausgeführt

| Test | Ergebnis |
|---|---|
| Sample-genaue Trennung zweier Stereo-WAVs bei unregelmäßigen Capture-Blöcken | bestanden |
| 15 Minuten bei 48 kHz / 24 Bit, 43.200.000 Frames plus 12.345 Frames, unabhängiger SHA-256-Vergleich beider zusammengesetzter Stereospuren | bestanden |
| WAV-Header, Mono-Padding, Kanalreihenfolge und deaktivierte Paare | bestanden |
| 16-/24-/32-Bit-PCM-Umwandlung und ALSA-null-Capture | bestanden |
| 90/85-%-Löschlogik, Reihenfolge trotz Uhrzeitwechsel, Schutz laufender und favorisierter Abschnitte | bestanden |
| Wiederherstellung letzter gemeinsamer Checkpoint, gekürzte Spur, ungesicherte Reste nicht löschen | bestanden |
| Web-API: Einrichtung/Login (Samba-Helper simuliert), Origin-Prüfung, Einstellungen, Range-Download, Favoriten, Umbenennen, Traversal-Schutz | bestanden |
| Daemon-Prozess mit simuliertem USB/MIDI: Daueraufnahme, harter Prozessabbruch, Recovery, alle 3 Modi, USB-Hotplug, sauberer Stop | bestanden |

Gesamt: 24 Tests erfolgreich (0.1.1-beta.1). Zusätzlich: USB-Dateisystemauswahl und Mount-Optionen, Fehlerweitergabe, Checkpoint-Status und Hintergrund-Speicherpflege. Kein physischer Pi, kein echter USB-Audiostream und kein echter Samba-Client beteiligt. Shell-/Python-/JavaScript-Syntax zusätzlich geprüft.

## Stufe 1 – Image-Build und erster Start (offen)

- CI: GitHub Actions Image-Job erfolgreich; Artefakt enthält `.img.xz`, SHA256SUMS; Root- und Datenpartition vorhanden. Initramfs ist für ARMv7. Installation auf leerer SD über Raspberry Pi Imager.
- Boot mit Ethernet und UMC404HD, kein Monitor/Keyboard; erste automatische Partitionsvergrößerung prüfen. Nach abgeschlossenem ersten Start 10 normale Kaltstarts: Zeit ab Strom an bis grün dauerhaft/echte Audioaufnahme messen. Ziel <=15 s, Obergrenze 30 s; nicht durch bloßen Prozessstart messen. Ohne Netzwerk erneut messen.
- Windows: Browser via mDNS und IP, einmaliges Passwort, Samba-Anmeldung und Copy/Play. Neustart: Auth und Einstellungen erhalten.
- Basis: read-only physischer Root, flüchtiges Overlay, boot FAT ro, Daten ext4 rw; keine Aufnahme im Overlay oder bei fehlendem Datenmount.

- Externe Datenträger: FAT32, exFAT, NTFS, ext4 sowie Btrfs/XFS/F2FS soweit Treiber vorhanden, jeweils mit bereits vorhandenen Fremddateien. Schreibprobe, 15-Minuten-Dateiwechsel, Favoriten, 90/85-%-Löschlogik, Reboot und Samba testen. Keine fremden Dateien verändern. Mehrere Partitionen, schreibgeschützte und unbekannte Formate: sicherer SD-Fallback mit sichtbarem Hinweis. USB-Medium nur bei ausgeschaltetem Pi wechseln.

## Stufe 2 – echtes Audio (offen)

- UMC404HD: unabhängige Testsignale auf 1,2,3,4; Reihenfolge L/R und keine Vertauschung. 48 kHz, 24 Bit, zwei Stereo-WAVs prüfen. Mindestens 45 Minuten durchgehend mit externer Referenz aufnehmen; Frame-Counts, Stream-ID, Offset, Sample-Kontinuität und hörbare Übergänge an zwei 15-Minuten-Grenzen prüfen.
- Reaper: beide Paare lückenlos aneinanderreihen. Parallel ein großes WAV via Samba und HTTP herunterladen; erneut auf Overruns prüfen. Jede ALSA-Unterbrechung muss sichtbar sein und eine neue Stream-ID beginnen.
- USB: UMC abziehen, wieder anstecken, Strom am Interface ab-/anschalten. Aufnahme startet in Daueraufnahme ohne Bedienung. Mindestens ein Stereo-USB-Synth und ein weiteres class-compliant Interface ausprobieren. Abweichende native Raten und Mono-Kanal prüfen.
- MIDI: Start/Stop/Continue am Circuit, leeres Projekt beim freien MiniFreak-Spiel, Quelle auswählen, Gerät abziehen; manuelle Aufnahme in allen Modi. MIDI-Start-Latenz und ggf. fehlende Anfangsnoten messen, keine Sample-Genauigkeit zum Transport voraussetzen.

## Stufe 3 – Fehler und Dauerbetrieb (offen)

- Auf einer separaten Test-SD mindestens 50 harte Stromunterbrechungen: mitten im Schreiben, direkt vor/nach Dateigrenze, während des ersten Checkpoints, während Löschung, während Startup. Keine wertvollen Aufnahmen auf der Testkarte. Nach jedem Neustart automatisch aufnahmebereit; WAV-Header lesbar, beide Spuren gleich lang, Metadaten konsistent. Datenverlust in Sekunden dokumentieren; Ziel <=10 s, nicht garantiert.
- Speichergrenzen real füllen: automatische Löschung bei 90%, Rückgang auf ca. 85%; älteste nicht geschützte Abschnitte zuerst, Favoriten und laufende Dateien nie löschen. Wenn nur geschützte Dateien Platz verbrauchen, rotes Fehlersignal und keine unbemerkte Löschung. Nach Freigabe von Speicher automatischer Wiederanlauf. Fremde Dateien bleiben unangetastet.
- Router und Netzwerk mehrfach trennen; Audioaufnahme läuft ohne Unterbrechung weiter, Web/Samba werden nach Wiederanschluss verfügbar.
- Recorder-Prozess und Web-Prozess separat beenden (Entwicklertest), Neustart durch systemd beobachten. Hardware-Watchdog separat testen.
- LEDs: Boot, aufnahmebereit, tatsächliches Schreiben, fehlendes Interface, Speichermangel, Unterspannung; Verfügbarkeit der roten LED-Steuerung am konkreten Pi 2 prüfen.
- 7 Tage Dauerbetrieb, möglichst mit regelmäßigem tatsächlichem Audiosignal. Kein unbemerkter Xrun, kein unbegrenztes Log-/RAM-Wachstum. CPU, RAM, SD-Schreiblatenz, Temperatur und Unterspannung beobachten. Test bei gleichzeitigem Windows-Zugriff. Danach für den Alltag freigeben, nicht vorher.

## Freigabekriterien

- Alle Softwaretests grün und Image-Build erfolgreich.
- Headless Boot und Netzfreigabe ohne Linux-Befehle.
- Echte Audioqualität und lückenlose Dateiwechsel bestätigt.
- Boot- und Recovery-Ziele gemessen und erreicht bzw. Abweichungen ausdrücklich akzeptiert.
- Kein Datenverlust außerhalb dokumentierter Fehlerfälle. Unbekannte oder nicht steuerbare Hardwareeigenschaften sichtbar dokumentiert.
