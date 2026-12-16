"""Material store for IEX (Idea Extractor) inside the Ideas page.

IEX works like preparing a patient for surgery: first the user brings the
material (documents, images, audio, video) to the operating theatre and it is
stored; later the extraction method is chosen and applied. This module is only
step one: keeping the material and listing what is ready for extraction.

Files live under ~/.english-bot/iex_materials/<material_id>/:
    <original name>   the uploaded file, untouched
    meta.json         id, name, kind, size, created_at, transcription state
    transcription.txt the editable transcription, once generated

The index is a JSON list in ~/.english-bot/iex_materials/index.json.
"""
from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

IEX_DIR = Path.home() / ".english-bot" / "iex_materials"
IEX_INDEX = IEX_DIR / "index.json"
_lock = threading.RLock()

# Extensiones por tipo: documentos, imágenes, audio y vídeo más usados.
DOC_EXTS = {
    ".txt", ".md", ".csv", ".json", ".html", ".htm", ".xml", ".pdf", ".docx",
    ".doc", ".gdoc", ".rtf", ".epub", ".odt", ".py", ".rst",
}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tiff", ".tif", ".heic"}
AUDIO_EXTS = {".mp3", ".wav", ".ogg", ".oga", ".m4a", ".flac", ".aac", ".opus", ".wma", ".amr"}
VIDEO_EXTS = {".mp4", ".webm", ".mkv", ".mov", ".avi", ".m4v", ".wmv", ".flv", ".mpeg", ".mpg"}

ALL_EXTS = DOC_EXTS | IMAGE_EXTS | AUDIO_EXTS | VIDEO_EXTS
MAX_BYTES = 300 * 1024 * 1024  # 300 MB: un vídeo corto cabe


def kind_of(filename: str) -> str:
    suffix = Path(filename or "").suffix.lower()
    if suffix in IMAGE_EXTS:
        return "image"
    if suffix in AUDIO_EXTS:
        return "audio"
    if suffix in VIDEO_EXTS:
        return "video"
    if suffix in DOC_EXTS:
        return "document"
    return "unknown"


def supported_extensions() -> Dict[str, List[str]]:
    return {
        "document": sorted(DOC_EXTS),
        "image": sorted(IMAGE_EXTS),
        "audio": sorted(AUDIO_EXTS),
        "video": sorted(VIDEO_EXTS),
    }


def _load_index() -> List[Dict[str, Any]]:
    with _lock:
        if not IEX_INDEX.exists():
            return []
        try:
            data = json.loads(IEX_INDEX.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (json.JSONDecodeError, OSError):
            return []


def _save_index(items: List[Dict[str, Any]]) -> None:
    with _lock:
        IEX_DIR.mkdir(parents=True, exist_ok=True)
        tmp = IEX_INDEX.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(IEX_INDEX)


def _material_dir(material_id: str) -> Path:
    return IEX_DIR / material_id


def _meta_path(material_id: str) -> Path:
    return _material_dir(material_id) / "meta.json"


def _update_meta(material_id: str, **fields) -> Optional[Dict[str, Any]]:
    with _lock:
        items = _load_index()
        for item in items:
            if item["id"] == material_id:
                item.update(fields)
                _save_index(items)
                _meta_path(material_id).write_text(
                    json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                return item
        return None


def list_materials() -> List[Dict[str, Any]]:
    # newest first
    return sorted(_load_index(), key=lambda m: m.get("created_at", ""), reverse=True)


def add_material(filename: str, raw: bytes) -> Dict[str, Any]:
    name = Path(filename or "material").name
    suffix = Path(name).suffix.lower()
    if suffix not in ALL_EXTS:
        raise ValueError(
            "Formato no soportado. Prueba con documentos (txt, md, csv, json, pdf, docx, gdoc…), "
            "imágenes (jpg, png, webp…), audio (mp3, wav, m4a…) o vídeo (mp4, webm, mkv…)."
        )
    if not raw:
        raise ValueError("El archivo está vacío")
    if len(raw) > MAX_BYTES:
        raise ValueError("El archivo es demasiado grande (máximo 300 MB)")

    material_id = "mat_" + uuid.uuid4().hex[:12]
    folder = _material_dir(material_id)
    folder.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^\w.\- ()]+", "_", name)[:160] or "material" + suffix
    (folder / safe_name).write_bytes(raw)

    item = {
        "id": material_id,
        "name": name,
        "stored_name": safe_name,
        "kind": kind_of(name),
        "size": len(raw),
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "transcription": "none",   # none | pending | done | error
        "transcription_chars": 0,
    }
    with _lock:
        items = _load_index()
        items.append(item)
        _save_index(items)
    _meta_path(material_id).write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
    return item


def get_material(material_id: str) -> Optional[Dict[str, Any]]:
    return next((m for m in _load_index() if m["id"] == material_id), None)


def material_file(material_id: str) -> Optional[Path]:
    item = get_material(material_id)
    if not item:
        return None
    path = _material_dir(material_id) / item["stored_name"]
    return path if path.exists() else None


def delete_material(material_id: str) -> bool:
    with _lock:
        items = _load_index()
        kept = [m for m in items if m["id"] != material_id]
        if len(kept) == len(items):
            return False
        _save_index(kept)
    folder = _material_dir(material_id)
    if folder.exists():
        import shutil
        shutil.rmtree(folder, ignore_errors=True)
    return True


def transcription_path(material_id: str) -> Path:
    return _material_dir(material_id) / "transcription.txt"


def save_transcription(material_id: str, text: str) -> Dict[str, Any]:
    folder = _material_dir(material_id)
    folder.mkdir(parents=True, exist_ok=True)
    transcription_path(material_id).write_text(text or "", encoding="utf-8")
    item = _update_meta(
        material_id,
        transcription="done",
        transcription_chars=len(text or ""),
        transcribed_at=datetime.now().isoformat(timespec="seconds"),
    )
    if item is None:
        raise ValueError("Material no encontrado")
    return item


def read_transcription(material_id: str) -> str:
    path = transcription_path(material_id)
    return path.read_text(encoding="utf-8") if path.exists() else ""
