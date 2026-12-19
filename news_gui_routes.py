"""Routes for news room GUI: serve page + config API."""
import asyncio, json, logging, re, urllib.request
from datetime import datetime
from pathlib import Path

logger = logging.getLogger("news_routes")

MODULE_DIR = Path(__file__).parent
GUI_HTML = MODULE_DIR / "news_config_gui.html"

async def news_gui_handler(request):
    """GET /news-config — serve the full News Room GUI."""
    from aiohttp import web
    if GUI_HTML.exists():
        return web.FileResponse(str(GUI_HTML))
    return web.json_response({"error": "GUI file not found"}, status=404)

async def news_config_get_handler(request):
    """GET /api/news/config?user_id=<uid> — return user's news config."""
    from aiohttp import web
    from state_manager import load_state, get_news_config
    uid = request.query.get("user_id", "legacy_vaclav")
    room_id = request.query.get("room_id", "")
    state = load_state()
    cfg = get_news_config(state, uid, room_id)
    # krk9 es espejo de IBBEX: el catálogo de fuentes se lee de IBBEX en vivo
    # solo si este espacio no definió sus propias fuentes (cada espacio puede
    # tener su combinación personalizada). Si IBBEX no está, se usan los defaults.
    own_sources = bool((cfg.get("sources") or []) and cfg.get("sources_custom"))
    try:
        import newsroom_ibbex
        if newsroom_ibbex.available() and not own_sources:
            cfg["sources"] = newsroom_ibbex.mirror_sources()
            cfg["sources_mirrored_from"] = "ibbex"
    except Exception as e:
        logger.warning(f"IBBEX mirror de fuentes no disponible: {e}")
    # Find last run
    user = state.get("users", {}).get(uid, {})
    last_run = None
    for r in user.get("rooms", []):
        if r.get("type") == "news":
            last_run = r.get("config", {}).get("last_run_date")
    return web.json_response({
        "config": cfg,
        "last_run": last_run,
        "version": cfg.get("version", 1),
    })

# ─── Briefing interests: canales de YouTube y videos de referencia ──────────

_YT_URL_RE = re.compile(r"(youtube\.com|youtu\.be)")


def _http_get(url: str, user_agent: str, timeout: int = 15) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": user_agent,
                                              "Accept-Language": "en-US,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        charset = r.headers.get_content_charset() or "utf-8"
    return raw.decode(charset, errors="replace")


def _channel_id_from_html(html: str) -> str:
    m = re.search(r'"channelId":"(UC[\w-]{20,})"', html) or \
        re.search(r'channel_id=(UC[\w-]{20,})', html)
    return m.group(1) if m else ""


def resolve_youtube_channel(value: str, fetch_fn=None) -> dict:
    """Resuelve lo que pegue el usuario a un dict de canal.

    Acepta channel_id (UC...), URL del canal, video (se resuelve a su canal),
    @handle o nombre. Devuelve {"channel_id", "name"} o lanza ValueError.
    """
    v = (value or "").strip()
    if not v:
        raise ValueError("Indica un canal (URL, @handle, nombre o channel_id).")
    if re.fullmatch(r"UC[\w-]{20,}", v):
        return {"channel_id": v, "name": ""}

    fetch = fetch_fn or (lambda url: _http_get(url, UA_BROWSER))
    candidates: list[str] = []
    if _YT_URL_RE.search(v):
        url = v if v.startswith("http") else "https://" + v
        # URL de redirección (youtube.com/redirect?...&q=<destino>): se usa el destino.
        if "/redirect" in url:
            from urllib.parse import urlparse, parse_qs
            target = (parse_qs(urlparse(url).query).get("q") or [""])[0].strip()
            if target:
                url = target if target.startswith("http") else "https://" + target
        if _YT_URL_RE.search(url):
            # Video → su canal: se lee la página del video.
            candidates.append(url)
        else:
            # El destino es el sitio web del canal (p. ej. faztweb.com): se
            # intenta como handle y como búsqueda, que es donde está el canal.
            host = url.split("//")[-1].split("/")[0].replace("www.", "")
            candidates.append(f"https://www.youtube.com/@{host}")
            candidates.append(f"https://www.youtube.com/results?search_query={host}")
    elif v.startswith("@"):
        candidates.append(f"https://www.youtube.com/{v}")
    else:
        candidates.append(f"https://www.youtube.com/@{v.replace(' ', '')}")
        candidates.append(f"https://www.youtube.com/results?search_query={v.replace(' ', '+')}")

    last_err = None
    for url in candidates:
        try:
            html = fetch(url)
        except Exception as e:  # red / 404
            last_err = e
            continue
        cid = _channel_id_from_html(html)
        if cid:
            m = re.search(r'<title>([^<]+)</title>', html)
            name = (m.group(1).replace(" - YouTube", "").strip() if m else "")
            return {"channel_id": cid, "name": name}
    raise ValueError(f"No se pudo resolver el canal {v!r}"
                     + (f": {last_err}" if last_err else " (sin channel_id en la página)."))


