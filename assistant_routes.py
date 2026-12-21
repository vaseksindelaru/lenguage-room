"""Rutas HTTP para el Asistente KRK-9 y su harnés de recados.

Sigue el mismo patrón de charts_routes.py / ideas_routes.py / iex_routes.py:
`register_assistant_routes(app, cors=cors)`.
"""
from __future__ import annotations

import logging
from aiohttp import web

import assistant_store
import krk9_assistant
import krk9_context
import krk9_harness

logger = logging.getLogger("assistant_routes")

DEFAULT_UID = "legacy_vaclav"


def _uid_from_req(request: web.Request, body: dict | None = None) -> str:
    if body and body.get("user_id"):
        return str(body["user_id"])
    return request.query.get("user_id", DEFAULT_UID)


async def assistant_help_handler(request: web.Request) -> web.Response:
    """GET /api/assistant/help → el CLI del loro (misma fuente que /cli)."""
    import krk9_harness
    return web.json_response({"ok": True, "cli": krk9_harness._CLI_HELP})


async def assistant_chat_handler(request: web.Request) -> web.Response:
    """POST /api/assistant/chat {user_id, message, page?, mode?, lang?}"""
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Invalid JSON"}, status=400)

    uid = _uid_from_req(request, body)
    message = (body.get("message") or "").strip()
    if not message:
        return web.json_response({"ok": False, "error": "message required"}, status=400)

    try:
        res = await krk9_assistant.assistant_reply_full(
            uid=uid,
            message=message,
            page=body.get("page") if isinstance(body.get("page"), dict) else None,
            mode_override=body.get("mode"),
            lang_override=body.get("lang"),
            session_id=body.get("session_id"),
        )
        return web.json_response(res)
    except Exception as e:
        logger.error(f"assistant_chat_handler error: {e}")
        return web.json_response({"ok": False, "error": str(e)}, status=500)


async def assistant_context_handler(request: web.Request) -> web.Response:
    """GET /api/assistant/context?user_id=...&path=/charts&query=..."""
    uid = _uid_from_req(request)
    path = request.query.get("path", "/")
    query = request.query.get("query", "")
    prefs = assistant_store.get_prefs(uid)
    ctx = krk9_context.build_page_context(uid, path=path, query=query, prefs=prefs)
    try:
        from llm_client import LLM_CLIENTS
        llm_ready = len(LLM_CLIENTS) > 0
        providers = [p["name"] for p in LLM_CLIENTS]
    except Exception:
        llm_ready = False
        providers = []
    harness_info = krk9_harness.list_messages(limit=5)
    return web.json_response({
        "module": ctx["module"],
        "summary": ctx["summary"],
        "chips": ctx["chips"],
        "mission": ctx["mission"],
        "prefs": prefs,
        "pending_harness": harness_info["pending_count"],
        "llm_ready": llm_ready,
        "providers": providers,
    })


async def assistant_prefs_get_handler(request: web.Request) -> web.Response:
    uid = _uid_from_req(request)
    return web.json_response({"ok": True, "prefs": assistant_store.get_prefs(uid)})


