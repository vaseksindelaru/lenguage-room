"""HTTP routes for the Ideas & Projects page (/ideas and /api/ideas/*)."""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from aiohttp import web
import json
import re
from urllib.parse import urlparse
from xml.etree import ElementTree
from zipfile import ZipFile
from io import BytesIO

logger = logging.getLogger("ideas_routes")

IDEAS_HTML = Path(__file__).parent / "ideas_page.html"
PROJECTS_HTML = Path(__file__).parent / "projects_page.html"


async def ideas_page_handler(request):
    if IDEAS_HTML.exists():
        return web.FileResponse(str(IDEAS_HTML))
    return web.json_response({"error": "ideas_page.html not found"}, status=404)


async def projects_page_handler(request):
    if PROJECTS_HTML.exists():
        return web.FileResponse(str(PROJECTS_HTML))
    return web.json_response({"error": "projects_page.html not found"}, status=404)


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


async def subproject_create_handler(request):
    import ideas_store
    pid = request.match_info.get("project_id", "")
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)
    try:
        sub = ideas_store.create_subproject(pid, body.get("name", ""), body.get("brand", ""),
                                            body.get("repo", ""), body.get("description", ""))
        return web.json_response({"ok": True, "subproject": sub}, status=201)
    except KeyError as e:
        return web.json_response({"error": str(e)}, status=404)
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=400)
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


async def subproject_patch_handler(request):
    import ideas_store
    pid = request.match_info.get("project_id", "")
    sid = request.match_info.get("sub_id", "")
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)
    try:
        sub = ideas_store.update_subproject(pid, sid, body)
        if not sub:
            return web.json_response({"error": "Subproject not found"}, status=404)
        return web.json_response({"ok": True, "subproject": sub})
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=400)
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


async def subproject_delete_handler(request):
    import ideas_store
    pid = request.match_info.get("project_id", "")
    sid = request.match_info.get("sub_id", "")
    if ideas_store.delete_subproject(pid, sid):
        return web.json_response({"ok": True, "deleted": sid})
    return web.json_response({"error": "Subproject not found"}, status=404)


async def subproject_source_local_handler(request):
    import ideas_store
    pid = request.match_info.get("project_id", "")
    sid = request.match_info.get("sub_id", "")
    try:
        reader = await request.multipart()
    except Exception:
        return web.json_response({"error": "Se esperaba multipart/form-data"}, status=400)
    field = await reader.next()
    while field is not None and field.name != "file":
        field = await reader.next()
    if field is None:
        return web.json_response({"error": "Falta el campo file"}, status=400)
    raw = await field.read()
    filename = field.filename or "documento"
    try:
        text = _extract_document_text(filename, raw)
        source = ideas_store.add_subproject_source(pid, sid, name=filename, source_type="local", content=text)
        return web.json_response({"ok": True, "source": source})
    except KeyError as e:
        return web.json_response({"error": str(e)}, status=404)
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=400)
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


async def subproject_source_note_handler(request):
    """Añade una nota escrita a mano (texto o markdown) como fuente del caso."""
    import ideas_store
    pid = request.match_info.get("project_id", "")
    sid = request.match_info.get("sub_id", "")
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)
    try:
        source = ideas_store.add_subproject_source(
            pid, sid, name=body.get("name") or "Nota", source_type="note",
            content=body.get("content", ""), url=body.get("url", ""))
        return web.json_response({"ok": True, "source": source})
    except KeyError as e:
        return web.json_response({"error": str(e)}, status=404)
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=400)
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


async def subproject_source_delete_handler(request):
    import ideas_store
    pid = request.match_info.get("project_id", "")
    sid = request.match_info.get("sub_id", "")
    src = request.match_info.get("source_id", "")
    if ideas_store.remove_subproject_source(pid, sid, src):
        return web.json_response({"ok": True})
    return web.json_response({"error": "Source not found"}, status=404)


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


async def ideas_meeting_handler(request):
    """POST /api/ideas/items/{idea_id}/meeting {lang?, cuando?} ->
    plan de la reunión de agentes expertos sobre la idea (idioma + idea) y su
    evento en el calendario, colgado de la reunión principal si existe."""
    import ideas_store
    iid = request.match_info.get("idea_id", "")
    try:
        body = await request.json()
    except Exception:
        body = {}
    lang = (body.get("lang") or "es").strip().lower()
    try:
        idea = next((i for i in ideas_store.list_data()["ideas"] if i["id"] == iid), None)
        if not idea:
            return web.json_response({"error": f"No existe la idea {iid}"}, status=404)

        from llm_client import call_openrouter_meta
        prompt = (
            f"Prepara una REUNIÓN DE AGENTES EXPERTOS sobre esta idea de un proyecto, "
            f"para pulirla y a la vez practicar idioma ({lang}) conversando.\n\n"
            f"IDEA {idea['id']} «{idea.get('title')}» (proyecto {idea.get('project_id')}):\n"
            f"{(idea.get('doc') or idea.get('text') or '')[:1800]}\n\n"
            f"Agentes expertos: arquitecto, crítico, documentador y profesor de idioma.\n"
            f"Devuelve SOLO un plan breve en {lang} con:\n"
            f"1) Tema de la reunión en una frase.\n"
            f"2) Qué aporta cada agente (una línea).\n"
            f"3) Tres preguntas para el usuario, cada una con una pista de vocabulario "
            f"en {lang} (así practica idioma al responder).\n"
            f"4) Qué quedará escrito en la idea al cerrar (2 viñetas)."
        )
        res = await call_openrouter_meta([{"role": "user", "content": prompt}], max_tokens=900)
        plan = (res.get("text") or "").strip()
        if not plan:
            return web.json_response({"error": "El LLM no devolvió plan"}, status=502)

        # Calendario: el evento de la reunión principal + este tema.
        cuando = (body.get("cuando") or "").strip()[:10]
        if not cuando:
            import datetime as _dt
            d = _dt.date.today() + _dt.timedelta(days=(2 - _dt.date.today().weekday()) % 7 or 7)
            cuando = d.isoformat()
        calendar_event = None
        calendar_error = None
        try:
            import gcalendar
            # los eventos de todo el día empiezan a medianoche local: pedir desde el día antes
            import datetime as _dtd
            _desde = (_dtd.date.fromisoformat(cuando) - _dtd.timedelta(days=1)).isoformat()
            eventos = gcalendar.list_events(_desde + "T00:00:00Z", cuando + "T23:59:59Z")
            principal = next((e for e in eventos if (e.get("title") or "").lower().startswith(("reunión", "reunion", "krk"))), None)
            titulo = f"Tema de reunión: «{idea.get('title')}» ({iid})"
            desc = (f"Tema de la reunión de KRK-9 sobre la idea {iid}.\n\n{plan[:1500]}")
            if principal:
                titulo = f"{principal.get('title')} · tema: {iid}"
                desc += f"\n\nColgada de la reunión principal: {principal.get('title')} ({principal.get('start')})"
            ev = gcalendar.create_event(titulo, cuando, cuando, description=desc, all_day=True)
            calendar_event = {"id": ev.get("id"), "title": titulo, "date": cuando, "link": ev.get("link"),
                              "principal": (principal or {}).get("title")}
        except Exception as e:  # noqa: BLE001
            calendar_error = str(e)

        return web.json_response({"ok": True, "idea_id": iid, "plan": plan,
                                  "provider": res.get("provider"), "calendar": calendar_event,
                                  "calendar_error": calendar_error})
    except Exception as e:
        logger.error(f"Idea meeting error: {e}")
        return web.json_response({"error": str(e)}, status=500)


