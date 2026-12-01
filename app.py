from contextlib import asynccontextmanager
import atexit
import json
import os
import re
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
MEDIAMTX_BIN = BASE_DIR / "mediamtx" / "mediamtx.exe"
MEDIAMTX_CFG = BASE_DIR / "mediamtx.yml"
LOGS_DIR = BASE_DIR / "logs"
LOGS_DIR.mkdir(exist_ok=True)

STREAM_NAME = "firestick"
MEDIAMTX_API = "http://127.0.0.1:9997"
RTSP_PORT = 8554
HLS_PORT = 8888
WEBRTC_PORT = 8889
HTTP_PORT = 8000

QUALITY_PRESETS = {
    "720p30": {
        "label": "720p · 30 fps (léger / Wi-Fi faible)",
        "size": "1280x720",
        "fps": "30",
        "bitrate": "2500k",
        "maxrate": "3000k",
        "bufsize": "3000k",
        "gop": "30",
    },
    "1080p30": {
        "label": "1080p · 30 fps (recommandé)",
        "size": "1920x1080",
        "fps": "30",
        "bitrate": "4500k",
        "maxrate": "5000k",
        "bufsize": "5000k",
        "gop": "30",
    },
    "1080p60": {
        "label": "1080p · 60 fps (fluide / sport)",
        "size": "1920x1080",
        "fps": "60",
        "bitrate": "6500k",
        "maxrate": "7500k",
        "bufsize": "7500k",
        "gop": "60",
    },
}

DEFAULT_CONFIG = {
    "firestick_ip": "",
    "video_device": "auto",
    "audio_device": "auto",
    "quality": "1080p30",
    "autostart": True,
}

ADB_KEYCODES = {
    "up": "19",
    "down": "20",
    "left": "21",
    "right": "22",
    "ok": "23",          # DPAD_CENTER (meilleure compatibilité Fire TV / IPTV)
    "enter": "66",
    "back": "4",
    "home": "3",
    "menu": "82",
    "play_pause": "85",
    "play": "85",
    "pause": "85",
    "stop": "86",
    "next": "87",
    "prev": "88",
    "rewind": "89",
    "fast_forward": "90",
    "vol_up": "24",
    "vol_down": "25",
    "mute": "164",
    "power": "26",
    "sleep": "223",
    "wakeup": "224",
    "ch_up": "166",
    "ch_down": "167",
    "0": "7",
    "1": "8",
    "2": "9",
    "3": "10",
    "4": "11",
    "5": "12",
    "6": "13",
    "7": "14",
    "8": "15",
    "9": "16",
}


# ============ CONFIGURATION PERSISTANTE ============

