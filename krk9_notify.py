"""Avisos de KRK-9: las dos listas de mensajes y los canales de YouTube.

- Correo: Gmail sin leer (lo cuenta nav.js con /api/mail/list).
- Canal cgAlpha: ~/.english-bot/krk9/messages/cgalpha.jsonl, con su marca de leído.
- YouTube: los canales que sigue el usuario (suscripciones), leídos por su feed
  Atom público (https://www.youtube.com/feeds/videos.xml?channel_id=UC…).
  Se cuentan como «nuevos» los vídeos publicados después de la última visita.

Todo el estado vive en ~/.english-bot/krk9/notify.json (600).
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

KRK9_DIR = Path.home() / ".english-bot" / "krk9"
CHANNEL = KRK9_DIR / "messages" / "cgalpha.jsonl"
STATE = KRK9_DIR / "notify.json"
FEED = "https://www.youtube.com/feeds/videos.xml?channel_id="
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"

_cache: Dict[str, Any] = {"at": 0.0, "feeds": {}}


def load() -> Dict[str, Any]:
    try:
        d = json.loads(STATE.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            return d
    except Exception:
        pass
    return {}


def save(d: Dict[str, Any]) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, STATE)
    try:
        STATE.chmod(0o600)
    except OSError:
        pass


# --- canal cgAlpha ---
def channel_messages(limit: int = 100) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not CHANNEL.exists():
        return out
    for ln in CHANNEL.read_text(encoding="utf-8").splitlines()[-limit:]:
        ln = ln.strip()
        if not ln:
            continue
        try:
            out.append(json.loads(ln))
        except Exception:
            continue
    return out


def krk9_unread() -> int:
    read_ts = int(load().get("krk9_read_ts") or 0)
    return sum(1 for m in channel_messages() if int(m.get("ts") or 0) > read_ts)


def mark_krk9_read() -> int:
    d = load()
    d["krk9_read_ts"] = int(time.time())
    save(d)
    return 0


# --- canales de YouTube ---
def channels() -> List[Dict[str, str]]:
    return list((load().get("youtube") or {}).get("channels") or [])


def _set_channels(chans: List[Dict[str, str]]) -> None:
    d = load()
    yt = d.setdefault("youtube", {})
    yt["channels"] = chans
    yt.setdefault("seen", {})
    save(d)
    # El mismo listado alimenta el briefing de noticias (IBBEX lo lee de state.json).
    try:
        import state_manager
        st = state_manager.load_state()
        for user in (st.get("users") or {}).values():
            for room in user.get("rooms") or []:
                if room.get("type") != "news":
                    continue
                cfg = room.setdefault("config", {})
                bi = dict(cfg.get("briefing_interests") or {})
                bi["youtube_channels"] = chans
                cfg["briefing_interests"] = bi
        state_manager.save_state(st)
    except Exception:
        pass


def resolve_channel(text: str) -> Optional[Dict[str, str]]:
    """Acepta UC…, un enlace /channel/UC…, /@handle o /c/nombre → {id, name}."""
    text = (text or "").strip()
    if not text:
        return None
    m = re.search(r"(UC[A-Za-z0-9_-]{22})", text)
    if m:
        cid = m.group(1)
        name = next((c.get("name") for c in channels() if c.get("channel_id") == cid), "")
        if name:
            return {"channel_id": cid, "name": name}
    if not re.match(r"^(https?://|www\.|youtube\.com)", text, re.I):
        text = "https://www.youtube.com/@" + text.lstrip("@")
    elif not re.match(r"^https?://", text, re.I):
        text = "https://" + text
    try:
        req = urllib.request.Request(text, headers={"User-Agent": UA, "Accept-Language": "en"})
        with urllib.request.urlopen(req, timeout=20) as r:
            html = r.read(1_500_000).decode("utf-8", "replace")
    except Exception:
        return None
    m = (re.search(r'<link rel="canonical" href="https://www\.youtube\.com/channel/(UC[A-Za-z0-9_-]{22})"', html)
         or re.search(r'"channelId":"(UC[A-Za-z0-9_-]{22})"', html)
         or re.search(r"channel/(UC[A-Za-z0-9_-]{22})", html))
    if not m:
        return None
    t = re.search(r"<title>([^<]+)</title>", html)
    name = (t.group(1) if t else "").replace(" - YouTube", "").strip()
    return {"channel_id": m.group(1), "name": name}


def add_channel(text: str) -> Dict[str, Any]:
    ch = resolve_channel(text)
    if not ch:
        raise ValueError("no encuentro ese canal: pega el enlace del canal o su código UC…")
    chans = [c for c in channels() if c.get("channel_id") != ch["channel_id"]]
    if not ch["name"]:
        ch["name"] = next((c.get("name") for c in channels() if c.get("channel_id") == ch["channel_id"]), "") or ch["channel_id"]
    chans.append(ch)
    _set_channels(chans)
    _cache["at"] = 0
    return ch


def remove_channel(channel_id: str) -> bool:
    chans = channels()
    left = [c for c in chans if c.get("channel_id") != channel_id]
    _set_channels(left)
    return len(left) != len(chans)


def _feed(channel_id: str) -> List[Dict[str, Any]]:
    """Vídeos del canal (Atom), con caché de 5 minutos por proceso."""
    if time.time() - _cache["at"] > 300:
        _cache["feeds"] = {}
        _cache["at"] = time.time()
    if channel_id in _cache["feeds"]:
        return _cache["feeds"][channel_id]
    out: List[Dict[str, Any]] = []
    try:
        req = urllib.request.Request(FEED + channel_id, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=20) as r:
            xml = r.read().decode("utf-8", "replace")
    except Exception:
        xml = ""
    for entry in re.findall(r"<entry>(.*?)</entry>", xml, re.S):
        vid = re.search(r"<yt:videoId>([^<]+)</yt:videoId>", entry)
        t = re.search(r"<title>([^<]*)</title>", entry)
        pub = re.search(r"<published>([^<]+)</published>", entry)
        out.append({"video_id": vid.group(1) if vid else "",
                    "title": (t.group(1) if t else "").strip(),
                    "published": pub.group(1) if pub else "",
                    "url": "https://www.youtube.com/watch?v=" + (vid.group(1) if vid else "")})
    _cache["feeds"][channel_id] = out
    return out


def youtube_new(limit: int = 20) -> Dict[str, Any]:
    """Vídeos publicados después de la última visita, por canal."""
    d = load()
    seen = (d.get("youtube") or {}).get("seen") or {}
    items: List[Dict[str, Any]] = []
    for ch in channels():
        cid = ch.get("channel_id") or ""
        since = seen.get(cid) or ""
        for v in _feed(cid):
            if since and v["published"] and v["published"] <= since:
                continue
            if not since:
                continue   # primera vez: se marca lo actual como visto, sin avisar de todo el historial
            items.append({**v, "channel": ch.get("name") or cid, "channel_id": cid})
    items.sort(key=lambda x: x.get("published") or "", reverse=True)
    return {"count": len(items), "items": items[:limit]}


def mark_youtube_seen() -> None:
    d = load()
    yt = d.setdefault("youtube", {})
    seen = yt.setdefault("seen", {})
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    for ch in yt.get("channels") or []:
        cid = ch.get("channel_id")
        newest = max((v["published"] for v in _feed(cid) if v.get("published")), default="")
        seen[cid] = max(now, newest) if newest else now
    save(d)


def summary() -> Dict[str, Any]:
    """Lo que pinta la campanita: correo, canal cgAlpha y YouTube nuevos."""
    yt = youtube_new()
    src = sources()
    return {"krk9": krk9_unread() if src["krk9"] else 0,
            "youtube": yt["count"] if src["youtube"] else 0,
            "youtube_items": yt["items"][:5] if src["youtube"] else [],
            "youtube_channels": [c.get("name") or c.get("channel_id") for c in channels()],
            "sources": src}


# --- qué fuentes avisan (mail se cuenta en nav.js; aquí las dos locales) ---
DEFAULT_SOURCES = {"mail": True, "krk9": True, "youtube": True}


def sources() -> Dict[str, bool]:
    s = dict(DEFAULT_SOURCES)
    s.update({k: bool(v) for k, v in ((load().get("sources") or {}).items()) if k in s})
    return s


def set_sources(changes: Dict[str, Any]) -> Dict[str, bool]:
    d = load()
    cur = dict(DEFAULT_SOURCES)
    cur.update({k: bool(v) for k, v in ((d.get("sources") or {}).items()) if k in cur})
    for k, v in (changes or {}).items():
        if k in cur:
            cur[k] = bool(v)
    d["sources"] = cur
    save(d)
    return cur
