"""Routes for news room GUI: serve page + config API."""
import json, logging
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
    state = load_state()
    cfg = get_news_config(state, uid)
    # krk9 es espejo de IBBEX: el catálogo de fuentes se lee de IBBEX en vivo
    # (13 fuentes). Si IBBEX no está disponible se usan los defaults locales.
    try:
        import newsroom_ibbex
        if newsroom_ibbex.available():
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

async def news_config_post_handler(request):
    """POST /api/news/config — save user's news config."""
    from aiohttp import web
    from state_manager import load_state, save_state, save_news_config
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
    save_news_config(state, uid, config)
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
    sources = [s for s in cfg.get("sources", []) if s.get("enabled")]

    items = await fetch_rss_items(sources, max_per_source=3)
    return web.json_response({
        "ok": True,
        "items_count": len(items),
        "sources_ok": len(sources),
        "sources_total": len(cfg.get("sources", [])),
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
    try:
        md = await asyncio.wait_for(generate_briefing(uid), timeout=120)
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
    try:
        uid = (await request.json()).get("user_id") or uid
    except Exception:
        pass
    try:
        report = await asyncio.wait_for(
            asyncio.to_thread(newsroom_ibbex.rank_news), timeout=300)
        # Cada nuevo briefing actualiza el contexto que ven los agentes del chat.
        ctx = newsroom_ibbex.sync_news_context(report, uid)
    except asyncio.TimeoutError:
        return web.json_response({"error": "IBBEX refresh timed out (300s)"}, status=504)
    except Exception as e:
        logger.error(f"IBBEX refresh failed: {e}")
        return web.json_response({"error": str(e)}, status=500)
    return web.json_response({"ok": True, "report": report, "context": ctx})


async def ibbex_latest_handler(request):
    """GET /api/news/ibbex/latest?user_id=<uid> — último JSON IBBEX."""
    from aiohttp import web
    import newsroom_ibbex
    if not newsroom_ibbex.available():
        return _ibbex_unavailable(web)
    try:
        report = newsroom_ibbex.latest()
    except Exception as e:
        logger.error(f"IBBEX latest failed: {e}")
        return web.json_response({"error": str(e)}, status=500)
    if not report:
        return web.json_response(
            {"error": "no IBBEX report yet", "hint": "POST /api/news/ibbex/refresh"},
            status=404)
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
            timeout=300)
        data = newsroom_ibbex.briefing(max_items=max_items, rank=rank)
    except asyncio.TimeoutError:
        return web.json_response({"error": "IBBEX briefing timed out (300s)"}, status=504)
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
