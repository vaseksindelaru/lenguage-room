"""Página Library de KRK-9: todo tu material organizado por categorías.

- /library                     página
- /api/library/data            catálogo (campos, conteos y piezas) con filtros q/field/link
- /api/library/items           crear pieza (texto pegado o subida de ficheros)
- /api/library/items/{id}      editar (PATCH) o borrar (DELETE)
- /api/library/items/{id}/file/{name}   descargar un fichero guardado
- /api/library/import/drive    traer un fichero de Google Drive al almacén
- /api/library/structure       estructura compartida KRK-9 <-> wiki-llm
- /api/library/seed            sembrar el catálogo inicial desde los proyectos

El almacén replica la estructura de wiki_llm (raw/sources/concepts/ideas/themes/book
+ index.jsonl + cross-wiki-links.jsonl); KRK-9 es la antesala de wiki-llm.
"""
from __future__ import annotations

import json
from pathlib import Path

from aiohttp import web

import library_store as ls

LIBRARY_HTML = Path(__file__).parent / "library_page.html"
MAX_UPLOAD = 60 * 1024 * 1024  # por fichero


async def library_page_handler(request):
    return web.FileResponse(LIBRARY_HTML)


async def library_data_handler(request):
    data = ls.list_items(
        field=request.query.get("field", ""),
        q=request.query.get("q", ""),
        link_kind=request.query.get("link_kind", ""),
        link_id=request.query.get("link_id", ""),
    )
    data["root"] = str(ls.root())
    return web.json_response(data)


async def library_structure_handler(request):
    r = ls.ensure_layout()
    tree = {}
    for d in ls.SHARED_DIRS:
        p = r / d
        tree[d] = sorted([c.name for c in p.iterdir()])[:20] if p.exists() else []
    return web.json_response({
        "ok": True, "root": str(r),
        "shared_with": "wiki-llm (cgalpha-transform/wiki_llm)",
        "layout": ["raw/", "sources/", "concepts/", "ideas/", "themes/", "book/",
                   "index.jsonl", "cross-wiki-links.jsonl"],
        "fields": ls.FIELDS, "tree": tree,
    })


async def library_create_handler(request):
    ct = request.content_type or ""
    files = []
    meta = {}
    if ct.startswith("multipart/"):
        reader = await request.multipart()
        while True:
            part = await reader.next()
            if part is None:
                break
            if part.name == "file":
                data = b""
                while True:
                    chunk = await part.read_chunk()
                    if not chunk:
                        break
                    data += chunk
                    if len(data) > MAX_UPLOAD:
                        return web.json_response({"error": "Fichero demasiado grande"}, status=413)
                files.append({"name": part.filename or "file", "data": data,
                              "mime": part.headers.get("Content-Type", "")})
            else:
                meta[part.name] = (await part.text()).strip()
    else:
        try:
            meta = await request.json()
        except Exception:
            meta = {}
        if meta.get("text"):
            files.append({"name": meta.get("file_name") or "nota.md",
                          "data": str(meta["text"]).encode("utf-8"), "mime": "text/markdown"})
    title = meta.get("title") or ""
    if not title and files:
        title = Path(files[0]["name"]).stem
    if not title:
        return web.json_response({"error": "Falta el título"}, status=400)
    links = []
    if meta.get("link_kind") and meta.get("link_id"):
        links.append({"kind": meta["link_kind"], "id": meta["link_id"],
                      "name": meta.get("link_name", "")})
    item = ls.create_item(
        title=title, field=meta.get("field", "otros"), kind=meta.get("kind", "documento"),
        description=meta.get("description", ""), tags=[t for t in (meta.get("tags") or "").split(",") if t.strip()],
        links=links, origin=meta.get("origin", "manual"), files=files,
    )
    return web.json_response({"ok": True, "item": item})


async def library_patch_handler(request):
    item_id = request.match_info["item_id"]
    try:
        body = await request.json()
    except Exception:
        body = {}
    item = ls.update_item(item_id, body)
    if not item:
        return web.json_response({"error": "Pieza no encontrada"}, status=404)
    return web.json_response({"ok": True, "item": item})