async def ideas_project_chat_handler(request):
    import ideas_store
    pid = request.match_info.get("project_id", "")
    try:
        body = await request.json()
        result = await ideas_store.chat_with_project_llm(
            pid, body.get("message", ""), (body.get("lang") or "es").strip().lower(),
            agents=body.get("agents") or []
        )
        return web.json_response(result)
    except KeyError as exc:
        return web.json_response({"error": str(exc)}, status=404)
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except Exception as exc:
        logger.error("Project chat error: %s", exc)
        return web.json_response({"error": str(exc)}, status=500)


def _extract_document_text(filename: str, raw: bytes) -> str:
    """Extract text without persisting arbitrary uploads on the server."""
    suffix = Path(filename or "").suffix.lower()
    if suffix in {".txt", ".md", ".csv", ".json", ".py", ".rst", ".html", ".htm"}:
        return raw.decode("utf-8", errors="replace")
    if suffix == ".docx":
        try:
            with ZipFile(BytesIO(raw)) as archive:
                xml = archive.read("word/document.xml")
            root = ElementTree.fromstring(xml)
            return "\n".join(t.text or "" for t in root.iter() if t.tag.endswith("}t"))
        except Exception as exc:
            raise ValueError("Could not read this DOCX file") from exc
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader
            reader = PdfReader(BytesIO(raw))
            return "\n".join(page.extract_text() or "" for page in reader.pages)
        except ImportError as exc:
            raise ValueError("PDF import needs the optional pypdf package") from exc
        except Exception as exc:
            raise ValueError("Could not extract text from this PDF") from exc
    raise ValueError("Supported local formats: TXT, MD, CSV, JSON, HTML, DOCX and PDF")


async def ideas_local_source_handler(request):
    import ideas_store
    pid = request.match_info.get("project_id", "")
    try:
        form = await request.post()
        upload = form.get("file")
        if not upload or not getattr(upload, "file", None):
            return web.json_response({"error": "file required"}, status=400)
        raw = upload.file.read(2_000_001)
        if len(raw) > 2_000_000:
            return web.json_response({"error": "File is too large (maximum 2 MB)"}, status=400)
        name = Path(upload.filename or "document").name
        text = _extract_document_text(name, raw)
        source = ideas_store.add_project_source(pid, name=name, source_type="local", content=text)
        return web.json_response({"ok": True, "source": source}, status=201)
    except KeyError as exc:
        return web.json_response({"error": str(exc)}, status=404)
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except Exception as exc:
        logger.exception("Local source upload error")
        return web.json_response({"error": str(exc)}, status=500)


def _drive_export_url(url: str) -> str:
    """Build a text export URL for a public Google Drive/Docs share link."""
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if not host.endswith("google.com"):
        raise ValueError("Only a public Google Drive or Google Docs link is accepted")
    match = re.search(r"/d/([a-zA-Z0-9_-]+)", parsed.path) or re.search(r"[?&]id=([a-zA-Z0-9_-]+)", parsed.query)
    if not match:
        raise ValueError("Could not find a Google Drive file ID in that link")
    file_id = match.group(1)
    if "docs.google.com/document" in host + parsed.path:
        return f"https://docs.google.com/document/d/{file_id}/export?format=txt"
    return f"https://drive.google.com/uc?export=download&id={file_id}"


async def ideas_drive_source_handler(request):
    import ideas_store
    pid = request.match_info.get("project_id", "")
    try:
        body = await request.json()
        url = (body.get("url") or "").strip()
        if not url:
            return web.json_response({"error": "url required"}, status=400)
        export_url = _drive_export_url(url)
        timeout = __import__("aiohttp").ClientTimeout(total=20)
        async with __import__("aiohttp").ClientSession(timeout=timeout) as session:
            async with session.get(export_url, allow_redirects=True) as response:
                if response.status != 200:
                    raise ValueError("Drive could not read this file. Check that the link is shared publicly.")
                raw = await response.content.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError("Drive file is too large (maximum 2 MB)")
        name = (body.get("name") or "Google Drive document").strip()
        text = raw.decode("utf-8", errors="replace")
        # A private Drive page is HTML; storing it would pollute LLM context.
        if "accounts.google.com" in text[:4_000] or "Sign in" in text[:1_000]:
            raise ValueError("Drive requires access. Share the document publicly, then try again.")
        source = ideas_store.add_project_source(pid, name=name, source_type="drive", content=text, url=url)
        return web.json_response({"ok": True, "source": source}, status=201)
    except KeyError as exc:
        return web.json_response({"error": str(exc)}, status=404)
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except Exception as exc:
        logger.exception("Drive source import error")
        return web.json_response({"error": str(exc)}, status=500)


