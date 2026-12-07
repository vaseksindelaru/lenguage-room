"""Utilidades de contexto para las conversaciones de KRK-9.

Concentra aquí la lógica pura (sin Discord ni red) que decide QUÉ ve el LLM
cuando le toca hablar a un agente:

- Normaliza autores: el relay de voz del navegador aparece como "Vaclav".
- Formatea el historial con una ventana configurable y sin líneas vacías.
- Resume el tema activo (theme + hook + vocabulario semilla) para que los
  agentes sepan de qué se está hablando.
"""

# Prefijo que usa audio_server/audio_player al reenviar el dictado por webhook.
VOICE_RELAY_PREFIX = "🎤 **Vaclav (voice):**"

# Nombres de autor que en realidad son Vaclav hablando por el relay.
VOICE_RELAY_AUTHORS = {"ConversationRoom-VaclavVoice", "Vaclav (voice)"}


def normalize_message(msg: dict) -> tuple[str, str]:
    """Devuelve (autor, contenido) limpios.

    El relay de voz llega como bot con prefijo markdown; lo convertimos en
    "Vaclav" y quitamos el prefijo para que el LLM no lo confunda con un
    agente más ni intente leerlo como texto literal.
    """
    author = (msg.get("author") or msg.get("agent") or "Unknown")
    content = (msg.get("content") or "").strip()

    if author in VOICE_RELAY_AUTHORS or content.startswith(VOICE_RELAY_PREFIX):
        author = "Vaclav"
        if content.startswith(VOICE_RELAY_PREFIX):
            content = content[len(VOICE_RELAY_PREFIX):].strip()

    return str(author), content


def format_history(messages, limit: int = 20) -> str:
    """Últimos `limit` mensajes como "Autor: texto", sin vacíos."""
    lines = []
    for msg in list(messages)[-limit:]:
        author, content = normalize_message(msg)
        if not content:
            continue
        lines.append(f"{author}: {content}")
    return "\n".join(lines)


def topic_block(topic) -> str:
    """Describe el tema activo para meterlo en el prompt."""
    if not topic:
        return ""
    theme = (topic.get("theme") or "").strip()
    hook = (topic.get("hook") or "").strip()
    seed = topic.get("seed_vocab") or []
    parts = []
    if theme:
        parts.append(f"Current topic: {theme}")
    if hook:
        parts.append(f"Opening question: {hook}")
    if seed:
        parts.append(f"Vocabulary to work in naturally: {', '.join(seed)}")
    if not parts:
        return ""
    return "\n".join(parts) + "\n"


def build_context(messages, topic=None, limit: int = 20, learner: str = "Vaclav") -> str:
    """Bloque completo de contexto listo para el prompt de un agente."""
    history = format_history(messages, limit=limit)
    header = topic_block(topic)
    who = f"The human learner is {learner}. Messages from {learner} are the student's own words.\n"
    body = history if history else "(no messages yet)"
    return f"{header}{who}\nRecent conversation:\n{body}"


# ─── Historial por sesión del chat de Discord ────────────────────────────────
# Cada sesión guarda sus mensajes en state["users"][uid]["sessions"][sid]["messages"]
# y es independiente: al cambiar de sesión, el chat arranca con SU historial.

SESSION_MESSAGE_LIMIT = 500   # mensajes por sesión antes de recortar


def ensure_chat_session(state: dict, uid: str, topic: str = "Chat de noticias") -> dict:
    """Sesión activa del usuario, creándola si no existe."""
    user = state.setdefault("users", {}).setdefault(uid, {})
    sessions = user.setdefault("sessions", [])
    active = user.get("active_session")
    for s in sessions:
        if s.get("id") == active:
            return s
    # Sin sesión activa: crear una.
    import uuid
    from datetime import datetime
    s = {"id": str(uuid.uuid4())[:8], "topic": topic,
         "created": datetime.now().isoformat(),
         "updated": datetime.now().isoformat(), "messages": []}
    sessions.append(s)
    user["active_session"] = s["id"]
    return s


def append_chat_message(user: dict, message: dict) -> dict:
    """Añade un mensaje a la sesión activa y la marca actualizada."""
    from datetime import datetime
    sessions = user.setdefault("sessions", [])
    active = user.get("active_session")
    session = next((s for s in sessions if s.get("id") == active), None)
    if session is None:
        return {}
    session.setdefault("messages", []).append(message)
    session["messages"] = session["messages"][-SESSION_MESSAGE_LIMIT:]
    session["updated"] = datetime.now().isoformat()
    return session


def session_transcript(session: dict, limit: int | None = None) -> list[dict]:
    """Mensajes de una sesión en formato normalizado de autor/contenido."""
    msgs = (session or {}).get("messages") or []
    if limit:
        msgs = msgs[-limit:]
    out = []
    for m in msgs:
        author, content = normalize_message(m)
        if content:
            out.append({"author": author, "content": content,
                        "timestamp": m.get("timestamp") or m.get("time")})
    return out
