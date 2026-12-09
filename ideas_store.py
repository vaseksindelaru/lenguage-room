"""Persistent store and collaborative LLM chat for the Ideas & Projects page."""
from __future__ import annotations

import copy
import json
import logging
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("ideas_store")

IDEAS_DIR = Path.home() / ".english-bot"
IDEAS_PATH = IDEAS_DIR / "ideas_store.json"
_store_lock = threading.Lock()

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
        entry["created_at"] = now
        projects.append(entry)
    return {
        "version": 1,
        "next_seq": 1,
        "projects": projects,
        "ideas": [],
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
        # Asegurar campos drive en proyectos existentes
        for proj in data.get("projects", []):
            proj.setdefault("drive_file_id", "")
            proj.setdefault("drive_file_url", "")
            proj.setdefault("drive_file_name", "")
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
    return {"projects": data["projects"], "ideas": data["ideas"]}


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
            "created_at": _now_iso(),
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
        for k in ("name", "brand", "repo", "description", "drive_file_id", "drive_file_url", "drive_file_name"):
            if k in fields and fields[k] is not None:
                val = str(fields[k]).strip()
                if k == "name" and not val:
                    raise ValueError("Project name cannot be empty")
                proj[k] = val
        _save_unlocked(data)
        return proj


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
    if project_id not in valid_project_ids:
        project_id = data["projects"][0]["id"] if data["projects"] else ""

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