async def ideas_source_delete_handler(request):
    import ideas_store
    try:
        removed = ideas_store.remove_project_source(
            request.match_info.get("project_id", ""), request.match_info.get("source_id", "")
        )
        if not removed:
            return web.json_response({"error": "Source not found"}, status=404)
        return web.json_response({"ok": True})
    except KeyError as exc:
        return web.json_response({"error": str(exc)}, status=404)


async def ideas_discussion_handler(request):
    import ideas_store
    pid = request.match_info.get("project_id", "")
    try:
        body = await request.json()
        discussion = ideas_store.create_project_discussion(
            pid, body.get("question", ""), body.get("invited_agents", []), body.get("initiator", "LLM Project Editor")
        )
        return web.json_response({"ok": True, "discussion": discussion}, status=201)
    except KeyError as exc:
        return web.json_response({"error": str(exc)}, status=404)
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=400)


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


MAIL_HTML = Path(__file__).parent / "mail_page.html"


async def mail_page_handler(request):
    return web.FileResponse(MAIL_HTML)


# --- canal de KRK-9 dentro de Messages ---
# Un buzón propio (Gmail "KRK9") donde el asistente deja sus reportes (cgAlpha,
# colector, respaldos…) en vez de mandarlos al correo del usuario. Solo el
# asistente de KRK-9 lo lee: aquí se muestra como una conversación aparte.
KRK9_CHANNEL = "KRK9"
KRK9_STORE = Path.home() / ".english-bot" / "krk9" / "messages" / "cgalpha.jsonl"


def _krk9_store_read(limit: int = 100) -> List[Dict[str, Any]]:
    import json as _json
    out: List[Dict[str, Any]] = []
    if KRK9_STORE.exists():
        for ln in KRK9_STORE.read_text(encoding="utf-8").splitlines()[-limit:]:
            ln = ln.strip()
            if not ln:
                continue
            try:
                out.append(_json.loads(ln))
            except Exception:
                continue
    return out


async def mail_krk9_handler(request):
    """GET /api/mail/krk9 → mensajes del canal de KRK-9 (proyecto cgAlpha)."""
    import krk9_notify
    return web.json_response({"ok": True, "channel": KRK9_CHANNEL,
                              "mailbox": KRK9_CHANNEL,
                              "unread": krk9_notify.krk9_unread(),
                              "messages": list(reversed(_krk9_store_read()))})


async def mail_krk9_read_handler(request):
    """POST /api/mail/krk9/read → marca el canal como leído (apaga la campanita)."""
    import krk9_notify
    return web.json_response({"ok": True, "unread": krk9_notify.mark_krk9_read()})


async def notify_sources_handler(request):
    """GET/POST /api/notify/sources → de dónde se avisa en la campanita.
    {mail, krk9, youtube} enciende o apaga cada fuente."""
    import krk9_notify
    if request.method == "GET":
        return web.json_response({"ok": True, "sources": krk9_notify.sources()})
    body = await request.json()
    return web.json_response({"ok": True, "sources": krk9_notify.set_sources(body)})


async def notify_seen_handler(request):
    """POST /api/notify/seen {source: mail|krk9|youtube} → da por leída esa fuente."""
    import krk9_notify
    body = await request.json()
    src = str(body.get("source") or "")
    if src == "krk9":
        krk9_notify.mark_krk9_read()
    elif src == "youtube":
        krk9_notify.mark_youtube_seen()
    elif src == "mail":
        d = krk9_notify.load()
        d["mail_seen_ts"] = int(__import__("time").time())
        krk9_notify.save(d)
    else:
        return web.json_response({"ok": False, "error": "source desconocida"}, status=400)
    return web.json_response({"ok": True})


async def notify_summary_handler(request):
    """GET /api/notify → lo que muestra la campanita (canal cgAlpha y YouTube)."""
    import krk9_notify
    try:
        return web.json_response({"ok": True, **krk9_notify.summary()})
    except Exception as e:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(e)}, status=500)


async def notify_youtube_handler(request):
    """GET/POST /api/notify/youtube → canales seguidos y vídeos nuevos.
    POST {add: "enlace|@handle|UC…"} añade; {remove: "UC…"} quita;
    {seen: true} marca todo como visto."""
    import krk9_notify
    if request.method == "GET":
        yt = krk9_notify.youtube_new()
        return web.json_response({"ok": True, "channels": krk9_notify.channels(), **yt})
    body = await request.json()
    try:
        if body.get("add"):
            ch = krk9_notify.add_channel(str(body["add"]))
            return web.json_response({"ok": True, "added": ch, "channels": krk9_notify.channels()})
        if body.get("remove"):
            ok = krk9_notify.remove_channel(str(body["remove"]))
            return web.json_response({"ok": ok, "channels": krk9_notify.channels()})
        if body.get("seen"):
            krk9_notify.mark_youtube_seen()
            return web.json_response({"ok": True, "channels": krk9_notify.channels()})
    except ValueError as e:
        return web.json_response({"ok": False, "error": str(e)}, status=400)
    return web.json_response({"ok": False, "error": "nada que hacer"}, status=400)


async def mail_mailboxes_handler(request):
    import mail_routes
    try:
        return web.json_response({"ok": True, "mailboxes": mail_routes.list_mailboxes()})
    except Exception as e:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(e)}, status=500)


