"""Rutas de Radio para KRK-9.

- /radio                               página
- /api/radio/state                     estado (estaciones, actual, historial)
- /api/radio/stations                  crear estación (POST)
- /api/radio/stations/{sid}            renombrar/borrar (PATCH/DELETE)
- /api/radio/stations/{sid}/tracks     añadir pistas de YouTube (POST)
- /api/radio/stations/{sid}/youtube    importar una playlist (POST, solo metadatos)
- /api/radio/active                   elegir estación (POST)
- /api/radio/current                  canción/estado de reproducción (POST)
- /api/radio/playlist?url=             metadatos de una playlist sin guardar
- /api/radio/track?url=               metadatos de un vídeo suelto
"""
from __future__ import annotations

import time
from pathlib import Path

from aiohttp import web

import radio_store as rs

RADIO_HTML = Path(__file__).parent / "radio_page.html"


async def radio_page_handler(request):
    return web.FileResponse(RADIO_HTML)


async def radio_state_handler(request):
    st = rs.load()
    rs.liked_station(st)   # siempre existe la lista de «me gustan»
    return web.json_response({"ok": True, **st})


async def radio_station_create_handler(request):
    body = await request.json()
    st = rs.load()
    station = rs.new_station(st, (body.get("name") or "").strip() or "Nueva estación",
                             body.get("icon") or "📻", body.get("source") or "")
    rs.save(st)
    return web.json_response({"ok": True, "station": station})


async def radio_station_handler(request):
    sid = request.match_info["sid"]
    st = rs.load()
    station = rs.find_station(st, sid)
    if not station:
        return web.json_response({"error": "Estación no encontrada"}, status=404)
    if request.method == "DELETE":
        if sid == rs.LIKED_ID:
            return web.json_response({"error": "«Me gustan» es una lista especial: no se borra"}, status=400)
        st["stations"] = [s for s in st["stations"] if s.get("id") != sid]
        if st.get("active") == sid and st["stations"]:
            st["active"] = st["stations"][0]["id"]
        rs.save(st)
        return web.json_response({"ok": True})
    body = await request.json()
    if "name" in body:
        station["name"] = (body.get("name") or station["name"]).strip()
    if "icon" in body:
        station["icon"] = body.get("icon") or station["icon"]
    rs.save(st)
    return web.json_response({"ok": True, "station": station})


async def radio_tracks_add_handler(request):
    sid = request.match_info["sid"]
    body = await request.json()
    st = rs.load()
    station = rs.find_station(st, sid)
    if not station:
        return web.json_response({"error": "Estación no encontrada"}, status=404)
    added, skipped = 0, 0
    have = {t.get("id") for t in station.get("tracks", [])}
    for u in (body.get("urls") or ([body["url"]] if body.get("url") else [])):
        t = rs.track_from_url(u)
        if not t:
            skipped += 1
            continue
        if t["id"] in have:
            skipped += 1
            continue
        station.setdefault("tracks", []).append(t)
        have.add(t["id"])
        added += 1
    rs.save(st)
    return web.json_response({"ok": True, "added": added, "skipped": skipped,
                              "total": len(station.get("tracks", []))})


async def radio_station_youtube_handler(request):
    """Importa (solo metadatos) una playlist de YouTube a la estación."""
    sid = request.match_info["sid"]
    body = await request.json()
    st = rs.load()
    station = rs.find_station(st, sid)
    if not station:
        return web.json_response({"error": "Estación no encontrada"}, status=404)
    try:
        data = rs.fetch_playlist(body.get("url") or station.get("source") or "")
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=400)
    have = {t.get("id") for t in station.get("tracks", [])}
    added = [t for t in data["tracks"] if t["id"] not in have]
    station.setdefault("tracks", []).extend(added)
    station["source"] = f"https://www.youtube.com/playlist?list={data['playlist']}"
    if not station.get("name") or station.get("name") == "Nueva estación":
        station["name"] = data["title"]
    rs.save(st)
    return web.json_response({"ok": True, "playlist": data["title"], "added": len(added),
                              "total": len(station["tracks"])})


