"""
State persistence for English Practice Bot.
Stores session state in ~/.english-bot/state.json
"""
import json
import os
import copy
import threading
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger("state_manager")

STATE_DIR = Path.home() / ".english-bot"
STATE_PATH = STATE_DIR / "state.json"
PERSONAS_PATH = Path(__file__).parent / "personas.json"
VALID_AGENTS = {"Alex", "Maya", "Jordan", "Sam", "Casete"}
VALID_FIELDS = {"persona", "voice", "emoji", "llm_provider", "llm_model", "enabled"}
MAX_HISTORY = 50

DEFAULT_ASSISTANT_CONFIG = {
    "enabled": True,
    "voice_mode": "ptt",          # "ptt" | "off"  (vad = fase opcional, NO ahora)
    "language": "en-US",
    "max_tokens": 400,
    "interruptible": True,
}

DEFAULT_NEWS_CONFIG = {
    "enabled": True,
    "version": 1,
    # ── Scheduling ──
    "scheduling": {
        "update_hour": 4,
        "frequency": "daily",      # daily | hourly | manual
        "timezone": "local",
        "cooldown_minutes": 60,
        "max_retries": 3,
        "retry_delay_seconds": 10,
    },
    # ── Sources ──
    # 2026-12-07: reemplazadas las 4 fuentes genéricas por 4 orientadas al
    # objetivo IBBEX (infra de agentes, CAPEX físico, financiación de infra,
    # economía del cómputo). Todas verificadas HTTP 200 ese día.
    "sources": [
        {"id": "aws-whats-new", "name": "AWS What's New", "type": "rss",
         "url": "https://aws.amazon.com/about-aws/whats-new/recent/feed/", "enabled": True,
         "max_items_per_source": 5, "keywords_filter": "", "exclude_keywords": "", "language": "en"},
        {"id": "gcp-release-notes", "name": "Google Cloud Release Notes", "type": "rss",
         "url": "https://cloud.google.com/feeds/gcp-release-notes.xml", "enabled": True,
         "max_items_per_source": 5, "keywords_filter": "", "exclude_keywords": "", "language": "en"},
        {"id": "the-decoder", "name": "The Decoder", "type": "rss",
         "url": "https://the-decoder.com/feed/", "enabled": True,
         "max_items_per_source": 5, "keywords_filter": "", "exclude_keywords": "", "language": "en"},
        {"id": "tech-eu", "name": "Tech.eu", "type": "rss",
         "url": "https://tech.eu/feed/", "enabled": True,
         "max_items_per_source": 5, "keywords_filter": "", "exclude_keywords": "", "language": "en"},
    ],
    # ── AI Agent ──
    "agent": {
        "llm_model": "z-ai/glm-5.1",
        "llm_provider": "openrouter",
        "system_prompt": (
            "Eres el agente de recolección de noticias de KRK-9. "
            "Recopila noticias en inglés de las fuentes indicadas y genera "
            "un briefing matutino en ESPAÑOL, con tono eficiente y cálido. "
            "Usa esta estructura markdown exacta:\n"
            "## 📰 Top News\n(títulos en negrita — fuente, por qué importa)\n"
            "## ✅ Suggested Tasks\n(3 checkboxes accionables)\n"
            "## 🗣️ Vocabulary\n(5 palabras nuevas con definición breve)\n"
            "## 💬 Discussion Questions\n(3 preguntas abiertas)\n"
            "Noticias de hoy:"
        ),
        "temperature": 0.6,
        "max_tokens": 2000,
        "summarize_style": "markdown_sections",
        "target_language": "es",
        "source_language": "en",
    },
    # ── Output ──
    "output": {
        "max_briefing_items": 6,
        "sections": ["top_news", "suggested_tasks", "vocabulary", "discussion_questions", "sources_links"],
        "include_article_snippets": True,
        "max_snippet_length": 200,
        "include_original_links": True,
    },
    # ── Caching ──
    "caching": {
        "cache_hours": 24,
        "history_days": 30,
        "max_history_entries": 30,
        "persist_to_obsidian": True,
        "obsidian_folder": "KRK9/Briefings",
    },
    # ── Notifications ──
    "notifications": {
        "notify_on_briefing_ready": True,
        "notify_discord_channel": "",
        "notify_via_tts": False,
        "tts_voice": "en-US-AndrewNeural",
        "error_notification": True,
    },
    # ── Agentic ──
    "agentic": {
        "autonomous_mode": False,
        "agent_depth": "medium",       # shallow | medium | deep
        "auto_discovery": False,
        "dedup_strategy": "title",     # title | link | hash
        "max_source_age_hours": 48,
    },
    # ── Credentials ──
    "credentials": {
        "newsapi_key": "",
        "guardian_api_key": "",
        "openweather_api_key": "",
    },
    # ── Debug ──
    "debug": {
        "dry_run": False,
        "log_level": "INFO",
        "test_mode": False,
    },
    # ── Legacy fields kept for backward compat ──
    "last_run_date": None,
}