async def mail_list_handler(request):
    import mail_routes
    mailbox = request.query.get("mailbox", "inbox")
    q = (request.query.get("q") or "").strip()
    try:
        page_size = int(request.query.get("page_size", "25"))
    except ValueError:
        page_size = 25
    try:
        return web.json_response({"ok": True, "messages": mail_routes.list_envelopes(
            mailbox=mailbox, page_size=page_size, query=q)})
    except Exception as e:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(e)}, status=400)


async def mail_message_handler(request):
    import mail_routes
    mid = request.query.get("id", "")
    mailbox = request.query.get("mailbox", "inbox")
    if not mid:
        return web.json_response({"ok": False, "error": "id required"}, status=400)
    try:
        return web.json_response({"ok": True, "message": mail_routes.read_message(mid, mailbox)})
    except Exception as e:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(e)}, status=400)


CALENDAR_HTML = Path(__file__).parent / "calendar_page.html"


async def calendar_page_handler(request):
    return web.FileResponse(CALENDAR_HTML)


async def calendar_status_handler(request):
    import gcalendar
    return web.json_response({"ok": True, **gcalendar.status()})


async def calendar_auth_start_handler(request):
    import gcalendar
    try:
        return web.json_response(gcalendar.start_auth())
    except Exception as e:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(e)}, status=500)


async def calendar_auth_delete_handler(request):
    import gcalendar
    return web.json_response(gcalendar.disconnect())


async def calendar_calendars_handler(request):
    import gcalendar
    try:
        return web.json_response({"ok": True, "calendars": gcalendar.list_calendars()})
    except Exception as e:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(e)}, status=400)


async def calendar_events_handler(request):
    import gcalendar
    from datetime import datetime, timedelta
    try:
        days = int(request.query.get("days", "7"))
    except ValueError:
        days = 7
    days = max(1, min(days, 366))
    cal = (request.query.get("calendar_id") or "primary").strip()
    now = datetime.now().astimezone()
    t_min = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    t_max = (now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=days)).isoformat()
    try:
        return web.json_response({"ok": True, "events": gcalendar.list_events(t_min, t_max, cal)})
    except Exception as e:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(e)}, status=400)


async def calendar_event_create_handler(request):
    """POST /api/calendar/events {title, start, end?, description?, calendar_id?, all_day?}"""
    import gcalendar
    from datetime import datetime, timedelta
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    title = (body.get("title") or "").strip()
    start = (body.get("start") or "").strip()
    if not title or not start:
        return web.json_response({"ok": False, "error": "title y start son obligatorios"}, status=400)
    end = (body.get("end") or "").strip()
    if not end:
        # Por defecto: una hora si lleva hora, o el mismo día si es de día completo.
        if len(start) == 10:
            end = start
        else:
            try:
                end = (datetime.fromisoformat(start) + timedelta(hours=1)).isoformat(timespec="minutes")
            except ValueError:
                end = start
    try:
        ev = gcalendar.create_event(
            title=title, start=start, end=end,
            description=(body.get("description") or "")[:2000],
            calendar_id=(body.get("calendar_id") or "primary").strip(),
            all_day=bool(body.get("all_day")),
        )
        return web.json_response({"ok": True, "event": ev})
    except Exception as e:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(e)}, status=400)


CONSTITUTION_DIR = Path.home() / "artur-projects" / "ibbex"
CONSTITUTION_MARKERS = ("constitution", "agent", "protocol", "journal", "gates", "state", "agenda", "agend")


def _constitution_files() -> list[dict]:
    """Archivos .md constitucionales disponibles en el repo IBBEX."""
    out = []
    if not CONSTITUTION_DIR.is_dir():
        return out
    for p in sorted(CONSTITUTION_DIR.rglob("*.md")):
        if ".pytest_cache" in p.parts or "node_modules" in p.parts:
            continue
        name = p.name.lower()
        if any(m in name for m in CONSTITUTION_MARKERS) or p.parent.name in {"decisions", "context", "docs"}:
            out.append({"path": str(p), "name": p.name,
                        "relative": str(p.relative_to(CONSTITUTION_DIR)),
                        "size": p.stat().st_size})
    return out


async def constitution_list_handler(request):
    return web.json_response({"ok": True, "dir": str(CONSTITUTION_DIR), "files": _constitution_files(),
                              "linked": _linked_constitution(request.match_info.get("project_id", ""))})


def _linked_constitution(project_id: str) -> list[dict]:
    import ideas_store
    data = ideas_store.load_store()
    project = next((p for p in data.get("projects", []) if p.get("id") == project_id), None)
    if not project:
        return []
    return [{"id": s.get("id"), "name": s.get("name"), "origin_path": s.get("origin_path", "")}
            for s in project.get("sources", []) if s.get("type") == "constitution"]


async def constitution_link_handler(request):
    """POST {path} — enlaza un .md constitucional al proyecto (lee su contenido actual)."""
    import ideas_store
    pid = request.match_info.get("project_id", "")
    body = await request.json()
    rel = str(body.get("path") or "").strip()
    target = (CONSTITUTION_DIR / rel).resolve()
    if not str(target).startswith(str(CONSTITUTION_DIR.resolve())) or target.suffix != ".md" or not target.is_file():
        return web.json_response({"error": "Archivo constitucional no válido"}, status=400)
    text = target.read_text(encoding="utf-8", errors="replace")
    # Un archivo solo se enlaza una vez: si ya está, se refresca.
    for s in _linked_constitution(pid):
        if s["origin_path"] == str(target):
            ideas_store.remove_project_source(pid, s["id"])
    source = ideas_store.add_project_source(pid, name=target.name, source_type="constitution",
                                            content=text, url=str(target))
    return web.json_response({"ok": True, "source": {k: source[k] for k in ("id", "name", "origin_path")}}, status=201)


