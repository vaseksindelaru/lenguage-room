"""Persistent store and collaborative LLM chat for the Ideas & Projects page."""
from __future__ import annotations

import copy
import json
import logging
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("ideas_store")

IDEAS_DIR = Path.home() / ".english-bot"
IDEAS_PATH = IDEAS_DIR / "ideas_store.json"
_store_lock = threading.RLock()

DEFAULT_PROJECTS: List[Dict[str, Any]] = [
    {
        "id": "cga",
        "name": "CGAlpha",
        "brand": "cga",
        "repo": "/home/vaclav/CGAlpha_0.0.1-Aipha_0.0.3/ ; /home/vaclav/cgalpha-transform/",
        "description": "bot de trading algoritmico",
    },
    {
        "id": "ib",
        "name": "IBBEX",
        "brand": "ib",
        "repo": "/home/vaclav/artur-projects/ibbex/",
        "description": "indicador de riesgo y de las oportunidades de inversion en la industria de la ia",
    },
    {
        "id": "krk",
        "name": "krk9",
        "brand": "krk",
        "repo": "/home/vaclav/discord-english-room/",
        "description": "app de uso personal (ideas foman su parte), chats, news leters, diccionario con objetivo de practicar ingles y aleman",
    },
    {
        "id": "iex",
        "name": "extractor de ideas",
        "brand": "iex",
        "repo": "vive dentro de krk9",
        "description": "debe ser capaz de extraer ideas de textos",
    },
    {
        "id": "q",
        "name": "Don Quijote",
        "brand": "q",
        "repo": "archivo de google drive",
        "description": "coleccion de reflexiones",
        "drive_file_id": "",
        "drive_file_url": "",
        "drive_file_name": "",
    },
    {
        "id": "px",
        "name": "PEEX",
        "brand": "px",
        "repo": "archivo de google drive",
        "description": "metodos inovadores de uso de la ia",
        "drive_file_id": "",
        "drive_file_url": "",
        "drive_file_name": "",
    },
    {
        "id": "wllm",
        "name": "wiki-LLM",
        "brand": "wllm",
        "repo": "/home/vaclav/.llm-wiki/",
        "description": "api que nutre al llm de los projectos con informacion actualisada. unica fuente de la verdad",
    },
]

_LANG_NAMES = {
    "es": "Spanish (Español)",
    "en": "English",
    "de": "German (Deutsch)",
}

_DOC_UPDATE_RE = re.compile(r"<DOC_UPDATE>([\s\S]*?)</DOC_UPDATE>", re.IGNORECASE)


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _default_store() -> Dict[str, Any]:
    now = _now_iso()
    projects = []
    for p in DEFAULT_PROJECTS:
        entry = dict(p)
        entry.setdefault("drive_file_id", "")
        entry.setdefault("drive_file_url", "")
        entry.setdefault("drive_file_name", "")
        entry.setdefault("sources", [])
        entry.setdefault("chat_history", [])
        entry["created_at"] = now
        projects.append(entry)
    return {
        "version": 1,
        "next_seq": 1,
        "projects": projects,
        "ideas": [],
        "discussions": [],
    }