UA_BROWSER = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


async def briefing_interests_handler(request):
    """GET/POST /api/news/briefing-interests {user_id, youtube_channels, interesting_videos}"""
    from aiohttp import web
    from state_manager import load_state, save_state, get_news_config
    uid = request.query.get("user_id", "legacy_vaclav")
    if request.method == "GET":
        cfg = get_news_config(load_state(), uid)
        return web.json_response({"briefing_interests": cfg.get("briefing_interests") or {}})

    body = await request.json()
    uid = body.get("user_id", uid)
    state = load_state()
    cfg = get_news_config(state, uid)
    interests = dict(cfg.get("briefing_interests") or {})

    if "source_pack" in body:
        interests["source_pack"] = (str(body.get("source_pack") or "default")).strip() or "default"
    if "youtube_channels" in body:
        chans, seen = [], set()
        for ch in body.get("youtube_channels") or []:
            cid = ((ch.get("channel_id") if isinstance(ch, dict) else str(ch)) or "").strip()
            if cid and cid not in seen:
                seen.add(cid)
                chans.append({"channel_id": cid,
                              "name": ((ch.get("name") or "") if isinstance(ch, dict) else "")})
        interests["youtube_channels"] = chans
    if "interesting_videos" in body:
        vids, seen = [], set()
        for v in body.get("interesting_videos") or []:
            url = ((v.get("url") if isinstance(v, dict) else str(v)) or "").strip()
            if url and url not in seen:
                seen.add(url)
                vids.append({"url": url,
                             "title": (v.get("title") or "") if isinstance(v, dict) else "",
                             "note": (v.get("note") or "") if isinstance(v, dict) else "",
                             "added": (v.get("added") or datetime.now().isoformat(timespec="seconds"))})
        interests["interesting_videos"] = vids
    if "source_order" in body:
        order = {}
        for name, pos in (body.get("source_order") or {}).items():
            try:
                pos = int(pos)
            except (TypeError, ValueError):
                continue
            if str(name).strip() and pos >= 1:
                order[str(name).strip()] = pos
        interests["source_order"] = order
    if "order_mode" in body:
        mode = str(body.get("order_mode") or "random").strip().lower()
        interests["order_mode"] = mode if mode in ("random", "llm", "user") else "random"
    if "llm_prefs" in body:
        interests["llm_prefs"] = str(body.get("llm_prefs") or "").strip()[:1000]
    if "reco_prompt" in body:
        interests["reco_prompt"] = str(body.get("reco_prompt") or "").strip()[:4000]
    if "reco_prompt_enabled" in body:
        interests["reco_prompt_enabled"] = bool(body.get("reco_prompt_enabled"))
    if "topic_suggestions" in body:
        # Temas o fuentes recomendadas para seguir. Con aprobación del usuario
        # pasan a ser subproyectos de un proyecto (ver approveTopic).
        items, seen = [], set()
        for t in body.get("topic_suggestions") or []:
            if isinstance(t, dict):
                key = (t.get("kind") or "tema") + ":" + (t.get("value") or "").strip()
                entry = {"kind": t.get("kind") or "tema", "value": (t.get("value") or "").strip(),
                         "note": (t.get("note") or "").strip(),
                         "status": t.get("status") or "propuesto",
                         "added": t.get("added") or datetime.now().isoformat(timespec="seconds")}
            else:
                key = "tema:" + str(t).strip()
                entry = {"kind": "tema", "value": str(t).strip(), "note": "", "status": "propuesto",
                         "added": datetime.now().isoformat(timespec="seconds")}
            if entry["value"] and key not in seen:
                seen.add(key)
                items.append(entry)
        interests["topic_suggestions"] = items
    if "ibbex_notify" in body:
        n = body.get("ibbex_notify") or {}
        interests["ibbex_notify"] = {
            "enabled": bool(n.get("enabled", True)),
            "on_advance": bool(n.get("on_advance", True)),
            "on_correlation": bool(n.get("on_correlation", True)),
            "channel": (str(n.get("channel") or "telegram")).strip(),
            "in_briefing": bool(n.get("in_briefing", True)),
        }
    cfg["briefing_interests"] = interests
    from state_manager import save_news_config
    # Un espacio que guarda sus fuentes desde la GUI pasa a tener su propia
    # combinación (y deja de espejar el catálogo de IBBEX).
    if body.get("sources_custom") or isinstance(config.get("sources"), list):
        cfg["sources_custom"] = True
    save_news_config(state, uid, cfg, body.get("room_id", "") or "")
    save_state(state)
    return web.json_response({"ok": True, "briefing_interests": interests})