async def constitution_refresh_handler(request):
    """POST {source_id} — relee del disco el archivo enlazado (sin editar)."""
    import ideas_store
    pid = request.match_info.get("project_id", "")
    body = await request.json()
    sid = str(body.get("source_id") or "")
    data = ideas_store.load_store()
    project = next((p for p in data.get("projects", []) if p.get("id") == pid), None)
    if not project:
        return web.json_response({"error": "Proyecto no encontrado"}, status=404)
    src = next((s for s in project.get("sources", []) if s.get("id") == sid and s.get("type") == "constitution"), None)
    if not src:
        return web.json_response({"error": "Fuente constitucional no encontrada"}, status=404)
    path = Path(src.get("origin_path", ""))
    if not path.is_file():
        return web.json_response({"error": f"No existe en disco: {path}"}, status=400)
    ideas_store.remove_project_source(pid, sid)
    new = ideas_store.add_project_source(pid, name=path.name, source_type="constitution",
                                         content=path.read_text(encoding="utf-8", errors="replace"), url=str(path))
    return web.json_response({"ok": True, "source": {k: new[k] for k in ("id", "name", "origin_path")}})


async def constitution_save_handler(request):
    """POST {source_id, content} — edita el archivo constitucional.

    1) guarda una copia de seguridad con fecha en el mismo directorio;
    2) escribe el archivo en el repo IBBEX;
    3) si es 'constitution.md', sube la línea de versión del encabezado;
    4) refresca la fuente del proyecto con el contenido nuevo.
    """
    import ideas_store
    pid = request.match_info.get("project_id", "")
    body = await request.json()
    sid = str(body.get("source_id") or "")
    content = str(body.get("content") or "")
    if not content.strip():
        return web.json_response({"error": "El documento no puede quedar vacío"}, status=400)
    data = ideas_store.load_store()
    project = next((p for p in data.get("projects", []) if p.get("id") == pid), None)
    if not project:
        return web.json_response({"error": "Proyecto no encontrado"}, status=404)
    src = next((s for s in project.get("sources", []) if s.get("id") == sid and s.get("type") == "constitution"), None)
    if not src:
        return web.json_response({"error": "Fuente constitucional no encontrada"}, status=404)
    path = Path(src.get("origin_path", ""))
    if not path.is_file():
        return web.json_response({"error": f"No existe en disco: {path}"}, status=400)

    original = path.read_text(encoding="utf-8", errors="replace")
    if original == content:
        return web.json_response({"ok": True, "changed": False})
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.bak.{stamp}")
    backup.write_text(original, encoding="utf-8")

    new_content = content
    version_bumped = ""
    if path.name == "constitution.md":
        m = re.search(r"IBBEX v(\d+)\.(\d+)", content)
        if m:
            major, minor = int(m.group(1)), int(m.group(2))
            new_version = f"IBBEX v{major}.{minor + 1}"
            new_content = re.sub(r"IBBEX v\d+\.\d+", new_version, content, count=1)
            version_bumped = new_version
    path.write_text(new_content, encoding="utf-8")

    ideas_store.remove_project_source(pid, sid)
    new_src = ideas_store.add_project_source(pid, name=path.name, source_type="constitution",
                                             content=new_content, url=str(path))
    return web.json_response({"ok": True, "changed": True, "backup": str(backup),
                              "version": version_bumped,
                              "source": {k: new_src[k] for k in ("id", "name", "origin_path")}})


def _json_err(msg: str, status: int = 400):
    return web.json_response({"error": msg}, status=status)


async def _parse_json_body(request):
    try:
        body = await request.json()
    except Exception:
        return None, _json_err("Invalid JSON", 400)
    if not isinstance(body, dict):
        return None, _json_err("JSON body must be an object", 400)
    return body, None


async def subproject_lifecycle_get_handler(request):
    """GET .../subprojects/{sub_id}/lifecycle — estado completo del caso."""
    import ibbex_lifecycle
    pid = request.match_info.get("project_id", "")
    sid = request.match_info.get("sub_id", "")
    try:
        return web.json_response({"ok": True, **ibbex_lifecycle.get_lifecycle(pid, sid)})
    except KeyError as e:
        return _json_err(str(e), 404)
    except Exception as e:
        logger.exception("Lifecycle get error")
        return _json_err(str(e), 500)


async def subproject_status_post_handler(request):
    """POST .../subprojects/{sub_id}/status {status, note?, post_mortem?, dry_run?}."""
    import ibbex_lifecycle
    pid = request.match_info.get("project_id", "")
    sid = request.match_info.get("sub_id", "")
    body, err = await _parse_json_body(request)
    if err:
        return err
    dry_run = bool(body.get("dry_run", True))
    try:
        res = ibbex_lifecycle.set_status(
            pid, sid, body.get("status"),
            note=str(body.get("note") or ""),
            by=str(body.get("by") or "operator"),
            post_mortem=body.get("post_mortem") if isinstance(body.get("post_mortem"), dict) else None,
            dry_run=dry_run,
        )
        return web.json_response({"ok": True, **res})
    except KeyError as e:
        return _json_err(str(e), 404)
    except ValueError as e:
        return _json_err(str(e), 400)
    except Exception as e:
        return _json_err(str(e), 500)


async def subproject_trigger_post_handler(request):
    """POST .../subprojects/{sub_id}/triggers {text, kind, symbol?, op?, value?, due?}."""
    import ibbex_lifecycle
    pid = request.match_info.get("project_id", "")
    sid = request.match_info.get("sub_id", "")
    body, err = await _parse_json_body(request)
    if err:
        return err
    try:
        res = ibbex_lifecycle.add_trigger(pid, sid, body, by=str(body.get("by") or "operator"))
        return web.json_response({"ok": True, **res}, status=201)
    except KeyError as e:
        return _json_err(str(e), 404)
    except ValueError as e:
        return _json_err(str(e), 400)
    except Exception as e:
        return _json_err(str(e), 500)


