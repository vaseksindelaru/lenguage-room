"""HTTP routes for the Ideas & Projects page (/ideas and /api/ideas/*)."""
from __future__ import annotations

import logging
from pathlib import Path
from aiohttp import web
import json
import re

logger = logging.getLogger("ideas_routes")

IDEAS_HTML = Path(__file__).parent / "ideas_page.html"


async def ideas_page_handler(request):
    if IDEAS_HTML.exists():
        return web.FileResponse(str(IDEAS_HTML))
    return web.json_response({"error": "ideas_page.html not found"}, status=404)


async def ideas_data_get_handler(request):
    import ideas_store
    return web.json_response({"ok": True, **ideas_store.list_data()})


async def ideas_project_create_handler(request):
    import ideas_store
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)
    try:
        project = ideas_store.create_project(
            name=body.get("name", ""),
            brand=body.get("brand", ""),
            repo=body.get("repo", ""),
            description=body.get("description", ""),
        )
        return web.json_response({"ok": True, "project": project}, status=201)
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=400)
    except Exception as e:
        logger.error(f"Create project error: {e}")
        return web.json_response({"error": str(e)}, status=500)


async def ideas_project_patch_handler(request):
    import ideas_store
    pid = request.match_info.get("project_id", "")
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)
    try:
        project = ideas_store.update_project(pid, body)
        if not project:
            return web.json_response({"error": "Project not found"}, status=404)
        return web.json_response({"ok": True, "project": project})
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=400)
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


async def ideas_project_delete_handler(request):
    import ideas_store
    pid = request.match_info.get("project_id", "")
    if ideas_store.delete_project(pid):
        return web.json_response({"ok": True, "deleted": pid})
    return web.json_response({"error": "Project not found"}, status=404)


async def ideas_item_create_handler(request):
    import ideas_store
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)
    try:
        idea = ideas_store.create_idea(body)
        return web.json_response({"ok": True, "idea": idea}, status=201)
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=400)
    except Exception as e:
        logger.error(f"Create idea error: {e}")
        return web.json_response({"error": str(e)}, status=500)


async def ideas_item_patch_handler(request):
    import ideas_store
    iid = request.match_info.get("idea_id", "")
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)
    try:
        idea = ideas_store.update_idea(iid, body)
        if not idea:
            return web.json_response({"error": "Idea not found"}, status=404)
        return web.json_response({"ok": True, "idea": idea})
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=400)
    except Exception as e:
        logger.error(f"Update idea error: {e}")
        return web.json_response({"error": str(e)}, status=500)


async def ideas_item_delete_handler(request):
    import ideas_store
    iid = request.match_info.get("idea_id", "")
    if ideas_store.delete_idea(iid):
        return web.json_response({"ok": True, "deleted": iid})
    return web.json_response({"error": "Idea not found"}, status=404)


async def ideas_reorder_handler(request):
    import ideas_store
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)
    ordered = body.get("ordered_ids")
    if not isinstance(ordered, list):
        return web.json_response({"error": "ordered_ids must be a list"}, status=400)
    ideas = ideas_store.reorder_ideas([str(x) for x in ordered])
    return web.json_response({"ok": True, "ideas": ideas})


async def ideas_chat_handler(request):
    import ideas_store
    iid = request.match_info.get("idea_id", "")
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)
    msg = (body.get("message") or "").strip()
    if not msg:
        return web.json_response({"error": "message required"}, status=400)
    lang = (body.get("lang") or "es").strip().lower()
    current_doc = body.get("current_doc")
    try:
        result = await ideas_store.chat_with_idea_llm(
            idea_id=iid,
            user_message=msg,
            lang=lang,
            current_doc=current_doc,
        )
        return web.json_response(result)
    except KeyError as e:
        return web.json_response({"error": str(e)}, status=404)
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=400)
    except Exception as e:
        logger.error(f"Idea chat error: {e}")
        return web.json_response({"error": str(e)}, status=500)


async def ideas_drive_connect_handler(request):
    """Conectar un archivo de Google Drive a un proyecto.
    Body: { project_id, drive_file_id, drive_file_url, drive_file_name }
    """
    import ideas_store
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)

    pid = (body.get("project_id") or "").strip()
    file_id = (body.get("drive_file_id") or "").strip()
    file_url = (body.get("drive_file_url") or "").strip()
    file_name = (body.get("drive_file_name") or "").strip()

    if not pid:
        return web.json_response({"error": "project_id required"}, status=400)

    # Si solo pasan URL, extraer file_id
    if not file_id and file_url:
        m = re.search(r"/d/([a-zA-Z0-9_-]+)", file_url) or re.search(r"id=([a-zA-Z0-9_-]+)", file_url)
        if m:
            file_id = m.group(1)
            if not file_url.startswith("http"):
                file_url = f"https://drive.google.com/file/d/{file_id}/view"

    if not file_id and not file_name:
        return web.json_response({"error": "drive_file_id or drive_file_name required"}, status=400)

    project = ideas_store.update_project(pid, {
        "drive_file_id": file_id,
        "drive_file_url": file_url or (f"https://drive.google.com/file/d/{file_id}/view" if file_id else ""),
        "drive_file_name": file_name or f"archivo-{file_id[:8]}",
    })

    if not project:
        return web.json_response({"error": "Project not found"}, status=404)

    return web.json_response({"ok": True, "project": project})


async def ideas_drive_disconnect_handler(request):
    """Desconectar el archivo de Drive de un proyecto."""
    import ideas_store
    pid = request.match_info.get("project_id", "")
    if not pid:
        return web.json_response({"error": "project_id required"}, status=400)

    project = ideas_store.update_project(pid, {
        "drive_file_id": "",
        "drive_file_url": "",
        "drive_file_name": "",
    })

    if not project:
        return web.json_response({"error": "Project not found"}, status=404)

    return web.json_response({"ok": True, "project": project})


def register_ideas_routes(app, cors=None):
    routes = [
        app.router.add_get("/ideas", ideas_page_handler),
        app.router.add_get("/api/ideas/data", ideas_data_get_handler),
        app.router.add_post("/api/ideas/projects", ideas_project_create_handler),
        app.router.add_patch("/api/ideas/projects/{project_id}", ideas_project_patch_handler),
        app.router.add_delete("/api/ideas/projects/{project_id}", ideas_project_delete_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/drive", ideas_drive_connect_handler),
        app.router.add_delete("/api/ideas/projects/{project_id}/drive", ideas_drive_disconnect_handler),
        app.router.add_post("/api/ideas/items", ideas_item_create_handler),
        app.router.add_patch("/api/ideas/items/{idea_id}", ideas_item_patch_handler),
        app.router.add_delete("/api/ideas/items/{idea_id}", ideas_item_delete_handler),
        app.router.add_post("/api/ideas/reorder", ideas_reorder_handler),
        app.router.add_post("/api/ideas/items/{idea_id}/chat", ideas_chat_handler),
    ]
    if cors is not None:
        for r in routes:
            cors.add(r)
