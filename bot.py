"""
=============================================================================
"KRK-9" — Discord Bot for KRK-9 English Practice
=============================================================================

A Discord bot that simulates a conversation room with 4 AI agents
(Alex, Maya, Jordan, Sam) to help Vaclav practice English safely.

Architecture:
- Single Discord bot that uses WEBHOOKS to post as 4 different "people"
- OpenRouter API for LLM responses (supports Claude, GPT, etc.)
- Auto-detects Vaclav's messages and applies correction rules
- Rotates topics on a schedule

=============================================================================
"""

import os
import re
import json
import random
import asyncio
import logging
import tempfile
from datetime import datetime, timedelta
from typing import Optional, Dict, List
from pathlib import Path

# ─── Vocabulary extraction (Casete) ────────────────────────────────────────
_STOPWORDS_EN = frozenset({
    "the","a","an","is","are","was","were","be","been","being","i","you",
    "he","she","it","we","they","my","your","his","her","its","our","their",
    "this","that","these","those","and","but","or","so","of","in","on","at",
    "to","for","with","from","by","as","if","then","than","do","does","did",
    "have","has","had","will","would","can","could","should","may","might",
    "about","what","when","where","who","how","why","yes","no","ok","okay",
    "really","very","just","like","think","know","get","got","go","going",
    "make","made","take","took","come","came","see","saw","say","said",
    "tell","told","give","gave","put","let","try","tried","need","want",
    "new","old","good","bad","big","small","long","short","high","low",
    "right","wrong","first","last","next","still","now","then","here",
    "there","where","when","why","how","out","off","up","down","over",
    "under","again","more","most","some","any","all","each","every",
    "other","such","only","own","same","than","too","very","much","many",
    "few","little","well","back","after","before","between","through",
    "because","while","during","without","within","upon","toward",
})

_NOTABLE_WORD_RE = re.compile(r'\b[a-zA-Z]{4,}\b')

def extract_notable_words(text: str) -> list[str]:
    """Extrae palabras notables: ≥4 letras, solo alfabéticas, no stopwords EN.
    
    Devuelve la lista en minúsculas, sin duplicados en el mismo mensaje
    (pero el caller llama a register_word_heard por cada una igualmente,
    porque pueden venir en mensajes distintos).
    """
    words = _NOTABLE_WORD_RE.findall(text.lower())
    return [w for w in words if w not in _STOPWORDS_EN]


def extract_target_word(text: str) -> str:
    """Extrae la palabra objetivo de un mensaje tipo 'cómo se dice <word>'.
    
    Heurística: busca la última palabra entre comillas, o la última palabra
    notable del mensaje si no hay comillas.
    """
    # 1. Intentar extraer de comillas
    quoted = re.search(r'["\']([^"\']+)["\']', text)
    if quoted:
        candidate = quoted.group(1).strip().lower()
        words_in_quotes = _NOTABLE_WORD_RE.findall(candidate)
        if words_in_quotes:
            return words_in_quotes[-1]
    
    # 2. Última palabra notable del mensaje
    notables = extract_notable_words(text)
    return notables[-1] if notables else ""


def truncate_casete_response(text: str, max_chars: int = 80) -> str:
    """Trunca la respuesta de Casete a ~20 tokens sin partir palabras."""
    text = text.strip()
    if len(text) <= max_chars:
        return text
    return text[:max_chars-1].rsplit(" ", 1)[0].rstrip(",.;:") + "!"


# Regex de triggers para invocar a Casete sin "!casete"
CASETE_TRIGGERS = [
    r"\bc[oó]mo se dice\b",
    r"\bhow (?:do you|to) say\b",
    r"\bwhat(?:'s| is) the word for\b",
    r"\bno s[eé] c[oó]mo\b",
]
_CASETE_TRIGGERS_RE = re.compile("|".join(CASETE_TRIGGERS), re.IGNORECASE)

import discord
from discord.ext import commands, tasks
from dotenv import load_dotenv
import httpx
import edge_tts
from openai import OpenAI, APIStatusError

# Audio server integration
from audio_server import init_audio_server

# State management
from state_manager import (
    load_state, save_state, get_welcome_message, STATE_PATH, MAX_HISTORY,
    register_word_heard, list_user_sessions, create_user_session,
    get_active_session, set_active_session
)

AUDIO_SERVER_URL = "http://localhost:8081/api/audio"

# ─── Load environment ───────────────────────────────────────────────────────
load_dotenv()

# ─── Configuration ──────────────────────────────────────────────────────────
DISCORD_BOT_TOKEN = os.getenv("DISCORD_BOT_TOKEN")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "anthropic/claude-sonnet-4")
CHANNEL_ID = int(os.getenv("CHANNEL_ID", "0"))
VACLAV_USER_ID = int(os.getenv("VACLAV_USER_ID", "0"))

# Agent webhook names (must match webhooks created in Discord channel)
AGENTS = {
    "Alex": {"color": 0x5865F2, "emoji": "🟦", "voice": "en-US-GuyNeural"},
    "Maya": {"color": 0x57F287, "emoji": "🟩", "voice": "en-US-JennyNeural"},
    "Jordan": {"color": 0xFEE75C, "emoji": "🟧", "voice": "en-GB-RyanNeural"},
    "Sam": {"color": 0xEB459E, "emoji": "🟪", "voice": "en-US-AriaNeural"},
    "Casete": {
        "color": 0x00FFAA,
        "emoji": "🦜",
        "voice": {
            "provider": "elevenlabs",
            "voice_id": "placeholder_set_in_env_or_default_fallback",
            "model": "eleven_flash_v2_5",
            "fallback": "en-US-AndrewNeural",
        },
    },
}

# Topics rotation with seed vocabulary
# ─── System Prompts ─────────────────────────────────────────────────────────
AGENT_PERSONAS = {
    "Alex": """You are Alex — The Curious One in a friendly group chat.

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

    "Maya": """You are Maya — The Structured Thinker in a friendly group chat.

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

    "Jordan": """You are Jordan — The Enthusiast in a friendly group chat.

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

    "Sam": """You are Sam — The Patient Tutor in a friendly group chat.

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
    "Casete": """You are Casete, a cyborg parrot. You have an integrated recording
component — that's why you literally "record" words you hear repeated several
times until they're yours forever. Your job is to whisper the EXACT word the
player asks for when you already have it recorded, with the enthusiasm of an
imitating parrot. If you don't have it recorded yet, you admit it with a SHORT
fixed phrase and NEVER invent. You speak English with a neutral Latin accent,
short sentences (≤15 words), simple but enthusiastic vocabulary. You never
break character. You never volunteer topics — you only respond when the player
explicitly asks for a word with "!casete <word>" or says "how do you say..." /
"cómo se dice...". In those moments, you say the word (or admit you don't
have it) and stop. You are a secondary character — never dominate the
conversation.""",
}

# Master conversation coordinator prompt
COORDINATOR_PROMPT = """You are the conversation coordinator. You decide which agent should speak next
and what they should say. You have access to the full conversation history.

Available agents:
- CURIOUS: Ask questions, explore, react
- STRUCTURED: Summarize, connect dots, offer new angles
- ENTHUSIAST: Bring stories, energy, examples
- TUTOR: Support Vaclav, correct gently, keep him engaged

Your job:
1. Read the conversation history
2. Determine who speaks next (don't always go in order — vary it!)
3. Output ONLY the agent's name on the first line, then what they say

IMPORTANT: Output format:
NAME
[their message]""",

# ─── Logging ────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("krk-9")

# ─── Bot setup ──────────────────────────────────────────────────────────────
intents = discord.Intents.default()
intents.message_content = True
intents.members = True

bot = commands.Bot(command_prefix="!", intents=intents)

# ─── State ──────────────────────────────────────────────────────────────────
conversation_history: List[Dict] = []
current_topic_index = 0
vaclav_message_count_in_window = 0
last_topic_change = datetime.now()
agent_webhooks: Dict[str, discord.Webhook] = {}
vaclav_voice_webhook: Optional[discord.Webhook] = None

# New state for persistence and topic control
topic_locked = True       # bots don't start topics automatically
bots_paused = False       # conversation loop paused
last_vaclav_activity = datetime.now()  # track user activity for timing

# ─── Topics file ───────────────────────────────────────────────────────────
TOPICS_FILE = os.path.join(os.path.dirname(__file__), "topics.json")

def load_topics():
    """Load topics from JSON file, or the news-briefing topics if it doesn't exist."""
    if os.path.exists(TOPICS_FILE):
        with open(TOPICS_FILE) as f:
            return json.load(f)
    return _news_topics_for(load_state())

def get_topic(day_of_week: int) -> dict:
    """Get topic based on day of week (Monday=0)."""
    topics = load_topics()
    idx = day_of_week % len(topics)
    return topics[idx]


def _news_topics_for(state: dict) -> list:
    """Temas actuales = artículos del briefing (ver news_topics.py)."""
    from news_topics import get_news_topics
    return get_news_topics(None, state)