async def subproject_trigger_patch_handler(request):
    """PATCH .../subprojects/{sub_id}/triggers/{tid} {status?, note?, text?, dry_run?}."""
    import ibbex_lifecycle
    pid = request.match_info.get("project_id", "")
    sid = request.match_info.get("sub_id", "")
    tid = request.match_info.get("tid", "")
    body, err = await _parse_json_body(request)
    if err:
        return err
    try:
        res = ibbex_lifecycle.update_trigger(
            pid, sid, tid, body,
            by=str(body.get("by") or "operator"),
            dry_run=bool(body.get("dry_run", True)),
        )
        return web.json_response({"ok": True, **res})
    except KeyError as e:
        return _json_err(str(e), 404)
    except ValueError as e:
        return _json_err(str(e), 400)
    except Exception as e:
        return _json_err(str(e), 500)


async def subproject_trigger_delete_handler(request):
    """DELETE .../subprojects/{sub_id}/triggers/{tid}."""
    import ibbex_lifecycle
    pid = request.match_info.get("project_id", "")
    sid = request.match_info.get("sub_id", "")
    tid = request.match_info.get("tid", "")
    try:
        if ibbex_lifecycle.delete_trigger(pid, sid, tid):
            return web.json_response({"ok": True, "deleted": tid})
        return _json_err("Trigger not found", 404)
    except KeyError as e:
        return _json_err(str(e), 404)
    except Exception as e:
        return _json_err(str(e), 500)


async def subproject_correlation_post_handler(request):
    """POST .../subprojects/{sub_id}/correlations {with_case, note, source_ids?, dry_run?}."""
    import ibbex_lifecycle
    pid = request.match_info.get("project_id", "")
    sid = request.match_info.get("sub_id", "")
    body, err = await _parse_json_body(request)
    if err:
        return err
    source_ids = body.get("source_ids")
    if source_ids is None:
        source_ids = body.get("sources")
    if source_ids is not None and not isinstance(source_ids, list):
        return _json_err("source_ids debe ser una lista", 400)
    try:
        res = ibbex_lifecycle.add_correlation(
            pid, sid, body.get("with_case", ""), body.get("note", ""),
            source_ids=source_ids,
            by=str(body.get("by") or "operator"),
            dry_run=bool(body.get("dry_run", True)),
        )
        return web.json_response({"ok": True, **res}, status=201)
    except KeyError as e:
        return _json_err(str(e), 404)
    except ValueError as e:
        return _json_err(str(e), 400)
    except Exception as e:
        return _json_err(str(e), 500)


async def subproject_correlation_delete_handler(request):
    """DELETE .../subprojects/{sub_id}/correlations/{cid}."""
    import ibbex_lifecycle
    pid = request.match_info.get("project_id", "")
    sid = request.match_info.get("sub_id", "")
    cid = request.match_info.get("cid", "")
    try:
        if ibbex_lifecycle.delete_correlation(pid, sid, cid):
            return web.json_response({"ok": True, "deleted": cid})
        return _json_err("Correlation not found", 404)
    except KeyError as e:
        return _json_err(str(e), 404)
    except Exception as e:
        return _json_err(str(e), 500)


async def subproject_plan_post_handler(request):
    """POST .../subprojects/{sub_id}/plan {steps, auto_status?, dry_run?}."""
    import ibbex_lifecycle
    pid = request.match_info.get("project_id", "")
    sid = request.match_info.get("sub_id", "")
    body, err = await _parse_json_body(request)
    if err:
        return err
    try:
        res = ibbex_lifecycle.save_plan(
            pid, sid, body.get("steps"),
            by=str(body.get("by") or "operator"),
            auto_status=bool(body.get("auto_status", True)),
            dry_run=bool(body.get("dry_run", True)),
        )
        return web.json_response({"ok": True, **res})
    except KeyError as e:
        return _json_err(str(e), 404)
    except ValueError as e:
        return _json_err(str(e), 400)
    except Exception as e:
        return _json_err(str(e), 500)


async def subproject_verdict_post_handler(request):
    """POST .../subprojects/{sub_id}/verdict {bubble, axis_type, axis_state, evidence, note?}."""
    import ibbex_lifecycle
    pid = request.match_info.get("project_id", "")
    sid = request.match_info.get("sub_id", "")
    body, err = await _parse_json_body(request)
    if err:
        return err
    try:
        res = ibbex_lifecycle.sign_verdict(pid, sid, body, dry_run=bool(body.get("dry_run", True)))
        return web.json_response({"ok": True, **res})
    except KeyError as e:
        return _json_err(str(e), 404)
    except ValueError as e:
        return _json_err(str(e), 400)
    except Exception as e:
        return _json_err(str(e), 500)


async def subproject_verdict_override_post_handler(request):
    """POST .../subprojects/{sub_id}/verdict/override {reason, dry_run?}."""
    import ibbex_lifecycle
    pid = request.match_info.get("project_id", "")
    sid = request.match_info.get("sub_id", "")
    body, err = await _parse_json_body(request)
    if err:
        return err
    try:
        res = ibbex_lifecycle.override_verdict(
            pid, sid, body.get("reason", ""),
            by=str(body.get("by") or "operador"),
            dry_run=bool(body.get("dry_run", True)),
        )
        return web.json_response({"ok": True, **res})
    except KeyError as e:
        return _json_err(str(e), 404)
    except ValueError as e:
        return _json_err(str(e), 400)
    except Exception as e:
        return _json_err(str(e), 500)


async def ibbex_watch_run_handler(request):
    """POST /api/ibbex/watch/run {dry_run?, project_id?, sub_id?}."""
    import ibbex_lifecycle
    body = {}
    if request.can_read_body:
        try:
            parsed = await request.json()
            if isinstance(parsed, dict):
                body = parsed
        except Exception:
            return _json_err("Invalid JSON", 400)
    dry_run = bool(body.get("dry_run", True))
    project_id = body.get("project_id", "ib")
    sub_id = body.get("sub_id")
    try:
        res = ibbex_lifecycle.run_watch(
            dry_run=dry_run,
            project_id=str(project_id).strip() if project_id else None,
            sub_id=str(sub_id).strip() if sub_id else None,
        )
        return web.json_response(res)
    except Exception as e:
        logger.exception("Watch run error")
        return _json_err(str(e), 500)


