"""Library de KRK-9: almacén compartido con wiki-llm (misma estructura).

KRK-9 es la antesala de wiki-llm. Para que la transición empiece desde ya, el
almacén de Library replica el layout de wiki_llm (cgalpha-transform/wiki_llm):

    <root>/
      raw/                material original inmutable (por categoría)
      sources/            fuentes procesadas con sus metadatos
      concepts/           páginas de conocimiento (tipos/subtipos)
      ideas/              ideas e inbox
      themes/             temas transversales
      book/               libros y capítulos
      index.jsonl         catálogo: una línea JSON por pieza
      cross-wiki-links.jsonl  enlaces entre piezas de distintos orígenes

Cada categoría de Library es un "campo" del índice (field) y guarda sus ficheros
en raw/<field>/... . Una pieza (item) puede tener varios ficheros y enlazarse a
proyectos, subproyectos o casos de IBBEX.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

# ─── Rutas ──────────────────────────────────────────────────────────────────
DEFAULT_ROOT = Path.home() / "wiki-llm"
ROOT_ENV = "KRK9_LIBRARY_ROOT"

# Estructura compartida KRK-9 <-> wiki-llm (idéntica a wiki_llm/).
SHARED_DIRS = ("raw", "sources", "concepts", "ideas", "themes", "book")

# Campos (= categorías de Library). Cada uno vive en raw/<field>/.
FIELDS: Dict[str, Dict[str, str]] = {
    "libros":      {"label": "Libros",           "icon": "📚", "desc": "Obras completas y sus capítulos"},
    "juegos":      {"label": "Juegos",           "icon": "🎮", "desc": "Proyectos jugables (AstroFleet)"},
    "pinturas":    {"label": "Pinturas",         "icon": "🎨", "desc": "Colección de cuadros"},
    "musica":      {"label": "Música",           "icon": "🎵", "desc": "Canciones, playlists y radio"},
    "documentos":  {"label": "Documentos",       "icon": "📄", "desc": "IDs, contratos, alquileres"},
    "conversaciones": {"label": "Conversaciones", "icon": "💬", "desc": "Historial con KRK-9"},
    "ejecuciones": {"label": "Ejecuciones",      "icon": "🕘", "desc": "Historial de tareas de KRK-9"},
    "proyectos":   {"label": "Proyectos",        "icon": "📁", "desc": "Fuentes y productos por proyecto"},
    "otros":       {"label": "Otros",            "icon": "🗂", "desc": "Todo lo que no encaja aún"},
}

TEXT_EXTS = {".md", ".txt", ".json", ".jsonl", ".csv", ".tsv", ".yaml", ".yml",
             ".py", ".js", ".ts", ".html", ".css", ".xml", ".log", ".ini", ".toml"}
MAX_INLINE_CHARS = 120_000  # lo que se guarda en sources/ como texto procesado

# ─── Utilidades ─────────────────────────────────────────────────────────────

def root() -> Path:
    return Path(os.environ.get(ROOT_ENV) or DEFAULT_ROOT).expanduser()


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_layout(r: Optional[Path] = None) -> Path:
    """Crea la estructura compartida si falta (idempotente)."""
    r = r or root()
    for d in SHARED_DIRS:
        (r / d).mkdir(parents=True, exist_ok=True)
    for field in FIELDS:
        (r / "raw" / field).mkdir(parents=True, exist_ok=True)
    (r / "sources").mkdir(exist_ok=True)
    (r / "index.jsonl").touch(exist_ok=True)
    (r / "cross-wiki-links.jsonl").touch(exist_ok=True)
    return r


def _slugify(text: str, max_len: int = 60) -> str:
    text = (text or "").strip().lower()
    text = re.sub(r"[áàäâ]", "a", text); text = re.sub(r"[éèëê]", "e", text)
    text = re.sub(r"[íìïî]", "i", text); text = re.sub(r"[óòöô]", "o", text)
    text = re.sub(r"[úùüû]", "u", text); text = text.replace("ñ", "n")
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return (text[:max_len].rstrip("-")) or "item"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_index(r: Path) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    p = r / "index.jsonl"
    if not p.exists():
        return items
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            items.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return items


def _write_index(r: Path, items: Iterable[Dict[str, Any]]) -> None:
    p = r / "index.jsonl"
    tmp = p.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for it in items:
            fh.write(json.dumps(it, ensure_ascii=False) + "\n")
    tmp.replace(p)


def _append_jsonl(r: Path, name: str, entry: Dict[str, Any]) -> None:
    with (r / name).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


# ─── Índice: CRUD de piezas ─────────────────────────────────────────────────

def list_items(field: str = "", q: str = "", link_kind: str = "", link_id: str = "") -> Dict[str, Any]:
    r = ensure_layout()
    items = _read_index(r)
    if field:
        items = [it for it in items if it.get("field") == field]
    if link_kind and link_id:
        items = [it for it in items if any(
            (lk.get("kind") == link_kind and str(lk.get("id")) == str(link_id))
            for lk in it.get("links", []))]
    ql = (q or "").strip().lower()
    if ql:
        items = [it for it in items if ql in json.dumps(it, ensure_ascii=False).lower()]
    counts: Dict[str, int] = {}
    for it in _read_index(r):
        counts[it.get("field", "otros")] = counts.get(it.get("field", "otros"), 0) + 1
    return {"ok": True, "root": str(r), "fields": FIELDS, "counts": counts, "items": items}


def get_item(item_id: str) -> Optional[Dict[str, Any]]:
    for it in _read_index(ensure_layout()):
        if it.get("id") == item_id:
            return it
    return None


def _next_id(items: List[Dict[str, Any]]) -> str:
    n = 1 + max([int(str(it.get("id", "lib-0")).split("-")[-1]) for it in items if str(it.get("id", "")).startswith("lib-")
                 and str(it.get("id")).split("-")[-1].isdigit()] or [0])
    return f"lib-{n:04d}"


def create_item(
    *,
    title: str,
    field: str = "otros",
    kind: str = "documento",
    description: str = "",
    links: Optional[List[Dict[str, str]]] = None,
    tags: Optional[List[str]] = None,
    origin: str = "manual",
    files: Optional[List[Dict[str, Any]]] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Crea una pieza del catálogo.

    files: [{name, data(bytes)|path, mime}] → se guarda en raw/<field>/<slug>/
    """
    r = ensure_layout()
    field = field if field in FIELDS else "otros"
    items = _read_index(r)
    item_id = _next_id(items)
    slug = _slugify(title or item_id)
    stored: List[Dict[str, Any]] = []
    dest = r / "raw" / field / slug
    for f in (files or []):
        orig = Path(str(f.get("name") or "file")).name
        ext = Path(orig).suffix.lower()
        name = (_slugify(Path(orig).stem) or "file") + ext
        data = f.get("data")
        if data is None and f.get("path"):
            data = Path(str(f["path"])).read_bytes()
        if data is None:
            continue
        if isinstance(data, str):
            data = data.encode("utf-8")
        dest.mkdir(parents=True, exist_ok=True)
        target = dest / (name if name.endswith(ext) or not ext else name + ext)
        target.write_bytes(data)
        digest = sha256_bytes(data)
        source_rel = ""
        if ext in TEXT_EXTS or (f.get("mime") or "").startswith("text/"):
            try:
                text = data.decode("utf-8", errors="replace")[:MAX_INLINE_CHARS]
            except Exception:
                text = ""
            if text:
                src_path = r / "sources" / f"{item_id}-{target.stem}.md"
                src_path.write_text(
                    f"---\nitem: {item_id}\ntitle: {title}\nfile: {target.name}\n"
                    f"sha256: {digest}\ningested: {now_iso()}\n---\n\n{text}",
                    encoding="utf-8")
                source_rel = str(src_path.relative_to(r))
        stored.append({"name": target.name, "path": str(target.relative_to(r)),
                       "bytes": len(data), "sha256": digest, "source": source_rel})
    if stored:
        _append_jsonl(r, "cross-wiki-links.jsonl",
                      {"at": now_iso(), "item": item_id, "files": [s["path"] for s in stored]})
    entry: Dict[str, Any] = {
        "id": item_id, "title": title, "field": field, "kind": kind,
        "description": description, "tags": tags or [], "links": links or [],
        "files": stored, "origin": origin, "created": now_iso(), "updated": now_iso(),
    }
    if extra:
        entry.update(extra)
    items.append(entry)
    _write_index(r, items)
    return entry


