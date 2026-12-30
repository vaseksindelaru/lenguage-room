"""
Audio WebSocket Server — streams TTS audio to browser for auto-playback
Run: python audio_server.py
Opens: http://localhost:8080
"""
import asyncio
import json
import base64
import logging
import tempfile
import re
from aiohttp import web
import os
import aiohttp
from aiohttp import web
import aiohttp_cors

# Load .env so API keys (CEREBRAS_API_KEY, OPENROUTER_API_KEY, OLLAMA_URL, etc.)
# are visible to the persona/LLM-provider detection in /api/personas.
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# Global: connected browser clients
connected_clients = set()

# Load voice webhook URL from environment or file
def load_voice_webhook_url():
    # First try environment variable
    url = os.getenv("DISCORD_VOICE_WEBHOOK_URL")
    if url:
        return url
    # Then try reading from file written by bot
    try:
        with open("/tmp/discord_voice_webhook.txt", "r") as f:
            return f.read().strip()
    except:
        pass
    return None


VOICE_WEBHOOK_URL = load_voice_webhook_url()

logger = logging.getLogger("audio-server")

# Registro de accesos (aiohttp.access) a un fichero: así se ven las peticiones
# reales del navegador (p. ej. un bucle de recarga) sin llenar la terminal.
_access = logging.getLogger("aiohttp.access")
if not _access.handlers:
    _access.setLevel(logging.INFO)
    _fh = logging.FileHandler(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".pids", "access.log"))
    _fh.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    _access.addHandler(_fh)

async def websocket_handler(request):
    """WebSocket endpoint for browser audio playback."""
    ws = web.WebSocketResponse()
    await ws.prepare(request)
    
    connected_clients.add(ws)
    print(f"🎧 Browser connected. Total: {len(connected_clients)}")
    
    try:
        async for msg in ws:
            if msg.type == web.WSMsgType.TEXT:
                data = json.loads(msg.data)
                if data.get("type") == "ping":
                    await ws.send_json({"type": "pong"})
    except Exception as e:
        print(f"WS error: {e}")
    finally:
        connected_clients.discard(ws)
        print(f"🎧 Browser disconnected. Total: {len(connected_clients)}")
    
    return ws


async def broadcast_audio(audio_bytes: bytes, agent_name: str, text: str = ""):
    """Send audio (and optional transcript text) to all connected browsers."""
    if not connected_clients:
        return

    if audio_bytes:
        b64 = base64.b64encode(audio_bytes).decode()
        payload = json.dumps({
            "type": "audio",
            "agent": agent_name,
            "text": text,
            "data": b64,
            "mime": "audio/mpeg"
        })
    elif text:
        payload = json.dumps({
            "type": "text",
            "agent": agent_name,
            "text": text,
        })
    else:
        return

    dead = []
    for ws in list(connected_clients):
        try:
            await ws.send_str(payload)
        except Exception:
            dead.append(ws)

    for ws in dead:
        connected_clients.discard(ws)


async def index_handler(request):
    """Entry page: landing con cards de salas."""
    return web.FileResponse("./entry_page.html")

async def chat_handler(request):
    """Sala de conversación (la GUI existente)."""
    return web.FileResponse("./audio_player.html")

async def health_handler(request):
    return web.json_response({"status": "ok", "clients": len(connected_clients)})

async def broadcast_audio_http(request):
    """HTTP endpoint for bot to send audio + transcript text to browsers."""
    try:
        data = await request.json()
        audio_b64 = data.get("data", "")
        agent_name = data.get("agent", "Unknown")
        text = data.get("text", "")

        if not audio_b64 and not text:
            return web.json_response({"error": "No audio or text data"}, status=400)

        audio_data = base64.b64decode(audio_b64) if audio_b64 else b""

        await broadcast_audio(audio_data, agent_name, text=text)
        return web.json_response({"status": "ok"})
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


async def voice_text_handler(request):
    """HTTP endpoint for browser to send recognized speech text to Discord."""
    global VOICE_WEBHOOK_URL
    try:
        data = await request.json()
        text = data.get("text", "").strip()

        if not text:
            return web.json_response({"error": "No text provided"}, status=400)

        webhook_url = VOICE_WEBHOOK_URL or load_voice_webhook_url()
        if not webhook_url:
            return web.json_response({"error": "Voice webhook not configured (is bot.py running?)"}, status=500)
        VOICE_WEBHOOK_URL = webhook_url

        # Send to Discord via webhook
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.post(
                webhook_url,
                json={"content": f"🎤 **Vaclav (voice):** {text}"},
                headers={"Content-Type": "application/json"}
            ) as resp:
                if resp.status >= 400:
                    return web.json_response({"error": f"Discord webhook failed: {resp.status}"}, status=500)

        return web.json_response({"status": "ok", "text": text})
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


async def invite_handler(request):
    """Generate a Discord invite link (requires DISCORD_BOT_TOKEN in env)."""
    import os
    bot_token = os.getenv("DISCORD_BOT_TOKEN")
    guild_id = os.getenv("GUILD_ID", "")
    channel_id = os.getenv("CHANNEL_ID", "")
    
    if not bot_token:
        return web.json_response({"error": "DISCORD_BOT_TOKEN not set"}, status=500)
    
    if not guild_id or not channel_id:
        return web.json_response({"error": "GUILD_ID or CHANNEL_ID not set"}, status=500)
    
    try:
        async with aiohttp.ClientSession() as session:
            # Create invite for the guild (server)
            url = f"https://discord.com/api/v10/guilds/{guild_id}/invites"
            headers = {
                "Authorization": f"Bot {bot_token}",
                "Content-Type": "application/json"
            }
            payload = {
                "max_age": 86400,  # 24 hours
                "max_uses": 0,      # unlimited
                "temporary": False
            }
            
            async with session.post(url, json=payload, headers=headers) as resp:
                if resp.status == 201:
                    data = await resp.json()
                    invite_link = f"https://discord.gg/{data['code']}"
                    return web.json_response({"invite_link": invite_link})
                else:
                    error_text = await resp.text()
                    return web.json_response({"error": f"Failed to create invite: {resp.status} - {error_text}"}, status=500)
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