async def ibbex_watch_status_handler(request):
    """GET /api/ibbex/watch/status — estado del último barrido de disparadores."""
    import ibbex_lifecycle
    return web.json_response({"ok": True, **ibbex_lifecycle.get_watch_status()})


async def ibbex_notices_get_handler(request):
    """GET /api/ibbex/notices?limit=50 — lista la cola de avisos."""
    import ibbex_lifecycle
    try:
        limit = int(request.query.get("limit", "50"))
    except ValueError:
        limit = 50
    notices = ibbex_lifecycle.list_notices(limit=limit)
    return web.json_response({"ok": True, "count": len(notices), "notices": notices,
                              "path": str(ibbex_lifecycle.NOTICES_PATH)})


async def ibbex_cases_export_handler(request):
    """POST /api/ibbex/cases/export {project_id?} — exporta casos a IBBEX docs/cases/."""
    import ibbex_lifecycle
    pid = "ib"
    if request.can_read_body:
        try:
            parsed = await request.json()
            if isinstance(parsed, dict) and parsed.get("project_id"):
                pid = str(parsed["project_id"]).strip()
        except Exception:
            return _json_err("Invalid JSON", 400)
    try:
        return web.json_response(ibbex_lifecycle.export_cases_to_ibbex(project_id=pid))
    except KeyError as e:
        return _json_err(str(e), 404)
    except Exception as e:
        logger.exception("Export cases error")
        return _json_err(str(e), 500)


async def drive_status_handler(request):
    """GET /api/drive/status — estado de conexión rclone/Google Drive (sin tokens)."""
    import gdrive_rclone
    try:
        return web.json_response(gdrive_rclone.get_status())
    except gdrive_rclone.DriveError as e:
        return _json_err(str(e), e.status)
    except Exception as e:
        logger.warning("Drive status error: %s", gdrive_rclone._sanitize(str(e)))
        return _json_err(gdrive_rclone._sanitize(str(e)), 502)


async def drive_auth_start_handler(request):
    """POST /api/drive/auth/start — prepara directorio 700 y devuelve comando OAuth."""
    import gdrive_rclone
    try:
        return web.json_response(gdrive_rclone.start_auth())
    except gdrive_rclone.DriveError as e:
        return _json_err(str(e), e.status)
    except Exception as e:
        return _json_err(gdrive_rclone._sanitize(str(e)), 500)


async def drive_auth_delete_handler(request):
    """DELETE /api/drive/auth — desconecta el remoto gdrive (no toca cgalpha-r2)."""
    import gdrive_rclone
    try:
        return web.json_response(gdrive_rclone.disconnect_auth())
    except gdrive_rclone.DriveError as e:
        return _json_err(str(e), e.status)
    except Exception as e:
        return _json_err(gdrive_rclone._sanitize(str(e)), 500)


async def drive_list_handler(request):
    """GET /api/drive/list?path=&q=&types= — explora archivos y carpetas en Drive."""
    import gdrive_rclone
    path = request.query.get("path", "")
    q = request.query.get("q", "")
    types = request.query.get("types", "")
    try:
        return web.json_response(gdrive_rclone.list_files(path=path, q=q, types=types))
    except gdrive_rclone.DriveError as e:
        return _json_err(str(e), e.status)
    except Exception as e:
        logger.warning("Drive list error: %s", gdrive_rclone._sanitize(str(e)))
        return _json_err(gdrive_rclone._sanitize(str(e)), 502)


def _normalize_drive_specs(body: dict) -> list:
    specs = []
    if isinstance(body.get("files"), list):
        specs.extend(body["files"])
    elif isinstance(body.get("file_ids"), list):
        specs.extend(body["file_ids"])
    elif body.get("file_id"):
        specs.append(body["file_id"])
    elif body.get("path"):
        specs.append({"path": body["path"], "name": body.get("name", ""), "mime_type": body.get("mime_type", "")})
    return specs


async def _drive_import_common(request, *, subproject_mode: bool):
    import gdrive_rclone
    import ideas_store
    pid = request.match_info.get("project_id", "")
    sid = request.match_info.get("sub_id", "") if subproject_mode else ""
    body, err = await _parse_json_body(request)
    if err:
        return err
    specs = _normalize_drive_specs(body)
    if not specs:
        return _json_err("Indica file_id, file_ids o files para importar desde Drive", 400)
    if len(specs) > 10:
        return _json_err("Máximo 10 archivos por importación", 400)

    imported = []
    errors = []
    for spec in specs:
        try:
            item = gdrive_rclone.import_file(spec, _extract_document_text)
            if subproject_mode:
                source = ideas_store.add_subproject_source(
                    pid, sid, name=item["name"], source_type="drive",
                    content=item["content"], url=item["url"],
                )
            else:
                source = ideas_store.add_project_source(
                    pid, name=item["name"], source_type="drive",
                    content=item["content"], url=item["url"],
                )
            imported.append({"source": source, "size": item["size"], "file_id": item["file_id"]})
        except gdrive_rclone.DriveNotConfiguredError as e:
            return _json_err(str(e), e.status)
        except gdrive_rclone.DriveAuthError as e:
            return _json_err(str(e), e.status)
        except KeyError as e:
            return _json_err(str(e), 404)
        except gdrive_rclone.DriveError as e:
            errors.append({"spec": spec if isinstance(spec, str) else spec.get("name") or spec.get("id"), "error": str(e)})
        except ValueError as e:
            errors.append({"spec": spec if isinstance(spec, str) else spec.get("name") or spec.get("id"), "error": str(e)})

    if not imported and errors:
        return web.json_response({"ok": False, "error": errors[0]["error"], "errors": errors}, status=400)
    return web.json_response({"ok": True, "imported": imported, "errors": errors}, status=201)


