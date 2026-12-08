<img src="assets/icon.svg" width="64" height="64" alt="">

# Medien-Server

Der Server-Teil zu [OfflineMedia](https://github.com/liebjohann-netizen/offlinemedia): Ein Laptop oder kleiner Server lädt Videos, Podcasts, Hörspiele und freie E-Books herunter, sortiert sie und synchronisiert sie per Syncthing aufs Handy. Dort spielt OfflineMedia alles werbefrei und offline ab.

| Dienst | Port | Aufgabe |
|---|---|---|
| Medien-Cockpit | 8080 | Zentrale Übersicht; Dateien per Drag & Drop hochladen (EPUB/PDF, Videos, Audio) |
| [MeTube](https://github.com/alexta69/metube) | 8081 | YouTube-Downloader (yt-dlp) |
| [MeTube Companion](https://github.com/falkloewert/metube-companion) | 8082 | Swipe-Oberfläche + Browser-Erweiterung |
| AudioSwipe | 8083 | Podcasts & Hörspiele swipen |
| BookSwipe | 8084 | Freie E-Books (Project Gutenberg) swipen |
| MediathekSwipe | 8085 | ÖRR-Dokus, Filme & Serien (ARD, ZDF, ARTE, 3sat, funk, Phoenix) swipen |
| Syncthing | 8384 | Sync zum Handy |

Alle Web-Oberflächen lauschen nur auf `127.0.0.1`. Fürs Handy unterwegs empfiehlt sich Tailscale (`tailscale serve`).

## Installation
```bash
git clone <dieses Repo> ~/medien-server && cd ~/medien-server
cp .env.example .env            # Tailscale-Domain eintragen (oder leer lassen)
docker compose up -d
cp scripts/systemd/* ~/.config/systemd/user/
systemctl --user enable --now auto-sort-media.timer serien-puffer.timer umwandlung-live.service
```
Medien liegen in `~/Medien/{YouTube,Podcasts,Hoerbuecher,Buecher}`. Serien gehören nach `~/Medien/YouTube/Serien/<Serienname>/`, mit `S01E01 - ` vor dem Dateinamen. OfflineMedia zeigt sie dann in eigener Rubrik, in Folgenreihenfolge und nie beim Zufalls-Button.

### YouTube-Zeitplan
Neue YouTube-Videos laden nicht sofort: sie warten, und das Cockpit startet sie zu festen Zeiten, etwa alle 4 Std. 2–5 Stück (meist 3), nie nachts. Der Plan wird pro Datum berechnet und steht damit im Voraus fest (`media-hub/app/ytplan.py`, Wachfenster per `YT_WAKE=08:30-22:30`). Geschaute oder schon geladene Videos lädt er nie ein zweites Mal. Nach einer YouTube-Sperre (429) fällt der nächste Start aus.

Läuft `scripts/webm-to-mp4.sh`, zeigt http://localhost:8086 live, wie weit die Umwandlung ist (Balken pro Datei und gesamt).

### Serien aus der Mediathek (optional)
```bash
python3 scripts/serien-puffer.py --add "Babylon Berlin"
```
Legt `~/Medien/YouTube/Serien/Babylon Berlin/` an und lädt Folge 1. Sobald eine Folge geschaut (in OfflineMedia gelöscht) ist, hält der Timer immer 3 Folgen bereit.

### Starter-Bücher (optional)
Das Repo enthält keine EPUB-Dateien, bringt aber eine kuratierte Liste von 202 gemeinfreien Klassikern (DE & EN) mit:
```bash
python3 scripts/starter-books.py --list          # Empfehlungen ansehen
python3 scripts/starter-books.py --de            # Nur deutsche Klassiker laden
python3 scripts/starter-books.py                 # Alle 202 Klassiker (DE + EN) laden
```

## Syncthing
- `.stignore`-Vorlagen aus `scripts/stignore/` nach `~/Medien/<Ordner>/.stignore` kopieren.
- Alle Ordner (inkl. Bücher): „Senden & Empfangen“ + Dateiversionierung „Papierkorb“ (7 Tage) auf dem Server.

## Rechtliches
Nur für den privaten Gebrauch und nur für Inhalte, die du herunterladen darfst. Gemeinfreie Bücher (Project Gutenberg), öffentliche Podcast-Feeds und die Mediatheken von ARD, ZDF und Co. sind unproblematisch. Beim Herunterladen von YouTube gelten dessen Nutzungsbedingungen. Dafür bist du selbst verantwortlich. Heruntergeladene Medien nicht weitergeben.

## Mitmachen
Ideen, Issues und Pull Requests sind willkommen. Lizenz: MIT.