async def library_delete_handler(request):
    item_id = request.match_info["item_id"]
    remove_files = request.query.get("files") == "1"
    if not ls.delete_item(item_id, remove_files=remove_files):
        return web.json_response({"error": "Pieza no encontrada"}, status=404)
    return web.json_response({"ok": True})


async def library_file_handler(request):
    item_id = request.match_info["item_id"]
    name = request.match_info["name"]
    p = ls.file_path(item_id, name)
    if not p:
        return web.json_response({"error": "Fichero no encontrado"}, status=404)
    # inline por defecto (ver en el visor); ?download=1 fuerza la descarga.
    disp = "attachment" if request.query.get("download") == "1" else "inline"
    return web.FileResponse(p, headers={"Content-Disposition": f'{disp}; filename="{name}"'})


async def library_drive_import_handler(request):
    """Importa un fichero de Drive: {id?, path?, name, field, title?, description?}."""
    from gdrive_rclone import import_file as drive_import, DriveError
    try:
        body = await request.json()
    except Exception:
        body = {}
    field = body.get("field", "documentos")
    def _extract(name: str, data: bytes) -> str:
        low = name.lower()
        if low.endswith(".pdf"):
            try:
                import io
                from pypdf import PdfReader
                return "\n\n".join((pg.extract_text() or "") for pg in PdfReader(io.BytesIO(data)).pages)
            except Exception:
                return data.decode("latin-1", errors="replace")
        return data.decode("utf-8", errors="replace")

    try:
        res = drive_import(
            {"id": body.get("id", ""), "path": body.get("path", ""),
             "name": body.get("name", ""), "mime_type": body.get("mime_type", ""),
             "size": body.get("size")},
            _extract,
        )
    except DriveError as e:
        return web.json_response({"error": str(e)}, status=getattr(e, "status", 400))
    text = res.get("content") or res.get("text") or ""
    name = res.get("name") or body.get("name") or "drive-file.txt"
    item = ls.create_item(
        title=body.get("title") or Path(name).stem,
        field=field, kind=body.get("kind", "documento"),
        description=body.get("description", ""),
        origin="drive",
        links=[{"kind": body["link_kind"], "id": body["link_id"], "name": body.get("link_name", "")}]
              if body.get("link_kind") and body.get("link_id") else [],
        files=([{"name": name, "data": text.encode("utf-8"), "mime": "text/plain"}] if text.strip() else [])
              + [{"name": "original-" + name, "data": res.get("raw_bytes") or b"",
                  "mime": res.get("mime_type") or "application/octet-stream"}],
    )
    return web.json_response({"ok": True, "item": item})


async def library_seed_handler(request):
    """Siembra el catálogo inicial desde los proyectos reales de esta máquina.

    Idempotente: no repite piezas cuyo título ya exista.
    """
    home = Path.home()
    existing = {it.get("title") for it in ls.list_items()["items"]}
    seeds = [
        dict(title="cgAlpha → NAF", field="libros", kind="libro",
             description="Libro del proyecto cgAlpha-transform (wiki_llm/book).",
             links=[{"kind": "project", "id": "cga", "name": "CGAlpha"}],
             origin="wiki-llm",
             files=[{"name": "cgalpha-naf-indice.md", "data": _book_index(home / "cgalpha-transform/wiki_llm/book"),
                     "mime": "text/markdown"}]),
        dict(title="Create harness from scratch (IBBEX)", field="libros", kind="libro",
             description="Serie de IBBEX sobre construir un harness desde cero.",
             links=[{"kind": "project", "id": "ib", "name": "IBBEX"}],
             origin="wiki-llm",
             files=[{"name": "harness-from-scratch.md", "data": _dir_index(home / "artur-projects/books/from-scratch-to-harness").encode(),
                     "mime": "text/markdown"}]),
        dict(title="Don Quijote", field="libros", kind="libro",
             description="Obra de Cervantes (docx en ~/dev2).",
             links=[{"kind": "project", "id": "don", "name": "Don Quijote"}],
             origin="local",
             files=[{"name": "don-quijote.md", "data": _docx_text(home / "dev2/Don Quijote.docx").encode(),
                     "mime": "text/markdown"}]),
        dict(title="Roger / AstroFleet", field="juegos", kind="juego",
             description="Juego de práctica de idiomas con KRK-9. Fase 1 + arte VGA.",
             links=[{"kind": "project", "id": "krk9", "name": "krk9"}],
             origin="local",
             files=[{"name": "astrofleet-readme.md", "data": _readme(home / "proyectos/roger"),
                     "mime": "text/markdown"}]),
        dict(title="Colección de pinturas", field="pinturas", kind="coleccion",
             description="Cuadros propios. Vacía hasta subir las imágenes.",
             origin="manual"),
        dict(title="Canal de radio (YouTube)", field="musica", kind="playlist",
             description="Canciones que te gustan, desde tu canal de radio.",
             origin="manual"),
        dict(title="Documentos personales", field="documentos", kind="coleccion",
             description="ID, contrato de trabajo, contrato de alquiler…",
             origin="manual"),
    ]
    added = []
    for s in seeds:
        if s["title"] in existing:
            continue
        added.append(ls.create_item(**s))
    return web.json_response({"ok": True, "added": len(added), "items": added})