async def project_drive_import_handler(request):
    """POST /api/ideas/projects/{project_id}/sources/drive-import."""
    return await _drive_import_common(request, subproject_mode=False)


async def subproject_drive_import_handler(request):
    """POST /api/ideas/projects/{project_id}/subprojects/{sub_id}/sources/drive-import."""
    return await _drive_import_common(request, subproject_mode=True)


def register_ideas_routes(app, cors=None):
    routes = [
        app.router.add_get("/ideas", ideas_page_handler),
        app.router.add_get("/projects", projects_page_handler),
        app.router.add_get("/calendar", calendar_page_handler),
        app.router.add_get("/mail", mail_page_handler),
        app.router.add_get("/correos", mail_page_handler),
        app.router.add_get("/api/mail/mailboxes", mail_mailboxes_handler),
        app.router.add_get("/api/mail/list", mail_list_handler),
        app.router.add_get("/api/mail/message", mail_message_handler),
        app.router.add_get("/api/mail/krk9", mail_krk9_handler),
        app.router.add_post("/api/mail/krk9/read", mail_krk9_read_handler),
        app.router.add_get("/api/notify", notify_summary_handler),
        app.router.add_get("/api/notify/sources", notify_sources_handler),
        app.router.add_post("/api/notify/sources", notify_sources_handler),
        app.router.add_post("/api/notify/seen", notify_seen_handler),
        app.router.add_get("/api/notify/youtube", notify_youtube_handler),
        app.router.add_post("/api/notify/youtube", notify_youtube_handler),
        app.router.add_get("/api/calendar/status", calendar_status_handler),
        app.router.add_post("/api/calendar/auth/start", calendar_auth_start_handler),
        app.router.add_delete("/api/calendar/auth", calendar_auth_delete_handler),
        app.router.add_get("/api/calendar/calendars", calendar_calendars_handler),
        app.router.add_get("/api/calendar/events", calendar_events_handler),
        app.router.add_post("/api/calendar/events", calendar_event_create_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/subprojects", subproject_create_handler),
        app.router.add_patch("/api/ideas/projects/{project_id}/subprojects/{sub_id}", subproject_patch_handler),
        app.router.add_delete("/api/ideas/projects/{project_id}/subprojects/{sub_id}", subproject_delete_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/subprojects/{sub_id}/sources/local", subproject_source_local_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/subprojects/{sub_id}/sources/note", subproject_source_note_handler),
        app.router.add_delete("/api/ideas/projects/{project_id}/subprojects/{sub_id}/sources/{source_id}", subproject_source_delete_handler),
        # Ciclo de vida de subproyectos IBBEX
        app.router.add_get("/api/ideas/projects/{project_id}/subprojects/{sub_id}/lifecycle", subproject_lifecycle_get_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/subprojects/{sub_id}/status", subproject_status_post_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/subprojects/{sub_id}/triggers", subproject_trigger_post_handler),
        app.router.add_patch("/api/ideas/projects/{project_id}/subprojects/{sub_id}/triggers/{tid}", subproject_trigger_patch_handler),
        app.router.add_delete("/api/ideas/projects/{project_id}/subprojects/{sub_id}/triggers/{tid}", subproject_trigger_delete_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/subprojects/{sub_id}/correlations", subproject_correlation_post_handler),
        app.router.add_delete("/api/ideas/projects/{project_id}/subprojects/{sub_id}/correlations/{cid}", subproject_correlation_delete_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/subprojects/{sub_id}/plan", subproject_plan_post_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/subprojects/{sub_id}/verdict", subproject_verdict_post_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/subprojects/{sub_id}/verdict/override", subproject_verdict_override_post_handler),
        app.router.add_post("/api/ibbex/watch/run", ibbex_watch_run_handler),
        app.router.add_get("/api/ibbex/watch/status", ibbex_watch_status_handler),
        app.router.add_get("/api/ibbex/notices", ibbex_notices_get_handler),
        app.router.add_post("/api/ibbex/cases/export", ibbex_cases_export_handler),
        app.router.add_get("/api/ideas/projects/{project_id}/constitution", constitution_list_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/constitution/link", constitution_link_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/constitution/refresh", constitution_refresh_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/constitution/save", constitution_save_handler),
        app.router.add_get("/api/ideas/data", ideas_data_get_handler),
        app.router.add_post("/api/ideas/projects", ideas_project_create_handler),
        app.router.add_patch("/api/ideas/projects/{project_id}", ideas_project_patch_handler),
        app.router.add_delete("/api/ideas/projects/{project_id}", ideas_project_delete_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/drive", ideas_drive_connect_handler),
        app.router.add_delete("/api/ideas/projects/{project_id}/drive", ideas_drive_disconnect_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/sources/local", ideas_local_source_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/sources/drive", ideas_drive_source_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/sources/drive-import", project_drive_import_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/subprojects/{sub_id}/sources/drive-import", subproject_drive_import_handler),
        app.router.add_get("/api/drive/status", drive_status_handler),
        app.router.add_post("/api/drive/auth/start", drive_auth_start_handler),
        app.router.add_delete("/api/drive/auth", drive_auth_delete_handler),
        app.router.add_get("/api/drive/list", drive_list_handler),
        app.router.add_delete("/api/ideas/projects/{project_id}/sources/{source_id}", ideas_source_delete_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/chat", ideas_project_chat_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/discussions", ideas_discussion_handler),
        app.router.add_post("/api/ideas/items", ideas_item_create_handler),
        app.router.add_patch("/api/ideas/items/{idea_id}", ideas_item_patch_handler),
        app.router.add_delete("/api/ideas/items/{idea_id}", ideas_item_delete_handler),
        app.router.add_post("/api/ideas/reorder", ideas_reorder_handler),
        app.router.add_post("/api/ideas/items/{idea_id}/chat", ideas_chat_handler),
        app.router.add_post("/api/ideas/items/{idea_id}/meeting", ideas_meeting_handler),
    ]
    if cors is not None:
        for r in routes:
            cors.add(r)
