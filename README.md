# Fire Stick · Diffusion Wi-Fi

Diffusez en direct sur tout votre réseau Wi-Fi le flux vidéo et audio d'un **Amazon Fire Stick** (ou toute autre box HDMI/IPTV) branché sur une carte de capture HDMI USB, avec **ultra basse latence (< 0,5 s)** via **WebRTC** et **télécommande virtuelle ADB** intégrée.

## Architecture

```
Fire Stick (HDMI)
   │
   ▼
Carte de capture HDMI USB (DirectShow)
   │
   ▼
FFmpeg (H.264 yuv420p zéro latence + AAC + Opus)
   │
   ▼
MediaMTX (RTSP / WebRTC WHEP / LL-HLS) ◄──► Serveur FastAPI (app.py + ADB)
   │
   ├──► Navigateurs PC / iOS / Android : WebRTC (< 0.5 s) + Télécommande (http://<IP>:8000)
   ├──► VLC / Kodi / TiviMate          : RTSP (rtsp://<IP>:8554/firestick)
   └──► Smart TV / Apps IPTV           : HLS (http://<IP>:8888/firestick/index.m3u8) & /playlist.m3u
```

## Fonctionnalités

- **Ultra basse latence (< 0,5 s)** dans le navigateur via WebRTC (WHEP), avec bascule HLS en 1 clic.
- **Double piste audio** : **Opus** pour WebRTC + **AAC** par défaut pour HLS, Smart TV, Safari et VLC.
- **Auto-détection DirectShow** : détecte automatiquement `USB Video` et la carte son `USB Digital Audio` (même si Windows change le numéro du périphérique USB), avec sélection manuelle et préréglages de qualité (`720p30`, `1080p30`, `1080p60`).
- **Télécommande Fire Stick (ADB)** : D-Pad complet, Accueil, Retour, Menu, Play/Pause, CH+/CH−, Volume, envoi de texte (recherche), raccourcis clavier et configuration de l'IP du Fire Stick directement depuis l'interface web.
- **Playlist IPTV `.m3u`** générée dynamiquement sur `/playlist.m3u`.

## Prérequis (Windows)

- **Python 3.10+**
- **FFmpeg** installé et présent dans le `PATH`
- **Carte de capture HDMI vers USB** (ex. MS2109 `USB Video`)
- **ADB** dans le `PATH` *(optionnel, uniquement pour la télécommande Fire Stick)*

## Installation rapide

1. Clonez le dépôt :
   ```bash
   git clone https://github.com/digitalway/diffusion-wifi.git
   cd diffusion-wifi
   ```
2. Exécutez `setup.bat` (crée `.venv`, installe FastAPI/Uvicorn et télécharge automatiquement MediaMTX).
3. Lancez `start.bat`.

## Utilisation sur le réseau Wi-Fi

Au démarrage, le serveur affiche automatiquement les URLs locales de votre PC (remplacez `<IP_PC>` par l'adresse affichée) :

| Usage | URL |
|---|---|
| Interface Web + Télécommande | `http://<IP_PC>:8000` |
| VLC / Kodi / TiviMate (RTSP) | `rtsp://<IP_PC>:8554/firestick` |
| Smart TV / Apps IPTV (HLS) | `http://<IP_PC>:8888/firestick/index.m3u8` |
| Playlist IPTV téléchargeable | `http://<IP_PC>:8000/playlist.m3u` |

### Activer la télécommande Fire Stick (ADB)

1. Sur le Fire Stick : **Paramètres → Mon Fire TV → Options pour les développeurs → Débogage ADB = Activé**.
2. Relevez son IP dans **Paramètres → Mon Fire TV → À propos → Réseau**.
3. Entrez cette IP dans le panneau **Télécommande Fire Stick** de l'interface web et cliquez sur **Connecter**, puis acceptez la demande d'autorisation affichée sur la TV.

### Pare-feu Windows

Pour que les autres appareils du Wi-Fi puissent se connecter, autorisez `python.exe` et `mediamtx.exe` sur votre réseau privé (ports TCP `8000`, `8554`, `8888`, `8889`, `8189` et UDP `8189`).