async def assistant_prefs_patch_handler(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Invalid JSON"}, status=400)
    uid = _uid_from_req(request, body)
    prefs = assistant_store.update_prefs(uid, body)
    return web.json_response({"ok": True, "prefs": prefs})


async def assistant_memory_get_handler(request: web.Request) -> web.Response:
    uid = _uid_from_req(request)
    return web.json_response({"ok": True, **assistant_store.get_memory(uid)})


async def assistant_memory_post_handler(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Invalid JSON"}, status=400)
    uid = _uid_from_req(request, body)
    text = (body.get("text") or "").strip()
    if not text:
        return web.json_response({"ok": False, "error": "text required"}, status=400)
    facts = assistant_store.add_fact(uid, text)
    return web.json_response({"ok": True, "facts": facts})


async def assistant_memory_delete_handler(request: web.Request) -> web.Response:
    uid = _uid_from_req(request)
    fact_id = request.match_info.get("fact_id", "")
    facts = assistant_store.delete_fact(uid, fact_id)
    return web.json_response({"ok": True, "facts": facts})


async def assistant_word_echo_handler(request: web.Request) -> web.Response:
    """POST /api/assistant/echo {user_id, word, translation, lang} — registra métrica de [+ Eco]."""
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Invalid JSON"}, status=400)
    uid = _uid_from_req(request, body)
    word = (body.get("word") or "").strip()
    if not word:
        return web.json_response({"ok": False, "error": "word required"}, status=400)
    assistant_store.record_saved_word(
        uid,
        word=word,
        translation=(body.get("translation") or "").strip(),
        lang=(body.get("lang") or "en").strip().lower(),
    )
    return web.json_response({"ok": True})


async def assistant_history_handler(request: web.Request) -> web.Response:
    uid = _uid_from_req(request)
    try:
        limit = int(request.query.get("limit", "24"))
    except ValueError:
        limit = 24
    sid = request.query.get("session_id") or None
    return web.json_response({"ok": True, "messages": assistant_store.get_history(uid, limit=limit, session_id=sid)})


async def assistant_clear_handler(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        body = {}
    uid = _uid_from_req(request, body)
    assistant_store.clear_history(uid, session_id=body.get("session_id"))
    return web.json_response({"ok": True})


# ─── Sesiones de chat ────────────────────────────────────────

async def sessions_list_handler(request: web.Request) -> web.Response:
    uid = _uid_from_req(request)
    data = assistant_store.list_sessions(uid)
    data["ok"] = True
    return web.json_response(data)


async def sessions_create_handler(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        body = {}
    uid = _uid_from_req(request, body)
    try:
        res = assistant_store.create_session(uid, body.get("title") or "Nueva sesión")
    except Exception as e:
        return web.json_response({"ok": False, "error": str(e)}, status=400)
    res["ok"] = True
    return web.json_response(res)


async def sessions_activate_handler(request: web.Request) -> web.Response:
    sid = request.match_info.get("sid", "")
    uid = _uid_from_req(request)
    try:
        res = assistant_store.set_active_session(uid, sid)
    except Exception as e:
        return web.json_response({"ok": False, "error": str(e)}, status=404)
    res["ok"] = True
    return web.json_response(res)


async def sessions_rename_handler(request: web.Request) -> web.Response:
    sid = request.match_info.get("sid", "")
    try:
        body = await request.json()
    except Exception:
        body = {}
    uid = _uid_from_req(request, body)
    try:
        res = assistant_store.rename_session(uid, sid, body.get("title") or "")
    except Exception as e:
        return web.json_response({"ok": False, "error": str(e)}, status=404)
    res["ok"] = True
    return web.json_response(res)


async def sessions_delete_handler(request: web.Request) -> web.Response:
    sid = request.match_info.get("sid", "")
    uid = _uid_from_req(request)
    try:
        res = assistant_store.delete_session(uid, sid)
    except Exception as e:
        return web.json_response({"ok": False, "error": str(e)}, status=400)
    res["ok"] = True
    return web.json_response(res)


async def harness_messages_handler(request: web.Request) -> web.Response:
    try:
        limit = int(request.query.get("limit", "30"))
    except ValueError:
        limit = 30
    return web.json_response({"ok": True, **krk9_harness.list_messages(limit=limit)})


async def harness_dispatch_handler(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Invalid JSON"}, status=400)
    uid = _uid_from_req(request, body)
    target = body.get("target") or ""
    text = body.get("text") or ""
    page = body.get("page") or "/"
    context_ref = body.get("context_ref") or ""
    confirmed = bool(body.get("confirmed", False))

    try:
        res = krk9_harness.dispatch(
            uid=uid,
            target=target,
            text=text,
            page=page,
            context_ref=context_ref,
            confirmed=confirmed,
        )
        return web.json_response(res)
    except ValueError as e:
        return web.json_response({"ok": False, "error": str(e)}, status=400)
    except Exception as e:
        logger.error(f"harness_dispatch_handler error: {e}")
        return web.json_response({"ok": False, "error": str(e)}, status=500)


def register_assistant_routes(app: web.Application, cors=None) -> None:
    routes = [
        app.router.add_post("/api/assistant/chat", assistant_chat_handler),
        app.router.add_get("/api/assistant/help", assistant_help_handler),
        app.router.add_get("/api/assistant/context", assistant_context_handler),
        app.router.add_get("/api/assistant/prefs", assistant_prefs_get_handler),
        app.router.add_patch("/api/assistant/prefs", assistant_prefs_patch_handler),
        app.router.add_get("/api/assistant/memory", assistant_memory_get_handler),
        app.router.add_post("/api/assistant/memory", assistant_memory_post_handler),
        app.router.add_delete("/api/assistant/memory/{fact_id}", assistant_memory_delete_handler),
        app.router.add_post("/api/assistant/echo", assistant_word_echo_handler),
        app.router.add_get("/api/assistant/history", assistant_history_handler),
        app.router.add_post("/api/assistant/clear", assistant_clear_handler),
        app.router.add_get("/api/assistant/sessions", sessions_list_handler),
        app.router.add_post("/api/assistant/sessions", sessions_create_handler),
        app.router.add_post("/api/assistant/sessions/{sid}/activate", sessions_activate_handler),
        app.router.add_patch("/api/assistant/sessions/{sid}", sessions_rename_handler),
        app.router.add_delete("/api/assistant/sessions/{sid}", sessions_delete_handler),
        app.router.add_get("/api/harness/messages", harness_messages_handler),
        app.router.add_post("/api/harness/dispatch", harness_dispatch_handler),
    ]
    if cors is not None:
        for r in routes:
            cors.add(r)
