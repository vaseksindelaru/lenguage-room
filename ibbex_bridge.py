"""Puente krk9 → IBBEX: guarda notas del chat de Discord en wiki_llm.

El asistente KRK-9 (icono 🤖) interpreta peticiones como
'oye krk9 guarda en ibbex lo que dijo agente jordan sobre HBM capacity'
y este módulo escribe la nota en el wiki_llm del proyecto cgAlpha-NAF
(/home/vaclav/cgalpha-transform/wiki_llm), que es la memoria de IBBEX.

Reglas:
- Nunca inventa el contenido: se copia literal lo que dijo el agente.
- Si no encuentra la cita, responde con error y NO escribe nada.
- Cada nota es un archivo markdown con frontmatter, sin sobrescribir otros.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

WIKI_ROOT = Path("/home/vaclav/cgalpha-transform/wiki_llm")
NOTES_DIR = WIKI_ROOT / "ideas" / "inbox"     # bandeja de ideas de IBBEX

AGENTS = ("Alex", "Maya", "Jordan", "Sam", "Casete")

# "lo que dijo agente jordan", "lo que dijo Jordan", "que dijo sam"
_CITE_RE = re.compile(
    r"(?:lo que|qu[eé]) (?:dijo|coment[oó]|explic[oó]|aport[oó])\s+"
    r"(?:el\s+)?(?:agente\s+)?(" + "|".join(AGENTS) + r")",
    re.IGNORECASE,
)
# "... sobre HBM capacity"
_ABOUT_RE = re.compile(r"\bsobre\s+(.+)$", re.IGNORECASE | re.DOTALL)
_SAVE_RE = re.compile(r"\b(guarda|guardar|salva|salvar|apunta|anota|archiva)\b", re.IGNORECASE)


def is_save_request(message: str) -> bool:
    return bool(_SAVE_RE.search(message)) and (
        bool(_CITE_RE.search(message)) or "ibbex" in message.lower() or "wiki" in message.lower()
    )


def parse_request(message: str) -> dict:
    """{agent, about} de la petición; agent/about vacíos si no se especifican."""
    m = _CITE_RE.search(message or "")
    agent = m.group(1).capitalize() if m else ""
    a = _ABOUT_RE.search(message or "")
    about = (a.group(1).strip().rstrip(".") if a else "")
    return {"agent": agent, "about": about}


def find_quote(session: dict, agent: str, about: str = "", window: int = 60) -> dict | None:
    """Último mensaje del agente en la sesión, filtrado por tema si `about` viene dado.

    Con `about`, TODAS sus palabras significativas deben aparecer en el mensaje:
    «HBM capacity» no debe casar con un mensaje que solo diga «cooling capacity».
    """
    from chat_context import session_transcript

    msgs = session_transcript(session)
    words = [w for w in re.findall(r"[a-z0-9]+", (about or "").lower()) if len(w) > 2]
    if agent:
        # Cita de un AGENTE: solo sus mensajes.
        candidates = [m for m in msgs if m["author"].lower() == agent.lower()]
    else:
        # Sin agente (p.ej. «lo que dije»): lo del humano es la petición misma,
        # nunca se cita; se busca en las respuestas de los agentes.
        import chat_context as _cc
        human_names = {"vaclav"} | {n.lower() for n in _cc.VOICE_RELAY_AUTHORS}
        candidates = [m for m in msgs[:-1] if m["author"].lower() not in human_names]
    for m in reversed(candidates[-window:]):
        if words:
            text = m["content"].lower()
            if not all(w in text for w in words):
                continue
        return m
    return None


def _slug(s: str, max_len: int = 50) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")
    return s[:max_len] or "nota"


def save_note(agent: str, quote: str, about: str = "", session_id: str = "",
              user_id: str = "", target_dir: Path | None = None) -> Path:
    """Escribe la nota en wiki_llm/ideas/inbox y devuelve su ruta."""
    target = Path(target_dir) if target_dir else NOTES_DIR
    target.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    title = about or quote[:60]
    path = target / f"IDEA-{now:%Y%m%d-%H%M}-{_slug(title)}.md"
    n = 2
    while path.exists():          # nunca sobrescribir una nota existente
        path = path.with_name(f"{path.stem[:-1]}{n}.md" if path.stem[-1].isdigit()
                              else f"{path.stem}-{n}.md")
        n += 1
    body = (
        "---\n"
        f"id: {path.stem}\n"
        f"date: {now:%Y-%m-%d}\n"
        "status: seed\n"
        "source: chat\n"
        f"target_agent: {agent or 'krk9'}\n"
        "related_invariants: []\n"
        "zone: libre\n"
        "priority: low\n"
        "effort: S\n"
        "risk: bajo\n"
        "next_action: revisar en IBBEX\n"
        "---\n\n"
        f"# {title}\n\n"
        "## Qué dijo\n\n"
        f"> {quote.strip()}\n\n"
        "## Contexto\n\n"
        f"- Agente: {agent or '(sin agente)'}\n"
        f"- Sesión de Discord: `{session_id}`\n"
        f"- Usuario: `{user_id}`\n"
        f"- Guardado: {now.isoformat(timespec='seconds')}\n\n"
        "## Próxima acción\n\n"
        "Revisar en IBBEX y decidir si se convierte en idea, concepto o pregunta.\n"
    )
    path.write_text(body, encoding="utf-8")
    return path


def save_from_chat(message: str, session: dict, user_id: str = "") -> dict:
    """Comando completo: interpreta, encuentra la cita y guarda.

    Devuelve {ok, path, agent, about, quote} o {ok: False, error}.
    """
    req = parse_request(message)
    quote = find_quote(session, req["agent"], req["about"])
    if not quote:
        who = req["agent"] or "el chat"
        what = f" sobre «{req['about']}»" if req["about"] else ""
        return {"ok": False,
                "error": f"No encontré mensajes de {who}{what} en esta sesión. "
                         "No guardo nada si no tengo la cita literal."}
    path = save_note(req["agent"], quote["content"], req["about"],
                     session_id=(session or {}).get("id", ""), user_id=user_id)
    return {"ok": True, "path": str(path), "agent": req["agent"],
            "about": req["about"], "quote": quote["content"][:200]}