def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            saved = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                cfg.update(saved)
        except Exception:
            pass
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(
        json.dumps(cfg, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


config = load_config()
state_lock = threading.Lock()
mediamtx_proc: Optional[subprocess.Popen] = None
ffmpeg_proc: Optional[subprocess.Popen] = None
active_devices = {"video": None, "audio": None}


# ============ RÉSEAU & DÉTECTION MATÉRIEL ============

def get_lan_ip() -> str:
    """Détecte l'adresse IP locale Wi-Fi/Ethernet du PC."""
    for target in (("10.0.0.1", 80), ("192.168.1.1", 80), ("8.8.8.8", 80)):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(0.5)
            s.connect(target)
            ip = s.getsockname()[0]
            s.close()
            if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
                return ip
        except Exception:
            pass
    try:
        return socket.gethostbyname(socket.gethostname())
    except Exception:
        return "127.0.0.1"


def list_dshow_devices() -> dict:
    """Liste les périphériques vidéo et audio DirectShow réellement actifs."""
    video_devices = []
    audio_devices = []
    try:
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
            capture_output=True,
            text=True,
            timeout=10,
            encoding="utf-8",
            errors="replace",
        )
        for line in result.stderr.splitlines():
            m = re.search(r'"([^"]+)"\s+\((video|audio)\)', line)
            if m:
                name, kind = m.group(1), m.group(2)
                if kind == "video" and name not in video_devices:
                    video_devices.append(name)
                elif kind == "audio" and name not in audio_devices:
                    audio_devices.append(name)
    except Exception as e:
        print(f"[DEVICES] Erreur détection DirectShow: {e}")

    return {"video": video_devices, "audio": audio_devices}


def resolve_devices(cfg: dict) -> tuple[Optional[str], Optional[str]]:
    """Résout les périphériques vidéo/audio (avec auto-détection de la carte USB)."""
    available = list_dshow_devices()

    # Vidéo
    video_pref = cfg.get("video_device", "auto")
    video_name = None
    if video_pref and video_pref != "auto":
        if video_pref in available["video"]:
            video_name = video_pref
        else:
            print(f"[DEVICES] Vidéo configurée '{video_pref}' absente, fallback auto.")

    if not video_name:
        for candidate in ("USB Video", "OBS Virtual Camera"):
            if candidate in available["video"]:
                video_name = candidate
                break
        if not video_name and available["video"]:
            video_name = available["video"][0]

    # Audio
    audio_pref = cfg.get("audio_device", "auto")
    audio_name = None
    if audio_pref == "none":
        audio_name = None
    elif audio_pref and audio_pref != "auto":
        if audio_pref in available["audio"]:
            audio_name = audio_pref
        else:
            print(f"[DEVICES] Audio configuré '{audio_pref}' absent, fallback auto.")

    if audio_pref != "none" and not audio_name:
        # Priorité à la carte HDMI USB (peu importe le numéro Windows: 3-, 5-, etc.)
        for dev in available["audio"]:
            if "usb digital audio" in dev.lower() or "hdmi" in dev.lower():
                audio_name = dev
                break

    return video_name, audio_name


# ============ GESTION MEDIAMTX & FFMPEG ============

def _mediamtx_api_get(path: str) -> Optional[dict]:
    try:
        with urllib.request.urlopen(f"{MEDIAMTX_API}{path}", timeout=1.5) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def is_mediamtx_running() -> bool:
    if mediamtx_proc is not None and mediamtx_proc.poll() is None:
        return True
    return _mediamtx_api_get("/v3/paths/list") is not None


def start_mediamtx() -> bool:
    global mediamtx_proc
    if is_mediamtx_running():
        return True

    if not MEDIAMTX_BIN.exists():
        print(f"[MEDIAMTX] Introuvable: {MEDIAMTX_BIN}")
        return False

    log_path = LOGS_DIR / "mediamtx.log"
    log_file = open(log_path, "w", encoding="utf-8", errors="replace")
    mediamtx_proc = subprocess.Popen(
        [str(MEDIAMTX_BIN), str(MEDIAMTX_CFG)],
        cwd=str(BASE_DIR),
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    # Attendre que l'API MediaMTX réponde
    for _ in range(25):
        if mediamtx_proc.poll() is not None:
            print("[MEDIAMTX] Le processus s'est arrêté prématurément.")
            return False
        if _mediamtx_api_get("/v3/paths/list") is not None:
            print(f"[MEDIAMTX] Démarré (PID {mediamtx_proc.pid})")
            return True
        time.sleep(0.2)

    print("[MEDIAMTX] Démarré mais API non joignable dans les temps.")
    return mediamtx_proc.poll() is None


def stop_mediamtx() -> None:
    global mediamtx_proc
    if mediamtx_proc and mediamtx_proc.poll() is None:
        mediamtx_proc.terminate()
        try:
            mediamtx_proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            mediamtx_proc.kill()
    mediamtx_proc = None


def is_ffmpeg_running() -> bool:
    return ffmpeg_proc is not None and ffmpeg_proc.poll() is None


def build_ffmpeg_command(video_device: str, audio_device: Optional[str], quality_key: str) -> list[str]:
    preset = QUALITY_PRESETS.get(quality_key, QUALITY_PRESETS["1080p30"])
    is_usb_capture = video_device.lower() == "usb video"

    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel", "warning",
        "-f", "dshow",
        "-rtbufsize", "100M",
        "-thread_queue_size", "512",
    ]

    if is_usb_capture:
        cmd += [
            "-vcodec", "mjpeg",
            "-video_size", preset["size"],
            "-framerate", preset["fps"],
        ]

    if audio_device:
        input_spec = f"video={video_device}:audio={audio_device}"
    else:
        input_spec = f"video={video_device}"

    cmd += ["-i", input_spec]

    if audio_device:
        # Piste audio 0 = AAC (défaut HLS/Smart TV/VLC), Piste audio 1 = Opus (WebRTC ultra basse latence)
        cmd += [
            "-map", "0:v:0",
            "-map", "0:a:0",
            "-map", "0:a:0",
        ]
    else:
        cmd += ["-map", "0:v:0"]

    # Encodage vidéo H.264 universel + zéro latence (WebRTC sans B-frames + HLS 1s)
    cmd += [
        "-c:v", "libx264",
        "-preset", "ultrafast",
        "-tune", "zerolatency",
        "-profile:v", "main",
        "-pix_fmt", "yuv420p",
        "-bf", "0",
        "-g", preset["gop"],
        "-keyint_min", preset["gop"],
        "-sc_threshold", "0",
        "-b:v", preset["bitrate"],
        "-maxrate", preset["maxrate"],
        "-bufsize", preset["bufsize"],
    ]

    if audio_device:
        cmd += [
            "-c:a:0", "aac",
            "-b:a:0", "128k",
            "-ar:a:0", "48000",
            "-ac:a:0", "2",
            "-c:a:1", "libopus",
            "-b:a:1", "128k",
            "-ar:a:1", "48000",
            "-ac:a:1", "2",
        ]

    cmd += [
        "-f", "rtsp",
        "-rtsp_transport", "tcp",
        "-pkt_size", "1200",
        f"rtsp://127.0.0.1:{RTSP_PORT}/{STREAM_NAME}",
    ]
    return cmd


def start_stream() -> dict:
    global ffmpeg_proc
    with state_lock:
        if not start_mediamtx():
            return {"ok": False, "error": "Impossible de démarrer MediaMTX"}

        if is_ffmpeg_running():
            return {
                "ok": True,
                "status": "already_running",
                "video_device": active_devices["video"],
                "audio_device": active_devices["audio"],
            }

        video_dev, audio_dev = resolve_devices(config)
        if not video_dev:
            return {"ok": False, "error": "Aucune source vidéo DirectShow détectée"}

        cmd = build_ffmpeg_command(video_dev, audio_dev, config.get("quality", "1080p30"))
        log_path = LOGS_DIR / "ffmpeg.log"
        log_file = open(log_path, "w", encoding="utf-8", errors="replace")

        print(f"[FFMPEG] Démarrage: video='{video_dev}' audio='{audio_dev}' quality='{config.get('quality')}'")
        ffmpeg_proc = subprocess.Popen(
            cmd,
            cwd=str(BASE_DIR),
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
        active_devices["video"] = video_dev
        active_devices["audio"] = audio_dev

        # Laisser un instant pour vérifier un éventuel crash immédiat
        time.sleep(0.8)
        if ffmpeg_proc.poll() is not None:
            err_tail = log_path.read_text(encoding="utf-8", errors="replace")[-600:]
            return {"ok": False, "error": f"FFmpeg s'est arrêté: {err_tail.strip()}"}

        return {
            "ok": True,
            "status": "started",
            "video_device": video_dev,
            "audio_device": audio_dev,
            "quality": config.get("quality", "1080p30"),
        }


def stop_stream() -> dict:
    global ffmpeg_proc
    with state_lock:
        if ffmpeg_proc and ffmpeg_proc.poll() is None:
            ffmpeg_proc.terminate()
            try:
                ffmpeg_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                ffmpeg_proc.kill()
        ffmpeg_proc = None
        return {"ok": True, "status": "stopped"}


def restart_stream() -> dict:
    stop_stream()
    time.sleep(0.3)
    return start_stream()


def get_stream_metrics() -> dict:
    data = _mediamtx_api_get(f"/v3/paths/get/{STREAM_NAME}")
    if not data:
        return {
            "ready": False,
            "online": False,
            "tracks": [],
            "viewers": 0,
            "readers": [],
            "bytes_received": 0,
        }
    readers = data.get("readers", []) or []
    return {
        "ready": bool(data.get("ready")),
        "online": bool(data.get("online")),
        "tracks": data.get("tracks", []),
        "viewers": len(readers),
        "readers": [r.get("type", "unknown") for r in readers],
        "bytes_received": data.get("bytesReceived", 0),
    }


# ============ ADB FIRE STICK ============

def normalize_adb_target(raw_ip: str) -> str:
    ip = (raw_ip or "").strip()
    if not ip:
        return ""
    if ":" not in ip:
        ip = f"{ip}:5555"
    return ip


def run_adb(args: list[str], target: Optional[str] = None, timeout: float = 5.0) -> tuple[bool, str]:
    cmd = ["adb"]
    if target:
        cmd += ["-s", target]
    cmd += args
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
        out = (res.stdout + "\n" + res.stderr).strip()
        return res.returncode == 0, out
    except FileNotFoundError:
        return False, "adb introuvable dans le PATH"
    except subprocess.TimeoutExpired:
        return False, "Timeout ADB"
    except Exception as e:
        return False, str(e)


def adb_connect(raw_ip: str) -> dict:
    target = normalize_adb_target(raw_ip)
    if not target:
        return {"ok": False, "error": "Adresse IP Fire Stick vide"}

    config["firestick_ip"] = target
    save_config(config)

    ok, out = run_adb(["connect", target], timeout=6.0)
    connected = ok and ("connected to" in out.lower() or "already connected" in out.lower())
    model = None
    if connected:
        ok_m, out_m = run_adb(["shell", "getprop", "ro.product.model"], target=target, timeout=4.0)
        if ok_m and out_m:
            model = out_m.splitlines()[0].strip()

    return {
        "ok": connected,
        "target": target,
        "model": model,
        "message": out,
    }


def adb_status() -> dict:
    target = normalize_adb_target(config.get("firestick_ip", ""))
    ok, out = run_adb(["devices"], timeout=3.0)
    attached = []
    if ok:
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2:
                attached.append({"id": parts[0], "state": parts[1]})

    connected = False
    device_state = "disconnected"
    if target:
        for d in attached:
            if d["id"] == target:
                device_state = d["state"]
                connected = d["state"] == "device"
                break

    model = None
    if connected:
        ok_m, out_m = run_adb(["shell", "getprop", "ro.product.model"], target=target, timeout=3.0)
        if ok_m and out_m:
            model = out_m.splitlines()[0].strip()

    return {
        "target": target,
        "connected": connected,
        "state": device_state,
        "model": model,
        "devices": attached,
    }


def adb_send_key(key: str) -> dict:
    target = normalize_adb_target(config.get("firestick_ip", ""))
    if not target:
        return {"ok": False, "error": "Aucune IP Fire Stick configurée"}

    code = ADB_KEYCODES.get(key.lower())
    if not code:
        return {"ok": False, "error": f"Touche inconnue: {key}"}

    ok, out = run_adb(["shell", "input", "keyevent", code], target=target, timeout=4.0)
    if not ok and "not found" in out.lower():
        # Reconnexion automatique rapide puis retry
        run_adb(["connect", target], timeout=4.0)
        ok, out = run_adb(["shell", "input", "keyevent", code], target=target, timeout=4.0)

    return {"ok": ok, "key": key, "message": out}


def adb_send_text(text: str) -> dict:
    target = normalize_adb_target(config.get("firestick_ip", ""))
    if not target:
        return {"ok": False, "error": "Aucune IP Fire Stick configurée"}
    if not text:
        return {"ok": False, "error": "Texte vide"}

    # Échappement sûr pour `input text` sur Android/FireOS
    escaped = text.replace("\\", "\\\\").replace(" ", "%s")
    for ch in ('"', "'", "(", ")", "&", ";", "|", "<", ">", "$", "`"):
        escaped = escaped.replace(ch, f"\\{ch}")

    ok, out = run_adb(["shell", "input", "text", escaped], target=target, timeout=5.0)
    return {"ok": ok, "text": text, "message": out}


# ============ FASTAPI LIFESPAN & ROUTES ============

def shutdown_all():
    stop_stream()
    stop_mediamtx()


atexit.register(shutdown_all)


@asynccontextmanager
async def lifespan(app: FastAPI):
    lan_ip = get_lan_ip()
    print("\n" + "=" * 64)
    print("  FIRE STICK DIFFUSION WI-FI (MediaMTX WebRTC + HLS + RTSP)")
    print("=" * 64)
    start_mediamtx()
    if config.get("autostart", True):
        res = start_stream()
        print(f"[STARTUP] Auto-capture: {res}")
    if config.get("firestick_ip"):
        adb_res = adb_connect(config["firestick_ip"])
        print(f"[STARTUP] ADB ({config['firestick_ip']}): {adb_res.get('ok')} - {adb_res.get('message')}")
    print(f"  Dashboard Wi-Fi : http://{lan_ip}:{HTTP_PORT}")
    print(f"  WebRTC (WHEP)   : http://{lan_ip}:{WEBRTC_PORT}/{STREAM_NAME}/whep")
    print(f"  HLS (.m3u8)     : http://{lan_ip}:{HLS_PORT}/{STREAM_NAME}/index.m3u8")
    print(f"  RTSP (VLC/IPTV) : rtsp://{lan_ip}:{RTSP_PORT}/{STREAM_NAME}")
    print("=" * 64 + "\n")
    yield
    print("[SHUTDOWN] Arrêt de FFmpeg et MediaMTX...")
    shutdown_all()


app = FastAPI(title="Fire Stick Diffusion Wi-Fi", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class StreamSettingsPayload(BaseModel):
    video_device: Optional[str] = None
    audio_device: Optional[str] = None
    quality: Optional[str] = None
    autostart: Optional[bool] = None


class AdbConnectPayload(BaseModel):
    ip: str


class RemoteTextPayload(BaseModel):
    text: str


@app.get("/")
def serve_index():
    return FileResponse(BASE_DIR / "index.html", media_type="text/html")


@app.get("/api/status")
def api_status():
    lan_ip = get_lan_ip()
    metrics = get_stream_metrics()
    return {
        "lan_ip": lan_ip,
        "mediamtx_running": is_mediamtx_running(),
        "ffmpeg_running": is_ffmpeg_running(),
        "stream": metrics,
        "active_devices": active_devices,
        "config": config,
        "presets": QUALITY_PRESETS,
        "urls": {
            "dashboard": f"http://{lan_ip}:{HTTP_PORT}",
            "webrtc_whep": f"http://{lan_ip}:{WEBRTC_PORT}/{STREAM_NAME}/whep",
            "webrtc_page": f"http://{lan_ip}:{WEBRTC_PORT}/{STREAM_NAME}",
            "hls": f"http://{lan_ip}:{HLS_PORT}/{STREAM_NAME}/index.m3u8",
            "rtsp": f"rtsp://{lan_ip}:{RTSP_PORT}/{STREAM_NAME}",
            "m3u": f"http://{lan_ip}:{HTTP_PORT}/playlist.m3u",
        },
        "ports": {
            "http": HTTP_PORT,
            "webrtc": WEBRTC_PORT,
            "hls": HLS_PORT,
            "rtsp": RTSP_PORT,
        },
        "stream_name": STREAM_NAME,
    }


@app.get("/api/devices")
def api_devices():
    return list_dshow_devices()


@app.post("/api/stream/start")
def api_stream_start():
    return start_stream()


@app.post("/api/stream/stop")
def api_stream_stop():
    return stop_stream()


@app.post("/api/stream/restart")
def api_stream_restart():
    return restart_stream()


@app.post("/api/settings")
def api_update_settings(payload: StreamSettingsPayload):
    changed = False
    if payload.video_device is not None:
        config["video_device"] = payload.video_device
        changed = True
    if payload.audio_device is not None:
        config["audio_device"] = payload.audio_device
        changed = True
    if payload.quality is not None and payload.quality in QUALITY_PRESETS:
        config["quality"] = payload.quality
        changed = True
    if payload.autostart is not None:
        config["autostart"] = payload.autostart
        changed = True

    if changed:
        save_config(config)

    stream_res = restart_stream() if (changed and is_ffmpeg_running()) else None
    return {"ok": True, "config": config, "stream": stream_res}


@app.get("/api/adb/status")
def api_adb_status():
    return adb_status()


@app.post("/api/adb/connect")
def api_adb_connect(payload: AdbConnectPayload):
    return adb_connect(payload.ip)


@app.post("/api/remote/key/{key}")
def api_remote_key(key: str):
    return adb_send_key(key)


@app.post("/api/remote/text")
def api_remote_text(payload: RemoteTextPayload):
    return adb_send_text(payload.text)


@app.get("/api/logs")
def api_logs():
    def tail(path: Path, max_chars: int = 3000) -> str:
        if not path.exists():
            return ""
        content = path.read_text(encoding="utf-8", errors="replace")
        return content[-max_chars:]

    return {
        "ffmpeg": tail(LOGS_DIR / "ffmpeg.log"),
        "mediamtx": tail(LOGS_DIR / "mediamtx.log"),
    }


@app.get("/playlist.m3u", response_class=PlainTextResponse)
def serve_m3u_playlist():
    """Playlist M3U importable dans VLC, TiviMate, Kodi ou toute app IPTV du Wi-Fi."""
    lan_ip = get_lan_ip()
    content = (
        "#EXTM3U\n"
        f"#EXTINF:-1 tvg-name=\"Fire Stick (RTSP)\" group-title=\"Maison\",Fire Stick Live (RTSP - Basse Latence)\n"
        f"rtsp://{lan_ip}:{RTSP_PORT}/{STREAM_NAME}\n"
        f"#EXTINF:-1 tvg-name=\"Fire Stick (HLS)\" group-title=\"Maison\",Fire Stick Live (HLS)\n"
        f"http://{lan_ip}:{HLS_PORT}/{STREAM_NAME}/index.m3u8\n"
    )
    return PlainTextResponse(
        content=content,
        media_type="audio/x-mpegurl",
        headers={"Content-Disposition": 'attachment; filename="firestick-wifi.m3u"'},
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="0.0.0.0", port=HTTP_PORT, reload=False)