def _book_index(book_dir: Path) -> str:
    lines = ["# cgAlpha → NAF · índice del libro", ""]
    if book_dir.exists():
        for f in sorted(book_dir.glob("*.md")):
            lines.append(f"- {f.name}")
        chapters = book_dir / "chapters"
        if chapters.exists():
            ch = sorted(chapters.glob("*.md"))
            lines += ["", f"## Capítulos ({len(ch)})", ""] + [f"- {c.name}" for c in ch]
    return "\n".join(lines) + "\n"


def _dir_index(d: Path) -> str:
    lines = [f"# {d.name}", ""]
    if d.exists():
        for f in sorted(d.rglob("*")):
            if f.is_file() and "node_modules" not in f.parts:
                lines.append(f"- {f.relative_to(d)}")
    return "\n".join(lines) + "\n"


def _docx_text(p: Path) -> str:
    if not p.exists():
        return f"# Don Quijote\n\n(no se encontró {p})\n"
    # docx = zip con word/document.xml: extrae los párrafos sin dependencias.
    try:
        import zipfile
        import re as _re
        with zipfile.ZipFile(p) as z:
            xml = z.read("word/document.xml").decode("utf-8", errors="replace")
        paras = _re.findall(r"<w:p[ >].*?</w:p>", xml, flags=_re.S)
        out = []
        for par in paras:
            text = "".join(_re.findall(r"<w:t[^>]*>(.*?)</w:t>", par, flags=_re.S))
            text = (text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
                    .replace("&quot;", '"').replace("&apos;", "'"))
            if text.strip():
                out.append(text)
        body = "\n\n".join(out)
        return f"# Don Quijote\n\n(fuente: {p.name}, {len(out)} párrafos)\n\n{body}"
    except Exception as e:
        return f"# Don Quijote\n\nOrigen: {p} ({p.stat().st_size} bytes). No se pudo extraer: {e}\n"


def _readme(p: Path) -> str:
    for name in ("README.md", "docs/DISEÑO.md", "docs/AUDITORIA.md"):
        f = p / name
        if f.is_file():
            return f"# Roger / AstroFleet\n\n(fuente: {f})\n\n" + f.read_text(encoding="utf-8", errors="replace")[:20000]
    return "# Roger / AstroFleet\n\nJuego Phaser 3 + Vite con KRK-9.\n"


def register_library_routes(app, cors=None):
    routes = [
        app.router.add_get("/library", library_page_handler),
        app.router.add_get("/api/library/data", library_data_handler),
        app.router.add_get("/api/library/structure", library_structure_handler),
        app.router.add_post("/api/library/items", library_create_handler),
        app.router.add_patch("/api/library/items/{item_id}", library_patch_handler),
        app.router.add_delete("/api/library/items/{item_id}", library_delete_handler),
        app.router.add_get("/api/library/items/{item_id}/file/{name}", library_file_handler),
        app.router.add_post("/api/library/import/drive", library_drive_import_handler),
        app.router.add_post("/api/library/seed", library_seed_handler),
    ]
    if cors is not None:
        for r in routes:
            cors.add(r)
    return routes