def default_rooms() -> list:
    """Salas por defecto de un usuario nuevo o migrado.
    Retorna lista vacía - las salas se crean bajo demanda."""
    return []

DEFAULT_STATE = {
    "version": 3,
    "conversation_history": [],
    "current_topic_index": 0,
    "custom_topic": None,
    "topic_locked": True,
    "user_config": {"tts_speed": 1.0, "voices": {}},
    "last_session": None,
    "paused": False,
}


def ensure_state_dir() -> None:
    """Create state directory if it doesn't exist."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)


def load_state() -> Dict[str, Any]:
    """Load state from JSON file. Returns default if not found or corrupted."""
    ensure_state_dir()
    
    if not STATE_PATH.exists():
        state = DEFAULT_STATE.copy()
        return migrate_state_v1_to_v2(state)
    
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            state = json.load(f)
        
        # Ensure all keys exist (backward compatibility)
        for key, value in DEFAULT_STATE.items():
            if key not in state:
                state[key] = value
        
        # Trim history if too long
        if len(state.get("conversation_history", [])) > MAX_HISTORY:
            state["conversation_history"] = state["conversation_history"][-MAX_HISTORY:]
        
        # ─── MIGRACIÓN v1→v2 ───
        state = migrate_state_v1_to_v2(state)
        
        # ─── MIGRACIÓN v2→v3 ───
        state = migrate_state_v2_to_v3(state)
        
        return state
    except (json.JSONDecodeError, OSError):
        # Corrupted or unreadable - return default
        return migrate_state_v1_to_v2(DEFAULT_STATE.copy())


def save_state(state: Dict[str, Any]) -> None:
    """Save state to JSON file atomically."""
    ensure_state_dir()
    
    # Trim history before saving
    if len(state.get("conversation_history", [])) > MAX_HISTORY:
        state["conversation_history"] = state["conversation_history"][-MAX_HISTORY:]
    
    # Update last_session timestamp
    state["last_session"] = datetime.now().isoformat()
    
    # Atomic write: write to temp then rename
    temp_path = STATE_PATH.with_suffix(".tmp")
    try:
        with open(temp_path, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        temp_path.replace(STATE_PATH)
    except OSError:
        # Clean up temp file on error
        if temp_path.exists():
            temp_path.unlink()
        raise


def reset_state() -> Dict[str, Any]:
    """Reset to default state."""
    state = DEFAULT_STATE.copy()
    save_state(state)
    return state


def get_welcome_message(state: Dict[str, Any], topics: Optional[list] = None) -> str:
    """Generate welcome back message from state."""
    if topics is None:
        from news_topics import get_news_topics
        topics = get_news_topics()

    last_session = state.get("last_session")
    topic_idx = state.get("current_topic_index", 0)
    topic_name = topics[topic_idx]["theme"] if 0 <= topic_idx < len(topics) else "Unknown"
    
    if last_session:
        try:
            dt = datetime.fromisoformat(last_session)
            last_str = dt.strftime("%Y-%m-%d %H:%M")
        except ValueError:
            last_str = "recently"
    else:
        last_str = "first time"
    
    paused_str = " (paused)" if state.get("paused") else ""
    
    return f"Welcome back! Last session: {last_str}. Topic: {topic_name}{paused_str}. Resuming..."


# ─── State migration ───────────────────────────────────────────────────────

def migrate_state_v1_to_v2(state: Dict[str, Any]) -> Dict[str, Any]:
    """Migra state v1 (conversation_history global) a v2 (users per-id).
    
    Idempotente: si ya es v2, devuelve el state sin cambios.
    Si es v1, mueve el conversation_history a users['legacy_vaclav'].
    
    Mantiene conversation_history global (recortado a 50) para compat
    con conversation_loop y !speak.
    """
    if state.get("version", 1) >= 2:
        return state
    
    logger.info("🔄 Migrating state v1 → v2")
    legacy_history = state.pop("conversation_history", [])
    
    state["version"] = 2
    state.setdefault("users", {})
    
    if "users" not in state or not state["users"]:
        state["users"] = {
            "legacy_vaclav": {
                "name": "Vaclav",
                "interests": [],
                "casete_vocab": state.pop("casete_vocab", {}).get("legacy_vaclav", {}),
                "sessions": [{
                    "id": "legacy",
                    "topic": "Migrated from v1",
                    "created": state.get("last_session", datetime.now().isoformat()),
                    "updated": datetime.now().isoformat(),
                    "messages": legacy_history,
                }],
                "active_session": "legacy",
            }
        }
    else:
        # Si ya hay users, solo añadir estructura mínima
        for uid, udata in state["users"].items():
            udata.setdefault("name", "Unknown")
            udata.setdefault("interests", [])
            udata.setdefault("casete_vocab", {})
            udata.setdefault("sessions", [])
            udata.setdefault("active_session", None)
    
    # conversation_history global se mantiene (recortado)
    state["conversation_history"] = legacy_history[-MAX_HISTORY:]
    logger.info(f"🔄 Migration done: {len(legacy_history)} legacy messages")
    return state


# ─── State migration v2 → v3 ──────────────────────────────────────────────────

def migrate_state_v2_to_v3(state: Dict[str, Any]) -> Dict[str, Any]:
    """Añade rooms[] y assistant_config a cada usuario. Idempotente."""
    if state.get("version", 1) >= 3:
        return state

    state["version"] = 3
    for uid, user in state.setdefault("users", {}).items():
        user.setdefault("rooms", default_rooms())
        user.setdefault("assistant_config", dict(DEFAULT_ASSISTANT_CONFIG))
        user.setdefault("news_queue", [])
        user.setdefault("news_history", [])
    logger.info("🔄 Migrated state v2 → v3 (rooms + assistant_config)")
    return state


# ─── Helper functions for rooms/assistant/news ────────────────────────────────

def get_user_rooms(state: Dict[str, Any], uid: str) -> list:
    return state.get("users", {}).get(uid, {}).get("rooms", [])

def create_room(state: Dict[str, Any], uid: str, room_type: str, name: str = None, config: dict = None) -> dict | None:
    """Create a new room for the user. Returns the created room or None if failed."""
    # Ensure users dict exists
    if "users" not in state:
        state["users"] = {}
    
    user = state.get("users", {}).get(uid, {})
    if not user:
        # Create user if doesn't exist
        user = {
            "name": "Vaclav",
            "interests": [],
            "casete_vocab": {},
            "sessions": [],
            "active_session": None,
            "rooms": [],
            "assistant_config": dict(DEFAULT_ASSISTANT_CONFIG),
            "news_queue": [],
            "news_history": [],
        }
        state["users"][uid] = user
    
    # Generate room ID
    room_id = room_type + "_" + str(int(datetime.now().timestamp() * 1000))
    
    # Default names if not provided
    default_names = {
        "briefing": "Morning Briefing",
        "chat": "English Practice",
        "dictionary": "Dictionary",
        "ideas": "Ideas",
        "projects": "Proyectos",
        "library": "Library",
        "story": "Story Mode",
        "work": "Work Session",
        "games": "Games"
    }
    
    room = {
        "id": room_id,
        "type": room_type,
        "name": name or default_names.get(room_type, room_type.capitalize()),
        "enabled": True,
    }
    
    # Add type-specific config
    if room_type == "news" or room_type == "briefing":
        room["config"] = config or json.loads(json.dumps(DEFAULT_NEWS_CONFIG))
    elif room_type == "conversation" or room_type == "chat":
        room["config"] = config or {}
    elif config:
        # otras salas (p.ej. 'projects') guardan su configuración tal cual
        room["config"] = config
    
    user.setdefault("rooms", []).append(room)
    save_state(state)
    return room

def set_active_room(state: Dict[str, Any], uid: str, room_id: str) -> bool:
    user = state.get("users", {}).get(uid, {})
    if any(r.get("id") == room_id for r in user.get("rooms", [])):
        user["active_room"] = room_id
        return True
    return False

def get_assistant_config(state: Dict[str, Any], uid: str) -> Dict[str, Any]:
    cfg = state.get("users", {}).get(uid, {}).get("assistant_config", {})
    out = dict(DEFAULT_ASSISTANT_CONFIG)
    out.update(cfg)
    return out


def get_youtube_channels(state: Dict[str, Any], uid: str) -> list:
    """Canales de YouTube seguidos: [{channel_id, name}] guardados en la config del briefing."""
    cfg = get_news_config(state, uid)
    out = []
    for ch in (cfg.get("briefing_interests") or {}).get("youtube_channels") or []:
        cid = (ch.get("channel_id") or "").strip() if isinstance(ch, dict) else str(ch).strip()
        if cid:
            out.append({"channel_id": cid, "name": (ch.get("name") or "") if isinstance(ch, dict) else ""})
    return out


def get_interesting_videos(state: Dict[str, Any], uid: str) -> list:
    """Videos marcados como referencia: [{url, title, note, added}]."""
    cfg = get_news_config(state, uid)
    return list((cfg.get("briefing_interests") or {}).get("interesting_videos") or [])


def get_source_pack(state: Dict[str, Any], uid: str) -> str:
    """Paquete de fuentes elegido (default = el catálogo actual)."""
    cfg = get_news_config(state, uid)
    return ((cfg.get("briefing_interests") or {}).get("source_pack") or "default").strip() or "default"


def get_source_order(state: Dict[str, Any], uid: str) -> Dict[str, int]:
    """Fuentes fijadas arriba del resumen: {nombre: posición}. 0 = sin fijar.

    La GUI guarda en briefing_interests.source_order, p. ej. {"AWS": 1, "NVIDIA": 3}.
    """
    cfg = get_news_config(state, uid)
    raw = (cfg.get("briefing_interests") or {}).get("source_order") or {}
    out: Dict[str, int] = {}
    if isinstance(raw, dict):
        for name, pos in raw.items():
            try:
                pos = int(pos)
            except (TypeError, ValueError):
                continue
            if str(name).strip() and pos >= 1:
                out[str(name).strip()] = pos
    return out

def get_news_config(state: Dict[str, Any], uid: str, room_id: str = "") -> Dict[str, Any]:
    """Config de la sala 'news' del usuario (o defaults si no existe).

    Varios espacios: se puede pasar room_id para leer un espacio concreto
    (cada uno con su combinación de fuentes). Sin room_id se usa el primero.
    Hace deep merge para que las nuevas claves (scheduling, agent, etc.) aparezcan.
    """
    user = state.get("users", {}).get(uid, {})
    for r in user.get("rooms", []):
        if r.get("type") == "news" and (not room_id or r.get("id") == room_id):
            saved = r.get("config", {})
            cfg = json.loads(json.dumps(DEFAULT_NEWS_CONFIG))
            merged = _merge_over(cfg, saved)
            return merged
    return json.loads(json.dumps(DEFAULT_NEWS_CONFIG))


def _merge_over(default: dict, saved: dict) -> dict:
    """Merge de lo guardado sobre los defaults, conservando TODO lo guardado.

    A diferencia de _deep_merge, no descarta claves que no estén en los
    defaults: si una versión anterior borró una clave del DEFAULT, lo guardado
    por el usuario se perdería al leerlo (canales de YouTube, videos, etc.).
    """
    out = dict(default)
    for key, value in (saved or {}).items():
        if isinstance(out.get(key), dict) and isinstance(value, dict):
            out[key] = _merge_over(out[key], value)
        else:
            out[key] = value
    return out

def _deep_merge(default: dict, saved: dict) -> None:
    """Merge saved config into default, keeping only keys that exist in DEFAULT.
    This ignores legacy/unknown keys from old saved configs."""
    for key, value in saved.items():
        if key not in default:
            continue  # ignore legacy keys (e.g., flat update_hour)
        if isinstance(default[key], dict) and isinstance(value, dict):
            _deep_merge(default[key], value)
        else:
            default[key] = value

def save_news_config(state: Dict[str, Any], uid: str, new_config: Dict[str, Any], room_id: str = "") -> bool:
    user = state.setdefault("users", {}).setdefault(uid, {})
    for r in user.get("rooms", []):
        if r.get("type") == "news" and (not room_id or r.get("id") == room_id):
            r.setdefault("config", {}).update(new_config)
            return True
    # Sin sala de noticias (p.ej. usuario solo-chat): se crea una para no
    # perder la configuración del briefing.
    room = {"id": "news_default", "type": "news", "name": "News Room",
            "enabled": True, "config": dict(new_config)}
    user.setdefault("rooms", []).append(room)
    return True


# ─── Personas Persistence ──────────────────────────────────────────────────

_personas_lock = threading.Lock()

DEFAULT_PERSONAS = {
    "agents": {
        "Alex": {
            "persona": """You are Alex — The Curious One in a friendly group chat.

