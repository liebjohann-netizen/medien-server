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
| Syncthing | 8384 | Sync zum Handy |

Alle Web-Oberflächen lauschen nur auf `127.0.0.1`. Fürs Handy unterwegs empfiehlt sich Tailscale (`tailscale serve`).

## Installation
```bash
git clone <dieses Repo> ~/medien-server && cd ~/medien-server
cp .env.example .env            # Tailscale-Domain eintragen (oder leer lassen)
docker compose up -d
cp scripts/systemd/* ~/.config/systemd/user/
systemctl --user enable --now auto-sort-media.timer southpark-refill.timer
```
Medien liegen in `~/Medien/{YouTube,Podcasts,Hoerbuecher,Buecher}`.

## Syncthing
- `.stignore`-Vorlagen aus `scripts/stignore/` nach `~/Medien/<Ordner>/.stignore` kopieren.
- YouTube, Podcasts, Hörspiele: „Senden & Empfangen“ + Dateiversionierung „Papierkorb“ (7 Tage) auf dem Server.
- Bücher: „Nur senden“.

## Mitmachen
Ideen, Issues und Pull Requests sind willkommen. Lizenz: MIT.