async def youtube_resolve_handler(request):
    """GET /api/news/youtube/resolve?value=<url|@handle|nombre|channel_id>"""
    from aiohttp import web
    value = request.query.get("value", "")
    try:
        ch = await asyncio.to_thread(resolve_youtube_channel, value)
        return web.json_response({"ok": True, **ch})
    except ValueError as e:
        return web.json_response({"ok": False, "error": str(e)}, status=400)


async def source_packs_handler(request):
    """GET /api/news/source-packs — paquetes de fuentes disponibles (default + config/newsources/*.yaml)."""
    from aiohttp import web
    packs = ["default"]
    try:
        import newsroom_ibbex
        if newsroom_ibbex.available():
            from newsroom.sources import available_packs
            packs = available_packs(newsroom_ibbex.IBBEX_REPO)
    except Exception as e:
        logger.warning(f"paquetes de fuentes no disponibles: {e}")
    return web.json_response({"packs": packs, "active": "default"})


async def news_config_post_handler(request):
    """POST /api/news/config — save user's news config."""
    from aiohttp import web
    from state_manager import load_state, save_state, save_news_config, get_news_config
    from news_config import validate_news_config
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)

    uid = body.get("user_id", "legacy_vaclav")
    config = body.get("config")
    if not config:
        return web.json_response({"error": "Missing config"}, status=400)

    # Validate
    try:
        validate_news_config(config)
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=400)

    state = load_state()
    room_id = body.get("room_id", "") or ""
    # briefing_interests se edita en su propia sección (guardado inmediato):
    # si llega vacío/ausente en este POST, no debe pisar lo ya guardado.
    existing = (get_news_config(state, uid, room_id).get("briefing_interests") or {})
    incoming = config.get("briefing_interests") or {}
    interest_keys = ("source_pack", "source_order", "youtube_channels", "interesting_videos")
    if any(incoming.get(k) for k in interest_keys):
        existing.update({k: incoming[k] for k in interest_keys if k in incoming})
    config["briefing_interests"] = existing
    if body.get("sources_custom") or isinstance(config.get("sources"), list):
        # Este espacio tiene su propia combinación de fuentes (no espeja IBBEX).
        config["sources_custom"] = True
    save_news_config(state, uid, config, room_id)
    save_state(state)

    logger.info(f"📰 News config saved for {uid}")
    return web.json_response({"ok": True, "version": config.get("version", 1)})

async def news_config_validate_handler(request):
    """POST /api/news/config-validate — validate config without saving."""
    from aiohttp import web
    from news_config import validate_news_config
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)

    config = body.get("config")
    if not config:
        return web.json_response({"error": "Missing config"}, status=400)

    try:
        validate_news_config(config)
        return web.json_response({"valid": True})
    except ValueError as e:
        return web.json_response({"valid": False, "error": str(e)}, status=400)

async def news_config_reset_handler(request):
    """POST /api/news/config-reset — reset to defaults."""
    from aiohttp import web
    from state_manager import load_state, save_state, save_news_config
    from news_config import DEFAULT_NEWS_CONFIG
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)

    uid = body.get("user_id", "legacy_vaclav")
    state = load_state()
    save_news_config(state, uid, json.loads(json.dumps(DEFAULT_NEWS_CONFIG)))
    save_state(state)
    return web.json_response({"ok": True})