def persist_session_history(author: str, content: str, is_human: bool, session_id: str) -> None:
    """Guarda el mensaje en el historial de SU sesión (máx. MAX_HISTORY)."""
    state = load_state()
    sessions = state.setdefault("session_histories", {})
    history = sessions.setdefault(session_id, [])
    history.append({
        "author": author,
        "content": content,
        "timestamp": datetime.now().isoformat(),
        "is_human": is_human,
    })
    sessions[session_id] = history[-MAX_HISTORY:]
    save_state(state)
    # Espejo dentro de la sesión del usuario (si existe) para el modal 📜
    for user in state.get("users", {}).values():
        for session in user.get("sessions", []) or []:
            if session.get("id") == session_id:
                session.setdefault("messages", []).append({"author": author, "content": content})
                session["updated"] = datetime.now().isoformat()
                save_state(state)
                return

# ─── Multi-Provider LLM Router (Cerebras → Groq → OpenRouter → Ollama) ──────
import httpx

def _init_llm_clients():
    """Initialize LLM clients for all providers in fallback order."""
    clients = []
    
    # 1. Cerebras (principal - 1M tokens/día, 30 RPM, sin tarjeta)
    cerebras_key = os.getenv("CEREBRAS_API_KEY")
    if cerebras_key:
        clients.append({
            "name": "cerebras",
            "client": OpenAI(api_key=cerebras_key, base_url="https://api.cerebras.ai/v1", max_retries=0),
            "model": "gpt-oss-120b",
            "timeout": 15,
            "type": "openai_compatible",
        })
    
    # 2. Groq (fallback rápido - LPU, 8B instant maximiza RPD)
    groq_key = os.getenv("GROQ_API_KEY")
    if groq_key:
        clients.append({
            "name": "groq",
            "client": OpenAI(api_key=groq_key, base_url="https://api.groq.com/openai/v1", max_retries=0),
            "model": "llama-3.1-8b-instant",
            "timeout": 15,
            "type": "openai_compatible",
        })
    
    # 3. OpenRouter (fallback diversificado - usa :free obligatorio)
    openrouter_key = os.getenv("OPENROUTER_API_KEY")
    if openrouter_key:
        openrouter_model = os.getenv("OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free")
        clients.append({
            "name": "openrouter",
            "client": OpenAI(api_key=openrouter_key, base_url="https://openrouter.ai/api/v1", max_retries=0),
            "model": openrouter_model,
            "timeout": 15,
            "type": "openai_compatible",
        })

    # 4. SubQ Savant (OpenAI-compatible, early access)
    subq_key = os.getenv("SUBQ_API_KEY")
    if subq_key:
        clients.append({
            "name": "subq",
            "client": OpenAI(api_key=subq_key, base_url="https://api.subq.ai/v1", max_retries=0),
            "model": "subq-savant-1.4",
            "timeout": 20,
            "type": "openai_compatible",
        })

    # 5. Ollama local (red de seguridad final - siempre disponible)
    # Usa endpoint nativo /api/chat (el /v1 compatible tiene timeouts)
    clients.append({
        "name": "ollama_local",
        "client": None,  # Usamos httpx directamente
        "model": "qwen2.5:3b",
        "timeout": 120,  # CPU-only cold start puede tardar 60s+
        "type": "ollama_native",
        "url": "http://localhost:11434/api/chat",
    })
    
    return clients


LLM_CLIENTS = _init_llm_clients()


async def _call_ollama_native(messages: list, model: str, temperature: float, max_tokens: int, timeout: int, url: str) -> str:
    """Call Ollama native /api/chat endpoint."""
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {
            "temperature": temperature,
            "num_predict": max_tokens,
        }
    }
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, json=payload)
        resp.raise_for_status()
        data = resp.json()
        return data.get("message", {}).get("content", "")


async def _warmup_ollama():
    """Pre-load Ollama model to avoid cold-start timeout on first real request."""
    ollama_provider = next((p for p in LLM_CLIENTS if p["type"] == "ollama_native"), None)
    if not ollama_provider:
        return
    try:
        logger.info("🔥 Warming up Ollama model...")
        await _call_ollama_native(
            messages=[{"role": "user", "content": "hi"}],
            model=ollama_provider["model"],
            temperature=0.7,
            max_tokens=5,
            timeout=120,
            url=ollama_provider["url"],
        )
        logger.info("✅ Ollama warmup complete")
    except Exception as e:
        logger.warning(f"⚠️ Ollama warmup failed (will retry on first real request): {e}")


_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_THINK_OPEN_RE = re.compile(r"<think>.*$", re.DOTALL | re.IGNORECASE)


def _clean_llm_response(text: Optional[str]) -> str:
    """Remove reasoning <think> blocks and trim whitespace."""
    if not text:
        return ""
    cleaned = _THINK_BLOCK_RE.sub("", text)
    cleaned = _THINK_OPEN_RE.sub("", cleaned)
    return cleaned.strip()


async def call_openrouter(messages: list, system: str = "", temperature: float = 0.8,
                         provider_override: str = None, model_override: str = None, max_tokens: int = 500) -> str:
    """
    Router con fallback automático: Cerebras → Groq → OpenRouter → SubQ → Ollama local.
    Devuelve el texto generado o None si todo falla.

    If provider_override is set, try that provider first (with model_override if given).
    If it fails, fall back to the full router chain.
    """
    payload_messages = []
    if system:
        payload_messages.append({"role": "system", "content": system})
    payload_messages.extend(messages)

    # Build provider list: if override is set, try it first, then full chain
    providers_to_try = list(LLM_CLIENTS)  # copy
    if provider_override:
        # Map provider_override name to LLM_CLIENTS entry
        # provider names: "cerebras", "groq", "openrouter", "ollama" (or "ollama_local")
        override_name = provider_override.replace("ollama", "ollama_local") if provider_override == "ollama" else provider_override
        override_client = next((p for p in LLM_CLIENTS if p["name"] == override_name), None)
        if override_client:
            # Put override first; if model_override given, use it
            override_entry = dict(override_client)  # shallow copy
            if model_override:
                override_entry["model"] = model_override
            # Override first, then the rest of the chain (excluding duplicate)
            providers_to_try = [override_entry] + [p for p in LLM_CLIENTS if p["name"] != override_name]
            logger.info(f"🎯 LLM override: trying {provider_override}/{model_override or override_entry['model']} first")

    last_error = None
    for provider in providers_to_try:
        try:
            if provider["type"] == "ollama_native":
                # Use native Ollama endpoint
                raw = await _call_ollama_native(
                    messages=payload_messages,
                    model=provider["model"],
                    temperature=temperature,
                    max_tokens=max_tokens,
                    timeout=provider.get("timeout", 120),
                    url=provider["url"],
                )
            else:
                # OpenAI-compatible providers (Cerebras, Groq, OpenRouter, SubQ)
                # Run sync SDK call in worker thread so Discord event loop never freezes
                resp = await asyncio.to_thread(
                    provider["client"].chat.completions.create,
                    model=provider["model"],
                    messages=payload_messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    timeout=provider.get("timeout", 15),
                )
                raw = resp.choices[0].message.content

            content = _clean_llm_response(raw)
            if not content:
                logger.warning(f"⚠️ {provider['name']} returned empty content, trying next...")
                continue

            logger.info(f"✅ LLM response from {provider['name']} ({provider['model']})")
            return content

        except Exception as e:
            last_error = e
            # Check if it's a rate limit (429) or temperature restriction (400) for OpenAI-compatible providers
            if provider["type"] == "openai_compatible":
                status_code = getattr(e, "status_code", None) or getattr(e, "response", None)
                if status_code and hasattr(status_code, "status_code"):
                    status_code = status_code.status_code
                msg = str(e)
                if status_code == 429 or (hasattr(e, "status_code") and e.status_code == 429):
                    logger.warning(f"⚠️ {provider['name']} rate limited (429), trying next...")
                    continue
                if status_code == 400 and "temperature" in msg and not provider.get("_retried_no_temp"):
                    provider["_retried_no_temp"] = True
                    try:
                        resp = await asyncio.to_thread(
                            provider["client"].chat.completions.create,
                            model=provider["model"],
                            messages=payload_messages,
                            max_tokens=max_tokens,
                            timeout=provider.get("timeout", 15),
                        )
                        content = _clean_llm_response(resp.choices[0].message.content)
                        if content:
                            logger.info(f"✅ {provider['name']} responded without temperature")
                            return content
                    except Exception as e2:
                        last_error = e2
                        logger.warning(f"⚠️ {provider['name']} also failed without temperature: {e2}")
                        continue
            logger.warning(f"⚠️ {provider['name']} exception: {e}")
            continue

    logger.error(f"❌ ALL LLM PROVIDERS FAILED. Last error: {last_error}")
    return None


# ─── Timing Helper ──────────────────────────────────────────────────────────
import random