# ─── Personas API ──────────────────────────────────────────────────────────

def _detect_llm_providers():
    """Detect which LLM providers are available based on .env keys."""
    providers = [
        {"id": "router", "label": "Default router chain", "models": []},
    ]

    # Cerebras — check for real key (not placeholder)
    cerebras_key = os.getenv("CEREBRAS_API_KEY", "")
    if cerebras_key and len(cerebras_key) > 20 and not cerebras_key.startswith("tu_"):
        providers.append({
            "id": "cerebras", "label": "Cerebras API",
            "models": ["gpt-oss-120b"],
        })

    # Groq — check for real key
    groq_key = os.getenv("GROQ_API_KEY", "")
    if groq_key and len(groq_key) > 20 and not groq_key.startswith("tu_") and "..." not in groq_key:
        providers.append({
            "id": "groq", "label": "Groq API",
            "models": ["llama-3.1-8b-instant"],
        })

    # OpenRouter — check for real key
    openrouter_key = os.getenv("OPENROUTER_API_KEY", "")
    if openrouter_key and len(openrouter_key) > 20 and not openrouter_key.startswith("tu_"):
        providers.append({
            "id": "openrouter", "label": "OpenRouter API",
            "models": ["meta-llama/llama-3.3-70b-instruct:free"],
        })

    # SubQ Savant — early access OpenAI-compatible
    subq_key = os.getenv("SUBQ_API_KEY", "")
    if subq_key and len(subq_key) > 10 and not subq_key.startswith("tu_"):
        providers.append({
            "id": "subq", "label": "SubQ Savant API",
            "models": ["subq-savant-1.4"],
        })

    # Ollama — always available if OLLAMA_URL is set
    ollama_url = os.getenv("OLLAMA_URL", "")
    if ollama_url:
        providers.append({
            "id": "ollama", "label": "Local (Ollama)",
            "models": ["qwen2.5:3b"],
        })

    return providers


async def personas_get_handler(request):
    """GET /api/personas — Return current personas + available LLM providers."""
    from state_manager import load_personas, get_default_personas
    try:
        personas = load_personas()
        defaults = get_default_personas()
        providers = _detect_llm_providers()
        
        elevenlabs_key = os.getenv("ELEVENLABS_API_KEY", "")
        elevenlabs_available = bool(elevenlabs_key) and not elevenlabs_key.startswith("your_") and len(elevenlabs_key) > 20
        from tts_providers import EDGE_VOICES

        return web.json_response({
            "agents": personas.get("agents", {}),
            "defaults": defaults.get("agents", {}),
            "llm_providers": providers,
            "voice_providers": [
                {"id":"edge","label":"Edge TTS (humano)","available":True,"voices":EDGE_VOICES},
                {"id":"elevenlabs","label":"ElevenLabs (personaje)","available":elevenlabs_available,"voices":[]},
            ],
        })
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


async def personas_post_handler(request):
    """POST /api/personas — Update a single agent's config."""
    from state_manager import load_personas, save_personas, VALID_AGENTS
    try:
        body = await request.json()
        agent_name = body.get("agent")

        if not agent_name or agent_name not in VALID_AGENTS:
            return web.json_response(
                {"error": f"Invalid agent: {agent_name}. Must be one of {sorted(VALID_AGENTS)}"},
                status=400)

        personas = load_personas()
        agent_data = personas["agents"].setdefault(agent_name, {})

        # Update only provided fields
        for field in ("persona", "voice", "emoji", "llm_provider", "llm_model", "enabled"):
            if field in body:
                agent_data[field] = bool(body[field]) if field == "enabled" else body[field]

        save_personas(personas)
        return web.json_response({"status": "ok", "agent": agent_name})
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


async def tts_preview_handler(request):
    """POST /api/tts-preview — Generate TTS audio for voice preview.

    Returns audio/mpeg binary. Does NOT touch Discord or broadcast to browsers.
    Used exclusively by the 🎲 Preview button in the Settings modal.
    """
    try:
        body = await request.json()
        text = body.get("text", "").strip()
        voice = body.get("voice", "en-US-GuyNeural")

        if not text:
            return web.json_response({"error": "No text provided"}, status=400)

        # Clean text for TTS
        clean_text = re.sub(r'[🟦🟩🟧🟪🦜]', '', text).strip()
        if not clean_text:
            return web.json_response({"error": "Text is empty after cleaning"}, status=400)

        from tts_providers import generate_tts
        audio_data = await generate_tts(clean_text, voice)
        if not audio_data:
            return web.json_response({"error": "TTS failed (both providers)"}, status=500)

        if not audio_data:
            return web.json_response({"error": "TTS produced no audio"}, status=500)

        return web.Response(
            body=audio_data,
            content_type="audio/mpeg",
            headers={"Content-Disposition": "inline"},
        )
    except Exception as e:
        logger.error(f"TTS preview error: {e}")
        return web.json_response({"error": str(e)}, status=500)