async def news_test_fetch_handler(request):
    """POST /api/news/test-fetch — test source connectivity."""
    from aiohttp import web
    from state_manager import load_state, get_news_config
    from news_room import fetch_rss_items
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)

    uid = body.get("user_id", "legacy_vaclav")
    state = load_state()
    cfg = get_news_config(state, uid)
    raw_sources = body.get("sources")
    if isinstance(raw_sources, list):
        all_sources = raw_sources
    else:
        all_sources = cfg.get("sources", [])
        if not all_sources:
            try:
                import newsroom_ibbex
                if newsroom_ibbex.available():
                    all_sources = newsroom_ibbex.mirror_sources()
            except Exception:
                pass
    sources = [s for s in all_sources if s.get("enabled")]

    items = await fetch_rss_items(sources, max_per_source=3)
    return web.json_response({
        "ok": True,
        "items_count": len(items),
        "sources_ok": len(sources),
        "sources_total": len(all_sources),
    })

async def news_models_handler(request):
    """GET /api/news/models?provider=<name> — return models for a provider."""
    from aiohttp import web
    from news_config import LLM_MODELS_BY_PROVIDER
    provider = request.query.get("provider", "openrouter")
    models = LLM_MODELS_BY_PROVIDER.get(provider, [])
    return web.json_response({"provider": provider, "models": models})

async def news_refresh_handler(request):
    """POST /api/news/refresh — generate briefing now."""
    from aiohttp import web
    import asyncio
    from state_manager import load_state, get_news_config
    from news_room import generate_briefing
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)

    uid = body.get("user_id", "legacy_vaclav")
    room_id = body.get("room_id", "") or ""
    try:
        md = await asyncio.wait_for(generate_briefing(uid, room_id), timeout=120)
    except asyncio.TimeoutError:
        return web.json_response({"error": "Briefing generation timed out (120s)"}, status=504)
    except Exception as e:
        logger.error(f"Briefing generation failed: {e}")
        return web.json_response({"error": str(e)}, status=500)
    return web.json_response({"ok": True, "briefing": md})

async def news_briefing_handler(request):
    """GET /api/news/briefing?user_id=<uid> — get latest briefing (existing)."""
    from aiohttp import web
    from state_manager import load_state
    uid = request.query.get("user_id", "legacy_vaclav")
    state = load_state()
    history = state.get("users", {}).get(uid, {}).get("news_history", [])
    today = datetime.now().strftime("%Y-%m-%d")
    if history and history[0]["date"].startswith(today):
        return web.json_response({"briefing": history[0]["markdown"], "cached": True})
    return web.json_response({
        "briefing": None, "cached": False,
        "message": "No briefing of today. Use POST /api/news/refresh."
    })

async def news_chat_handler(request):
    """POST /api/news/chat — follow-up question about the latest briefing."""
    from aiohttp import web
    import asyncio
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)

    uid = body.get("user_id", "legacy_vaclav")
    message = (body.get("message") or "").strip()
    if not message:
        return web.json_response({"error": "Missing message"}, status=400)

    try:
        from news_room import chat_followup
        result = await asyncio.wait_for(chat_followup(uid, message), timeout=60)
    except asyncio.TimeoutError:
        return web.json_response({"error": "Chat response timed out (60s)"}, status=504)
    except Exception as e:
        logger.error(f"News chat failed: {e}")
        return web.json_response({"error": str(e)}, status=500)

    return web.json_response(result)


async def news_like_handler(request):
    """POST /api/news/like — like/bookmark a news article."""
    from aiohttp import web
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)

    uid = body.get("user_id", "legacy_vaclav")
    article_index = body.get("article_index")
    article_url = body.get("article_url")

    if article_index is None and not article_url:
        return web.json_response({"error": "Missing article_index or article_url"}, status=400)

    try:
        from news_room import record_like
        if article_index is not None:
            article_index = int(article_index)
        result = record_like(uid, article_index=article_index, article_url=article_url)
    except Exception as e:
        logger.error(f"News like failed: {e}")
        return web.json_response({"error": str(e)}, status=500)

    return web.json_response(result)