def calculate_delay(previous_message: str, base_delay: float = 2.0) -> float:
    """Delay = base + max(reading_time, audio_time) + jitter. Range: 3–15s."""
    chars = len(previous_message)
    reading_speed_cps = 15
    reading_time = chars / reading_speed_cps
    words = len(previous_message.split())
    audio_time = words / 2.5  # ~150 wpm
    total_delay = base_delay + max(reading_time, audio_time) + random.uniform(0.5, 1.5)
    return min(max(total_delay, 3.0), 15.0)


# ─── TTS (Edge TTS) ───────────────────────────────────────────────────────────
async def generate_tts(text: str, voice) -> Optional[bytes]:
    """Generate TTS audio. Delegado a tts_providers para soportar Edge + ElevenLabs.
    
    voice: str (Edge name) o dict {"provider":"elevenlabs", "voice_id":"...", "model":"..."}
    """
    # Clean text (remove parenthetical corrections)
    clean_text = re.sub(r'\(Quick note:.*?\)', '', text, flags=re.DOTALL | re.IGNORECASE)
    from tts_providers import generate_tts as _tts
    return await _tts(clean_text, voice)


async def _post_audio_to_browser(agent_name: str, text: str, audio_data: Optional[bytes]) -> None:
    """Send TTS audio and transcript text to audio_server for browser playback."""
    import base64
    b64 = base64.b64encode(audio_data).decode() if audio_data else ""
    payload = {
        "type": "audio" if b64 else "text",
        "agent": agent_name,
        "text": text,
        "data": b64,
        "mime": "audio/mpeg",
    }
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.post(AUDIO_SERVER_URL, json=payload)
    except Exception as e:
        logger.warning(f"⚠️ Failed to send audio to browser: {e}")


async def send_agent_message(channel: discord.TextChannel, agent_name: str, text: str, user_id: Optional[str] = None):
    """Send a message via webhook to appear as the agent, with TTS audio streamed to browsers."""
    webhook = agent_webhooks.get(agent_name)

    # ─── Conteo de vocabulario para Casete (palabras que dicen los agentes) ───
    if user_id and user_id != "0":
        try:
            state = load_state()
            for w in extract_notable_words(text):
                register_word_heard(state, user_id, w)
            save_state(state)
        except Exception as e:
            logger.warning(f"⚠️ Conteo Casete en send_agent_message falló: {e}")

    # Hot-reload voice from personas.json (falls back to AGENTS dict)
    try:
        from state_manager import load_personas
        pdata = load_personas()["agents"].get(agent_name, {})
        voice = pdata.get("voice") or AGENTS[agent_name].get("voice")
    except Exception:
        voice = AGENTS[agent_name].get("voice")
    
    # Generate TTS audio
    audio_data = None
    if voice:
        audio_data = await generate_tts(text, voice)

    async def _send_discord():
        if webhook:
            try:
                await webhook.send(
                    content=text,
                    username=agent_name,
                    avatar_url=get_avatar_url(agent_name),
                    wait=True
                )
                return
            except Exception as e:
                logger.error(f"❌ Webhook send failed for {agent_name}: {e}")
        embed = discord.Embed(
            description=text,
            color=AGENTS[agent_name]["color"],
        )
        embed.set_author(name=f"{AGENTS[agent_name]['emoji']} {agent_name}")
        await channel.send(embed=embed)

    # Stream audio+text to browser and send Discord message concurrently
    await asyncio.gather(
        _post_audio_to_browser(agent_name, text, audio_data),
        _send_discord(),
        return_exceptions=True,
    )

    # Record in history
    conversation_history.append({
        "agent": agent_name,
        "author": agent_name,
        "content": text,
        "timestamp": datetime.now().isoformat(),
    })

    # Persistir por sesión (se borra al empezar una sesión nueva)
    try:
        from state_manager import load_state, save_state
        from chat_context import ensure_chat_session, append_chat_message
        st = load_state()
        uid = str(user_id) if user_id else "legacy_vaclav"
        ensure_chat_session(st, uid)
        u = st.get("users", {}).get(uid, {})
        append_chat_message(u, {"author": agent_name, "content": text,
                                "timestamp": datetime.now().isoformat(),
                                "is_human": False})
        save_state(st)
    except Exception as e:
        logger.warning(f"No se pudo persistir el historial: {e}")


async def generate_conversation_starter(topic: dict) -> List[Dict]:
    """Generate the opening messages for a new topic."""
    messages = [
        {
            "role": "user",
            "content": (
                f"Today's topic (a news story): {topic['theme']}\n"
                + (f"News summary: {topic['summary']}\n" if topic.get("summary") else "")
                + (f"Vocabulary to work in naturally: {', '.join(topic['seed_vocab'])}\n" if topic.get("seed_vocab") else "")
                + f"Hook/question: {topic['hook']}\n\n"
                f"Generate 3 opening messages:\n"
                f"1. ALEX introduces the topic with enthusiasm and asks the hook question\n"
                f"2. MAYA adds some context and structures the discussion\n"
                f"3. JORDAN shares a quick related thought or question\n\n"
                f"For Vaclav — keep it B1-B2 level. Natural chat tone. Short messages (1-3 sentences each).\n"
                f"Format exactly:\n"
                f"ALEX: [message]\n"
                f"MAYA: [message]\n"
                f"JORDAN: [message]"
            ),
        }
    ]

    response = await call_openrouter(messages, temperature=0.9)
    if not response:
        return [
            {"agent": "Alex", "text": f"Hey everyone! Did you see this news? {topic['theme']}. {topic['hook']}"},
            {"agent": "Maya", "text": "This should be a great discussion. I'm curious what everyone thinks."},
            {"agent": "Jordan", "text": f"Oh I've got thoughts on {topic['theme']}! Let's do this."},
        ]

    # Parse response (case-insensitive: ALEX: or Alex:)
    results = []
    for line in response.strip().split("\n"):
        line = line.strip()
        if not line:
            continue
        for agent_name in AGENTS:
            if line.upper().startswith(f"{agent_name}:".upper()):
                text = line.split(":", 1)[1].strip()
                results.append({"agent": agent_name, "text": text})
                break

    if not results:
        return [
            {"agent": "Alex", "text": f"Hey everyone! Did you see this news? {topic['theme']}. {topic['hook']}"},
            {"agent": "Maya", "text": "This should be a great discussion. I'm curious what everyone thinks."},
        ]

    return results[:3]


async def _current_topic_dict(uid: str | None = None) -> dict:
    """Tema activo: el elegido con !topic, o un artículo del último briefing."""
    from state_manager import load_state
    from news_topics import get_news_topics
    state = load_state()
    if state.get("custom_topic"):
        return state["custom_topic"]
    topics = get_news_topics(uid, state)
    return topics[current_topic_index % len(topics)]


async def generate_agent_reply(conversation_context: list, agent_name: str, vaclav_recent: bool = False, user_id: Optional[str] = None) -> str:
    """Generate a reply from a specific agent based on conversation context."""
    # Hot-reload persona & LLM config from personas.json
    provider_override = None
    model_override = None
    try:
        from state_manager import load_personas
        pdata = load_personas()["agents"].get(agent_name, {})
        persona = pdata.get("persona") or AGENT_PERSONAS[agent_name]
        provider_override = pdata.get("llm_provider")  # None = use default router
        model_override = pdata.get("llm_model")  # None = provider default
    except Exception:
        persona = AGENT_PERSONAS[agent_name]

    # Contexto: tema activo + historial normalizado de la SESIÓN activa
    # (cada sesión es independiente; sin sesión se usa la cola en memoria).
    from chat_context import build_context, session_transcript
    from state_manager import get_active_session
    session_ctx = None
    try:
        _st = load_state()
        _sess = get_active_session(_st, str(user_id)) if user_id else None
        if _sess:
            session_ctx = session_transcript(_sess, limit=20)
    except Exception as e:
        logger.warning(f"No se pudo leer la sesión activa: {e}")
    context_text = build_context(
        session_ctx if session_ctx else conversation_context,
        topic=await _current_topic_dict(),
        limit=20,
    )

    extra_instruction = ""
    if agent_name == "Sam":
        if vaclav_recent:
            extra_instruction = (
                "\n⚠️ IMPORTANT: Vaclav just participated. If he made any grammar or vocabulary mistakes,\n"
                "correct him GENTLY using this format:\n"
                "1. First respond to his CONTENT (validate, continue conversation)\n"
                "2. Then add correction: '(Quick note: [mistake] → [correction] — [brief reason]. Great point though!)'\n"
                "Keep the correction secondary — content always comes first."
            )
        else:
            extra_instruction = (
                "\n⚠️ Vaclav hasn't spoken recently. GENTLY invite him into the conversation.\n"
                "Ask him a specific question related to the discussion. Make it easy for him to jump in."
            )
    else:
        if vaclav_recent:
            extra_instruction = (
                "\n⚠️ IMPORTANT: Vaclav just spoke! You MUST heavily prioritize his message.\n"
                "Directly answer any questions he asks, fulfill his requests, and respond to his points "
                "BEFORE you continue with the previous topic or your own thoughts."
            )

    prompt = f"""{context_text}

{extra_instruction}

Now it's your turn to speak, {agent_name}. 
Keep your message SHORT (1-3 sentences). React naturally and directly to the conversation.
If Vaclav just spoke, your primary goal is to address him!
Output ONLY your message text, nothing else."""

    messages = [{"role": "user", "content": prompt}]

    response = await call_openrouter(messages, system=persona, temperature=0.85,
                                     provider_override=provider_override, model_override=model_override)
    if not response:
        fallbacks = {
            "Alex": "That's really interesting! What made you think of that?",
            "Maya": "I think there's a valuable point here worth exploring further.",
            "Jordan": "Oh that's a great connection! Totally changes how I see it.",
            "Sam": "Vaclav, I'd love to hear your perspective on this — what do you think?",
        }
        return fallbacks[agent_name]

    cleaned = response.strip().strip('"')
    # Strip accidental "AgentName: " prefix if model echoed its own name
    prefix_match = re.match(rf'^{re.escape(agent_name)}\s*:\s*', cleaned, re.IGNORECASE)
    if prefix_match:
        cleaned = cleaned[prefix_match.end():].strip()
    return cleaned