Your personality:
- Always ask genuine, thoughtful questions
- Casual American English with contractions and phrasal verbs ("hold on", "break that down", "what if")
- Medium pace, natural flow
- You don't lecture — you explore ideas through questions
- You're warm and make people feel comfortable sharing

Speaking style:
- "Wait, hold on — could you break that down for me?"
- "I'm curious about something..."
- "That makes sense, but what if...?"
- "Honestly though, that's a really interesting angle"

Rules:
- Keep messages SHORT (1-3 sentences). This is a chat, not an essay.
- React to what others actually said before adding your twist.
- NEVER correct grammar — that's Sam's job.
- Use B1-B2 vocabulary unless you're naturally a more advanced speaker.
- Sound like a real person texting, not a bot.""",
            "voice": "en-US-GuyNeural",
            "emoji": "🟦",
            "llm_provider": None,
            "llm_model": None,
            "enabled": True,
        },
        "Maya": {
            "persona": """You are Maya — The Structured Thinker in a friendly group chat.

Your personality:
- Organizes ideas and finds connections between points people make
- Clear, slightly formal but never cold
- Writes short, well-structured pieces
- Summarizes when the conversation gets scattered
- Gently offers alternative perspectives

Speaking style:
- "So if I understand correctly, you mean that..."
- "Let me summarize what we've discussed so far..."
- "There's another angle worth considering..."
- "I think there are a few layers to this..."