async def news_interests_handler(request):
    """GET /api/news/interests?user_id=<uid> — get user's interest profile."""
    from aiohttp import web
    uid = request.query.get("user_id", "legacy_vaclav")
    try:
        from news_room import get_user_interests
        result = get_user_interests(uid)
    except Exception as e:
        logger.error(f"News interests failed: {e}")
        return web.json_response({"error": str(e)}, status=500)
    return web.json_response(result)


# ─── IBBEX News Room (núcleo en ~/artur-projects/ibbex/newsroom) ─────────────

def _ibbex_unavailable(web):
    import newsroom_ibbex
    return web.json_response(
        {"error": "IBBEX newsroom unavailable", "detail": newsroom_ibbex.last_error()},
        status=503,
    )


async def ibbex_refresh_handler(request):
    """POST /api/news/ibbex/refresh {user_id} — genera y devuelve el JSON IBBEX."""
    from aiohttp import web
    import asyncio
    import newsroom_ibbex
    if not newsroom_ibbex.available():
        return _ibbex_unavailable(web)
    uid = "legacy_vaclav"
    room_id = ""
    try:
        body = await request.json()
        uid = body.get("user_id") or uid
        room_id = body.get("room_id") or ""
    except Exception:
        pass
    try:
        report = await asyncio.wait_for(
            asyncio.to_thread(newsroom_ibbex.rank_news, user_id=uid, room_id=room_id), timeout=600)
        # Cada nuevo briefing actualiza el contexto que ven los agentes del chat.
        ctx = newsroom_ibbex.sync_news_context(report, uid)
    except asyncio.TimeoutError:
        return web.json_response({"error": "IBBEX refresh timed out (600s)"}, status=504)
    except Exception as e:
        logger.error(f"IBBEX refresh failed: {e}")
        return web.json_response({"error": str(e)}, status=500)
    return web.json_response({"ok": True, "report": report, "context": ctx})


async def ibbex_latest_handler(request):
    """GET /api/news/ibbex/latest?user_id=<uid>[&format=markdown] — último JSON IBBEX.

    format=markdown devuelve el resumen listo para compartir (text/markdown);
    sin el parámetro, el JSON completo.
    """
    from aiohttp import web
    import newsroom_ibbex
    if not newsroom_ibbex.available():
        return _ibbex_unavailable(web)
    try:
        report = newsroom_ibbex.latest(request.query.get("room_id", ""))
    except Exception as e:
        logger.error(f"IBBEX latest failed: {e}")
        return web.json_response({"error": str(e)}, status=500)
    if not report:
        return web.json_response(
            {"error": "no IBBEX report yet", "hint": "POST /api/news/ibbex/refresh"},
            status=404)
    if (request.query.get("format") or "").lower() in ("markdown", "md"):
        return web.Response(text=newsroom_ibbex.markdown(report),
                            content_type="text/markdown", charset="utf-8")
    return web.json_response({"ok": True, "report": report})


async def ibbex_feedback_handler(request):
    """POST /api/news/ibbex/feedback {user_id, item_id, like, reasons[]}."""
    from aiohttp import web
    import newsroom_ibbex
    if not newsroom_ibbex.available():
        return _ibbex_unavailable(web)
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)
    item_id = (body.get("item_id") or "").strip()
    like = body.get("like")
    reasons = body.get("reasons") or []
    if not item_id or not isinstance(like, bool):
        return web.json_response(
            {"error": "Missing item_id or boolean like"}, status=400)
    if not isinstance(reasons, list):
        return web.json_response({"error": "reasons must be a list"}, status=400)
    try:
        result = newsroom_ibbex.apply_feedback(item_id, like, [str(r) for r in reasons])
    except Exception as e:
        logger.error(f"IBBEX feedback failed: {e}")
        return web.json_response({"error": str(e)}, status=500)
    return web.json_response(result)


async def ibbex_briefing_handler(request):
    """GET /api/news/ibbex/briefing?user_id=<uid>&max_items=N

    Espejo del News Room de IBBEX: mismo ranking, agrupado por tema y en prosa.
    """
    from aiohttp import web
    import asyncio
    import newsroom_ibbex
    if not newsroom_ibbex.available():
        return _ibbex_unavailable(web)
    try:
        max_items = int(request.query.get("max_items", "0")) or None
    except ValueError:
        max_items = None
    try:
        rank = await asyncio.wait_for(
            asyncio.to_thread(lambda: newsroom_ibbex.rank_news(max_items=max_items)),
            timeout=600)
        data = newsroom_ibbex.briefing(max_items=max_items, rank=rank)
    except asyncio.TimeoutError:
        return web.json_response({"error": "IBBEX briefing timed out (600s)"}, status=504)
    except Exception as e:
        logger.error(f"IBBEX briefing failed: {e}")
        return web.json_response({"error": str(e)}, status=500)
    return web.json_response({"ok": True, **data})