async def radio_active_handler(request):
    body = await request.json()
    st = rs.load()
    if not rs.find_station(st, body.get("station") or ""):
        return web.json_response({"error": "Estación no encontrada"}, status=404)
    st["active"] = body["station"]
    rs.save(st)
    return web.json_response({"ok": True, "active": st["active"]})


async def radio_current_handler(request):
    """Guarda la canción actual / play / mute para el widget del dashboard."""
    body = await request.json()
    st = rs.load()
    cur = st.setdefault("current", {})
    if "track" in body:
        prev = cur.get("track") or {}
        cur["track"] = body["track"]
        if body["track"] and (body["track"].get("id") != prev.get("id")):
            st.setdefault("history", []).insert(0, {**body["track"], "at": time.strftime("%Y-%m-%dT%H:%M:%S")})
            st["history"] = st["history"][:200]
    for k in ("playing", "muted", "position"):
        if k in body:
            cur[k] = body[k]
    cur["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    rs.save(st)
    return web.json_response({"ok": True, "current": cur})


async def radio_like_handler(request):
    """❤️ Guarda una canción en «Me gustan» / 💔 la saca de la estación activa."""
    body = await request.json()
    st = rs.load()
    track = body.get("track") or {}
    if not track.get("id"):
        return web.json_response({"error": "Falta la canción"}, status=400)
    liked = rs.liked_station(st)
    if body.get("action") == "dislike":
        # Se borra de la playlist de la estación activa (no de «Me gustan»).
        station = rs.find_station(st, st.get("active") or "")
        removed = False
        if station and station.get("id") != rs.LIKED_ID:
            before = len(station.get("tracks") or [])
            station["tracks"] = [t for t in station.get("tracks") or [] if t.get("id") != track["id"]]
            removed = len(station["tracks"]) != before
        rs.save(st)
        return web.json_response({"ok": True, "removed": removed, "liked": liked.get("tracks", [])})
    have = {t.get("id") for t in liked.get("tracks") or []}
    if track["id"] not in have:
        liked.setdefault("tracks", []).append(track)
    rs.save(st)
    return web.json_response({"ok": True, "liked": liked.get("tracks", [])})


async def radio_playlist_preview_handler(request):
    try:
        data = rs.fetch_playlist(request.query.get("url", ""))
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=400)
    return web.json_response({"ok": True, **data, "count": len(data["tracks"])})


async def radio_track_preview_handler(request):
    t = rs.track_from_url(request.query.get("url", ""))
    if not t:
        return web.json_response({"error": "URL de YouTube no válida"}, status=400)
    return web.json_response({"ok": True, "track": t})


def register_radio_routes(app, cors=None):
    routes = [
        app.router.add_get("/radio", radio_page_handler),
        app.router.add_get("/api/radio/state", radio_state_handler),
        app.router.add_post("/api/radio/stations", radio_station_create_handler),
        app.router.add_patch("/api/radio/stations/{sid}", radio_station_handler),
        app.router.add_delete("/api/radio/stations/{sid}", radio_station_handler),
        app.router.add_post("/api/radio/stations/{sid}/tracks", radio_tracks_add_handler),
        app.router.add_post("/api/radio/stations/{sid}/youtube", radio_station_youtube_handler),
        app.router.add_post("/api/radio/active", radio_active_handler),
        app.router.add_post("/api/radio/current", radio_current_handler),
        app.router.add_post("/api/radio/like", radio_like_handler),
        app.router.add_get("/api/radio/playlist", radio_playlist_preview_handler),
        app.router.add_get("/api/radio/track", radio_track_preview_handler),
    ]
    if cors is not None:
        for r in routes:
            cors.add(r)
    return routes