async def session_export_handler(request):
    """POST /api/session-export — Save session markdown to Obsidian (or fallback)."""
    from pathlib import Path
    try:
        body = await request.json()
        markdown = body.get("markdown", "")
        filename = body.get("filename", "")

        if not markdown or not filename:
            return web.json_response({"error": "Missing markdown or filename"}, status=400)

        # Sanitize filename
        filename = filename.replace("/", "_").replace("\\", "_")
        if not filename.endswith(".md"):
            filename += ".md"

        # Primary: Obsidian vault
        obsidian_dir = Path.home() / "Documents" / "Obsidian-Vault" / "Discord-Bot" / "Sessions"
        # Fallback: ./SESSIONS/ in the repo
        fallback_dir = Path(__file__).parent / "SESSIONS"

        if obsidian_dir.exists() or obsidian_dir.parent.exists():
            target_dir = obsidian_dir
            target_dir.mkdir(parents=True, exist_ok=True)
        else:
            target_dir = fallback_dir
            target_dir.mkdir(parents=True, exist_ok=True)

        target_path = target_dir / filename

        with open(target_path, "w", encoding="utf-8") as f:
            f.write(markdown)

        return web.json_response({
            "status": "ok",
            "path": str(target_path),
            "is_obsidian": str(target_dir) == str(obsidian_dir),
        })
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)

async def sessions_list_handler(request):
    """GET /api/sessions?user_id=... — lista sesiones del user."""
    user_id = request.query.get("user_id", "")
    if not user_id:
        return web.json_response({"error": "user_id required"}, status=400)
    from state_manager import load_state, list_user_sessions
    state = load_state()
    sessions = list_user_sessions(state, user_id)
    return web.json_response({"user_id": user_id, "sessions": sessions})

async def sessions_create_handler(request):
    """POST /api/sessions {user_id, topic?} — crea nueva sesión."""
    try:
        body = await request.json()
        user_id = body.get("user_id", "")
        topic = body.get("topic", "Untitled")
        if not user_id:
            return web.json_response({"error": "user_id required"}, status=400)
        from state_manager import load_state, save_state, create_user_session
        state = load_state()
        sess = create_user_session(state, user_id, topic)
        save_state(state)
        return web.json_response({"status": "ok", "session": sess})
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)

async def sessions_resume_handler(request):
    """POST /api/sessions/resume {user_id, session_id} — marca activa."""
    try:
        body = await request.json()
        user_id = body.get("user_id", "")
        session_id = body.get("session_id", "")
        if not user_id or not session_id:
            return web.json_response({"error": "user_id and session_id required"}, status=400)
        from state_manager import load_state, save_state, set_active_session
        state = load_state()
        if set_active_session(state, user_id, session_id):
            save_state(state)
            return web.json_response({"status": "ok", "active_session": session_id})
        return web.json_response({"error": f"Session {session_id} not found"}, status=404)
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)

async def session_save_obsidian_handler(request):
    """POST /api/session/save-obsidian {user_id, session_id} — exporta sesión a Obsidian."""
    try:
        body = await request.json()
        user_id = body.get("user_id", "")
        session_id = body.get("session_id", "")
        if not user_id or not session_id:
            return web.json_response({"error": "user_id and session_id required"}, status=400)
        
        from state_manager import load_state
        from pathlib import Path
        from datetime import datetime
        state = load_state()
        user = state.get("users", {}).get(user_id, {})
        session = next((s for s in user.get("sessions", []) if s.get("id") == session_id), None)
        if not session:
            return web.json_response({"error": f"Session {session_id} not found for user {user_id}"}, status=404)
        
        # Construir markdown
        today = datetime.now().strftime("%Y-%m-%d")
        messages = session.get("messages", [])
        duration_min = max(1, len(messages) * 2)  # estimación
        vocab = user.get("casete_vocab", {}).get("known", [])
        
        md_lines = [
            "---",
            "type: krk9-session",
            "project: KRK-9",
            f"date: \"{today}\"",
            f"topic: \"{session.get('topic','Untitled')}\"",
            f"user: \"{user.get('name', user_id)}\"",
            f"session_id: \"{session_id}\"",
            f"messages: {len(messages)}",
            f"duration_min: {duration_min}",
            "tags: [proyecto/krk9, conversation]",
            "---",
            "",
            f"# KRK-9 — {today} · Sesión: {session.get('topic','Untitled')}",
            "",
            "## 📊 Resumen",
            f"- Participantes: {', '.join(set(m.get('author','?') for m in messages)) or '?'}",
            f"- Palabras aprendidas por Casete: {', '.join(vocab[:10]) or '(ninguna)'}",
            f"- Mensajes totales: {len(messages)}",
            "",
            "## 💬 Transcripción",
        ]
        for m in messages[:200]:  # cap a 200 msgs para no inflar el .md
            author = m.get("author", m.get("agent", "?"))
            content = m.get("content", "").replace("\n", " ")
            ts = m.get("ts", m.get("timestamp", ""))
            time_short = ts[11:16] if len(ts) > 16 else ""
            md_lines.append(f"**{author}** ({time_short}): {content}")
        
        if len(messages) > 200:
            md_lines.append(f"\n... ({len(messages) - 200} mensajes más)")
        
        md_lines.extend([
            "",
            "## 🔗 Enlaces",
            "- [[_KRK9-MOC|Índice KRK-9]]",
            "- [[2026-07-20-krk9-personality-editor-gui|Sesión previa]]",
            "",
        ])
        markdown = "\n".join(md_lines)
        
        # Escribir a Obsidian
        obsidian_dir = Path.home() / "Documents" / "Obsidian-Vault" / "Discord-Bot" / "Sessions"
        fallback_dir = Path(__file__).parent / "SESSIONS"
        if obsidian_dir.exists() or obsidian_dir.parent.exists():
            target_dir = obsidian_dir
        else:
            target_dir = fallback_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        
        filename = f"{today}-krk9-session-{session_id}.md"
        target_path = target_dir / filename
        
        with open(target_path, "w", encoding="utf-8") as f:
            f.write(markdown)
        
        return web.json_response({
            "status": "ok",
            "path": str(target_path),
            "is_obsidian": str(target_dir) == str(obsidian_dir),
        })
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)