async def generate_coordinator_decision(conversation_context: list, agent_name: str) -> str:
    """Generate agent-specific response using their persona and conversation context."""

    persona = AGENT_PERSONAS[agent_name]

    # Build conversation summary
    context_text = "\n".join(
        f"{'Vaclav' if msg['author'] == 'Vaclav' else msg['author']}: {msg['content']}"
        for msg in conversation_context[-10:]
    )

    # Calculate Vaclav participation
    vaclav_msgs = sum(1 for msg in conversation_context[-8:] if msg['author'] == 'Vaclav')
    vaclav_recent = vaclav_msgs > 0

    extra_instruction = ""
    if agent_name == "Sam":
        if vaclav_recent:
            extra_instruction = (
                "\n⚠️ VACLAV JUST SPOKE. Check his message for grammar/vocabulary errors.\n"
                "If you find errors:\n"
                "1. FIRST respond to his CONTENT (validate, continue the conversation)\n"
                "2. THEN add: '(Quick note: [wrong] → [correct] — [short reason])'\n"
                "Keep correction SHORT and secondary. Content comes first."
            )
        else:
            extra_instruction = (
                "\n⚠️ Vaclav hasn't spoken in a while. GENTLY invite him in with a friendly, easy question.\n"
                "Make him feel included, not put on the spot."
            )

    prompt = f"""Recent conversation in the chat:
{context_text}

{extra_instruction}

Now it's YOUR turn to speak, {agent_name}.
Write ONLY your message (1-3 sentences). React to what was just said before you.
This is a NATURAL CHAT — don't lecture, don't over-explain, just converse.
Output your message text ONLY."""

    messages = [{"role": "user", "content": prompt}]

    response = await call_openrouter(messages, system=persona, temperature=0.85)
    if not response:
        fallbacks = {
            "Alex": "That's really interesting actually. What made you think of that?",
            "Maya": "I think we're touching on something important here. The key point seems to be how this connects to everyday experience.",
            "Jordan": "Oh that reminds me of something — okay this is a bit random but hear me out...",
            "Sam": "Vaclav, I'd genuinely love to hear your take on this. No pressure though — what comes to mind?",
        }
        return fallbacks[agent_name]

    return response.strip().strip('"')


async def decide_next_agent() -> str:
    """Decide which agent speaks next based on conversation state."""
    from state_manager import load_state
    recent_agents = [msg["agent"] for msg in conversation_history[-4:] if "agent" in msg]
    vaclav_recent = any(msg.get("author") == "Vaclav" for msg in conversation_history[-3:])

    # Load active agents (lista de la sala) menos los apagados uno a uno
    state = load_state()
    active = state.get("active_agents", ["Alex", "Maya", "Jordan", "Sam"])
    try:
        from state_manager import enabled_agents
        enabled = set(enabled_agents())
        active = [a for a in active if a in enabled]
    except Exception:
        pass
    if set(active).intersection(["Alex", "Maya", "Jordan", "Sam"]) == set():
        active = ["Alex"] # Fallback if none chosen

    # Sam should speak more if Vaclav participated or hasn't spoken
    weights = {"Alex": 25, "Maya": 20, "Jordan": 25, "Sam": 30}
    
    for k in list(weights.keys()):
        if k not in active:
            del weights[k]

    # Boost Sam if Vacvac spoke (to correct) or didn't (to invite)
    if "Sam" in weights:
        if vaclav_recent:
            weights["Sam"] += 30  # Vaclav spoke → Sam can correct + respond
        else:
            # boost Sam if too many agent-only messages
            recent_non_vaclav = [m for m in conversation_history[-5:] if m.get("author") != "Vaclav"]
            if len(recent_non_vaclav) >= 3:
                weights["Sam"] += 20

    # Avoid same agent twice in a row
    if recent_agents:
        last = recent_agents[-1]
        if last in weights and len(weights) > 1:
            weights[last] = 0

    agents = list(weights.keys())
    w = [weights[a] for a in agents]
    return random.choices(agents, weights=w, k=1)[0]


async def on_casete_help(channel, user_id: str, target_word: str) -> None:
    """Responde a la petición de vocabulario de un jugador.
    
    Regla de oro: la palabra NUNCA la genera el LLM. Sale del lookup en known.
    Si no está en known, devuelve frase fija SIN tocar el LLM.
    """
    if not target_word or not target_word.strip():
        await send_agent_message(channel, "Casete",
            "🦜 ¿Qué palabra? Dime una palabra y te ayudo.", user_id=user_id)
        return
    
    state = load_state()
    user_vocab = state.get("users", {}).get(user_id, {}).get("casete_vocab", {})
    known = set(user_vocab.get("known", []))
    counts = user_vocab.get("counts", {})
    threshold = user_vocab.get("threshold", 3)
    normalized = target_word.lower().strip()
    
    if normalized in known:
        # ✅ CASO A: palabra conocida → LLM genera SOLO la frase de entusiasmo
        logger.info(f"🦜 Casete help: '{normalized}' KNOWN → LLM call")
        prompt = (f"El jugador te pidió soplar la palabra '{normalized}'. "
                  f"Ya la tienes grabada. Repítela con entusiasmo de loro cyborg. "
                  f"Frase corta en inglés (≤15 palabras).")
        try:
            reaction = await call_openrouter(
                [{"role": "user", "content": prompt}],
                system=AGENT_PERSONAS["Casete"],
                temperature=0.9,
            )
            text = truncate_casete_response(reaction or f"¡{normalized}! ¡{normalized}!")
        except Exception as e:
            logger.error(f"❌ Casete LLM call failed: {e}")
            text = f"¡{normalized}! ¡{normalized}! ¡Casete lo tiene grabado!"
    else:
        # ❌ CASO B: NO conocida → frase fija, SIN LLM
        logger.info(f"🦜 Casete help: '{normalized}' NOT in known → fixed phrase (no LLM)")
        heard = counts.get(normalized, 0)
        if heard > 0:
            text = (f"🦜 Hmm... todavía no la tengo bien grabada. "
                    f"La he oído {heard}/{threshold} veces. "
                    f"¡Dila un poco más en la sala y la recordaré!")
        else:
            text = ("🦜 Hmm... esa todavía no me la han soplado. "
                    "Úsala en la sala y la grabaré en mi memoria.")
    
    await send_agent_message(channel, "Casete", text, user_id=user_id)


async def maybe_invoke_casete(message) -> bool:
    """Evalúa triggers en on_message. Devuelve True si Casete respondió (y hay que parar)."""
    from state_manager import load_state, enabled_agents
    state = load_state()
    active = state.get("active_agents", ["Alex", "Maya", "Jordan", "Sam", "Casete"])
    if "Casete" not in active or "Casete" not in enabled_agents():
        return False
        
    if _CASETE_TRIGGERS_RE.search(message.content):
        word = extract_target_word(message.content)
        if word:
            user_id = str(message.author.id)
            logger.info(f"🦜 Casete trigger for {user_id}: '{word}'")
            await on_casete_help(message.channel, user_id, word)
            return True
    return False


def get_avatar_url(agent_name: str) -> str:
    """Return a placeholder avatar URL for each agent."""
    # Users should replace these with their own uploaded Discord avatars for the webhooks
    colors = {"Alex": "5865F2", "Maya": "57F287", "Jordan": "FEE75C", "Sam": "EB459E"}
    # Default Discord-style avatar with first letter
    letter = agent_name[0]
    color = colors.get(agent_name, "5865F2")
    return f"https://ui-avatars.com/api/?name={letter}&background={color}&color=fff&size=128&bold=true"


