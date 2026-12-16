"""HTTP routes for IEX (Idea Extractor) inside /ideas.

Step 1 of IEX: bring the material to the store. Later steps will apply an
extraction method to the stored material. The transcription of the material is
the first method available, and its output is an editable document, not the
dictionary panel.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from aiohttp import web

import iex_store

logger = logging.getLogger("iex_routes")

FFMPEG = shutil.which("ffmpeg") or str(Path.home() / ".hermes/tools/ffmpeg-9.0.1-linux-x64/bin/ffmpeg")
WHISPER = shutil.which("whisper") or str(Path.home() / ".local/bin/whisper")

# ── Registro de métodos de extracción (los siguientes pasos de IEX) ──────────
EXTRACTION_METHODS = [
    {
        "id": "transcribe",
        "label": "📝 Transcribir",
        "kinds": ["document", "image", "audio", "video"],
        "description": "Extrae el texto del material y lo abre en un documento editable.",
        "ready": True,
    },
]


# ─── Helpers ────────────────────────────────────────────────────────────────

def _public_item(item: dict) -> dict:
    """Item para la UI, con la transcripción disponible si existe."""
    out = dict(item)
    out["has_transcription"] = iex_store.transcription_path(item["id"]).exists()
    return out


def _read_docx(raw: bytes) -> str:
    from zipfile import ZipFile
    from xml.etree import ElementTree
    with ZipFile(io.BytesIO(raw)) as archive:
        xml = archive.read("word/document.xml")
    root = ElementTree.fromstring(xml)
    return "\n".join(t.text or "" for t in root.iter() if t.tag.endswith("}t"))


def _read_pdf(path: Path) -> str:
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def _read_text_document(path: Path, name: str) -> str:
    suffix = Path(name).suffix.lower()
    if suffix == ".docx":
        return _read_docx(path.read_bytes())
    if suffix == ".pdf":
        return _read_pdf(path)
    if suffix == ".gdoc":
        # Un .gdoc real es un JSON de Google Drive con un enlace; se acepta también
        # un enlace o texto plano pegado como .gdoc.
        raw = path.read_text(encoding="utf-8", errors="replace")
        match = re.search(r"https?://\S+", raw)
        if match:
            return _fetch_gdoc(match.group(0))
        return raw
    return path.read_text(encoding="utf-8", errors="replace")


def _fetch_gdoc(url: str) -> str:
    import urllib.request
    match = re.search(r"/d/([a-zA-Z0-9_-]+)", url) or re.search(r"[?&]id=([a-zA-Z0-9_-]+)", url)
    if not match:
        raise ValueError("No se encontró el ID del documento en el enlace")
    export = f"https://docs.google.com/document/d/{match.group(1)}/export?format=txt"
    with urllib.request.urlopen(export, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _vision_ocr(path: Path) -> str:
    """Transcribe una imagen con el modelo de visión (OpenRouter), bloqueante."""
    from PIL import Image
    from llm_client import LLM_CLIENTS

    provider = next((p for p in LLM_CLIENTS if p["name"] == "openrouter"), None)
    if provider is None:
        raise ValueError("No hay proveedor de visión configurado (falta OPENROUTER_API_KEY)")

    img = Image.open(path)
    img = img.convert("RGB")
    img.thumbnail((1400, 1400))  # más rápida de procesar; sobra para transcribir
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    model = os.getenv("IEX_VISION_MODEL") or provider["model"]
    # El modelo razona antes de transcribir y a veces consume todo el presupuesto
    # y devuelve vacío (finish_reason=length): reintentar con más margen.
    last = ""
    for attempt, budget in enumerate((16000, 32000)):
        resp = provider["client"].chat.completions.create(
            model=model,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "text", "text": (
                        "Transcribe literally all the text in this image, keeping lines and structure. "
                        "Do not translate, do not summarize, do not add comments. If a word is unreadable write [?]. "
                        "Reply with the transcription only, without reasoning or explanation."
                    )},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                ],
            }],
            temperature=0.1,
            max_tokens=budget,
            timeout=180,
        )
        last = (resp.choices[0].message.content or "").strip()
        if last:
            return last
        logger.warning("Visión devolvió vacío (intento %s, finish=%s)", attempt + 1, resp.choices[0].finish_reason)
    return last


def _whisper_transcribe(path: Path, kind: str) -> str:
    """Transcribe audio o vídeo con whisper (CLI), bloqueante."""
    if not shutil.which(WHISPER) and not Path(WHISPER).exists():
        raise ValueError("whisper no está disponible en esta máquina")
    workdir = Path(tempfile.mkdtemp(prefix="iex_whisper_"))
    try:
        audio = path
        if kind == "video":
            audio = workdir / "audio.wav"
            subprocess.run(
                [FFMPEG, "-y", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", str(audio)],
                check=True, capture_output=True, timeout=600,
            )
        subprocess.run(
            [WHISPER, str(audio), "--model", "base", "--language", "auto",
             "--output_format", "txt", "--output_dir", str(workdir)],
            check=True, capture_output=True, timeout=1800,
        )
        txt = next(iter(workdir.glob("*.txt")), None)
        return txt.read_text(encoding="utf-8").strip() if txt else ""
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _transcribe_sync(path: Path, kind: str, name: str) -> str:
    if kind == "image":
        return _vision_ocr(path)
    if kind in ("audio", "video"):
        return _whisper_transcribe(path, kind)
    return _read_text_document(path, name)


# ─── Handlers ──────────────────────────────────────────────────────────────

async def iex_materials_list_handler(request):
    return web.json_response({
        "ok": True,
        "materials": [_public_item(m) for m in iex_store.list_materials()],
        "methods": EXTRACTION_METHODS,
        "supported": iex_store.supported_extensions(),
    })


async def iex_material_upload_handler(request):
    try:
        form = await request.post()
    except web.HTTPRequestEntityTooLarge:
        return web.json_response({"error": "El archivo supera el máximo de 300 MB"}, status=413)
    except Exception:
        return web.json_response({"error": "Se esperaba multipart/form-data"}, status=400)
    uploads = [v for v in form.values() if getattr(v, "file", None)]
    if not uploads:
        return web.json_response({"error": "No llego ningun archivo"}, status=400)
    added, errors = [], []
    for upload in uploads:
        try:
            raw = upload.file.read(iex_store.MAX_BYTES + 1)
            added.append(_public_item(iex_store.add_material(upload.filename, raw)))
        except ValueError as exc:
            errors.append(f"{upload.filename}: {exc}")
        except Exception as exc:
            logger.exception("IEX upload error")
            errors.append(f"{upload.filename}: {exc}")
    return web.json_response({"ok": bool(added), "added": added, "errors": errors},
                             status=201 if added else 400)


async def iex_material_delete_handler(request):
    mid = request.match_info["material_id"]
    if iex_store.delete_material(mid):
        return web.json_response({"ok": True, "deleted": mid})
    return web.json_response({"error": "Material no encontrado"}, status=404)


async def iex_material_transcribe_handler(request):
    mid = request.match_info["material_id"]
    item = iex_store.get_material(mid)
    if not item:
        return web.json_response({"error": "Material no encontrado"}, status=404)
    path = iex_store.material_file(mid)
    if not path:
        return web.json_response({"error": "El archivo del material no existe en disco"}, status=404)

    iex_store._update_meta(mid, transcription="pending")
    try:
        text = await asyncio.wait_for(
            asyncio.to_thread(_transcribe_sync, path, item["kind"], item["name"]),
            timeout=1800,
        )
    except Exception as exc:
        logger.exception("IEX transcribe error")
        iex_store._update_meta(mid, transcription="error", transcription_error=str(exc)[:300])
        return web.json_response({"error": f"No se pudo transcribir: {exc}"}, status=502)

    if not (text or "").strip():
        iex_store._update_meta(mid, transcription="error", transcription_error="vacío")
        return web.json_response({"error": "No se encontró texto en el material"}, status=422)

    saved = iex_store.save_transcription(mid, text)
    return web.json_response({"ok": True, "material": _public_item(saved), "text": text})


async def iex_material_file_handler(request):
    mid = request.match_info["material_id"]
    item = iex_store.get_material(mid)
    path = iex_store.material_file(mid)
    if not item or not path:
        return web.json_response({"error": "Material no encontrado"}, status=404)
    return web.FileResponse(path, headers={"Content-Disposition": f'inline; filename="{item["stored_name"]}"'})


async def iex_material_document_get_handler(request):
    mid = request.match_info["material_id"]
    item = iex_store.get_material(mid)
    if not item:
        return web.json_response({"error": "Material no encontrado"}, status=404)
    return web.json_response({"ok": True, "material": _public_item(item),
                              "text": iex_store.read_transcription(mid)})


async def iex_material_document_save_handler(request):
    mid = request.match_info["material_id"]
    if not iex_store.get_material(mid):
        return web.json_response({"error": "Material no encontrado"}, status=404)
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "JSON inválido"}, status=400)
    saved = iex_store.save_transcription(mid, body.get("text") or "")
    return web.json_response({"ok": True, "material": _public_item(saved)})


def register_iex_routes(app, cors=None):
    routes = [
        app.router.add_get("/api/iex/materials", iex_materials_list_handler),
        app.router.add_post("/api/iex/materials", iex_material_upload_handler),
        app.router.add_delete("/api/iex/materials/{material_id}", iex_material_delete_handler),
        app.router.add_post("/api/iex/materials/{material_id}/transcribe", iex_material_transcribe_handler),
        app.router.add_get("/api/iex/materials/{material_id}/file", iex_material_file_handler),
        app.router.add_get("/api/iex/materials/{material_id}/document", iex_material_document_get_handler),
        app.router.add_post("/api/iex/materials/{material_id}/document", iex_material_document_save_handler),
    ]
    if cors is not None:
        for route in routes:
            cors.add(route)