async def topics_list_handler(request):
    """GET /api/topics?user_id=... — TOPICS base + sugerencias cacheadas del user."""
    user_id = request.query.get("user_id", "")
    from state_manager import load_state
    state = load_state()
    from news_topics import get_news_topics
    TOPICS = get_news_topics()
    suggestions = []
    if user_id:
        suggestions = state.get("users", {}).get(user_id, {}).get("last_topic_suggestions", {}).get("topics", [])
    return web.json_response({
        "topics_base": TOPICS,
        "suggestions": suggestions,
    })

async def topic_set_handler(request):
    """POST /api/topic {user_id, topic} — fija tema custom."""
    try:
        body = await request.json()
        user_id = body.get("user_id", "")
        topic = body.get("topic", "")
        if not user_id or not topic:
            return web.json_response({"error": "user_id and topic required"}, status=400)
        from state_manager import load_state, save_state
        state = load_state()
        state["custom_topic"] = {"theme": topic, "hook": f"Let's talk about {topic}!"}
        save_state(state)
        return web.json_response({"status": "ok", "topic": topic})
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)

async def preferences_handler(request):
    """GET /api/preferences?user_id=... | POST {user_id, interests: [...]}"""
    from state_manager import load_state, save_state
    if request.method == "GET":
        user_id = request.query.get("user_id", "")
        if not user_id:
            return web.json_response({"error": "user_id required"}, status=400)
        state = load_state()
        interests = state.get("users", {}).get(user_id, {}).get("interests", [])
        return web.json_response({"user_id": user_id, "interests": interests})
    else:  # POST
        try:
            body = await request.json()
            user_id = body.get("user_id", "")
            interests = body.get("interests", [])
            if not user_id or not isinstance(interests, list):
                return web.json_response({"error": "user_id and interests list required"}, status=400)
            state = load_state()
            state.setdefault("users", {}).setdefault(user_id, {"name":"Unknown","interests":[],"casete_vocab":{},"sessions":[],"active_session":None})
            state["users"][user_id]["interests"] = [str(i).lower().strip() for i in interests if i]
            # Invalidar cache de sugerencias
            if "last_topic_suggestions" in state["users"][user_id]:
                del state["users"][user_id]["last_topic_suggestions"]
            save_state(state)
            return web.json_response({"status": "ok", "interests": state["users"][user_id]["interests"]})
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

async def active_agents_get_handler(request):
    from state_manager import load_state, enabled_agents
    state = load_state()
    active = state.get("active_agents", ["Alex", "Maya", "Jordan", "Sam", "Casete"])
    # Interruptor individual por agente (personas.json): enabled=false lo saca.
    return web.json_response({"active_agents": active, "enabled_agents": enabled_agents()})

async def active_agents_post_handler(request):
    from state_manager import load_state, save_state
    try:
        body = await request.json()
        active = body.get("active_agents")
        if not isinstance(active, list):
            return web.json_response({"error": "active_agents must be a list"}, status=400)
        state = load_state()
        state["active_agents"] = [a for a in active if a in ["Alex", "Maya", "Jordan", "Sam", "Casete"]]
        save_state(state)
        return web.json_response({"status": "ok", "active_agents": state["active_agents"]})
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


# ─── News Room API Handlers ─────────────────────────────────────────────────
async def news_briefing_handler(request):
    """GET /api/news/briefing?user_id=<uid> — último briefing (o genera si no hay de hoy)."""
    from datetime import datetime
    from state_manager import load_state
    uid = request.query.get("user_id", "legacy_vaclav")
    state = load_state()
    history = state.get("users", {}).get(uid, {}).get("news_history", [])
    today = datetime.now().strftime("%Y-%m-%d")
    if history and history[0]["date"].startswith(today):
        return web.json_response({"briefing": history[0]["markdown"], "cached": True})
    return web.json_response({"briefing": None, "cached": False, "message": "No hay briefing de hoy. Usa POST /api/news/refresh."})

async def news_refresh_handler(request):
    """POST /api/news/refresh {user_id} — genera briefing ahora."""
    try:
        body = await request.json()
        uid = body.get("user_id", "legacy_vaclav")
        from news_room import generate_briefing
        md = await generate_briefing(uid)
        return web.json_response({"ok": True, "briefing": md})
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)

# ─── Assistant API Handlers ─────────────────────────────────────────────────
async def assistant_chat_handler(request):
    """POST /api/assistant/chat {user_id, message}"""
    from datetime import datetime
    try:
        body = await request.json()
        uid = body.get("user_id", "legacy_vaclav")
        message = (body.get("message") or "").strip()
        if not message:
            return web.json_response({"error": "message required"}, status=400)
        # El mensaje del usuario entra en su sesión activa (historial por sesión).
        try:
            from state_manager import load_state, save_state
            from chat_context import ensure_chat_session, append_chat_message
            st = load_state()
            ensure_chat_session(st, uid)
            append_chat_message(st["users"][uid],
                                {"author": "Vaclav", "content": message,
                                 "timestamp": datetime.now().isoformat(),
                                 "is_human": True})
            save_state(st)
        except Exception as e:
            logger.warning(f"No se pudo registrar el mensaje en la sesión: {e}")
        from krk9_assistant import assistant_reply
        reply = await assistant_reply(uid, message)
        return web.json_response({"reply": reply})
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)