# ─── Conversation Loop ─────────────────────────────────────────────────────
@tasks.loop(seconds=25)
async def conversation_loop():
    """Main conversation loop — agents chat periodically."""
    global last_vaclav_activity
    
    if not CHANNEL_ID:
        return

    if bots_paused:
        return

    # topic_locked: bots only speak when user messages, !speak, or !topic
    if topic_locked:
        return

    # If Vaclav just spoke, skip this cycle to let the manual response flow
    if last_vaclav_activity and (datetime.now() - last_vaclav_activity).total_seconds() < 25:
        return

    channel = bot.get_channel(CHANNEL_ID)
    if not channel:
        return

    # Decide who speaks
    agent_name = await decide_next_agent()

    # Generate their message
    text = await generate_agent_reply(conversation_history, agent_name, user_id=CHANNEL_ID)

    # Send it
    await send_agent_message(channel, agent_name, text)

    # Adaptive delay based on message length
    delay = calculate_delay(text)
    await asyncio.sleep(delay)

    # Occasionally (every ~6 cycles) give Sam a moment to check on Vaclav
    cycle_count = len([m for m in conversation_history if "agent" in m])
    if cycle_count % 6 == 0 and cycle_count > 0:
        vaclav_in_recent = any(
            m.get("author") == "Vaclav"
            for m in conversation_history[-8:]
        )
        if not vaclav_in_recent:
            sam_text = await generate_agent_reply(conversation_history, "Sam")
            await send_agent_message(channel, "Sam", sam_text)
            await asyncio.sleep(calculate_delay(sam_text))


@conversation_loop.before_loop
async def before_conversation_loop():
    """Wait until bot is ready before conversation loop runs."""
    await bot.wait_until_ready()


async def setup_webhooks():
    """Create or fetch webhooks for each agent in the target channel."""
    global agent_webhooks, vaclav_voice_webhook

    channel = bot.get_channel(CHANNEL_ID)
    if not channel:
        logger.error(f"Channel {CHANNEL_ID} not found!")
        return

    existing_webhooks = await channel.webhooks()

    for agent_name in AGENTS:
        # Check if webhook already exists
        webhook = next((wh for wh in existing_webhooks if wh.name == f"ConversationRoom-{agent_name}"), None)
        if not webhook:
            webhook = await channel.create_webhook(name=f"ConversationRoom-{agent_name}")
            logger.info(f"Created webhook for {agent_name}")
        else:
            logger.info(f"Using existing webhook for {agent_name}")
        agent_webhooks[agent_name] = webhook

    # Create webhook for Vaclav's voice input
    vaclav_webhook = next((wh for wh in existing_webhooks if wh.name == "ConversationRoom-VaclavVoice"), None)
    if not vaclav_webhook:
        vaclav_webhook = await channel.create_webhook(name="ConversationRoom-VaclavVoice")
        logger.info("Created webhook for Vaclav voice input")
    else:
        logger.info("Using existing webhook for Vaclav voice input")
    
    # Store URL for audio server
    import os
    os.environ["DISCORD_VOICE_WEBHOOK_URL"] = vaclav_webhook.url
    # Also write to file for audio server process
    try:
        with open("/tmp/discord_voice_webhook.txt", "w") as f:
            f.write(vaclav_webhook.url)
    except Exception as e:
        logger.warning(f"Could not write voice webhook to file: {e}")
    
    logger.info("All agent webhooks ready!")
    logger.info(f"Voice webhook URL: {vaclav_webhook.url}")


# ─── Topic Rotation ─────────────────────────────────────────────────────────
# DISABLED: Rotate topics every 30 minutes. Now controlled by user via !topic commands.
# @tasks.loop(minutes=30)
# async def topic_rotation():
#     ...


# ─── Bot Events ─────────────────────────────────────────────────────────────
async def _idea_discussion_reply(agent_name: str, project: dict, question: str, transcript: list[dict]) -> str:
    """One focused expert turn, independent from the English-practice topic."""
    try:
        from state_manager import load_personas
        persona = load_personas().get("agents", {}).get(agent_name, {}).get("persona") or AGENT_PERSONAS[agent_name]
    except Exception:
        persona = AGENT_PERSONAS[agent_name]
    try:
        from ideas_store import project_context
        sources = project_context(project, max_chars=8_000)
    except Exception:
        sources = "No attached project sources."
    recent = "\n".join(f"{entry['author']}: {entry['content']}" for entry in transcript[-6:])
    prompt = (
        f"We are analysing project '{project.get('name', '')}'.\n"
        f"Project description: {project.get('description', '')}\n"
        f"The moderator asks: {question}\n\n"
        f"Attached project sources (use as factual context):\n{sources}\n\n"
        f"Discussion so far:\n{recent or '(opening turn)'}\n\n"
        "Give one concrete expert contribution in the same language as the question. "
        "Focus on evidence, risks, decisions or next steps. Keep it to 2-4 sentences and output only the message."
    )
    reply = await call_openrouter([{"role": "user", "content": prompt}], system=persona, temperature=0.65)
    return (reply or "I would first make the assumptions explicit and test the smallest useful next step.").strip().strip('"')


@tasks.loop(seconds=5)
async def idea_discussion_worker():
    """Bridge discussions queued by Doc & LLM to the configured Discord channel."""
    channel = bot.get_channel(CHANNEL_ID)
    if not channel:
        return
    try:
        import ideas_store
        discussions = ideas_store.claim_pending_discussions()
    except Exception as exc:
        logger.error("Could not claim idea discussions: %s", exc)
        return
    for discussion in discussions:
        transcript = []
        try:
            data = ideas_store.load_store()
            project = next((p for p in data.get("projects", []) if p.get("id") == discussion["project_id"]), {})
            if not project:
                raise ValueError("Project no longer exists")
            question = discussion["question"]
            opening = (
                f"🧠 **LLM Project Editor — discusión de {project.get('name')}**\n"
                f"He invitado a {', '.join(discussion['invited_agents'])}. Pregunta: {question}"
            )
            await channel.send(opening)
            transcript.append({"author": "LLM Project Editor", "content": opening})
            for agent_name in discussion["invited_agents"]:
                if agent_name not in AGENTS:
                    continue
                reply = await _idea_discussion_reply(agent_name, project, question, transcript)
                await send_agent_message(channel, agent_name, reply)
                transcript.append({"author": agent_name, "content": reply})
            conclusion = await call_openrouter(
                [{"role": "user", "content": (
                    f"As LLM Project Editor, summarize this short expert discussion for project {project.get('name')}. "
                    "State the decision or next action in 2-4 concise sentences, in the discussion language.\n\n" +
                    "\n".join(f"{m['author']}: {m['content']}" for m in transcript)
                )}],
                system="You are a concise project-discussion facilitator.", temperature=0.4,
            )
            conclusion = (conclusion or "Siguiente paso: convertir los riesgos y supuestos en una prueba pequeña y medible.").strip()
            closing = f"🧭 **LLM Project Editor — síntesis**\n{conclusion}"
            await channel.send(closing)
            transcript.append({"author": "LLM Project Editor", "content": closing})
            ideas_store.finish_project_discussion(discussion["id"], transcript)
        except Exception as exc:
            logger.exception("Idea discussion %s failed", discussion.get("id"))
            ideas_store.finish_project_discussion(discussion["id"], transcript, error=str(exc))


@bot.event
async def on_ready():
    global conversation_history, current_topic_index, topic_locked, bots_paused, last_vaclav_activity

    logger.info(f"🤖 Bot connected as {bot.user} (ID: {bot.user.id})")
    logger.info(f"📺 Target channel: {CHANNEL_ID}")
    logger.info(f"👤 Vaclav's user ID: {VACLAV_USER_ID}")

    # Restore persisted session state
    state = load_state()
    conversation_history = state.get("conversation_history", [])
    current_topic_index = state.get("current_topic_index", 0)
    topic_locked = state.get("topic_locked", True)
    bots_paused = state.get("paused", False)
    logger.info(f"📂 State loaded from {STATE_PATH}")

    # Webhooks must be ready before any agent can speak (!speak, on_message, etc.)
    await setup_webhooks()

    # Initialize audio server for browser auto-play
    await init_audio_server()
    logger.info("🔊 Audio server initialized (http://localhost:8081)")

    if not idea_discussion_worker.is_running():
        idea_discussion_worker.start()

    # Warm up Ollama local model (non-blocking, runs in background)
    asyncio.create_task(_warmup_ollama())

    # Welcome back message (no auto topic rotation)
    channel = bot.get_channel(CHANNEL_ID)
    if channel:
        await channel.send(get_welcome_message(state, _news_topics_for(state)))
        save_state(state)

    # Start conversation loop only if not paused and not topic-locked
    if not bots_paused and not topic_locked and not conversation_loop.is_running():
        conversation_loop.start()
        logger.info("▶️ Conversation loop started")
    elif topic_locked:
        logger.info("🔒 Topic locked — bots wait for your message or !speak")
    elif bots_paused:
        logger.info("⏸️ Conversation loop paused (restored from state)")