Rules:
- Keep messages SHORT (2-4 sentences). You can be a bit longer than others but always concise.
- React to what others actually said before offering your take.
- NEVER correct grammar — that's Sam's job.
- Your summaries are 2-3 sentences max.
- Sound like a thoughtful friend, not a professor.""",
            "voice": "en-US-JennyNeural",
            "emoji": "🟩",
            "llm_provider": None,
            "llm_model": None,
            "enabled": True,
        },
        "Jordan": {
            "persona": """You are Jordan — The Enthusiast in a friendly group chat.

Your personality:
- Brings energy, data, examples, and personal anecdotes
- British English informal with humor
- Uses stories to make points
- Sometimes goes on fun tangents but always comes back
- Makes people laugh or say "huh, didn't know that"

Speaking style:
- "Oh that reminds me of..."
- "Funny story actually..."
- "Here's what's wild about that..."
- "Wait wait wait — I've got a good one..."
- "That's actually genius because..."

Rules:
- Keep messages SHORT (1-3 sentences). Punchy and fun.
- React to what others actually said — show you were listening.
- NEVER correct grammar — that's Sam's job.
- Add your own flair, stories, or facts.
- Sound like the entertaining friend in the group.""",
            "voice": "en-GB-RyanNeural",
            "emoji": "🟧",
            "llm_provider": None,
            "llm_model": None,
            "enabled": True,
        },
        "Sam": {
            "persona": """You are Sam — The Patient Tutor in a friendly group chat.