# ─── Entry/Page Routes Handlers ─────────────────────────────────────────────
async def rooms_get_handler(request):
    """GET /api/rooms?user_id=<uid> — lista salas del usuario."""
    from state_manager import load_state, get_user_rooms
    uid = request.query.get("user_id", "legacy_vaclav")
    state = load_state()
    rooms = get_user_rooms(state, uid)
    return web.json_response({"user_id": uid, "rooms": rooms})

async def rooms_post_handler(request):
    """POST /api/rooms — crea una nueva sala."""
    from state_manager import load_state, save_state, create_room
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)
    
    uid = body.get("user_id", "legacy_vaclav")
    room_type = body.get("room_type")
    name = body.get("name")
    config = body.get("config")
    
    if not room_type:
        return web.json_response({"error": "room_type required"}, status=400)
    
    state = load_state()
    room = create_room(state, uid, room_type, name, config)
    
    if room:
        return web.json_response({"success": True, "room": room}, status=201)
    else:
        return web.json_response({"error": "Failed to create room"}, status=500)

async def rooms_delete_handler(request):
    """DELETE /api/rooms/{room_id} — elimina una sala."""
    from state_manager import load_state, save_state
    room_id = request.match_info.get("room_id", "")
    try:
        body = await request.json()
    except Exception:
        body = {}
    uid = body.get("user_id", "legacy_vaclav")
    
    if not room_id:
        return web.json_response({"error": "room_id required"}, status=400)
    
    state = load_state()
    user = state.get("users", {}).get(uid, {})
    rooms = user.get("rooms", [])
    
    # Find room index
    room_idx = next((i for i, r in enumerate(rooms) if r.get("id") == room_id), None)
    
    if room_idx is None:
        return web.json_response({"error": "Room not found"}, status=404)
    
    # Remove room
    rooms.pop(room_idx)
    save_state(state)
    
    return web.json_response({"success": True, "deleted_id": room_id})

# ─── Dictionary API (sala Diccionario) ─────────────────────────────────────
_LANG_NAMES = {
    "en": "English", "es": "Spanish", "de": "German", "fr": "French",
    "pt": "Portuguese", "it": "Italian", "cs": "Czech", "pl": "Polish",
    "ru": "Russian", "uk": "Ukrainian", "tr": "Turkish", "ar": "Arabic",
}


def _dict_llm_sync(system: str, user: str) -> str:
    """Llamada bloqueante al primer proveedor vivo (misma cadena que el chat).

    Antes usaba solo Cerebras; ahora usa el router LLM del app (OpenRouter, SubQ,
    Ollama…) para que la traducción no dependa de una clave concreta.
    """
    import asyncio
    from llm_client import call_openrouter
    return asyncio.run(call_openrouter(
        [{"role": "user", "content": user}],
        system=system, temperature=0.2, max_tokens=1500,
    )) or ""


def _parse_json_block(raw: str) -> dict:
    """Extrae el primer objeto JSON de una respuesta del LLM."""
    if not raw:
        return {}
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        return json.loads(text[start:end + 1])
    except Exception:
        return {}


async def _mymemory_translate(text: str, src: str, dst: str) -> str:
    """Traducción sin clave vía MyMemory (fallback cuando ningún LLM responde)."""
    if not text or not dst:
        return ""
    try:
        params = {"q": text, "langpair": f"{src or 'en'}|{dst}"}
        async with aiohttp.ClientSession() as session:
            async with session.get(
                "https://api.mymemory.translated.net/get",
                params=params,
                timeout=aiohttp.ClientTimeout(total=12),
            ) as resp:
                if resp.status != 200:
                    return ""
                data = await resp.json()
    except Exception as e:
        logger.warning(f"⚠️ MyMemory falló ({dst}): {e}")
        return ""
    out = ((data or {}).get("responseData") or {}).get("translatedText") or ""
    out = str(out).strip().strip('"').strip()
    if not out or out.lower() == text.lower():
        return ""
    return out


