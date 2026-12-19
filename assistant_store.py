"""Persistencia aislada del asistente KRK-9.

Guarda preferencias, memoria explícita, errores recurrentes e historial del
panel flotante / puente de mando en ~/.english-bot/assistant_state.json
(escritura atómica + permisos 600), sin contaminar state.json ni sesiones de Discord.
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

STORE_DIR = Path.home() / ".english-bot"
STORE_PATH = STORE_DIR / "assistant_state.json"

MAX_MESSAGES = 40
MAX_FACTS = 30
MAX_MISTAKES = 40
MAX_SAVED_WORDS = 60

DEFAULT_PREFS: Dict[str, Any] = {
    "target_lang": "en",
    "native_lang": "es",
    "mode": "eco",          # eco | inmersion | correccion | silencio
    "lore_level": "crew",   # sobrio | crew | space_quest
    "voice_enabled": False,
    "quiet_missions": False,
    "last_mission_at": None,
}

VALID_MODES = {"eco", "inmersion", "correccion", "silencio"}
VALID_LORE = {"sobrio", "crew", "space_quest"}

_LOCK = threading.Lock()


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def load_store() -> Dict[str, Any]:
    if not STORE_PATH.exists():
        return {"version": 1, "users": {}}
    try:
        data = json.loads(STORE_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"version": 1, "users": {}}
        data.setdefault("version", 1)
        data.setdefault("users", {})
        return data
    except Exception:
        return {"version": 1, "users": {}}


def save_store(data: Dict[str, Any]) -> None:
    STORE_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = STORE_PATH.with_name(f".assistant_state.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp")
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(str(tmp_path), 0o600)
        tmp_path.replace(STORE_PATH)
        os.chmod(str(STORE_PATH), 0o600)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def get_user_bucket(data: Dict[str, Any], uid: str) -> Dict[str, Any]:
    users = data.setdefault("users", {})
    bucket = users.setdefault(uid, {})
    prefs = bucket.setdefault("prefs", {})
    for k, v in DEFAULT_PREFS.items():
        prefs.setdefault(k, v)
    learning = bucket.setdefault("learning", {})
    learning.setdefault("recurring_mistakes", [])
    learning.setdefault("saved_words_recent", [])
    learning.setdefault("missions_completed", 0)
    learning.setdefault("turn_count", 0)
    learning.setdefault("by_module", {})
    bucket.setdefault("facts", [])
    bucket.setdefault("messages", [])
    return bucket


def get_prefs(uid: str) -> Dict[str, Any]:
    with _LOCK:
        data = load_store()
        bucket = get_user_bucket(data, uid)
        return dict(bucket["prefs"])


def update_prefs(uid: str, patch: Dict[str, Any]) -> Dict[str, Any]:
    with _LOCK:
        data = load_store()
        bucket = get_user_bucket(data, uid)
        prefs = bucket["prefs"]
        if "mode" in patch and str(patch["mode"]).lower() in VALID_MODES:
            prefs["mode"] = str(patch["mode"]).lower()
        if "lore_level" in patch and str(patch["lore_level"]).lower() in VALID_LORE:
            prefs["lore_level"] = str(patch["lore_level"]).lower()
        if "target_lang" in patch:
            lang = str(patch["target_lang"] or "").strip().lower()
            if 2 <= len(lang) <= 5 and lang.isalpha():
                prefs["target_lang"] = lang
        if "native_lang" in patch:
            lang = str(patch["native_lang"] or "").strip().lower()
            if 2 <= len(lang) <= 5 and lang.isalpha():
                prefs["native_lang"] = lang
        if "voice_enabled" in patch:
            prefs["voice_enabled"] = bool(patch["voice_enabled"])
        if "quiet_missions" in patch:
            prefs["quiet_missions"] = bool(patch["quiet_missions"])
        if "last_mission_at" in patch:
            prefs["last_mission_at"] = patch["last_mission_at"]
        save_store(data)
        return dict(prefs)


def append_message(
    uid: str,
    role: str,
    text: str,
    meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    msg: Dict[str, Any] = {
        "id": f"m_{uuid.uuid4().hex[:8]}",
        "role": role,
        "text": str(text or ""),
        "ts": _now_iso(),
    }
    if meta:
        msg["meta"] = meta
    with _LOCK:
        data = load_store()
        bucket = get_user_bucket(data, uid)
        bucket["messages"].append(msg)
        bucket["messages"] = bucket["messages"][-MAX_MESSAGES:]
        if role == "user":
            bucket["learning"]["turn_count"] = int(bucket["learning"].get("turn_count", 0)) + 1
            mod = (meta or {}).get("module")
            if mod:
                by_mod = bucket["learning"].setdefault("by_module", {})
                by_mod[mod] = int(by_mod.get(mod, 0)) + 1
        save_store(data)
    return msg


def get_history(uid: str, limit: int = 20) -> List[Dict[str, Any]]:
    with _LOCK:
        data = load_store()
        bucket = get_user_bucket(data, uid)
        msgs = bucket.get("messages") or []
        return list(msgs[-max(1, min(limit, MAX_MESSAGES)):])


def clear_history(uid: str) -> None:
    with _LOCK:
        data = load_store()
        bucket = get_user_bucket(data, uid)
        bucket["messages"] = []
        save_store(data)


def get_memory(uid: str) -> Dict[str, Any]:
    with _LOCK:
        data = load_store()
        bucket = get_user_bucket(data, uid)
        return {
            "facts": list(bucket.get("facts") or []),
            "learning": dict(bucket.get("learning") or {}),
            "prefs": dict(bucket.get("prefs") or {}),
        }


def add_fact(uid: str, text: str) -> List[Dict[str, Any]]:
    cleaned = str(text or "").strip()
    if not cleaned:
        return get_memory(uid)["facts"]
    with _LOCK:
        data = load_store()
        bucket = get_user_bucket(data, uid)
        facts = bucket["facts"]
        if not any(f.get("text", "").lower() == cleaned.lower() for f in facts):
            facts.append({"id": f"f_{uuid.uuid4().hex[:8]}", "text": cleaned[:280], "ts": _now_iso()})
            bucket["facts"] = facts[-MAX_FACTS:]
            save_store(data)
        return list(bucket["facts"])


def delete_fact(uid: str, fact_id: str) -> List[Dict[str, Any]]:
    with _LOCK:
        data = load_store()
        bucket = get_user_bucket(data, uid)
        before = len(bucket["facts"])
        bucket["facts"] = [f for f in bucket["facts"] if f.get("id") != fact_id]
        if len(bucket["facts"]) != before:
            save_store(data)
        return list(bucket["facts"])


def record_mistake(uid: str, pattern: str, fix: str) -> None:
    p = str(pattern or "").strip()
    fx = str(fix or "").strip()
    if not p or not fx:
        return
    with _LOCK:
        data = load_store()
        bucket = get_user_bucket(data, uid)
        items = bucket["learning"].setdefault("recurring_mistakes", [])
        existing = next((m for m in items if m.get("pattern", "").lower() == p.lower()), None)
        if existing:
            existing["count"] = int(existing.get("count", 1)) + 1
            existing["fix"] = fx[:120]
            existing["last_seen"] = _now_iso()
        else:
            items.append({
                "pattern": p[:120],
                "fix": fx[:120],
                "count": 1,
                "last_seen": _now_iso(),
            })
        bucket["learning"]["recurring_mistakes"] = items[-MAX_MISTAKES:]
        save_store(data)


def record_saved_word(uid: str, word: str, translation: str = "", lang: str = "en") -> None:
    w = str(word or "").strip()
    if not w:
        return
    with _LOCK:
        data = load_store()
        bucket = get_user_bucket(data, uid)
        recent = bucket["learning"].setdefault("saved_words_recent", [])
        if not any(r.get("word", "").lower() == w.lower() for r in recent):
            recent.append({
                "word": w[:80],
                "translation": str(translation or "")[:120],
                "lang": lang or "en",
                "ts": _now_iso(),
            })
            bucket["learning"]["saved_words_recent"] = recent[-MAX_SAVED_WORDS:]
            save_store(data)