def _save_unlocked(data: Dict[str, Any]) -> None:
    IDEAS_DIR.mkdir(parents=True, exist_ok=True)
    tmp = IDEAS_PATH.with_suffix(".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        tmp.replace(IDEAS_PATH)
    except OSError:
        if tmp.exists():
            tmp.unlink()
        raise


SUBPROJECT_STATUSES = ("abierta", "en_reunion", "con_plan", "seguimiento", "cerrada")
DEFAULT_SUBPROJECT_STATUS = "abierta"
MAX_HISTORY_ITEMS = 500


def _ensure_subproject_lifecycle(sub: Dict[str, Any]) -> Dict[str, Any]:
    """Completa campos del ciclo de vida en subproyectos existentes (compatible atrás)."""
    sub.setdefault("sources", [])
    sub.setdefault("chat_history", [])
    if sub.get("status") not in SUBPROJECT_STATUSES:
        sub["status"] = DEFAULT_SUBPROJECT_STATUS
    if not isinstance(sub.get("triggers"), list):
        sub["triggers"] = []
    if not isinstance(sub.get("correlations"), list):
        sub["correlations"] = []
    if not isinstance(sub.get("plan"), dict):
        sub["plan"] = {"steps": [], "created_at": None}
    else:
        sub["plan"].setdefault("steps", [])
        sub["plan"].setdefault("created_at", None)
    if "verdict" not in sub:
        sub["verdict"] = None
    if not isinstance(sub.get("meeting"), dict):
        sub["meeting"] = {"started_at": None, "closed_at": None, "transcript": []}
    else:
        sub["meeting"].setdefault("started_at", None)
        sub["meeting"].setdefault("closed_at", None)
        if not isinstance(sub["meeting"].get("transcript"), list):
            sub["meeting"]["transcript"] = []
    if "post_mortem" not in sub:
        sub["post_mortem"] = None
    if not isinstance(sub.get("history"), list):
        sub["history"] = []
    return sub


def append_subproject_history(sub: Dict[str, Any], what: str, by: str = "operator", at: Optional[str] = None) -> Dict[str, Any]:
    """Añade una entrada inmutable (con tope) al historial del caso."""
    _ensure_subproject_lifecycle(sub)
    entry = {"at": at or _now_iso(), "what": str(what).strip()[:600], "by": str(by or "operator").strip()[:80]}
    sub["history"].append(entry)
    if len(sub["history"]) > MAX_HISTORY_ITEMS:
        sub["history"] = sub["history"][-MAX_HISTORY_ITEMS:]
    return entry


def load_store() -> Dict[str, Any]:
    """Load store from disk, seeding the 7 initial projects if missing or empty."""
    with _store_lock:
        if not IDEAS_PATH.exists():
            data = _default_store()
            _save_unlocked(data)
            return data
        try:
            with open(IDEAS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("Invalid store root")
        except (json.JSONDecodeError, OSError, ValueError):
            data = _default_store()
            _save_unlocked(data)
            return data

        data.setdefault("version", 1)
        data.setdefault("next_seq", len(data.get("ideas", [])) + 1)
        if not data.get("projects"):
            data["projects"] = _default_store()["projects"]
        data.setdefault("ideas", [])
        data.setdefault("discussions", [])
        # Asegurar campos drive en proyectos existentes y ciclo de vida en subproyectos
        for proj in data.get("projects", []):
            proj.setdefault("drive_file_id", "")
            proj.setdefault("drive_file_url", "")
            proj.setdefault("drive_file_name", "")
            proj.setdefault("sources", [])
            proj.setdefault("chat_history", [])
            for sub in proj.get("subprojects", []) or []:
                if isinstance(sub, dict):
                    _ensure_subproject_lifecycle(sub)
        return copy.deepcopy(data)


def save_store(data: Dict[str, Any]) -> None:
    with _store_lock:
        _save_unlocked(data)


def _derive_short_title(text: str, max_words: int = 6) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return "Untitled idea"
    words = cleaned.split(" ")
    if len(words) <= max_words and len(cleaned) <= 56:
        return cleaned
    short = " ".join(words[:max_words])
    if len(short) > 56:
        short = short[:53].rstrip() + "..."
    return short


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return slug[:24] or f"proj-{int(datetime.now().timestamp())}"


def list_data() -> Dict[str, Any]:
    data = load_store()
    return {"projects": data["projects"], "ideas": data["ideas"], "discussions": data.get("discussions", [])}


def create_project(name: str, brand: str = "", repo: str = "", description: str = "") -> Dict[str, Any]:
    name = (name or "").strip()
    if not name:
        raise ValueError("Project name is required")
    brand = (brand or "").strip()
    repo = (repo or "").strip()
    description = (description or "").strip()

    with _store_lock:
        if not IDEAS_PATH.exists():
            data = _default_store()
        else:
            with open(IDEAS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
        existing_ids = {p["id"] for p in data.get("projects", [])}
        base_id = _slugify(brand or name)
        pid = base_id
        n = 2
        while pid in existing_ids:
            pid = f"{base_id}-{n}"
            n += 1
        project = {
            "id": pid,
            "name": name,
            "brand": brand or pid,
            "repo": repo,
            "description": description,
            "drive_file_id": "",
            "drive_file_url": "",
            "drive_file_name": "",
            "sources": [],
            "chat_history": [],
            "created_at": _now_iso(),
            "priority": 0,
        }
        data.setdefault("projects", []).append(project)
        _save_unlocked(data)
        return project


def update_project(project_id: str, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    with _store_lock:
        if not IDEAS_PATH.exists():
            data = _default_store()
        else:
            with open(IDEAS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
        proj = next((p for p in data.get("projects", []) if p.get("id") == project_id), None)
        if not proj:
            return None
        if "priority" in fields and fields["priority"] is not None:
            try:
                proj["priority"] = int(fields["priority"])
            except (TypeError, ValueError):
                raise ValueError("La prioridad debe ser un número entero")
        for k in ("name", "brand", "repo", "description", "drive_file_id", "drive_file_url", "drive_file_name"):
            if k in fields and fields[k] is not None:
                val = str(fields[k]).strip()
                if k == "name" and not val:
                    raise ValueError("Project name cannot be empty")
                proj[k] = val
        _save_unlocked(data)
        return proj


def create_subproject(project_id: str, name: str, brand: str = "", repo: str = "", description: str = "") -> Dict[str, Any]:
    """Subcategoría de un proyecto: mismo formulario que un proyecto, anidada.

    Cada subproyecto tiene su propia lista de fuentes (caso de investigación).
    """
    name = (name or "").strip()
    if not name:
        raise ValueError("Subproject name is required")
    with _store_lock:
        data = load_store()
        project = _project_or_raise(data, project_id)
        subs = project.setdefault("subprojects", [])
        existing = {s.get("id") for s in subs}
        base = _slugify(brand or name)
        sid = base
        n = 2
        while sid in existing:
            sid = f"{base}-{n}"
            n += 1
        sub = {
            "id": sid,
            "name": name,
            "brand": (brand or "").strip() or sid,
            "repo": (repo or "").strip(),
            "description": (description or "").strip(),
            "sources": [],
            "chat_history": [],
            "created_at": _now_iso(),
        }
        _ensure_subproject_lifecycle(sub)
        append_subproject_history(sub, f"Caso creado: {name}", by="operator", at=sub["created_at"])
        subs.append(sub)
        _save_unlocked(data)
        return sub


def update_subproject(project_id: str, sub_id: str, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    with _store_lock:
        data = load_store()
        project = _project_or_raise(data, project_id)
        sub = next((s for s in project.get("subprojects", []) if s.get("id") == sub_id), None)
        if not sub:
            return None
        for k in ("name", "brand", "repo", "description"):
            if k in fields and fields[k] is not None:
                val = str(fields[k]).strip()
                if k == "name" and not val:
                    raise ValueError("Subproject name cannot be empty")
                sub[k] = val
        _save_unlocked(data)
        return sub


def delete_subproject(project_id: str, sub_id: str) -> bool:
    with _store_lock:
        data = load_store()
        project = _project_or_raise(data, project_id)
        subs = project.get("subprojects", [])
        before = len(subs)
        project["subprojects"] = [s for s in subs if s.get("id") != sub_id]
        if len(project["subprojects"]) == before:
            return False
        _save_unlocked(data)
        return True


def add_subproject_source(project_id: str, sub_id: str, *, name: str, source_type: str,
                          content: str, url: str = "") -> Dict[str, Any]:
    """Fuente de un caso de investigación (subproyecto), igual que las del proyecto."""
    clean_name = (name or "Documento").strip()[:160]
    clean_content = (content or "").strip()
    if not clean_content:
        raise ValueError("The document did not contain readable text")
    clean_content = clean_content[:120_000]
    if source_type not in {"local", "drive", "constitution", "note"}:
        raise ValueError("Unsupported source type")
    with _store_lock:
        data = load_store()
        project = _project_or_raise(data, project_id)
        sub = next((s for s in project.get("subprojects", []) if s.get("id") == sub_id), None)
        if not sub:
            raise KeyError(f"Subproject {sub_id} not found")
        source = {
            "id": f"src-{uuid.uuid4().hex[:10]}",
            "name": clean_name,
            "type": source_type,
            "url": (url or "").strip(),
            "content": clean_content,
            "created_at": _now_iso(),
        }
        sub.setdefault("sources", []).append(source)
        append_subproject_history(sub, f"Fuente añadida: {clean_name} ({source_type})", by="operator")
        _save_unlocked(data)
        return source


def remove_subproject_source(project_id: str, sub_id: str, source_id: str) -> bool:
    with _store_lock:
        data = load_store()
        project = _project_or_raise(data, project_id)
        sub = next((s for s in project.get("subprojects", []) if s.get("id") == sub_id), None)
        if not sub:
            return False
        removed = next((s for s in sub.get("sources", []) if s.get("id") == source_id), None)
        before = len(sub.get("sources", []))
        sub["sources"] = [s for s in sub.get("sources", []) if s.get("id") != source_id]
        if len(sub["sources"]) == before:
            return False
        if removed:
            append_subproject_history(sub, f"Fuente eliminada: {removed.get('name', source_id)}", by="operator")
        _save_unlocked(data)
        return True


def _project_or_raise(data: Dict[str, Any], project_id: str) -> Dict[str, Any]:
    project = next((p for p in data.get("projects", []) if p.get("id") == project_id), None)
    if not project:
        raise KeyError(f"Project {project_id} not found")
    project.setdefault("sources", [])
    return project


def add_project_source(
    project_id: str,
    *,
    name: str,
    source_type: str,
    content: str,
    url: str = "",
) -> Dict[str, Any]:
    """Attach extracted text to a project so it can be used as LLM context."""
    clean_name = (name or "Documento").strip()[:160]
    clean_content = (content or "").strip()
    if not clean_content:
        raise ValueError("The document did not contain readable text")
    # Keep the persistent store small enough to remain responsive, while retaining
    # a substantial amount of useful context per source.
    clean_content = clean_content[:120_000]
    if source_type not in {"local", "drive", "constitution"}:
        raise ValueError("Unsupported source type")
    with _store_lock:
        data = load_store()
        project = _project_or_raise(data, project_id)
        source = {
            "id": f"src-{uuid.uuid4().hex[:10]}",
            "name": clean_name,
            "type": source_type,
            "url": (url or "").strip(),
            "content": clean_content,
            "created_at": _now_iso(),
        }
        if source_type == "constitution":
            # Archivos constitucionales de IBBEX enlazados (no copiados): se releen del disco.
            source["origin_path"] = (url or "").strip()
            source["editable"] = True
        project["sources"].append(source)
        _save_unlocked(data)
        return source


def remove_project_source(project_id: str, source_id: str) -> bool:
    with _store_lock:
        data = load_store()
        project = _project_or_raise(data, project_id)
        before = len(project["sources"])
        project["sources"] = [s for s in project["sources"] if s.get("id") != source_id]
        if len(project["sources"]) == before:
            return False
        _save_unlocked(data)
        return True


def create_project_discussion(
    project_id: str, question: str, invited_agents: List[str], initiator: str = "LLM Project Editor"
) -> Dict[str, Any]:
    """Queue a moderated project discussion for the Discord bot process."""
    clean_question = (question or "Analizad esta idea y proponed los siguientes pasos.").strip()
    with _store_lock:
        data = load_store()
        project = _project_or_raise(data, project_id)
        valid_agents = {"Alex", "Maya", "Jordan", "Sam", "Casete"}
        invitees = [a for a in dict.fromkeys(invited_agents or []) if a in valid_agents]
        if not invitees:
            invitees = ["Alex", "Maya", "Jordan"]
        discussion = {
            "id": f"disc-{uuid.uuid4().hex[:10]}",
            "project_id": project_id,
            "project_name": project.get("name", project_id),
            "question": clean_question[:2_000],
            "invited_agents": invitees,
            "initiator": initiator,
            "status": "pending",
            "created_at": _now_iso(),
            "transcript": [],
        }
        data.setdefault("discussions", []).append(discussion)
        _save_unlocked(data)
        return discussion


def claim_pending_discussions() -> List[Dict[str, Any]]:
    """Atomically claim pending discussions. Called only by the Discord bot."""
    with _store_lock:
        data = load_store()
        pending = [d for d in data.get("discussions", []) if d.get("status") == "pending"]
        for discussion in pending:
            discussion["status"] = "running"
            discussion["started_at"] = _now_iso()
        if pending:
            _save_unlocked(data)
        return copy.deepcopy(pending)


def finish_project_discussion(discussion_id: str, transcript: List[Dict[str, Any]], error: str = "") -> None:
    with _store_lock:
        data = load_store()
        discussion = next((d for d in data.get("discussions", []) if d.get("id") == discussion_id), None)
        if not discussion:
            return
        discussion["status"] = "failed" if error else "complete"
        discussion["completed_at"] = _now_iso()
        discussion["transcript"] = transcript[-20:]
        if error:
            discussion["error"] = error[:500]
        _save_unlocked(data)


def project_context(project: Dict[str, Any], max_chars: int = 18_000) -> str:
    """Return labelled, bounded document context for an LLM request."""
    chunks: List[str] = []
    remaining = max_chars
    for source in project.get("sources", []):
        text = (source.get("content") or "").strip()
        if not text or remaining <= 0:
            continue
        excerpt = text[:remaining]
        chunks.append(f"Source: {source.get('name', 'Documento')} ({source.get('type', 'local')})\n{excerpt}")
        remaining -= len(excerpt)
    return "\n\n---\n\n".join(chunks) or "No project documents have been added yet."


def delete_project(project_id: str) -> bool:
    with _store_lock:
        if not IDEAS_PATH.exists():
            return False
        with open(IDEAS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        projects = data.get("projects", [])
        idx = next((i for i, p in enumerate(projects) if p.get("id") == project_id), None)
        if idx is None:
            return False
        projects.pop(idx)
        _save_unlocked(data)
        return True


def _clamp_stars(val: Any) -> int:
    try:
        n = int(val)
    except (TypeError, ValueError):
        n = 2
    return max(1, min(3, n))


def create_idea(payload: Dict[str, Any]) -> Dict[str, Any]:
    text = (payload.get("text") or "").strip()
    title = (payload.get("title") or "").strip()
    if not text and not title:
        raise ValueError("Idea text or short title is required")
    if not title:
        title = _derive_short_title(text)
    if not text:
        text = title

    data = load_store()
    valid_project_ids = {p["id"] for p in data["projects"]}
    project_id = (payload.get("project_id") or "").strip()
    # Sin inventar: un id que no existe es un error, no se cae al primer proyecto.
    if project_id and project_id not in valid_project_ids:
        raise ValueError(f"El proyecto '{project_id}' no existe")
    if not project_id:
        project_id = data["projects"][0]["id"] if data["projects"] else ""
    # Sin duplicados: misma idea (mismo texto normalizado) en el mismo proyecto.
    _norm = " ".join((text or title).lower().split())
    for _ex in data["ideas"]:
        if _ex.get("project_id") == project_id and " ".join((_ex.get("text") or _ex.get("title") or "").lower().split()) == _norm:
            return _ex

    seq = int(data.get("next_seq", len(data["ideas"]) + 1))
    idea_id = f"ID-{seq:03d}"
    existing_ids = {i["id"] for i in data["ideas"]}
    while idea_id in existing_ids:
        seq += 1
        idea_id = f"ID-{seq:03d}"

    related_projects = [
        str(p).strip() for p in (payload.get("related_projects") or [])
        if str(p).strip() in valid_project_ids and str(p).strip() != project_id
    ]
    related_ideas = [
        str(i).strip() for i in (payload.get("related_ideas") or [])
        if str(i).strip() in existing_ids
    ]

    max_rank = max((int(i.get("rank", idx)) for idx, i in enumerate(data["ideas"])), default=-1)
    now = _now_iso()
    doc = (payload.get("doc") or "").strip() or text

    idea = {
        "id": idea_id,
        "title": title,
        "text": text,
        "doc": doc,
        "project_id": project_id,
        "stars": _clamp_stars(payload.get("stars", 2)),
        "related_projects": list(dict.fromkeys(related_projects)),
        "related_ideas": list(dict.fromkeys(related_ideas)),
        "corr_origin": {
            str(k).strip(): str(v).strip().lower()
            for k, v in (payload.get("corr_origin") or {}).items()
            if str(k).strip() in set(related_projects) | set(related_ideas)
            and str(v).strip().lower() in ("humano", "ia")
        },
        "rank": max_rank + 1,
        "created_at": now,
        "updated_at": now,
        "chat_history": [],
    }
    data["next_seq"] = seq + 1
    data["ideas"].append(idea)
    save_store(data)
    return idea


def update_idea(idea_id: str, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    data = load_store()
    idea = next((i for i in data["ideas"] if i.get("id") == idea_id), None)
    if not idea:
        return None

    valid_project_ids = {p["id"] for p in data["projects"]}
    valid_idea_ids = {i["id"] for i in data["ideas"]}

    if "title" in fields and fields["title"] is not None:
        t = str(fields["title"]).strip()
        if not t:
            raise ValueError("Short name cannot be empty")
        idea["title"] = t
    if "text" in fields and fields["text"] is not None:
        idea["text"] = str(fields["text"]).strip()
    if "doc" in fields and fields["doc"] is not None:
        idea["doc"] = str(fields["doc"])
    if "project_id" in fields and fields["project_id"] is not None:
        pid = str(fields["project_id"]).strip()
        if pid in valid_project_ids:
            idea["project_id"] = pid
    if "stars" in fields and fields["stars"] is not None:
        idea["stars"] = _clamp_stars(fields["stars"])
    if "related_projects" in fields and isinstance(fields["related_projects"], list):
        idea["related_projects"] = list(dict.fromkeys(
            str(p).strip() for p in fields["related_projects"]
            if str(p).strip() in valid_project_ids and str(p).strip() != idea["project_id"]
        ))
    if "related_ideas" in fields and isinstance(fields["related_ideas"], list):
        idea["related_ideas"] = list(dict.fromkeys(
            str(i).strip() for i in fields["related_ideas"]
            if str(i).strip() in valid_idea_ids and str(i).strip() != idea_id
        ))
    if "corr_origin" in fields and isinstance(fields["corr_origin"], dict):
        # Origen de cada correlación (proyecto o idea): 'humano' o 'ia'.
        # Solo se guardan las que siguen existiendo como correlación.
        vinculadas = set(idea.get("related_projects") or []) | set(idea.get("related_ideas") or [])
        orig = dict(idea.get("corr_origin") or {})
        for tid, src in fields["corr_origin"].items():
            tid, src = str(tid).strip(), str(src).strip().lower()
            if tid not in vinculadas:
                continue
            if src not in ("humano", "ia"):
                raise ValueError(f"Origen no válido para {tid}: usa 'humano' o 'ia'")
            if orig.get(tid) == "humano" and src != "humano":
                # El sello del humano es permanente: no se puede deshacer.
                continue
            orig[tid] = src
        idea["corr_origin"] = {k: v for k, v in orig.items() if k in vinculadas}
    _vinc = set(idea.get("related_projects") or []) | set(idea.get("related_ideas") or [])
    idea["corr_origin"] = {k: v for k, v in (idea.get("corr_origin") or {}).items() if k in _vinc}
    if "rank" in fields and fields["rank"] is not None:
        try:
            idea["rank"] = int(fields["rank"])
        except (TypeError, ValueError):
            pass

    idea["updated_at"] = _now_iso()
    save_store(data)
    return idea


def delete_idea(idea_id: str) -> bool:
    data = load_store()
    idx = next((i for i, item in enumerate(data["ideas"]) if item.get("id") == idea_id), None)
    if idx is None:
        return False
    data["ideas"].pop(idx)
    # Clean dangling correlations
    for item in data["ideas"]:
        if idea_id in item.get("related_ideas", []):
            item["related_ideas"] = [r for r in item["related_ideas"] if r != idea_id]
    save_store(data)
    return True


def reorder_ideas(ordered_ids: List[str]) -> List[Dict[str, Any]]:
    data = load_store()
    pos_map = {iid: idx for idx, iid in enumerate(ordered_ids)}
    next_rank = len(ordered_ids)
    for item in data["ideas"]:
        if item["id"] in pos_map:
            item["rank"] = pos_map[item["id"]]
        else:
            item["rank"] = next_rank
            next_rank += 1
    save_store(data)
    return sorted(data["ideas"], key=lambda x: x.get("rank", 0))


async def chat_with_idea_llm(
    idea_id: str,
    user_message: str,
    lang: str = "es",
    current_doc: Optional[str] = None,
) -> Dict[str, Any]:
    """Collaborate with the LLM on an idea and its descriptive document."""
    from llm_client import call_openrouter

    msg = (user_message or "").strip()
    if not msg:
        raise ValueError("Message is required")

    data = load_store()
    idea = next((i for i in data["ideas"] if i.get("id") == idea_id), None)
    if not idea:
        raise KeyError(f"Idea {idea_id} not found")

    if current_doc is not None:
        idea["doc"] = str(current_doc)

    proj_map = {p["id"]: p for p in data["projects"]}
    idea_map = {i["id"]: i for i in data["ideas"]}

    primary_proj = proj_map.get(idea.get("project_id", ""), {})
    source_context = project_context(primary_proj)
    rel_projs = [
        f"{proj_map[pid]['name']} ({proj_map[pid].get('brand', pid)}): {proj_map[pid].get('description', '')}"
        for pid in idea.get("related_projects", []) if pid in proj_map
    ]
    rel_ideas = [
        f"{iid} — {idea_map[iid].get('title', '')}"
        for iid in idea.get("related_ideas", []) if iid in idea_map
    ]

    lang_code = lang if lang in _LANG_NAMES else "es"
    lang_label = _LANG_NAMES[lang_code]

    system_prompt = (
        f"You are a sharp product & engineering collaborator helping refine an idea document.\n"
        f"IMPORTANT: Respond ALWAYS in {lang_label}.\n"
        f"Idea ID: {idea['id']}\n"
        f"Short Name: {idea['title']}\n"
        f"Rating: {idea.get('stars', 2)}/3 stars\n"
        f"Primary Project: {primary_proj.get('name', '?')} ({primary_proj.get('brand', '')}) — "
        f"Repo: {primary_proj.get('repo', '')} — {primary_proj.get('description', '')}\n"
        f"Correlated Projects: {', '.join(rel_projs) if rel_projs else 'None'}\n"
        f"Correlated Ideas: {', '.join(rel_ideas) if rel_ideas else 'None'}\n\n"
        f"Project document sources (use these as factual context; say when they do not answer the question):\n"
        f"\"\"\"\n{source_context}\n\"\"\"\n\n"
        f"Current Idea Document:\n\"\"\"\n{idea.get('doc', '')}\n\"\"\"\n\n"
        f"Instructions:\n"
        f"- Help the user clarify, structure, challenge, or expand this idea.\n"
        f"- When the user asks to write, improve, structure, or update the idea document (or when you propose a concrete revised draft), "
        f"include the full revised document inside <DOC_UPDATE>...</DOC_UPDATE> tags so the UI can apply it with one click.\n"
        f"- Keep your conversational explanation concise and practical."
    )

    history = idea.setdefault("chat_history", [])
    messages = [{"role": h["role"], "content": h["content"]} for h in history[-10:]]
    messages.append({"role": "user", "content": msg})

    raw_reply = await call_openrouter(
        messages,
        system=system_prompt,
        temperature=0.7,
        max_tokens=900,
    )
    if not raw_reply:
        raw_reply = {
            "es": "No pude contactar con el LLM en este momento. Intenta de nuevo en unos segundos.",
            "en": "I could not reach the LLM right now. Please try again in a moment.",
            "de": "Ich konnte das LLM gerade nicht erreichen. Bitte versuche es gleich noch einmal.",
        }[lang_code]

    suggested_doc = ""
    match = _DOC_UPDATE_RE.search(raw_reply)
    if match:
        suggested_doc = match.group(1).strip()
        display_reply = _DOC_UPDATE_RE.sub("", raw_reply).strip()
        if not display_reply:
            display_reply = {
                "es": "He preparado una propuesta actualizada para el documento de la idea.",
                "en": "I prepared an updated draft for the idea document.",
                "de": "Ich habe einen aktualisierten Entwurf für das Ideendokument erstellt.",
            }[lang_code]
    else:
        display_reply = raw_reply.strip()

    now = _now_iso()
    history.append({"role": "user", "content": msg, "ts": now})
    assistant_entry: Dict[str, Any] = {"role": "assistant", "content": display_reply, "ts": now}
    if suggested_doc:
        assistant_entry["suggested_doc"] = suggested_doc
    history.append(assistant_entry)
    idea["chat_history"] = history[-40:]
    idea["updated_at"] = now
    save_store(data)

    return {
        "ok": True,
        "reply": display_reply,
        "suggested_doc": suggested_doc,
        "idea": idea,
    }


_EXPERT_PROFILES = {
    "Alex": ("Investigación", "busca datos, fuentes y evidencia antes de opinar"),
    "Maya": ("Seguridad", "mira riesgos, permisos y qué puede romperse"),
    "Jordan": ("Infraestructura", "piensa en servidores, despliegue y coste operativo"),
    "Sam": ("Inversión", "pesa coste, beneficio y da el veredicto final"),
    "Casete": ("Asistente KRK-9", "conoce la app y organiza el trabajo"),
}


async def chat_with_project_llm(project_id: str, user_message: str, lang: str = "es",
                                agents: List[str] | None = None) -> Dict[str, Any]:
    """Project-level LLM editor, grounded in its attached document sources.

    Si se pasan `agents`, responde COMO esos expertos (consulta directa en el chat,
    sin convocar la reunión).
    """
    from llm_client import call_openrouter

    message = (user_message or "").strip()
    if not message:
        raise ValueError("Message is required")
    data = load_store()
    project = _project_or_raise(data, project_id)
    language = _LANG_NAMES.get(lang if lang in _LANG_NAMES else "es", _LANG_NAMES["es"])
    ideas = [i for i in data.get("ideas", []) if i.get("project_id") == project_id]
    idea_summary = "\n".join(f"- {i['id']}: {i.get('title', '')}" for i in ideas) or "No ideas yet."
    consultados = [a for a in dict.fromkeys(agents or []) if a in _EXPERT_PROFILES]
    expertos = ""
    if consultados:
        lines = [f"- {a} ({_EXPERT_PROFILES[a][0]}): {_EXPERT_PROFILES[a][1]}" for a in consultados]
        expertos = (
            "\nCONSULTA DIRECTA: el Operador te habla A TI en este chat, en nombre de estos expertos:\n"
            + "\n".join(lines) +
            "\nResponde como esa consulta experta (puedes separar por experto si son varios), "
            "con su ámbito, sin convocar la reunión. Di al empezar quién responde.\n"
        )
    system = (
        "You are the LLM Project Editor and project facilitator. "
        f"Respond always in {language}.\n"
        f"{expertos}"
        f"Project: {project.get('name')} ({project.get('brand', project_id)})\n"
        f"Description: {project.get('description', '')}\n"
        f"Ideas in this project:\n{idea_summary}\n\n"
        "Attached sources are factual context. Clearly distinguish facts from assumptions.\n"
        f"SOURCES:\n\"\"\"\n{project_context(project)}\n\"\"\"\n\n"
        "Help to analyse, structure and improve the project. You can suggest a focused Discord expert discussion "
        "when the user needs competing perspectives. Be concise and practical."
    )
    history = project.setdefault("chat_history", [])
    messages = [{"role": h["role"], "content": h["content"]} for h in history[-10:]]
    messages.append({"role": "user", "content": message})
    reply = await call_openrouter(messages, system=system, temperature=0.6, max_tokens=900)
    if not reply:
        reply = {
            "es": "No pude contactar con el LLM en este momento. Inténtalo de nuevo en unos segundos.",
            "en": "I could not reach the LLM right now. Please try again in a moment.",
            "de": "Ich konnte das LLM gerade nicht erreichen. Bitte versuche es gleich noch einmal.",
        }.get(lang, "No pude contactar con el LLM en este momento.")
    now = _now_iso()
    history.extend([
        {"role": "user", "content": message, "agents": consultados, "ts": now},
        {"role": "assistant", "content": reply.strip(), "agents": consultados, "ts": now},
    ])
    project["chat_history"] = history[-40:]
    _save_unlocked(data)
    return {"ok": True, "reply": reply.strip(), "agents": consultados, "project": project}