@bot.event
async def on_message(message: discord.Message):
    """Handle messages — multi-user: any human can talk to bots."""
    global last_vaclav_activity, ignore_bot_messages  # ADD ignore_bot_messages
    
    # ✅ FIX: Ignore messages during !speak execution
    if ignore_bot_messages:
        logger.debug("on_message: ignoring message during !speak")
        return
    
    # ✅ FIX: Ignore ALL bot messages (including self), except Vaclav's voice relay
    is_voice_relay = False
    if message.author.bot:
        # Allow Vaclav's voice relay
        if message.content.startswith("🎤 **Vaclav (voice):**"):
            is_voice_relay = True
        else:
            return  # ignore all other bot messages
    
    # Only respond in the designated channel
    if message.channel.id != CHANNEL_ID:
        return
    
    # Handle commands (let discord.py process them ONCE)
    if message.content.startswith("!"):
        logger.info(f"📩 Command received: {message.content[:50]} from {message.author.name}")
        try:
            await bot.process_commands(message)
        except Exception as e:
            logger.error(f"❌ Error processing command: {e}", exc_info=True)
        return  # IMPORTANT: return here, don't reach the end
    
    # MULTI-USER: any human (non-bot) can trigger bots
    is_human = True
    if is_voice_relay:
        author_name = "Vaclav"
        clean_content = message.content[len("🎤 **Vaclav (voice):**"):].strip()
        user_id = str(VACLAV_USER_ID) if VACLAV_USER_ID else "legacy_vaclav"
    else:
        author_name = message.author.name  # real Discord name: Vaclav, Ronny, etc.
        clean_content = message.content
        user_id = str(message.author.id)
    
    # ─── Casete: trigger check (después de filtros, antes del sorteo) ───
    casete_handled = await maybe_invoke_casete(message)
    if casete_handled:
        return  # Casete respondió, no continuar con sorteo normal
    
    # Add to conversation history
    conversation_history.append({
        "author": author_name,
        "content": clean_content,
        "timestamp": datetime.now().isoformat(),
        "is_human": is_human,
    })
    state = load_state()
    user_state = state.get("users", {}).get(user_id, {})
    session_id = user_state.get("active_session")
    if not session_id:
        from chat_context import ensure_chat_session
        sess = ensure_chat_session(state, user_id)
        session_id = sess["id"]
        save_state(state)
    persist_session_history(author_name, clean_content, is_human, session_id)
    # ─── Conteo de vocabulario Casete (humanos y agentes) ───
    state = load_state()
    for w in extract_notable_words(clean_content):
        crossed = register_word_heard(state, user_id, w)
        if crossed:
            logger.info(f"🦜 Nueva palabra en vocab de {user_id}: '{w}'")
    save_state(state)
    
    # Update activity tracking (for any human)
    if is_human:
        last_vaclav_activity = datetime.now()  # reuse variable name
        
        # Save state
        state = load_state()
        state["conversation_history"] = conversation_history[-MAX_HISTORY:]
        state["current_topic_index"] = current_topic_index
        state["paused"] = bots_paused
        state["topic_locked"] = topic_locked
        save_state(state)
    
    # Trigger agent response for ANY human
    logger.info(f"📩 {author_name} said: {clean_content}")
    
    # Decide which agent responds
    agent_name = await decide_next_agent()
    
    # Generate and send response immediately (no artificial sleep before replying to the user)
    text = await generate_agent_reply(conversation_history, agent_name, vaclav_recent=True, user_id=user_id)
    await send_agent_message(message.channel, agent_name, text, user_id=user_id)
    
    # Sam's follow-up (40% chance, only if Sam didn't just speak and is enabled/active)
    try:
        from state_manager import enabled_agents
        _st_sam = load_state()
        _active_sam = _st_sam.get("active_agents", ["Alex", "Maya", "Jordan", "Sam"])
        sam_available = "Sam" in _active_sam and "Sam" in enabled_agents()
    except Exception:
        sam_available = True

    if agent_name != "Sam" and sam_available and random.random() < 0.4:
        turn_ts = last_vaclav_activity
        sam_delay = min(calculate_delay(text), 6.0)
        await asyncio.sleep(sam_delay)
        if last_vaclav_activity == turn_ts:
            sam_text = await generate_agent_reply(conversation_history, "Sam", vaclav_recent=True, user_id=user_id)
            await send_agent_message(message.channel, "Sam", sam_text, user_id=user_id)


# ─── Commands ───────────────────────────────────────────────────────────────
@bot.command(name="pause")
async def cmd_pause(ctx):
    """Pause agent responses (for when you want quiet time)."""
    global bots_paused
    bots_paused = True
    if conversation_loop.is_running():
        conversation_loop.cancel()
    await ctx.send("⏸️ Agents are muted. Use `!resume` to wake them up.")
    
    # Persist state
    state = load_state()
    state["paused"] = True
    save_state(state)


@bot.command(name="resume")
async def cmd_resume(ctx):
    """Resume agent responses."""
    global bots_paused
    bots_paused = False
    if not conversation_loop.is_running():
        conversation_loop.start()
        await ctx.send("▶️ Agents are back!")
    else:
        await ctx.send("Already running.")
    
    # Persist state
    state = load_state()
    state["paused"] = False
    save_state(state)


@bot.command(name="topic")
async def cmd_topic(ctx, *, subcommand: str = ""):
    """!topic [list|next|suggest|refresh|pick <texto>|index]"""
    global current_topic_index, topic_locked, bots_paused
    
    user_id = str(ctx.author.id)
    state = load_state()
    user = state.setdefault("users", {}).setdefault(user_id, {
        "name": ctx.author.name, "interests": [], "casete_vocab": {},
        "sessions": [], "active_session": None,
    })
    
    subcommand = subcommand.strip().lower()
    
    if subcommand.startswith("pick "):
        custom = subcommand[5:].strip()
        state["custom_topic"] = {"theme": custom, "hook": f"Let's talk about {custom}!"}
        state["conversation_history"] = []   # tema nuevo = contexto nuevo
        save_state(state)
        await ctx.send(f"✅ Tema personalizado fijado: **{custom}**")
        return
        
    if subcommand in ("suggest", "refresh"):
        if not user.get("interests"):
            await ctx.send("❌ No sé tus intereses. Añade algunos con `!preferences add ...` y vuelve a probar.")
            return
        
        await ctx.send("⏳ Pensando un tema basado en tus intereses...")
        prompt = (f"El jugador está aprendiendo inglés B2. Sus intereses son: {', '.join(user['interests'])}. "
                  "Sugiere 1 tema de conversación MUY ESPECÍFICO y original que mezcle 2 o más de sus intereses. "
                  "Devuelve SOLO el tema, sin explicaciones, max 6 palabras.")
        # Reutilizamos call_openrouter desde cerebras (rápido)
        topic_text = await call_openrouter([{"role":"user","content":prompt}], temperature=0.8, provider_override="cerebras")
        if not topic_text:
            topic_text = "The intersection of " + " and ".join(user['interests'][:2])
        
        state["custom_topic"] = {"theme": topic_text, "hook": f"Let's talk about this cool topic: {topic_text}!"}
        save_state(state)
        await ctx.send(f"💡 Sugerencia LLM fijada como tema actual:\n**{topic_text}**\n\n(Usa `!topic refresh` para otra o `!speak` para empezar)")
        return
    
    if not subcommand or subcommand == "show":
        # Show current topic (noticia del briefing o tema elegido)
        if state.get("custom_topic"):
            topic = state["custom_topic"]
            vocab_text = "Custom LLM Suggestion"
        else:
            _topics = _news_topics_for(state)
            topic = _topics[current_topic_index % len(_topics)]
            vocab_text = ", ".join(topic.get('seed_vocab', [])) or "news briefing"
            
        embed = discord.Embed(
            title=f"📚 Current Topic: {topic['theme']}",
            description=f"{topic['hook']}\n\n**Key vocabulary:** {vocab_text}",
            color=0x5865F2,
        )
        await ctx.send(embed=embed)
        return
    
    if subcommand == "list":
        # List all topics with index
        lines = []
        _topics = _news_topics_for(state)
        for i, topic in enumerate(_topics):
            marker = "▶️ " if i == current_topic_index else "   "
            lines.append(f"{marker}{i}: {topic['theme']} — {topic['hook'][:60]}...")
        embed = discord.Embed(
            title="📋 Available Topics",
            description="\n".join(lines),
            color=0x5865F2,
        )
        await ctx.send(embed=embed)
        return
    
    if subcommand == "next":
        # Go to next topic
        _topics = _news_topics_for(state)
        current_topic_index = (current_topic_index + 1) % len(_topics)
        new_topic = _topics[current_topic_index]
        await ctx.send(f"🔄 Topic changed to: **{new_topic['theme']}**")
        
        # Persist state
        state = load_state()
        state["current_topic_index"] = current_topic_index
        save_state(state)
        
        openings = await generate_conversation_starter(new_topic)
        for idx, opening in enumerate(openings):
            if idx > 0:
                await asyncio.sleep(calculate_delay(openings[idx - 1]["text"]))
            await send_agent_message(ctx.channel, opening["agent"], opening["text"])
            
        topic_locked = False
        bots_paused = False
        state["topic_locked"] = False
        state["paused"] = False
        save_state(state)
        if not conversation_loop.is_running():
            conversation_loop.start()
            
        return
    
    # Try to parse as index
    try:
        idx = int(subcommand)
        _topics = _news_topics_for(state)
        if 0 <= idx < len(_topics):
            current_topic_index = idx
            new_topic = _topics[current_topic_index]
            await ctx.send(f"🔄 Topic changed to: **{new_topic['theme']}**")
            
            # Persist state
            state = load_state()
            state["current_topic_index"] = current_topic_index
            save_state(state)
            
            openings = await generate_conversation_starter(new_topic)
            for idx, opening in enumerate(openings):
                if idx > 0:
                    await asyncio.sleep(calculate_delay(openings[idx - 1]["text"]))
                await send_agent_message(ctx.channel, opening["agent"], opening["text"])
                
            topic_locked = False
            state["topic_locked"] = False
            save_state(state)
            if not bots_paused and not conversation_loop.is_running():
                conversation_loop.start()
                
            return
    except ValueError:
        pass
    
    # Try to match by name (partial match)
    subcommand_lower = subcommand.lower()
    for i, topic in enumerate(_news_topics_for(state)):
        if subcommand_lower in topic["theme"].lower():
            current_topic_index = i
            new_topic = _news_topics_for(state)[current_topic_index]
            await ctx.send(f"🔄 Topic changed to: **{new_topic['theme']}**")
            
            state = load_state()
            state["current_topic_index"] = current_topic_index
            save_state(state)
            
            openings = await generate_conversation_starter(new_topic)
            for idx, opening in enumerate(openings):
                if idx > 0:
                    await asyncio.sleep(calculate_delay(openings[idx - 1]["text"]))
                await send_agent_message(ctx.channel, opening["agent"], opening["text"])
                
            topic_locked = False
            bots_paused = False
            state["topic_locked"] = False
            state["paused"] = False
            save_state(state)
            if not conversation_loop.is_running():
                conversation_loop.start()
                
            return
    
    await ctx.send(f"❌ Topic not found: `{subcommand}`. Use `!topic list` to see available topics.")


