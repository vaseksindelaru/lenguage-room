"""Radio de KRK-9: estaciones, playlists de YouTube y estado de reproducción.

- Estación: una colección con nombre; sus pistas pueden venir de una playlist
  de YouTube (se leen con yt-dlp, solo metadatos) o añadirse a mano.
- El audio lo reproduce el navegador con el reproductor embebido de YouTube;
  el servidor solo guarda estado (canción actual, favoritos, última estación).

Estado en ~/.english-bot/radio.json. Nunca descarga el audio de las canciones.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

STATE_FILE = Path.home() / ".english-bot" / "radio.json"
# El yt-dlp del sistema puede estar viejo (YouTube cambia a menudo): se usa el
# del venv de KRK-9 si está instalado, que se actualiza con pip.
YTDLP_CMD = [sys.executable, "-m", "yt_dlp"]


def _default_state() -> Dict[str, Any]:
    return {
        "stations": [
            {"id": "fav", "name": "Favoritas", "icon": "⭐", "tracks": [], "source": ""},
        ],
        "active": "fav",
        "current": {"track": None, "playing": False, "muted": False, "position": 0, "updated": ""},
        "history": [],
    }


def load() -> Dict[str, Any]:
    if STATE_FILE.exists():
        try:
            d = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            base = _default_state()
            base.update(d if isinstance(d, dict) else {})
            return base
        except (OSError, json.JSONDecodeError):
            pass
    return _default_state()


def save(state: Dict[str, Any]) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    # Antes de sobrescribir se guarda copia de lo anterior: si algo sale mal
    # (una prueba, un error) siempre hay de dónde recuperar.
    if STATE_FILE.exists():
        try:
            shutil.copyfile(STATE_FILE, STATE_FILE.with_suffix(".json.bak"))
        except OSError:
            pass
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


def find_station(state: Dict[str, Any], sid: str) -> Optional[Dict[str, Any]]:
    return next((s for s in state.get("stations", []) if s.get("id") == sid), None)


# La lista especial de «me gustan»: una estación que no se crea a mano ni se borra
# como las demás; guarda cada canción marcada con el corazón.
LIKED_ID = "liked"


def liked_station(state: Dict[str, Any]) -> Dict[str, Any]:
    st = find_station(state, LIKED_ID)
    if not st:
        st = {"id": LIKED_ID, "name": "Me gustan", "icon": "❤️", "tracks": [],
              "source": "", "special": True}
        state.setdefault("stations", []).insert(0, st)
    return st


def _slug(text: str) -> str:
    import re
    s = (text or "").lower().strip()
    for a, b in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u"), ("ñ", "n"), ("ü", "u")):
        s = s.replace(a, b)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:40] or "estacion"


def new_station(state: Dict[str, Any], name: str, icon: str = "📻", source: str = "") -> Dict[str, Any]:
    sid = _slug(name)
    existing = {s.get("id") for s in state["stations"]}
    base, n = sid, 2
    while sid in existing:
        sid = f"{base}-{n}"
        n += 1
    st = {"id": sid, "name": name or sid, "icon": icon, "tracks": [], "source": source}
    state["stations"].append(st)
    return st


# ─── YouTube ───────────────────────────────────────────────────────────────
def playlist_id(url: str) -> str:
    """Extrae el id de playlist de una URL de YouTube (o lo acepta tal cual)."""
    url = (url or "").strip()
    if not url:
        return ""
    if "list=" in url:
        qs = parse_qs(urlparse(url).query)
        if qs.get("list"):
            return qs["list"][0]
    if url.startswith("PL") and len(url) > 10:
        return url
    return ""


def track_from_url(url: str) -> Optional[Dict[str, Any]]:
    """Convierte una URL de vídeo de YouTube en una pista."""
    u = urlparse((url or "").strip())
    if "youtu" not in u.netloc:
        return None
    vid = ""
    if u.netloc.endswith("youtu.be"):
        vid = u.path.strip("/").split("/")[0]
    elif u.path.startswith("/shorts/") or u.path.startswith("/embed/"):
        vid = u.path.split("/")[2]
    else:
        vid = (parse_qs(u.query).get("v") or [""])[0]
    if not vid:
        return None
    return {"id": vid, "title": f"YouTube · {vid}", "artist": "",
            "thumb": f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg"}


def fetch_playlist(url: str, limit: int = 300) -> Dict[str, Any]:
    """Lee los metadatos de una playlist de YouTube con yt-dlp (sin descargar audio)."""
    pid = playlist_id(url)
    if not pid:
        raise ValueError("No parece una playlist de YouTube (falta list=…)")
    target = f"https://www.youtube.com/playlist?list={pid}"
    try:
        out = subprocess.run(
            YTDLP_CMD + ["--flat-playlist", "-J", "--no-warnings",
                         "--playlist-end", str(limit), target],
            capture_output=True, text=True, timeout=90, check=True,
        ).stdout
        data = json.loads(out)
    except subprocess.TimeoutExpired:
        raise ValueError("YouTube tardó demasiado; reintenta")
    except subprocess.CalledProcessError as e:
        raise ValueError((e.stderr or "yt-dlp falló").strip().splitlines()[-1][:200])
    except (json.JSONDecodeError, OSError) as e:
        raise ValueError(f"No se pudo leer la playlist: {e}")
    tracks: List[Dict[str, Any]] = []
    for e in data.get("entries") or []:
        if not e or not e.get("id"):
            continue
        thumbs = e.get("thumbnails") or []
        tracks.append({
            "id": e["id"],
            "title": e.get("title") or e["id"],
            "artist": e.get("channel") or e.get("uploader") or "",
            "thumb": (thumbs[0]["url"] if thumbs else f"https://i.ytimg.com/vi/{e['id']}/mqdefault.jpg"),
        })
    return {"playlist": pid, "title": data.get("title") or pid, "tracks": tracks}