def update_item(item_id: str, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    r = ensure_layout()
    items = _read_index(r)
    allowed = {"title", "field", "kind", "description", "tags", "links", "extra"}
    for it in items:
        if it.get("id") != item_id:
            continue
        for k, v in (fields or {}).items():
            if k in allowed:
                if k == "extra" and isinstance(v, dict):
                    it.update(v)
                elif k == "field":
                    it["field"] = v if v in FIELDS else it.get("field", "otros")
                else:
                    it[k] = v
        it["updated"] = now_iso()
        _write_index(r, items)
        return it
    return None


def delete_item(item_id: str, remove_files: bool = False) -> bool:
    r = ensure_layout()
    items = _read_index(r)
    keep: List[Dict[str, Any]] = []
    found: Optional[Dict[str, Any]] = None
    for it in items:
        if it.get("id") == item_id:
            found = it
        else:
            keep.append(it)
    if not found:
        return False
    if remove_files:
        for f in found.get("files", []):
            p = r / str(f.get("path", ""))
            try:
                if p.is_file():
                    p.unlink()
                if p.parent != r / "raw" and p.parent.parent == r / "raw" and p.parent.is_dir() and not any(p.parent.iterdir()):
                    p.parent.rmdir()
            except OSError:
                pass
            src = r / str(f.get("source") or "")
            if f.get("source") and src.is_file():
                try:
                    src.unlink()
                except OSError:
                    pass
    _write_index(r, keep)
    return True


def file_path(item_id: str, name: str) -> Optional[Path]:
    it = get_item(item_id)
    if not it:
        return None
    for f in it.get("files", []):
        if f.get("name") == name:
            p = root() / str(f.get("path"))
            return p if p.is_file() else None
    return None