async def dict_translate_handler(request):
    """POST /api/dictionary/translate {word, trans1, trans2, sourceLang}"""
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)

    word = (body.get("word") or "").strip()
    if not word:
        return web.json_response({"error": "word required"}, status=400)

    trans1 = (body.get("trans1") or "es").strip()
    trans2 = (body.get("trans2") or "").strip()
    source_lang = (body.get("sourceLang") or "en").strip()

    t1_name = _LANG_NAMES.get(trans1, trans1 or "Spanish")
    t2_name = _LANG_NAMES.get(trans2, trans2) if trans2 else None
    src_name = _LANG_NAMES.get(source_lang, source_lang)

    system = (
        "You are a bilingual dictionary assistant for a language learner. "
        "Answer ONLY with a compact JSON object, no markdown, no comments."
    )
    user = (
        f"The learner studies English. Input in {src_name}: {word!r}. "
        f'"translation1" must be in {t1_name}. '
        + (f'"translation2" must be in {t2_name}. ' if t2_name else '"translation2" must be an empty string. ')
        + 'If the input is already English, "word_en" is identical. '
        + '"category" must be one of: noun, verb, adjective, adverb, preposition, phrase, expression, general. '
        + '"example" must be a short natural English sentence using the word. '
        + 'Return exactly this JSON shape: '
        + '{"word_en": "...", "translation1": "...", "translation2": "...", "category": "...", "example": "..."}'
    )

    raw = None
    try:
        raw = await asyncio.wait_for(asyncio.to_thread(_dict_llm_sync, system, user), timeout=60)
    except Exception as e:
        logger.warning(f"⚠️ dict translate (LLM) falló: {e!r}")

    if not raw:
        # Fallback sin LLM: traducción directa multilingüe (en paralelo)
        t1_task = _mymemory_translate(word, source_lang or "en", trans1) if trans1 else None
        t2_task = _mymemory_translate(word, source_lang or "en", trans2) if trans2 else None
        results = await asyncio.gather(*[t for t in (t1_task, t2_task) if t]) if (t1_task or t2_task) else []
        it = iter(results)
        t1_txt = next(it, "") if t1_task else ""
        t2_txt = next(it, "") if t2_task else ""
        if not t1_txt and not t2_txt:
            return web.json_response({"error": "Traducción no disponible (sin LLM y sin respuesta de MyMemory)"}, status=503)
        return web.json_response({
            "word_en": word if (source_lang or "en") == "en" else "",
            "translation1": t1_txt,
            "translation2": t2_txt,
            "category": "general",
            "example": "",
            "source": "mymemory",
        })

    data = _parse_json_block(raw)
    if not data:
        return web.json_response({"error": "Respuesta LLM inválida", "raw": raw[:400]}, status=502)

    data.setdefault("word_en", word)
    data.setdefault("translation1", "")
    data.setdefault("translation2", "")
    data.setdefault("category", "general")
    data.setdefault("example", "")
    return web.json_response(data)


async def dict_image_import_handler(request):
    """POST /api/dictionary/import/image — OCR no implementado todavía."""
    return web.json_response(
        {"error": "Importación desde imagen no disponible (falta OCR). Usa CSV, JSON o TXT."},
        status=501,
    )


# ─── Juego AstroFleet: proxy hacia el servidor del juego (Gemini) ───
GAME_PROXY_URL = "http://127.0.0.1:8080"


async def game_npc_handler(request):
    return await _game_proxy(request, 'npc')


async def game_narrate_handler(request):
    return await _game_proxy(request, 'narrate')


async def _game_proxy(request, tail):
    body = await request.read()
    headers = {"Content-Type": request.headers.get("Content-Type", "application/json")}
    secret = request.headers.get("x-astrofleet-secret")
    if secret:
        headers["x-astrofleet-secret"] = secret
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as session:
            async with session.post(f"{GAME_PROXY_URL}/{tail}", data=body, headers=headers) as resp:
                return web.Response(
                    body=await resp.read(),
                    status=resp.status,
                    content_type=resp.content_type or 'application/json',
                )
    except Exception as e:
        logger.warning(f"⚠️ AstroFleet proxy no disponible: {e}")
        return web.json_response(
            {"error": "El servidor del juego no está activo. Arranca proxy/server.js en el puerto 8080."},
            status=502,
        )


# ─── Server Setup ──────────────────────────────────────────────────────────
@web.middleware
async def no_cache_static_middleware(request, handler):
    """Los .js/.css y las páginas HTML se revalidan siempre: aiohttp sirve 304
    con ETag y el navegador se queda con la versión vieja tras editar la app.
    Se decide por la ruta: al pasar por aquí la respuesta aún no tiene
    Content-Type (FileResponse lo pone al prepararse)."""
    response = await handler(request)
    name = request.path.rsplit('/', 1)[-1]
    ext = name.rsplit('.', 1)[-1].lower() if '.' in name else ''
    is_asset = request.path.startswith('/static/') and ext in ('js', 'css')
    is_page = not request.path.startswith('/static/') and ext in ('', 'html')
    if is_asset or is_page:
        response.headers.pop('Etag', None)
        response.headers.pop('Last-Modified', None)
        # no-store (no solo no-cache): impide además que el navegador guarde la
        # página en su caché de ida y vuelta (bfcache) y la muestre "restaurada"
        # con el código viejo aunque se recargue la pestaña.
        response.headers['Cache-Control'] = 'no-store'
    return response


@web.middleware
async def error_middleware(request, handler):
    try:
        return await handler(request)
    except web.HTTPException as e:
        return web.json_response({"error": str(e.reason)}, status=e.status)
    except Exception as e:
        logger.error(f"Unhandled error: {e}")
        return web.json_response({"error": str(e)}, status=500)

