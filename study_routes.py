"""Sala de estudio de KRK-9: estudio-cgalpha + estudio de Python, con chat del LLM.

- Sirve las páginas de estudio que ya existen (~/dossiers/NN.N/estudio.html) dentro de
  KRK-9, para no duplicar material.
- Registro de conceptos de Python: ~/dossiers/PYTHON-CONCEPTOS.md (fichas {#id}).
- Cada capítulo puede tener ~/dossiers/NN.N/python.md (el Python de cada bloque).
- Chat: reutiliza la cadena del loro (llm_client) con el contexto que se está viendo.
"""

import asyncio
import html as html_lib
import json
import pathlib
import re
from typing import Any, Dict, List

from aiohttp import web

DOSSIERS = pathlib.Path.home() / "dossiers"
CONCEPTOS = DOSSIERS / "PYTHON-CONCEPTOS.md"
STUDY_HTML = pathlib.Path(__file__).parent / "study_page.html"

_CHAPTER = re.compile(r"^\d{2}\.\d$")


def _chapters() -> List[Dict[str, Any]]:
    """Capítulos con estudio.html, con su título (del <title> de la página)."""
    out = []
    if not DOSSIERS.exists():
        return out
    for d in sorted(DOSSIERS.iterdir()):
        est = d / "estudio.html"
        if not (d.is_dir() and _CHAPTER.match(d.name) and est.exists()):
            continue
        title = f"Capítulo {d.name}"
        try:
            head = est.read_text(errors="ignore")[:4000]
            m = re.search(r"<title>(.*?)</title>", head, re.S)
            if m and m.group(1).strip():
                title = html_lib.unescape(m.group(1).strip())
        except OSError:
            pass
        out.append({
            "id": d.name,
            "title": title,
            "python": (d / "python.md").exists(),
            "url": f"/studying-room/chapter/{d.name}",
        })
    return out


def _parse_conceptos() -> List[Dict[str, Any]]:
    """Fichas de PYTHON-CONCEPTOS.md: sección (## N.) y ficha (### título {#ancla})."""
    if not CONCEPTOS.exists():
        return []
    text = CONCEPTOS.read_text(errors="ignore")
    cards, section, current = [], "", None
    for line in text.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m and not line.startswith("###"):
            section = re.sub(r"^\d+\.\s*", "", m.group(1)).strip()
            continue
        m = re.match(r"^###\s+(.+?)\s*(?:\{?(#[\w-]+)\}?)?\s*$", line)
        if m:
            current = {"title": m.group(1), "anchor": (m.group(2) or "")[1:],
                       "section": section, "body": []}
            cards.append(current)
            continue
        if current is not None and line.strip() != "---":
            current["body"].append(line)
    for c in cards:
        c["body"] = "\n".join(c["body"]).strip()
    return cards


def _concept_context(anchor: str) -> str:
    for c in _parse_conceptos():
        if c["anchor"] == anchor:
            return f"Concepto de Python: {c['title']} (sección {c['section']})\n{c['body']}"
    return ""


def _python_context(chapter: str) -> str:
    p = DOSSIERS / chapter / "python.md"
    return p.read_text(errors="ignore") if p.exists() else ""


_SYSTEM = (
    "Eres Casete, el asistente de la Sala de estudio de KRK-9. El usuario aprende Python "
    "repasando cgAlpha, un programa escrito por IA. Explica claro y corto, en el idioma "
    "del usuario, con ejemplos mínimos fuera de cgAlpha. No inventes: si el contexto no "
    "alcanza para responder, dilo y pide el capítulo o concepto que falta."
)


async def study_chat_handler(request):
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    message = (body.get("message") or "").strip()
    if not message:
        return web.json_response({"ok": False, "error": "message requerido"}, status=400)
    section = body.get("section") or "python"
    chapter = body.get("chapter") or ""
    anchor = body.get("anchor") or ""
    history = body.get("history") or []

    if chapter and not _CHAPTER.match(chapter):
        return web.json_response({"ok": False, "error": "capítulo inválido"}, status=400)

    ctx = ""
    if anchor:
        ctx += _concept_context(anchor) + "\n\n"
    if chapter:
        ctx += _python_context(chapter) + "\n\n"
    if len(ctx) > 12000:  # no llenar el prompt con el capítulo entero
        ctx = ctx[:12000] + "\n[…recortado]"

    turns = [{"role": "system", "content": _SYSTEM}]
    if ctx.strip():
        turns.append({"role": "system", "content": "Contexto que el usuario está viendo:\n" + ctx.strip()})
    for h in history[-8:]:
        role = "assistant" if h.get("role") == "assistant" else "user"
        turns.append({"role": role, "content": str(h.get("content") or "")[:4000]})
    turns.append({"role": "user", "content": message})

    from llm_client import call_openrouter_meta
    try:
        res = await call_openrouter_meta(turns, max_tokens=1200)
    except Exception as exc:  # noqa: BLE001
        return web.json_response({"ok": False, "error": f"LLM: {exc}"}, status=502)
    if not res.get("ok"):
        return web.json_response({"ok": False, "error": res.get("error") or "sin respuesta"}, status=502)
    return web.json_response({"ok": True, "reply": res["text"], "provider": res.get("provider"),
                              "model": res.get("model"), "latency_ms": res.get("latency_ms"),
                              "section": section})


async def study_page_handler(request):
    if not STUDY_HTML.exists():
        return web.json_response({"error": "study_page.html not found"}, status=404)
    return web.FileResponse(str(STUDY_HTML))


async def chapter_file_handler(request):
    """Sirve cualquier archivo de ~/dossiers/<cap>/ (estudio.html, extractos, diagrama…)."""
    chapter = request.match_info["chapter"]
    rel = request.match_info.get("file") or "estudio.html"
    if not _CHAPTER.match(chapter):
        raise web.HTTPNotFound()
    base = (DOSSIERS / chapter).resolve()
    target = (base / rel).resolve()
    if not str(target).startswith(str(base) + "/") or not target.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(str(target))


async def study_data_handler(request):
    return web.json_response({
        "ok": True,
        "chapters": _chapters(),
        "concepts": [{"title": c["title"], "anchor": c["anchor"], "section": c["section"]}
                     for c in _parse_conceptos()],
    })


def register_study_routes(app):
    app.router.add_get("/studying-room", study_page_handler)
    app.router.add_get("/api/study/data", study_data_handler)
    app.router.add_post("/api/study/chat", study_chat_handler)
    app.router.add_get("/studying-room/chapter/{chapter}/{file:.*}", chapter_file_handler)