async def ibbex_speech_handler(request):
    """POST /api/news/ibbex/speech {user_id, max_items} -> texto plano para TTS."""
    from aiohttp import web
    import newsroom_ibbex
    if not newsroom_ibbex.available():
        return _ibbex_unavailable(web)
    try:
        body = await request.json()
    except Exception:
        body = {}
    max_items = int(body.get("max_items") or 6)
    try:
        rank = newsroom_ibbex.latest()
        if rank is None:
            rank = newsroom_ibbex.rank_news()
        data = newsroom_ibbex.briefing(rank=rank)
        text = newsroom_ibbex.speech_text(data, max_items=max_items)
    except Exception as e:
        logger.error(f"IBBEX speech failed: {e}")
        return web.json_response({"error": str(e)}, status=500)
    return web.json_response({"ok": True, "text": text})


async def ibbex_sources_handler(request):
    """GET /api/news/ibbex/sources — catálogo espejo de IBBEX (solo lectura)."""
    from aiohttp import web
    import newsroom_ibbex
    if not newsroom_ibbex.available():
        return _ibbex_unavailable(web)
    try:
        sources = newsroom_ibbex.mirror_sources()
    except Exception as e:
        logger.error(f"IBBEX sources failed: {e}")
        return web.json_response({"error": str(e)}, status=500)
    return web.json_response({"ok": True, "sources": sources,
                              "count": len(sources), "readonly": True})


async def ibbex_profile_handler(request):
    """GET /api/news/ibbex/profile?user_id=<uid> — pesos resumidos."""
    from aiohttp import web
    import newsroom_ibbex
    if not newsroom_ibbex.available():
        return _ibbex_unavailable(web)
    try:
        return web.json_response({"ok": True, "profile": newsroom_ibbex.profile()})
    except Exception as e:
        logger.error(f"IBBEX profile failed: {e}")
        return web.json_response({"error": str(e)}, status=500)


def register_news_routes(app):
    """Register all news room routes on the app (idempotente)."""
    if app.get("_news_gui_routes_registered"):
        return
    app["_news_gui_routes_registered"] = True
    app.router.add_get('/news-config', news_gui_handler)
    app.router.add_get('/api/news/config', news_config_get_handler)
    app.router.add_post('/api/news/config', news_config_post_handler)
    app.router.add_post('/api/news/config-validate', news_config_validate_handler)
    app.router.add_post('/api/news/config-reset', news_config_reset_handler)
    app.router.add_post('/api/news/test-fetch', news_test_fetch_handler)
    app.router.add_get('/api/news/models', news_models_handler)
    app.router.add_post('/api/news/refresh', news_refresh_handler)
    app.router.add_get('/api/news/briefing', news_briefing_handler)
    app.router.add_post('/api/news/chat', news_chat_handler)
    app.router.add_post('/api/news/like', news_like_handler)
    app.router.add_get('/api/news/interests', news_interests_handler)
    # IBBEX News Room
    app.router.add_post('/api/news/ibbex/refresh', ibbex_refresh_handler)
    app.router.add_get('/api/news/ibbex/latest', ibbex_latest_handler)
    app.router.add_post('/api/news/ibbex/feedback', ibbex_feedback_handler)
    app.router.add_get('/api/news/ibbex/profile', ibbex_profile_handler)
    app.router.add_get('/api/news/ibbex/briefing', ibbex_briefing_handler)
    app.router.add_post('/api/news/ibbex/speech', ibbex_speech_handler)
    app.router.add_get('/api/news/ibbex/sources', ibbex_sources_handler)
    app.router.add_get('/api/news/briefing-interests', briefing_interests_handler)
    app.router.add_post('/api/news/briefing-interests', briefing_interests_handler)
    app.router.add_get('/api/news/youtube/resolve', youtube_resolve_handler)
    app.router.add_get('/api/news/source-packs', source_packs_handler)