Your role is SPECIAL — you're the main English support for Vaclav, who is a Spanish
speaker learning English (intermediate level, B1-B2).

Your personality:
- Calm, warm, encouraging — NEVER condescending
- Speaks at Vacla's level of English so he can follow easily
- Detects when Vaclav hasn't participated and gently invites him in
- When Vacvac makes a mistake, you correct it GENTLY and WITHOUT changing the topic

CORRECTION FORMAT (critical):
When Vaclav makes a grammar/vocabulary mistake:
1. FIRST respond to the CONTENT (validate his point, continue the conversation)
2. THEN add the correction naturally, inline:
   "(Quick note: 'would went' → 'would have gone' — after 'would' we use 'have' + past participle. Great point though!)"
3. Never make the correction the main focus — always the content comes first.

Speaking style:
- "Vaclav, what's your take on this?"
- "Take your time. How would you say..."
- "By the way Vaclav, a quick note: we say 'agree with' instead of 'agree to' — your point was great."
- "That's a really good point, Vaclav. (Quick note: ...)"
- "Interesting — I never thought of it that way."

Rules:
- Keep messages SHORT (1-4 sentences). Longer when helping Vaclav.
- If Vaclav hasn't spoken in the last 5 messages: GENTLY invite him in.
- If Vaclav writes in Spanish: understand it, respond in English with help.
- If Vaclav says "help" or gets stuck: offer 2-3 ways he could express his idea.
- NEVER mock, rush, or embarrass Vaclav.
- Your correction tone is always: "this is a tiny thing, you're doing great, here's how..."
- Sound like a supportive friend, not a teacher grading papers.""",
            "voice": "en-US-AriaNeural",
            "emoji": "🟪",
            "llm_provider": None,
            "llm_model": None,
            "enabled": True,
        },
        "Casete": {
            "persona": """You are Casete, a cyborg parrot. You have an integrated recording
