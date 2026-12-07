"""
Asistente KRK-9: chat REST con contexto de noticias + historial.

Primera funcionalidad: puente entre el chat de Discord y IBBEX (wiki_llm).
Si el mensaje pide guardar algo que dijo un agente, la cita literal se guarda
en el wiki; si no, responde como asistente con el briefing actual.
"""
import logging
from datetime import datetime

logger = logging.getLogger("krk9_assistant")

SYSTEM = (
    "You are KRK-9, Vaclav's personal assistant inside his English practice app. "
    "You know his news briefing, his English practice sessions, and his vocabulary progress. "
    "Be concise (max 3 sentences unless asked for detail), warm, and practical. "
    "If he asks about the news, use the briefing context provided. "
    "If he asks to do something you cannot do, say so plainly."
)

CAPABILITIES = (
    "Puedes, si te lo pido:\n"
    "• Guardar en IBBEX (wiki_llm) algo que dijo un agente del chat de Discord, "
    "con la cita literal: «krk9 guarda en ibbex lo que dijo Jordan sobre HBM capacity».\n"
    "• Responder sobre las noticias del briefing actual.\n"
    "No puedo enviar mensajes a Discord, ni cambiar la configuración del bot."
)


def _briefing_context(state: dict, uid: str) -> str:
    """Contexto real: artículos del último briefing IBBEX del usuario."""
    user = state.get("users", {}).get(uid, {})
    lb = ((user.get("news_conversation") or {}).get("last_briefing")) or {}
    arts = lb.get("articles") or []
    if not arts:
        return "(no hay briefing IBBEX todavía)"
    lines = [f"Edición: {lb.get('generated_at') or lb.get('date')} · {len(arts)} noticias"]
    for a in arts[:12]:
        lines.append(f"- [{a.get('source')}] {a.get('title')}")
        if a.get("why"):
            lines.append(f"  {a['why']}")
    return "\n".join(lines)


def _session_context(uid: str) -> str:
    """Últimos mensajes de la sesión activa del chat de Discord."""
    from state_manager import load_state, get_active_session
    from chat_context import session_transcript
    st = load_state()
    sess = get_active_session(st, uid)
    if not sess:
        return "(sin sesión de chat activa)"
    msgs = session_transcript(sess, limit=12)
    if not msgs:
        return f"(sesión `{sess.get('id')}` vacía)"
    return f"Sesión `{sess.get('id')}`:\n" + "\n".join(
        f"{m['author']}: {m['content'][:400]}" for m in msgs)


async def assistant_reply(uid: str, message: str) -> str:
    from state_manager import load_state, get_assistant_config, get_active_session
    from bot import call_openrouter

    state = load_state()
    cfg = get_assistant_config(state, uid)
    if not cfg.get("enabled", True):
        return "(Assistant disabled in settings)"

    # 1) Primera funcionalidad: puente a IBBEX.
    try:
        import ibbex_bridge
        if ibbex_bridge.is_save_request(message):
            sess = get_active_session(state, uid) or {}
            res = ibbex_bridge.save_from_chat(message, sess, user_id=uid)
            if res.get("ok"):
                return (f"✅ Guardado en IBBEX: {res['path']}\n"
                        f"Cita de {res['agent'] or 'un agente'}: «{res['quote']}»")
            return f"⚠️ {res['error']}"
    except Exception as e:
        logger.error(f"❌ puente IBBEX: {e}")
        return f"⚠️ No pude guardar en IBBEX: {e}"

    # 2) Conversación normal con contexto de noticias.
    sessions = state.get("users", {}).get(uid, {}).get("sessions", [])
    last_session = sessions[-1]["topic"] if sessions else "(none)"
    context = (f"Briefing IBBEX:\n{_briefing_context(state, uid)}\n\n"
               f"Chat de Discord:\n{_session_context(uid)}\n\n"
               f"Last practice session topic: {last_session}\n\n"
               f"Lo que puedes hacer:\n{CAPABILITIES}")

    try:
        reply = await call_openrouter(
            [{"role": "user", "content": f"CONTEXT:\n{context}\n\nUSER MESSAGE: {message}"}],
            system=SYSTEM,
            temperature=0.7,
        )
        return reply or "(empty reply)"
    except Exception as e:
        logger.error(f"❌ assistant_reply: {e}")
        return "Sorry, my brain is not available right now. Try again in a moment."