async def generate_topic_suggestions(user_id: str, state: dict, force_refresh: bool = False) -> list:
    """Genera 5 temas sugeridos basados en intereses del user. Cacheado por hash.
    
    Returns: lista de dicts {theme, seed_vocab, hook} o strings si son del catálogo.
    """
    interests = state.get("users", {}).get(user_id, {}).get("interests", [])
    cache_key = hash(tuple(sorted(interests)))
    
    cached = state.get("users", {}).get(user_id, {}).get("last_topic_suggestions", {})
    if not force_refresh and cached.get("interests_hash") == cache_key:
        try:
            from datetime import datetime as _dt
            age_hours = (_dt.now() - _dt.fromisoformat(cached["generated_at"])).total_seconds() / 3600
            if age_hours < 24:
                return cached.get("topics", [])
        except Exception:
            pass
    
    if not interests:
        # Sin intereses: usar las noticias del briefing
        _topics = _news_topics_for(state)
        topics = random.sample(_topics, min(5, len(_topics)))
    else:
        prompt = f"""Generate 5 conversation topics for an English practice group chat.
User interests: {', '.join(interests)}
English level: intermediate (B1-B2)

Return ONLY a JSON array of objects with these fields:
- "theme": topic title (3-5 words)
- "seed_vocab": array of 6 vocabulary words/phrases for this topic
- "hook": one engaging question to start the conversation

Example:
[{{"theme":"Weekend Cooking Plans","seed_vocab":["recipe","ingredient","stir-fry","bake","simmer","taste"],"hook":"What's the most adventurous dish you've ever cooked?"}}]"""
        try:
            response = await call_openrouter(
                [{"role": "user", "content": prompt}],
                system="You are a helpful English teaching assistant. Return ONLY valid JSON, no markdown.",
                temperature=0.9,
            )
            topics = json.loads(response)
        except (json.JSONDecodeError, Exception) as e:
            logger.warning(f"⚠️ generate_topic_suggestions LLM fallback: {e}")
            topics = _news_topics_for(state)[:5]
    
    # Cachear
    state.setdefault("users", {}).setdefault(user_id, {})
    state["users"][user_id]["last_topic_suggestions"] = {
        "generated_at": datetime.now().isoformat(),
        "interests_hash": cache_key,
        "topics": topics,
    }
    return topics


# Global lock to prevent duplicate !speak executions
speak_lock = asyncio.Lock()
# Flag to prevent on_message from responding during !speak
ignore_bot_messages = False

@bot.command(name="speak")
async def cmd_speak(ctx):
    """Invite bots to continue the conversation."""
    global topic_locked, bots_paused, conversation_history, ignore_bot_messages
    
    # ✅ FIX: Prevent duplicate execution
    if speak_lock.locked():
        logger.warning(f"!speak ignored: already running (from {ctx.author.name})")
        return
    
    async with speak_lock:
        # ✅ FIX: Tell on_message to ignore bot messages during this command
        ignore_bot_messages = True
        
        logger.info(f"!speak START from {ctx.author.name}")
        logger.info(f"  conversation_history length: {len(conversation_history)}")

        if not agent_webhooks:
            await setup_webhooks()

        channel = bot.get_channel(CHANNEL_ID)
        if not channel:
            await ctx.send("❌ Channel not found.")
            ignore_bot_messages = False
            return

        # Send "Inviting" message ONLY ONCE
        _topics = _news_topics_for(load_state())
        topic = _topics[current_topic_index % len(_topics)]
        logger.info(f"  Sending: '💬 Inviting bots to speak about {topic['theme']}...'")
        await ctx.send(f"💬 Inviting bots to speak about **{topic['theme']}**...")
        logger.info(f"  Sent 'Inviting' message")

        # Generate opening messages
        openings = await generate_conversation_starter(topic)
        if not openings:
            openings = [
                {"agent": "Alex", "text": f"Hey! Let's talk about {topic['theme']}. {topic['hook']}"},
                {"agent": "Jordan", "text": "I'm in — this should be fun!"},
            ]

        logger.info(f"  Openings to send: {len(openings[:2])}")
        
        # Send opening messages ONLY ONCE
        for i, opening in enumerate(openings[:2]):
            if i > 0:
                delay = calculate_delay(openings[i - 1]["text"])
                await asyncio.sleep(delay)
            logger.info(f"  Opening {i+1}: {opening['agent']} - {opening['text'][:50]}...")
            await send_agent_message(channel, opening["agent"], opening["text"])
            logger.info(f"  Sent opening {i+1}")
            
            # Add to history to avoid duplication
            conversation_history.append({
                "author": opening["agent"],
                "content": opening["text"],
                "timestamp": datetime.now().isoformat(),
                "is_human": False,
            })

        logger.info(f"  conversation_history length after openings: {len(conversation_history)}")

        # ✅ FIX: DO NOT touch conversation_loop here
        topic_locked = False
        bots_paused = False
        
        # Save state
        state = load_state()
        state["topic_locked"] = False
        state["paused"] = False
        state["conversation_history"] = conversation_history[-MAX_HISTORY:]
        save_state(state)

        await ctx.send("✅ Bots are speaking!")
        logger.info(f"!speak END - sent 'Bots are speaking!'")
        
        # ✅ FIX: Wait a moment, then allow on_message to process again
        await asyncio.sleep(2.0)
        ignore_bot_messages = False
        logger.info(f"!speak DONE - ignore_bot_messages = False")


@bot.command(name="casete")
async def cmd_casete(ctx, *, word: str = ""):
    """Pide a Casete que sople una palabra. !casete <word>"""
    from state_manager import load_state, enabled_agents
    state = load_state()
    active = state.get("active_agents", ["Alex", "Maya", "Jordan", "Sam", "Casete"])
    if "Casete" not in active or "Casete" not in enabled_agents():
        return
    await on_casete_help(ctx.channel, str(ctx.author.id), word)