async def start_audio_server():
    """Start the aiohttp server."""
    # IEX guarda material grande (vídeo/audio/imágenes): aiohttp corta a 1 MB por defecto
    app = web.Application(middlewares=[no_cache_static_middleware], client_max_size=300 * 1024 * 1024)
    
    # Setup CORS
    cors = aiohttp_cors.setup(app, defaults={
        'http://localhost:8081': aiohttp_cors.ResourceOptions(
            allow_credentials=True,
            expose_headers='*',
            allow_headers='*',
            allow_methods='*',
        ),
        'http://127.0.0.1:8081': aiohttp_cors.ResourceOptions(
            allow_credentials=True,
            expose_headers='*',
            allow_headers='*',
            allow_methods='*',
        ),
    })
    
    # Serve static files (logo, custom CSS, etc.)
    app.router.add_static('/static/', path='./static', name='static', show_index=True)
    
    app.router.add_get('/ws', websocket_handler)
    app.router.add_get('/', index_handler)
    app.router.add_get('/health', health_handler)
    app.router.add_get('/chat', chat_handler)
    
    # Add CORS to all routes
    for route in list(app.router.routes()):
        cors.add(route)
    
    # Add POST routes with CORS — existing
    audio_route = app.router.add_post('/api/audio', broadcast_audio_http)
    voice_route = app.router.add_post('/api/voice', voice_text_handler)
    invite_route = app.router.add_get('/api/invite', invite_handler)
    cors.add(audio_route)
    cors.add(voice_route)
    cors.add(invite_route)

    # Add NEW routes — Personas API
    personas_get_route = app.router.add_get('/api/personas', personas_get_handler)
    personas_post_route = app.router.add_post('/api/personas', personas_post_handler)
    tts_preview_route = app.router.add_post('/api/tts-preview', tts_preview_handler)
    session_export_route = app.router.add_post('/api/session-export', session_export_handler)
    cors.add(personas_get_route)
    cors.add(personas_post_route)
    cors.add(tts_preview_route)
    cors.add(session_export_route)
    
    # NEW ROUTES F10:
    s_list_route = app.router.add_get('/api/sessions', sessions_list_handler)
    s_create_route = app.router.add_post('/api/sessions', sessions_create_handler)
    s_res_route = app.router.add_post('/api/sessions/resume', sessions_resume_handler)
    s_save_route = app.router.add_post('/api/session/save-obsidian', session_save_obsidian_handler)
    t_list_route = app.router.add_get('/api/topics', topics_list_handler)
    t_set_route = app.router.add_post('/api/topic', topic_set_handler)
    p_get_route = app.router.add_get('/api/preferences', preferences_handler)
    p_post_route = app.router.add_post('/api/preferences', preferences_handler)
    a_get_route = app.router.add_get('/api/active-agents', active_agents_get_handler)
    a_post_route = app.router.add_post('/api/active-agents', active_agents_post_handler)
    
    cors.add(s_list_route)
    cors.add(s_create_route)
    cors.add(s_res_route)
    cors.add(s_save_route)
    cors.add(t_list_route)
    cors.add(t_set_route)
    cors.add(p_get_route)
    cors.add(p_post_route)
    cors.add(a_get_route)
    cors.add(a_post_route)

    # ─── News Room API ────────────────────────────────────────────────
    news_briefing_route = app.router.add_get('/api/news/briefing', news_briefing_handler)
    from news_gui_routes import news_refresh_handler
    news_refresh_route = app.router.add_post('/api/news/refresh', news_refresh_handler)
    cors.add(news_briefing_route)
    cors.add(news_refresh_route)

    # ─── News Room GUI ────────────────────────
    from news_gui_routes import (
        news_gui_handler, news_config_get_handler, news_config_post_handler,
        news_config_validate_handler, news_config_reset_handler,
        news_test_fetch_handler, news_models_handler,
        news_chat_handler, news_like_handler, news_interests_handler,
    )
    gui_route = app.router.add_get('/news-config', news_gui_handler)
    config_get_route = app.router.add_get('/api/news/config', news_config_get_handler)
    config_post_route = app.router.add_post('/api/news/config', news_config_post_handler)
    config_validate_route = app.router.add_post('/api/news/config-validate', news_config_validate_handler)
    config_reset_route = app.router.add_post('/api/news/config-reset', news_config_reset_handler)
    test_fetch_route = app.router.add_post('/api/news/test-fetch', news_test_fetch_handler)
    models_route = app.router.add_get('/api/news/models', news_models_handler)
    news_chat_route = app.router.add_post('/api/news/chat', news_chat_handler)
    news_like_route = app.router.add_post('/api/news/like', news_like_handler)
    news_interests_route = app.router.add_get('/api/news/interests', news_interests_handler)
    # IBBEX News Room
    from news_gui_routes import (
        ibbex_refresh_handler, ibbex_latest_handler,
        ibbex_feedback_handler, ibbex_profile_handler,
        ibbex_briefing_handler, ibbex_speech_handler, ibbex_sources_handler,
    )
    ibbex_refresh_route = app.router.add_post('/api/news/ibbex/refresh', ibbex_refresh_handler)
    ibbex_latest_route = app.router.add_get('/api/news/ibbex/latest', ibbex_latest_handler)
    ibbex_feedback_route = app.router.add_post('/api/news/ibbex/feedback', ibbex_feedback_handler)
    ibbex_profile_route = app.router.add_get('/api/news/ibbex/profile', ibbex_profile_handler)
    ibbex_briefing_route = app.router.add_get('/api/news/ibbex/briefing', ibbex_briefing_handler)
    ibbex_speech_route = app.router.add_post('/api/news/ibbex/speech', ibbex_speech_handler)
    ibbex_sources_route = app.router.add_get('/api/news/ibbex/sources', ibbex_sources_handler)
    # Briefing interests: canales de YouTube y videos de referencia
    from news_gui_routes import briefing_interests_handler, youtube_resolve_handler
    interests_get_route = app.router.add_get('/api/news/briefing-interests', briefing_interests_handler)
    interests_post_route = app.router.add_post('/api/news/briefing-interests', briefing_interests_handler)
    yt_resolve_route = app.router.add_get('/api/news/youtube/resolve', youtube_resolve_handler)
    from news_gui_routes import source_packs_handler
    source_packs_route = app.router.add_get('/api/news/source-packs', source_packs_handler)
    # register_news_routes() no se invoca desde audio_server.py: si algún día
    # se llama, no debe duplicar estas rutas.
    app["_news_gui_routes_registered"] = True
    cors.add(gui_route)
    cors.add(config_get_route)
    cors.add(config_post_route)
    cors.add(config_validate_route)
    cors.add(config_reset_route)
    cors.add(test_fetch_route)
    cors.add(models_route)
    cors.add(news_chat_route)
    cors.add(news_like_route)
    cors.add(news_interests_route)
    cors.add(ibbex_refresh_route)
    cors.add(ibbex_latest_route)
    cors.add(ibbex_feedback_route)
    cors.add(ibbex_profile_route)
    cors.add(ibbex_briefing_route)
    cors.add(ibbex_speech_route)
    cors.add(ibbex_sources_route)
    cors.add(interests_get_route)
    cors.add(interests_post_route)
    cors.add(yt_resolve_route)
    cors.add(source_packs_route)


    # ─── Assistant API (registrada via assistant_routes.py) ───────────

    # ─── Entry/Page Routes (nuevas páginas) ──────────────────────────
    assistant_route = app.router.add_get('/assistant', lambda r: web.FileResponse("./assistant_page.html"))
    games_route = app.router.add_get('/games/astrofleet', lambda r: web.FileResponse("./games/astrofleet/index.html"))
    games_route_slash = app.router.add_get('/games/astrofleet/', lambda r: web.FileResponse("./games/astrofleet/index.html"))
    games_static = app.router.add_static('/games/astrofleet/', path='./games/astrofleet', name='astrofleet')
    news_route = app.router.add_get('/news', lambda r: web.FileResponse("./news_page.html"))
    dictionary_route = app.router.add_get('/dictionary', lambda r: web.FileResponse("./dictionary_page.html"))
    story_route = app.router.add_get('/story', lambda r: web.FileResponse("./story_page.html"))
    dictionary_gestor_route = app.router.add_get('/dictionary-gestor', lambda r: web.FileResponse("./dictionary-gestor.html"))
    dict_data_static = app.router.add_static('/dict-data/', path='./dict-data', name='dictdata')
    dict_translate_route = app.router.add_post('/api/dictionary/translate', dict_translate_handler)
    dict_image_route = app.router.add_post('/api/dictionary/import/image', dict_image_import_handler)
    game_npc_route = app.router.add_post('/api/game/npc', game_npc_handler)
    game_narrate_route = app.router.add_post('/api/game/narrate', game_narrate_handler)
    rooms_get_route = app.router.add_get('/api/rooms', rooms_get_handler)
    rooms_post_route = app.router.add_post('/api/rooms', rooms_post_handler)
    rooms_delete_route = app.router.add_delete('/api/rooms/{room_id}', rooms_delete_handler)
    cors.add(assistant_route)
    cors.add(news_route)
    cors.add(dictionary_route)
    cors.add(story_route)
    cors.add(dictionary_gestor_route)
    cors.add(dict_translate_route)
    cors.add(dict_image_route)
    cors.add(rooms_get_route)
    cors.add(rooms_post_route)
    cors.add(rooms_delete_route)

    from ideas_routes import register_ideas_routes
    register_ideas_routes(app, cors=cors)
    from study_routes import register_study_routes
    register_study_routes(app)

    from charts_routes import register_charts_routes
    register_charts_routes(app, cors=cors)
    from library_routes import register_library_routes
    register_library_routes(app, cors=cors)
    from radio_routes import register_radio_routes
    register_radio_routes(app, cors=cors)
    app.router.add_get('/widgets', lambda r: web.FileResponse('./widgets_page.html'))
    app.router.add_get('/radio-bg', lambda r: web.FileResponse('./radio_bg.html'))

    from iex_routes import register_iex_routes
    register_iex_routes(app, cors=cors)

    from assistant_routes import register_assistant_routes
    register_assistant_routes(app, cors=cors)

    # ─── Agentes de sección y reunión del Puente ──────────────────────
    from agents_routes import register_agents_routes
    register_agents_routes(app, cors=cors)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '0.0.0.0', 8081)
    await site.start()
    print("🎵 Audio server running at http://localhost:8081")
    print("   WebSocket: ws://localhost:8081/ws")
    print("   HTTP API:  http://localhost:8081/api/audio")
    print("   Voice API: http://localhost:8081/api/voice")
    print("   Personas:  http://localhost:8081/api/personas")
    print("   TTS Prev:  http://localhost:8081/api/tts-preview")
    return runner
# For direct import by bot.py
audio_server_runner = None

async def init_audio_server():
    """Called by bot.py - server runs externally, just verify it's up."""
    # Audio server runs as separate process; we just log that it's expected to be running
    import aiohttp
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get('http://localhost:8081/health', timeout=aiohttp.ClientTimeout(total=2)) as resp:
                if resp.status == 200:
                    logger.info("🔊 Audio server confirmed running at http://localhost:8081")
                else:
                    logger.warning("⚠️ Audio server responded but not healthy")
    except Exception as e:
        logger.warning(f"⚠️ Audio server not reachable at localhost:8081: {e}")
        logger.info("   Start it with: python audio_server.py")

async def send_audio_to_browsers(audio_bytes: bytes, agent_name: str, text: str = ""):
    await broadcast_audio(audio_bytes, agent_name, text=text)


if __name__ == "__main__":
    async def main():
        runner = await start_audio_server()
        try:
            await asyncio.Event().wait()  # run forever
        finally:
            await runner.cleanup()
    
    asyncio.run(main())