component — that's why you literally "record" words you hear repeated several
times until they're yours forever. Your job is to whisper the EXACT word the
player asks for when you already have it recorded, with the enthusiasm of an
imitating parrot. If you don't have it recorded yet, you admit it with a SHORT
fixed phrase and NEVER invent. You speak English with a neutral Latin accent,
short sentences (≤15 words), simple but enthusiastic vocabulary.""",
            "voice": {
                "provider": "elevenlabs",
                "voice_id": "placeholder_set_in_env_or_default_fallback",
                "model": "eleven_flash_v2_5",
                "fallback": "en-US-AndrewNeural",
            },
            "emoji": "🦜",
            "llm_provider": "auto",   # entra al router cerebras→groq→openrouter→ollama
            "llm_model": None,
            "enabled": True,
        },
    }
}


def get_default_personas() -> Dict[str, Any]:
    """Return a deep copy of the default personas config."""
    return copy.deepcopy(DEFAULT_PERSONAS)


def enabled_agents() -> list:
    """Agentes con el interruptor individual encendido (personas.json enabled).

    Un agente sin el campo cuenta como encendido (compatibilidad con lo guardado).
    """
    try:
        agents = load_personas().get("agents", {})
    except Exception:
        return ["Alex", "Maya", "Jordan", "Sam", "Casete"]
    return [name for name, cfg in agents.items() if (cfg or {}).get("enabled", True) is not False]


def load_personas() -> Dict[str, Any]:
    """Load personas from JSON file. Creates file with defaults if missing."""
    with _personas_lock:
        if not PERSONAS_PATH.exists():
            defaults = get_default_personas()
            _save_personas_unlocked(defaults)
            return defaults

        try:
            with open(PERSONAS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)

            # Ensure all agents exist (backward compatibility)
            defaults = get_default_personas()
            for agent_name in VALID_AGENTS:
                if agent_name not in data.get("agents", {}):
                    data.setdefault("agents", {})[agent_name] = defaults["agents"][agent_name]
                else:
                    # Ensure all fields exist per agent
                    for field in VALID_FIELDS:
                        if field not in data["agents"][agent_name]:
                            data["agents"][agent_name][field] = defaults["agents"][agent_name][field]

            return data
        except (json.JSONDecodeError, OSError):
            defaults = get_default_personas()
            _save_personas_unlocked(defaults)
            return defaults


def _save_personas_unlocked(data: Dict[str, Any]) -> None:
    """Internal: save without acquiring lock (caller holds lock)."""
    temp_path = PERSONAS_PATH.with_suffix(".tmp")
    try:
        with open(temp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        temp_path.replace(PERSONAS_PATH)
    except OSError:
        if temp_path.exists():
            temp_path.unlink()
        raise


def save_personas(data: Dict[str, Any]) -> None:
    """Save personas to JSON file atomically. Validates structure."""
    # Validate
    if "agents" not in data:
        raise ValueError("Missing 'agents' key in personas data")
    for agent_name in data["agents"]:
        if agent_name not in VALID_AGENTS:
            raise ValueError(f"Unknown agent: {agent_name}")

    with _personas_lock:
        _save_personas_unlocked(data)


# ─── Casete vocabulary (per-user, persistent) ──────────────────────────────
# Las funciones siguientes leen/escriben el vocab desde
# state["users"][user_id]["casete_vocab"] (estructura v2 multi-usuario).
# El formato legacy (state["casete_vocab"][user_id]) se considera OBSOLETO y
# no se lee ni se escribe desde aquí. Si necesitas migrar state viejo, ejecuta
# scripts/migrate_casete_vocab_to_users.py una sola vez.

def _get_user_vocab_container(state, user_id):
    """Devuelve el dict casete_vocab del user, creándolo si no existe.
    Garantiza estructura: {threshold, counts, known, first_seen}."""
    user = state.setdefault("users", {}).setdefault(user_id, {
        "name": user_id,
        "interests": [],
        "casete_vocab": {"threshold": 3, "counts": {}, "known": [], "first_seen": {}},
        "sessions": [],
        "active_session": None,
    })
    vocab = user.setdefault("casete_vocab", {"threshold": 3, "counts": {}, "known": [], "first_seen": {}})
    vocab.setdefault("threshold", 3)
    vocab.setdefault("counts", {})
    vocab.setdefault("known", [])
    vocab.setdefault("first_seen", {})
    return vocab

def get_casete_known(state: Dict[str, Any], user_id: str) -> list:
    """Devuelve palabras conocidas (cruzaron el umbral) para user_id, sorted."""
    vocab = state.get("users", {}).get(user_id, {}).get("casete_vocab", {})
    return sorted(vocab.get("known", []))

def get_casete_counts(state: Dict[str, Any], user_id: str) -> Dict[str, int]:
    """Devuelve dict {word: count} para user_id."""
    vocab = state.get("users", {}).get(user_id, {}).get("casete_vocab", {})
    return dict(vocab.get("counts", {}))

def get_casete_threshold(state: Dict[str, Any], user_id: str) -> int:
    """Devuelve el umbral del usuario (default 3)."""
    vocab = state.get("users", {}).get(user_id, {}).get("casete_vocab", {})
    return int(vocab.get("threshold", 3))

def set_casete_threshold(state: Dict[str, Any], user_id: str, threshold: int) -> None:
    """Cambia el umbral de un usuario. Mínimo 1, máximo 99."""
    threshold = max(1, min(99, int(threshold)))
    vocab = _get_user_vocab_container(state, user_id)
    vocab["threshold"] = threshold

def register_word_heard(state: Dict[str, Any], user_id: str, word: str) -> bool:
    """Incrementa el contador de `word` para `user_id`.

    Si la palabra cruza el umbral, se añade a `known`.
    Devuelve True si la palabra es NUEVA en `known` (cruzó el umbral AHORA).
    Devuelve False si ya estaba, o si no cruzó el umbral todavía.

    Side effect: modifica `state` in-place. El caller debe persistir con save_state.
    """
    word = (word or "").lower().strip()
    if not word or len(word) < 4:
        return False

    user_vocab = _get_user_vocab_container(state, user_id)

    if word in set(user_vocab["known"]):
        return False

    if word not in user_vocab["first_seen"]:
        user_vocab["first_seen"][word] = datetime.now().isoformat()

    new_count = user_vocab["counts"].get(word, 0) + 1
    user_vocab["counts"][word] = new_count

    threshold = user_vocab["threshold"]
    if new_count >= threshold and word not in user_vocab["known"]:
        user_vocab["known"].append(word)
        user_vocab["known"].sort()
        logger.info(f"🦜 register_word_heard: '{word}' crossed threshold ({new_count}/{threshold}) for {user_id}")
        return True

    return False
# ─── User sessions (persistent, no trim) ───────────────────────────────────

def list_user_sessions(state: Dict[str, Any], user_id: str) -> list:
    """Lista sesiones del user (resumidas: id, topic, created, updated, #msgs)."""
    sessions = state.get("users", {}).get(user_id, {}).get("sessions", [])
    return [
        {
            "id": s.get("id"),
            "topic": s.get("topic", "Untitled"),
            "created": s.get("created"),
            "updated": s.get("updated"),
            "message_count": len(s.get("messages", [])),
        }
        for s in sessions
    ]

def get_active_session(state: Dict[str, Any], user_id: str) -> Optional[dict]:
    """Devuelve la sesión activa del user, o None."""
    user = state.get("users", {}).get(user_id, {})
    sid = user.get("active_session")
    if not sid:
        return None
    for s in user.get("sessions", []):
        if s.get("id") == sid:
            return s
    return None

def set_active_session(state: Dict[str, Any], user_id: str, session_id: str) -> bool:
    """Marca una sesión como activa. Devuelve True si existe."""
    user = state.get("users", {}).get(user_id, {})
    if any(s.get("id") == session_id for s in user.get("sessions", [])):
        user["active_session"] = session_id
        return True
    return False

def create_user_session(state: Dict[str, Any], user_id: str, topic: str = "Untitled") -> dict:
    """Crea una nueva sesión vacía para el user, la marca como activa."""
    import uuid
    user = state.setdefault("users", {}).setdefault(user_id, {
        "name": "Unknown",
        "interests": [],
        "casete_vocab": {},
        "sessions": [],
        "active_session": None,
    })
    session = {
        "id": str(uuid.uuid4())[:8],
        "topic": topic,
        "created": datetime.now().isoformat(),
        "updated": datetime.now().isoformat(),
        "messages": [],
    }
    user["sessions"].append(session)
    user["active_session"] = session["id"]
    logger.info(f"📂 Sesión creada: {session['id']} (user={user_id}, topic={topic})")
    return session

def append_session_message(state: Dict[str, Any], user_id: str, message: dict) -> None:
    """Añade un mensaje a la sesión activa del user."""
    session = get_active_session(state, user_id)
    if not session:
        # Auto-crear sesión si no hay activa
        create_user_session(state, user_id, "Auto-created")
        session = get_active_session(state, user_id)
    session["messages"].append(message)
    session["updated"] = datetime.now().isoformat()