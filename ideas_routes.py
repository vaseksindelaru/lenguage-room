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


async def ideas_project_chat_handler(request):
    import ideas_store
    pid = request.match_info.get("project_id", "")
    try:
        body = await request.json()
        result = await ideas_store.chat_with_project_llm(
            pid, body.get("message", ""), (body.get("lang") or "es").strip().lower()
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
            pid, body.get("question", ""), body.get("invited_agents", []), body.get("initiator", "LLM Idea Editor")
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


def register_ideas_routes(app, cors=None):
    routes = [
        app.router.add_get("/ideas", ideas_page_handler),
        app.router.add_get("/projects", projects_page_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/subprojects", subproject_create_handler),
        app.router.add_patch("/api/ideas/projects/{project_id}/subprojects/{sub_id}", subproject_patch_handler),
        app.router.add_delete("/api/ideas/projects/{project_id}/subprojects/{sub_id}", subproject_delete_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/subprojects/{sub_id}/sources/local", subproject_source_local_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/subprojects/{sub_id}/sources/note", subproject_source_note_handler),
        app.router.add_delete("/api/ideas/projects/{project_id}/subprojects/{sub_id}/sources/{source_id}", subproject_source_delete_handler),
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
        app.router.add_delete("/api/ideas/projects/{project_id}/sources/{source_id}", ideas_source_delete_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/chat", ideas_project_chat_handler),
        app.router.add_post("/api/ideas/projects/{project_id}/discussions", ideas_discussion_handler),
        app.router.add_post("/api/ideas/items", ideas_item_create_handler),
        app.router.add_patch("/api/ideas/items/{idea_id}", ideas_item_patch_handler),
        app.router.add_delete("/api/ideas/items/{idea_id}", ideas_item_delete_handler),
        app.router.add_post("/api/ideas/reorder", ideas_reorder_handler),
        app.router.add_post("/api/ideas/items/{idea_id}/chat", ideas_chat_handler),
    ]
    if cors is not None:
        for r in routes:
            cors.add(r)