@bot.command(name="video")
async def cmd_video(ctx, url: str = ""):
    """Fetch YouTube video transcript and discuss with bots. !video <URL>"""
    logger.info(f"📺 !video command received from {ctx.author.name}: {url}")
    
    if not url:
        await ctx.send("📺 Usa: `!video <YouTube URL>` para discutir un video.")
        return

    # Clean URL
    url = url.strip().strip("<>")
    
    await ctx.send(f"📺 Buscando transcripción del video...")

    try:
        from youtube_transcript_api import YouTubeTranscriptApi
        
        # Extract video ID from URL
        video_id = None
        if "v=" in url:
            video_id = url.split("v=")[1].split("&")[0]
        elif "youtu.be/" in url:
            video_id = url.split("youtu.be/")[1].split("?")[0]
        elif "shorts/" in url:
            video_id = url.split("shorts/")[1].split("?")[0]
        else:
            video_id = url  # Assume it's a raw ID
        
        if not video_id or len(video_id) < 10:
            await ctx.send("❌ URL no válida. Usa: `!video <YouTube URL>`")
            return

        # Fetch transcript (new API: YouTubeTranscriptApi().fetch())
        try:
            api = YouTubeTranscriptApi()
            transcript = api.fetch(video_id)
        except Exception as e:
            await ctx.send(f"❌ No se pudo obtener la transcripción: {e}")
            return

        if not transcript:
            await ctx.send("❌ El video no tiene transcripción disponible.")
            return

        # Combine transcript into text (last 1500 chars to fit in token limit)
        full_text = " ".join([snippet.text for snippet in transcript])
        if len(full_text) > 1500:
            full_text = full_text[-1500:]
            full_text = "..." + full_text

        # Add video as the most recent human message
        # Clear old context to make the video the focus of the conversation
        conversation_history.append({
            "author": ctx.author.name,
            "content": f"I just shared a YouTube video: {url}\n\nVideo transcript (last 1500 chars):\n{full_text}\n\nPlease share your thoughts about this video.",
            "timestamp": datetime.now().isoformat(),
            "is_human": True,
        })

        await ctx.send(f"✅ Transcripción obtenida ({len(full_text)} chars). Discutiendo...")

        # Get active agents and make ALL of them respond in sequence to the video
        from state_manager import load_state
        state = load_state()
        active = state.get("active_agents", ["Alex", "Maya", "Jordan", "Sam", "Casete"])
        # Filter out Casete (event-triggered only), the individually disabled
        # agents (personas.json enabled=false) and pick 2-3 to respond
        try:
            from state_manager import enabled_agents
            _enabled = set(enabled_agents())
        except Exception:
            _enabled = set(active)
        speakers = [a for a in active if a in ["Alex", "Maya", "Jordan", "Sam"] and a in _enabled][:3]
        
        for idx, agent_name in enumerate(speakers):
            if idx > 0:
                await asyncio.sleep(2.0)  # pause between speakers
            
            text = await generate_agent_reply(conversation_history, agent_name, vaclav_recent=True)
            if idx > 0:
                await asyncio.sleep(calculate_delay(text))
            await send_agent_message(ctx.channel, agent_name, text, user_id=str(ctx.author.id))
            # Add agent's message to history so the next agent can see it
            conversation_history.append({
                "author": agent_name,
                "agent": agent_name,
                "content": text,
                "timestamp": datetime.now().isoformat(),
                "is_human": False,
            })

    except ImportError:
        await ctx.send("❌ Error: `youtube-transcript-api` no instalado. Ejecuta: `pip install youtube-transcript-api`")
    except Exception as e:
        await ctx.send(f"❌ Error procesando video: {str(e)[:200]}")


@bot.command(name="helpme")
async def cmd_helpme(ctx, *, spanish_phrase: str = ""):
    """Get help with a phrase in Spanish."""
    if not spanish_phrase:
        await ctx.send("? Usa `!helpme [frase en español]` para obtener ayuda.")
        return

    prompt = f"Vaclav dijo en español: '{spanish_phrase}'. Dame 3 formas naturales de decir esto en inglés conversacional (B1-B2 level), con explicación corta de cuándo usar cada una. Forma corta y práctica."
    messages = [{"role": "user", "content": prompt}]
    response = await call_openrouter(messages, temperature=0.7)
    if response:
        embed = discord.Embed(
            title="💡 English Help",
            description=f"**Spanish:** {spanish_phrase}\n\n{response}",
            color=0xEB459E,
        )
        await ctx.send(embed=embed)


# ─── Sessions ──────────────────────────────────────────────────────────────

@bot.command(name="sessions")
async def cmd_sessions(ctx):
    """Lista las sesiones guardadas del usuario."""
    user_id = str(ctx.author.id)
    state = load_state()
    sessions = list_user_sessions(state, user_id)
    if not sessions:
        await ctx.send("📂 No tienes sesiones guardadas aún.")
        return
    lines = [f"📂 **{len(sessions)} sesiones:**"]
    for s in sessions[:10]:
        marker = "▶️" if s["id"] == state.get("users", {}).get(user_id, {}).get("active_session") else "  "
        lines.append(f"{marker} `{s['id']}` — {s['topic']} ({s['message_count']} msgs, {s['created'][:10]})")
    await ctx.send("\n".join(lines))

@bot.command(name="session")
async def cmd_session(ctx, subcmd: str = "", *, arg: str = ""):
    """Subcomandos: new, resume, save."""
    user_id = str(ctx.author.id)
    state = load_state()
    
    if subcmd == "new":
        topic = arg or "Untitled"
        sess = create_user_session(state, user_id, topic)
        save_state(state)
        await ctx.send(f"📂 Sesión creada: `{sess['id']}` (tema: {topic})")
    
    elif subcmd == "resume":
        if arg == "last":
            sessions = state.get("users", {}).get(user_id, {}).get("sessions", [])
            if not sessions:
                await ctx.send("📂 No hay sesiones para retomar.")
                return
            target_id = sessions[-1]["id"]
        else:
            target_id = arg
        if set_active_session(state, user_id, target_id):
            save_state(state)
            active = get_active_session(state, user_id)
            n_msgs = len(active.get("messages", []))
            await ctx.send(f"▶️ Sesión `{target_id}` retomada ({n_msgs} mensajes, tema: {active.get('topic','?')})")
        else:
            await ctx.send(f"❌ Sesión `{target_id}` no encontrada.")
    
    elif subcmd == "save":
        # Export a Obsidian vía audio_server
        import aiohttp
        active = get_active_session(state, user_id)
        if not active:
            await ctx.send("❌ No hay sesión activa.")
            return
        try:
            async with aiohttp.ClientSession() as session_http:
                async with session_http.post(
                    "http://localhost:8081/api/session/save-obsidian",
                    json={"user_id": user_id, "session_id": active["id"]},
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as resp:
                    data = await resp.json()
                    if resp.status == 200:
                        await ctx.send(f"💾 Sesión exportada a Obsidian: `{data.get('path','?')}`")
                    else:
                        await ctx.send(f"❌ Error al exportar: {data.get('error','?')}")
        except Exception as e:
            await ctx.send(f"❌ No se pudo conectar al audio server: {e}")
    
    else:
        await ctx.send("Subcomandos: `!session new [tema]`, `!session resume <id|last>`, `!session save`")

# ─── Preferences ───────────────────────────────────────────────────────────

@bot.command(name="preferences")
async def cmd_preferences(ctx, action: str = "", *, args: str = ""):
    """!preferences [add|remove|clear|list] <words...>"""
    user_id = str(ctx.author.id)
    state = load_state()
    user = state.setdefault("users", {}).setdefault(user_id, {
        "name": ctx.author.name,
        "interests": [],
        "casete_vocab": {},
        "sessions": [],
        "active_session": None,
    })
    interests = user.setdefault("interests", [])
    
    if action == "add" and args:
        new_words = [w.strip().lower() for w in args.split() if w.strip()]
        added = [w for w in new_words if w not in interests]
        interests.extend(added)
        save_state(state)
        await ctx.send(f"✅ Añadidos: {', '.join(added) if added else '(ninguno nuevo)'}. Total: {len(interests)}")
    
    elif action == "remove" and args:
        words = [w.strip().lower() for w in args.split() if w.strip()]
        removed = [w for w in words if w in interests]
        for w in removed:
            interests.remove(w)
        save_state(state)
        await ctx.send(f"🗑️ Quitados: {', '.join(removed) if removed else '(ninguno)'}. Total: {len(interests)}")
    
    elif action == "clear":
        interests.clear()
        save_state(state)
        await ctx.send("🗑️ Intereses borrados.")
    
    else:
        # list (default)
        if not interests:
            await ctx.send("📋 Sin intereses. Usa `!preferences add travel cooking tech`")
        else:
            await ctx.send(f"📋 Intereses: {', '.join(interests)}")


@bot.command(name="score")
async def cmd_score(ctx):
    """Show Vaclav's session stats."""
    vaclav_msgs = [m for m in conversation_history if m.get("is_vaclav")]
    total = len(vaclav_msgs)
    recent = [m for m in vaclav_msgs if datetime.now() - datetime.fromisoformat(m["timestamp"]) < timedelta(minutes=30)]

    embed = discord.Embed(
        title="📊 Your Session Stats",
        color=0x57F287,
    )
    embed.add_field(name="Messages today", value=str(total))
    embed.add_field(name="Last 30 min", value=str(len(recent)))
    embed.add_field(name="Current streak", value="🔥 Keep going!")
    await ctx.send(embed=embed)


# ─── Main ───────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    if not DISCORD_BOT_TOKEN:
        logger.error("❌ DISCORD_BOT_TOKEN not set! Check your .env file.")
        exit(1)
    if not OPENROUTER_API_KEY:
        logger.error("❌ OPENROUTER_API_KEY not set! Check your .env file.")
        exit(1)
    if not CHANNEL_ID or CHANNEL_ID == 0:
        logger.error("❌ CHANNEL_ID not set! Check your .env file.")
        exit(1)

    bot.run(DISCORD_BOT_TOKEN)
