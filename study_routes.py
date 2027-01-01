"""Sala de estudio de KRK-9: estudio-cgalpha + estudio de Python, con chat del LLM.

- Sirve las páginas de estudio que ya existen (~/dossiers/NN.N/estudio.html) dentro de
  KRK-9, para no duplicar material.
- Registro de conceptos de Python: ~/dossiers/PYTHON-CONCEPTOS.md (fichas {#id}).
- Cada capítulo puede tener ~/dossiers/NN.N/python.md (el Python de cada bloque).
- Chat: reutiliza la cadena del loro (llm_client) con el contexto que se está viendo.
"""

import asyncio
import base64
import difflib
import hashlib
import html as html_lib
import json
import logging
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

from aiohttp import web

import mixed_cage

DOSSIERS = pathlib.Path.home() / "dossiers"
CONCEPTOS = DOSSIERS / "PYTHON-CONCEPTOS.md"
STUDY_HTML = pathlib.Path(__file__).parent / "study_page.html"
STUDY_STORE = pathlib.Path.home() / ".english-bot" / "study_rooms.json"
# Documento fundacional de cada arquitecto (por sala y rama): texto aparte, no
# dentro de la ficha de la sala, para no engordar cada /api/study/rooms.
CONSTITUTION_STORE = pathlib.Path.home() / ".english-bot" / "study_constitutions.json"
# Tareas del terminal: el asistente propone, el alumno ejecuta. Una línea JSONL
# por evento (propuesta, ejecución); la última gana. KRK9_STUDY_TASKS=0 las apaga.
TASKS_STORE = pathlib.Path.home() / ".english-bot" / "study_tasks.jsonl"
TASKS_ENABLED = os.environ.get("KRK9_STUDY_TASKS", "1") != "0"
# Lecciones de repaso: AR49 las escribe desde el diario de dudas y las revisan
# las expertas. Viven aparte del libro: son datos de la app, no repo editorial.
LESSONS_DIR = pathlib.Path.home() / ".english-bot" / "study_lessons"
LESSONS_ENABLED = os.environ.get("KRK9_STUDY_LESSONS", "1") != "0"
LESSONS_MIN_DOUBTS = int(os.environ.get("KRK9_LESSONS_MIN_DOUBTS", "3"))
# Quién debe aprobar una lección según su materia (todas las listadas).
LESSON_REVIEWERS = {"python": ["jenny"], "cgalpha": ["lila"], "cgalpha-naf": ["lila", "jenny"]}
# El Aula del dashboard resume las tres jaulas (asistente ↔ experta).
AULA_ENABLED = os.environ.get("KRK9_AULA", "1") != "0"
CAGES = (("cgalpha", "Alice", "Lila"), ("python", "Jessy", "Jenny"), ("sr-3943aa9a", "Lara", "AR49"))
# Número de cada jaula y LLM padre al que consulta (se muestra junto al nombre: «3/ lara's cage .ar49»).
CAGE_NUM = {"lara": 3, "alice": 1, "jessy": 2}
CAGE_PARENT = {"lara": "ar49", "alice": "lila", "jessy": "jenny"}


def _cage_tag(room: Dict[str, Any]) -> Dict[str, str]:
    """Número y padre de una jaula para la fila de migas.

    En una jaula normal: num «3», parent «ar49». En la compartida, el conjunto:
    num «(1,2,3)» y parent «lila·jenny·ar49», en el mismo orden.
    """
    cages = [c.get("name", "") for c in (room.get("cages") or [])] if room.get("type") == "mixed-cage" else []
    if not cages:
        cages = [c.lower() for rid, c, _p in CAGES if rid == room.get("id")]
    cages = sorted([c for c in cages if c in CAGE_NUM], key=lambda c: CAGE_NUM[c])
    if not cages:
        return {}
    nums = [str(CAGE_NUM[c]) for c in cages]
    num = nums[0] if len(nums) == 1 else "(" + ",".join(nums) + ")"
    return {"num": num, "parent": "·".join(CAGE_PARENT[c] for c in cages)}
# Repaso espaciado: una lección leída vuelve a los 1, 3, 7 y 21 días (ajustable).
REPASO_ENABLED = os.environ.get("KRK9_REPASO", "1") != "0"
REPASO_DAYS = [int(x) for x in os.environ.get("KRK9_REPASO_DIAS", "1,3,7,21").split(",") if x.strip().isdigit()] or [1, 3, 7, 21]
# Modo examen: el asistente formula preguntas de repaso y la nota mueve tu nivel.
EXAMS_STORE = pathlib.Path.home() / ".english-bot" / "study_exams.jsonl"
EXAMS_ENABLED = os.environ.get("KRK9_EXAMEN", "1") != "0"
EXAM_QUESTIONS = int(os.environ.get("KRK9_EXAM_QUESTIONS", "5"))
# Práctica oral: se practica hablando (micro → texto → respuesta leída) y en
# varios idiomas: el alumno aprende inglés y también alemán.
PRACTICE_ENABLED = os.environ.get("KRK9_PRACTICA", "1") != "0"
PRACTICE_LANGS = {"en": "inglés americano", "de": "alemán"}
PRACTICE_TURNS = int(os.environ.get("KRK9_PRACTICE_TURNS", "4"))
# Materia del perfil por idioma de práctica (el nivel se lleva aparte en cada una).
PRACTICE_SUBJECTS = {"de": "aleman", "en": "ingles"}
# Voces de edge-tts por idioma (KRK9_TTS_VOICE sigue mandando en inglés).
PRACTICE_VOICES = {"de": os.environ.get("KRK9_TTS_VOICE_DE", "de-DE-KatjaNeural")}

# --- lila1: el experto tecnico de cgAlpha de la sala cgalpha -------------------
# Cada sala tiene su propia sesion de Hermes (lila1-<sala>) en el perfil cgalpha:
# nunca una lila1 compartida, porque una sesion solo la usa un proceso a la vez.
logger = logging.getLogger("study_routes")
LILA_ROOM = os.environ.get("KRK9_LILA_ROOM", "cgalpha")
LILA_PROFILE = os.environ.get("KRK9_LILA_PROFILE", "cgalpha")
LILA_TIMEOUT = int(os.environ.get("KRK9_LILA_TIMEOUT", "240"))
# modelo de lila1: por defecto subq (el perfil cgalpha ya tiene subq-savant-1.4
# como predeterminado); KRK9_LILA_MODEL="" lo deja al del perfil
LILA_MODEL = os.environ.get("KRK9_LILA_MODEL", "subq")


def _hermes_profile_model() -> str:
    """Modelo del perfil de Hermes que atiende a los expertos (AR49, Lila, Jenny).

    Se lee de su config.yaml para poder imprimirlo junto a la consulta; si no se
    encuentra, se devuelve vacío y la interfaz simplemente no lo muestra.
    """
    cfg = pathlib.Path.home() / ".hermes" / "profiles" / LILA_PROFILE / "config.yaml"
    try:
        for line in cfg.read_text(errors="ignore").splitlines():
            m = re.match(r"^\s*model:\s*(\S+)", line)
            if m:
                return m.group(1)
    except OSError:
        pass
    return ""
_lila_locks: Dict[str, threading.Lock] = {}
_lila_locks_guard = threading.Lock()

# --- Jenny: la experta de Python que consulta Jessy ----------------------------
# El alumno nunca habla con Jenny: Jessy la consulta, enseña la consulta y la
# respuesta profesional (plegadas) y debajo su propia simplificación.
JENNY_ROOM = os.environ.get("KRK9_JENNY_ROOM", "python")   # jessy's cage
JENNY_TIMEOUT = int(os.environ.get("KRK9_JENNY_TIMEOUT", "240"))
JENNY_MIN_SCORE = int(os.environ.get("KRK9_JENNY_MIN_SCORE", "2"))  # solape mínimo con sus lecciones

# --- AR49: el experto del método de transformación que consulta Lara ----------
# En lara's cage, Lara consulta a AR49; él lee el libro y los documentos del
# método en cgalpha-transform con sus propias herramientas.
AR49_ROOM = os.environ.get("KRK9_AR49_ROOM", "sr-3943aa9a")   # lara's cage
AR49_TIMEOUT = int(os.environ.get("KRK9_AR49_TIMEOUT", "240"))

# --- Ajustes vivos -----------------------------------------------------------
# Lo que se puede cambiar en caliente desde el Aula (el arquitecto los lee y
# propone cambios; los aplica el Operador). Prioridad: guardado > entorno > defecto.
SETTINGS_ENABLED = os.environ.get("KRK9_SETTINGS", "1") != "0"
SETTINGS_STORE = pathlib.Path.home() / ".english-bot" / "study_settings.json"
SETTINGS_LOG = pathlib.Path.home() / ".english-bot" / "study_settings.jsonl"
SETTINGS_KEYS = {
    "max_score": {"label": "Nota máxima", "type": "int", "min": 1, "max": 100, "default": 5},
    "pass_score": {"label": "Nota de aprobado", "type": "int", "min": 0, "max": 100, "default": 3},
    "up_streak": {"label": "Aciertos seguidos para subir", "type": "int", "min": 1, "max": 20, "default": 3},
    "down_streak": {"label": "Fallos seguidos para bajar", "type": "int", "min": 1, "max": 20, "default": 2},
    "repaso_dias": {"label": "Días de repaso (1,3,7,21)", "type": "str", "pattern": r"^\d{1,3}(,\d{1,3}){0,11}$",
                    "env": "KRK9_REPASO_DIAS", "default": "1,3,7,21"},
    "exam_questions": {"label": "Preguntas del examen", "type": "int", "min": 1, "max": 20,
                       "env": "KRK9_EXAM_QUESTIONS", "default": 5},
    "practice_turns": {"label": "Turnos de la práctica oral", "type": "int", "min": 1, "max": 12,
                       "env": "KRK9_PRACTICE_TURNS", "default": 4},
    "lessons_min_doubts": {"label": "Dudas mínimas para una lección", "type": "int", "min": 1, "max": 50,
                           "env": "KRK9_LESSONS_MIN_DOUBTS", "default": 3},
    "doubts_max": {"label": "Dudas del diario en el contexto", "type": "int", "min": 1, "max": 50, "default": 12},
    "lila_room": {"label": "Sala de Lila", "type": "str", "pattern": r"^[a-z0-9-]{2,40}$",
                  "env": "KRK9_LILA_ROOM", "default": "cgalpha"},
    "jenny_room": {"label": "Sala de Jenny", "type": "str", "pattern": r"^[a-z0-9-]{2,40}$",
                   "env": "KRK9_JENNY_ROOM", "default": "python"},
    "ar49_room": {"label": "Sala de AR49", "type": "str", "pattern": r"^[a-z0-9-]{2,40}$",
                  "env": "KRK9_AR49_ROOM", "default": "sr-3943aa9a"},
    "tts_voice_en": {"label": "Voz inglesa (edge-tts)", "type": "str",
                     "pattern": r"^[a-z]{2}-[A-Z]{2}-[A-Za-z]+Neural$", "env": "KRK9_TTS_VOICE",
                     "default": "en-US-AriaNeural"},
    "tts_voice_de": {"label": "Voz alemana (edge-tts)", "type": "str",
                     "pattern": r"^[a-z]{2}-[A-Z]{2}-[A-Za-z]+Neural$", "env": "KRK9_TTS_VOICE_DE",
                     "default": "de-DE-KatjaNeural"},
    "ui_lang": {"label": "Idioma de la interfaz", "type": "str", "pattern": r"^(es|en|de)$", "default": "es"},
}


def _load_settings() -> Dict[str, Any]:
    """Lee los ajustes guardados (los desconocidos o inválidos se ignoran)."""
    if not SETTINGS_ENABLED or not SETTINGS_STORE.exists():
        return {}
    try:
        data = json.loads(SETTINGS_STORE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    vals = data.get("values") if isinstance(data, dict) else None
    if not isinstance(vals, dict):
        return {}
    return {k: v for k, v in vals.items() if k in SETTINGS_KEYS}


SETTINGS: Dict[str, Any] = _load_settings()


def _setting(key: str, default: Any) -> Any:
    """Valor vivo de un ajuste: el guardado manda; si no, el default de quien llama
    (que ya suele venir del entorno)."""
    return SETTINGS.get(key, default)


def _setting_value(key: str) -> Any:
    """Valor efectivo de un ajuste con su prioridad completa (para el panel)."""
    spec = SETTINGS_KEYS.get(key) or {}
    env = os.environ.get(spec.get("env") or "", "")
    return _setting(key, env or spec.get("default"))


def _setting_source(key: str) -> str:
    if key in SETTINGS:
        return "guardado"
    spec = SETTINGS_KEYS.get(key) or {}
    if spec.get("env") and os.environ.get(spec["env"]):
        return "entorno"
    return "defecto"


def _repaso_days() -> list:
    raw = str(_setting("repaso_dias", os.environ.get("KRK9_REPASO_DIAS", "1,3,7,21")))
    days = [int(x) for x in raw.split(",") if x.strip().isdigit()]
    return days or [1, 3, 7, 21]


def _settings_summary() -> str:
    """Línea corta con los ajustes guardados, para el prompt del arquitecto."""
    if not SETTINGS:
        return "sin ajustes guardados (todo con el entorno o el defecto)"
    return ", ".join(f"{k}={v}" for k, v in sorted(SETTINGS.items()))


# --- Interfaz multilingüe ----------------------------------------------------
# Los textos de la interfaz (no el contenido) viven en ui_strings.json: español
# como base y lo que falte cae al español. KRK9_IDIOMAS=0 deja solo el español.
UI_LANG_ENABLED = os.environ.get("KRK9_IDIOMAS", "1") != "0"
UI_STRINGS = pathlib.Path(__file__).parent / "ui_strings.json"
UI_LANGS = ("es", "en", "de")


def _ui_strings(lang: str) -> Dict[str, str]:
    """Diccionario de esa lengua con el español de base (nunca deja huecos)."""
    try:
        data = json.loads(UI_STRINGS.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    base = data.get("es") or {}
    if lang == "es" or not UI_LANG_ENABLED:
        return base
    merged = dict(base)
    merged.update(data.get(lang) or {})
    return merged


# --- Conversación del arquitecto ---------------------------------------------
# El arquitecto guarda su conversación por sala y rama: recuerda lo que dijo ayer
# (antes vivía solo en la pestaña del navegador y se perdía al recargar).
ARCHITECT_ENABLED = os.environ.get("KRK9_ARQUITECTO", "1") != "0"
ARCH_CHATS = pathlib.Path.home() / ".english-bot" / "architect_chats.json"
ARCH_HISTORY_MAX = int(os.environ.get("KRK9_ARCH_HISTORY", "12"))


def _arch_key(room_id: str, branch_i: int) -> str:
    return f"{room_id or '-'}:{branch_i}"


def _ecosystem_map() -> str:
    """Mapa del ecosistema para el arquitecto global: jaulas, expertos, piezas compartidas y dueños."""
    lila = _setting("lila_room", LILA_ROOM)
    jenny = _setting("jenny_room", JENNY_ROOM)
    ar49 = _setting("ar49_room", AR49_ROOM)
    return (
        "MAPA DEL ECOSISTEMA (tu ámbito es el ecosistema entero, no una sala)\n"
        f"- Jaulas (asistente ↔ experto): alice's cage [{lila}] Alice ↔ Lila (cgAlpha); "
        f"jessy's cage [{jenny}] Jessy ↔ Jenny (Python); lara's cage [{ar49}] Lara ↔ AR49 (libro/NAF).\n"
        "- El Operador solo habla con Alice, Jessy y Lara; ellas consultan a las expertas.\n"
        "- Piezas COMPARTIDAS entre jaulas (las posees tú): el bloque de consulta "
        "(_consult_expert + _consultaBox, contrato {expert, question, answer, sources|lessons, model, latency_ms}), "
        "la malla de expertos, la apelación de notas, la reunión semanal, el perfil y su "
        "puntuación, los ajustes vivos y la interfaz multilingüe.\n"
        "- Ficheros y estado: la app en ~/discord-english-room (study_routes.py, study_page.html, "
        "entry_page.html, ui_strings.json); los datos en ~/.english-bot (perfil, dudas, lecciones, "
        "tareas, exámenes, ajustes, constituciones, chats del arquitecto); el libro en "
        "~/wiki-llm/book (no se toca desde las jaulas); el proyecto cgAlpha en ~/cgalpha-transform.\n"
        "- El arquitecto PROPONE (texto, diffs, fichas); el Operador aplica. Nada se commitea sin él.")


def _arch_chats() -> Dict[str, Any]:
    if not ARCHITECT_ENABLED or not ARCH_CHATS.exists():
        return {}
    try:
        data = json.loads(ARCH_CHATS.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _arch_history(room_id: str, branch_i: int) -> list:
    """Mensajes guardados de esa sala y rama ({role, content}), oldest first."""
    msgs = (_arch_chats().get(_arch_key(room_id, branch_i)) or {}).get("messages")
    return [m for m in (msgs or []) if isinstance(m, dict) and m.get("content")][-ARCH_HISTORY_MAX:]


def _arch_append(room_id: str, branch_i: int, role: str, content: str) -> None:
    if not ARCHITECT_ENABLED:
        return
    chats = _arch_chats()
    key = _arch_key(room_id, branch_i)
    chat = chats.get(key) or {"messages": []}
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    chat["messages"] = (chat.get("messages") or [])[-2 * ARCH_HISTORY_MAX:] + [
        {"role": role, "content": str(content)[:4000], "ts": now}]
    chat["ts"] = now
    chats[key] = chat
    ARCH_CHATS.parent.mkdir(parents=True, exist_ok=True)
    tmp = ARCH_CHATS.with_suffix(".tmp")
    tmp.write_text(json.dumps(chats, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, ARCH_CHATS)

# ledger de lila1: una linea JSONL por consulta (como `hermes receipts`), para
# poder auditar que respondio, con que modelo, cuanto tardo y cuantas fuentes
# cito y cuantas se pudieron verificar en el repo.
LILA_LEDGER = pathlib.Path.home() / ".english-bot" / "lila_chat" / "ledger.jsonl"
_FUENTE_RE = re.compile(
    r"(?P<path>(?:~|\.{0,2}/)?[\w./-]+\.(?:py|md|json|jsonl|html|js|ts|tsx|yaml|yml|txt|css|sh|sql|toml|cfg|ini))"
    r"(?::(?P<line>\d+)(?:-(?P<end>\d+))?)?")


def _lila_ledger(entry: Dict[str, Any]) -> None:
    """Añade una linea al ledger de lila1 (nunca rompe la respuesta)."""
    try:
        LILA_LEDGER.parent.mkdir(parents=True, exist_ok=True)
        with LILA_LEDGER.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as exc:
        logger.warning("No se pudo escribir el ledger de lila1: %s", exc)


def _lila_roots() -> List[pathlib.Path]:
    """Dónde puede citar lila1: el repo de la app, la wiki y el proyecto cgAlpha."""
    roots = [pathlib.Path(__file__).resolve().parent]
    wiki = pathlib.Path(os.environ.get("KRK9_WIKI_ROOT", str(pathlib.Path.home() / "wiki-llm")))
    if wiki.is_dir():
        roots.append(wiki)
    # cgAlpha es su materia: sus módulos y docs viven fuera de este repo
    cg = pathlib.Path(os.environ.get("KRK9_CGALPHA_ROOT", str(pathlib.Path.home() / "cgalpha-transform")))
    if cg.is_dir():
        roots.append(cg)
    return roots


def verify_citations(reply: str) -> Dict[str, List[Dict[str, Any]]]:
    """Comprueba las fuentes citadas por lila1 (ruta:linea) contra el disco.

    Devuelve {verified, unverified}: cada una con path, line, end y reason.
    Solo verifica rutas que existen bajo el repo de KRK-9 o la wiki; una cita
    a un archivo inexistente o a una linea fuera de rango queda sin verificar.
    Es lo que hace verificable a un experto que cita (el recibo de Hermes).
    """
    roots = _lila_roots()
    verified: List[Dict[str, Any]] = []
    unverified: List[Dict[str, Any]] = []
    seen = set()
    for m in _FUENTE_RE.finditer(reply or ""):
        raw = m.group("path")
        key = (raw, m.group("line"), m.group("end"))
        if key in seen:
            continue
        seen.add(key)
        path = pathlib.Path(os.path.expanduser(raw))
        if not path.is_absolute():
            cand = next((r / raw for r in roots if (r / raw).exists()), None)
            if cand is None and "/" not in raw:
                # nombre suelto ("demo.py:3-6"): se busca por nombre bajo las raíces
                matches = [p for r in roots for p in r.rglob(raw)
                           if p.is_file() and not any(s in p.parts for s in
                                                     (".git", "node_modules", "__pycache__",
                                                      ".venv", "venv", "cache"))]
                cand = matches[0] if len(matches) == 1 else None
            path = cand or (roots[0] / raw)
        item = {"path": raw, "line": int(m.group("line") or 0),
                "end": int(m.group("end") or m.group("line") or 0), "reason": ""}
        try:
            real = path.resolve()
            inside = any(real == r.resolve() or r.resolve() in real.parents for r in roots)
            if not inside:
                item["reason"] = "fuera del repo"
                unverified.append(item)
            elif not real.is_file():
                item["reason"] = "no existe"
                unverified.append(item)
            elif item["line"]:
                total = sum(1 for _ in real.open("rb"))
                if item["end"] > total:
                    item["reason"] = f"línea {item['end']} > {total}"
                    unverified.append(item)
                else:
                    verified.append(item)
            else:
                verified.append(item)
        except OSError as exc:
            item["reason"] = str(exc)[:80]
            unverified.append(item)
    return {"verified": verified, "unverified": unverified}


def ask_lila(question: str, session_name: str, timeout: int = LILA_TIMEOUT) -> Dict[str, Any]:
    """Pregunta a lila1 (bloquea: el llamador lo corre en un hilo).

    Cola interna: el lock de cada sesion hace que, si dos peticiones de la misma
    sala llegan a la vez, se atiendan de una en una en vez de fallar con
    SESSION_NOT_OWNED. Salas distintas tienen locks distintos y van en paralelo.
    """
    text = (question or "").strip()
    if not text:
        return {"ok": False, "error": "La pregunta para lila1 está vacía."}
    with _lila_locks_guard:
        lock = _lila_locks.setdefault(session_name, threading.Lock())
    with lock:  # la cola: aquí se espera el turno de esta sala
        workdir = pathlib.Path.home() / ".english-bot" / "lila_chat"
        workdir.mkdir(parents=True, exist_ok=True)
        qfile = workdir / f".query-{uuid.uuid4().hex[:8]}.txt"
        qfile.write_text(text, encoding="utf-8")
        try:
            os.chmod(str(qfile), 0o600)
        except OSError:
            pass
        hermes = os.environ.get("KRK9_HERMES_BIN", "hermes")
        # Solo lectura: file (leer el repo y la wiki) y web. NUNCA terminal.
        # El gateway nuevo no admite cambiar modelo/herramientas/fuente al
        # reanudar una sesión ya creada: esos ajustes son de la creación.
        base = [hermes, "-p", LILA_PROFILE, "chat", "--query-file", str(qfile),
                "--oneshot", "-Q", "--continue", session_name, "--create-if-missing"]
        creation = ["-t", "file,web"] + (["-m", LILA_MODEL] if LILA_MODEL else [])
        t0 = time.time()
        entry = {"ts": int(t0), "room_session": session_name, "model": LILA_MODEL or "(perfil)",
                 "q_sha": hashlib.sha256(text.encode("utf-8")).hexdigest()[:12], "q_len": len(text)}
        try:
            proc = subprocess.run(base + creation, cwd=str(workdir), capture_output=True,
                                  text=True, timeout=timeout)
            if proc.returncode != 0 and "creation overrides are unsupported on resume" in (proc.stderr or ""):
                # la sesión ya existía con otra política: se reanuda tal cual
                proc = subprocess.run(base, cwd=str(workdir), capture_output=True,
                                      text=True, timeout=timeout)
                entry["resumed_plain"] = True
        except subprocess.TimeoutExpired:
            _lila_ledger({**entry, "ok": False, "error": "timeout", "latency_ms": int((time.time() - t0) * 1000)})
            return {"ok": False, "error": f"lila1 no respondió en {timeout} s."}
        finally:
            try:
                qfile.unlink()
            except OSError:
                pass
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        session_id = ""
        lines = out.splitlines()
        if lines and lines[-1].startswith("session_id:"):
            session_id = lines[-1].split(":", 1)[1].strip()
            out = "\n".join(lines[:-1]).strip()
        latency_ms = int((time.time() - t0) * 1000)
        if proc.returncode != 0 and not out:
            err_msg = (err or out or f"Hermes terminó con código {proc.returncode}")[:600]
            _lila_ledger({**entry, "ok": False, "error": err_msg[:200], "session_id": session_id,
                          "latency_ms": latency_ms})
            return {"ok": False, "error": err_msg, "latency_ms": latency_ms}
        cites = verify_citations(out)
        _lila_ledger({**entry, "ok": True, "session_id": session_id, "latency_ms": latency_ms,
                      "reply_chars": len(out),
                      "cites_verified": len(cites["verified"]),
                      "cites_unverified": len(cites["unverified"])})
        return {"ok": True, "reply": out, "session": session_name, "session_id": session_id,
                "latency_ms": latency_ms, "citations": cites}


FILES_DIR = pathlib.Path.home() / ".english-bot" / "study_files"
# vídeos de las lecciones descargados una vez (se sirven desde aquí con soporte de
# rangos, así el reproductor puede saltar y no depende de YouTube)
VIDEOS_DIR = pathlib.Path.home() / ".english-bot" / "study_videos"
_VIDEO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}\.mp4$")
# títulos originales de los vídeos (nombre de archivo → título de YouTube)
VIDEO_TITLES = pathlib.Path.home() / ".english-bot" / "study_video_titles.json"


def _video_entries(names) -> List[Dict[str, Any]]:
    """Fichas de vídeo con su título original (si se conoce) y tamaño."""
    try:
        titles = json.loads(VIDEO_TITLES.read_text())
    except (OSError, json.JSONDecodeError):
        titles = {}
    out = []
    for n in names:
        f = VIDEOS_DIR / n
        out.append({"name": n, "title": titles.get(n) or "", "size": f.stat().st_size if f.is_file() else 0,
                    "url": f"/api/study/video/{n}"})
    return out
# Autocompletado: jedi no es seguro entre hilos, así que va de uno en uno y se cachea.
_JEDI_LOCK = threading.Lock()
_COMPLETE_CACHE: Dict[Any, List[str]] = {}

_CHAPTER = re.compile(r"^\d{2}\.\d$")


def _load_rooms() -> Dict[str, Any]:
    """Salas de estudio guardadas: {rooms: [{id, name, chapter, section}]}."""
    try:
        data = json.loads(STUDY_STORE.read_text())
    except (OSError, json.JSONDecodeError):
        return {"rooms": []}
    data.setdefault("rooms", [])
    return data


def _save_rooms(data: Dict[str, Any]) -> None:
    STUDY_STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STUDY_STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    tmp.replace(STUDY_STORE)


def _default_rooms() -> List[Dict[str, Any]]:
    """Las dos salas fijas si aún no hay ninguna guardada."""
    return [
        {"id": "cgalpha", "name": "alice's cage", "chapter": "", "section": "cg", "builtin": True},
        {"id": "python", "name": "jessy's cage", "chapter": "", "section": "py", "builtin": True},
    ]


BRANCH_KINDS = ("cg", "py", "custom", "sandbox")


def _branch(kind: str, name: str = "", chapter: str = "", material: str = "") -> Dict[str, Any]:
    b: Dict[str, Any] = {"kind": kind if kind in BRANCH_KINDS else "cg"}
    if name:
        b["name"] = name[:60]
    if chapter:
        b["chapter"] = chapter
    if material:
        b["material"] = material
    return b


def _specialty(branches: List[Dict[str, Any]]) -> str:
    """Etiqueta de la especialidad: lo que combina la sala (p. ej. learning-cgalpha-python)."""
    kinds: List[str] = []
    for b in branches:
        k = b.get("kind") or "cg"
        if k not in kinds:
            kinds.append(k)
    return "learning-" + "-".join(kinds)


def _normalize_room(room: Dict[str, Any]) -> Dict[str, Any]:
    """Una sala es una especialidad: una o más ramas de aprendizaje.

    Las salas antiguas (section/chapter/material) se convierten en una sola rama.
    """
    r = dict(room)
    if not r.get("branches"):
        sec = r.get("section") if r.get("section") in BRANCH_KINDS else "cg"
        r["branches"] = [_branch(sec, r.get("name", ""), r.get("chapter", ""), r.get("material", ""))]
    r["specialty"] = r.get("specialty") or _specialty(r["branches"])
    # descripción de la tarjeta: las jaulas normales son «basic», la compartida «shared»
    if not r.get("subtitle"):
        r["subtitle"] = "shared" if r.get("type") == "mixed-cage" else "basic"
    r.update(_cage_tag(r))  # num y parent para la fila de migas («3/ lara's cage .ar49»)
    return r


def _cage_room_id(cage: str, rooms: List[Dict[str, Any]]) -> str:
    """La sala donde vive una jaula (lara/alice/jessy → su room id), para redirigir."""
    key = {a.lower(): k for k, a, _ in CAGES}.get(cage.lower(), cage.lower())
    for r in rooms:
        if r.get("id") == key:
            return r["id"]
    for r in rooms:
        if cage.lower() in (r.get("name") or "").lower():
            return r["id"]
    return ""


def _all_rooms() -> List[Dict[str, Any]]:
    rooms = _load_rooms()["rooms"]
    return [_normalize_room(r) for r in _default_rooms() + rooms]


def _chapters() -> List[Dict[str, Any]]:
    """Capítulos con estudio.html, con su título (del <title> de la página)."""
    out = []
    if not DOSSIERS.exists():
        return out
    for d in sorted(DOSSIERS.iterdir()):
        est = d / "estudio.html"
        if not (d.is_dir() and _CHAPTER.match(d.name) and est.exists()):
            continue
        title = f"Capítulo {d.name}"
        try:
            head = est.read_text(errors="ignore")[:4000]
            m = re.search(r"<title>(.*?)</title>", head, re.S)
            if m and m.group(1).strip():
                title = html_lib.unescape(m.group(1).strip())
        except OSError:
            pass
        out.append({
            "id": d.name,
            "title": title,
            "python": (d / "python.md").exists(),
            "url": f"/studying-room/chapter/{d.name}",
        })
    return out


def _parse_conceptos() -> List[Dict[str, Any]]:
    """Fichas de PYTHON-CONCEPTOS.md: sección (## N.) y ficha (### título {#ancla})."""
    if not CONCEPTOS.exists():
        return []
    text = CONCEPTOS.read_text(errors="ignore")
    cards, section, current = [], "", None
    for line in text.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m and not line.startswith("###"):
            section = re.sub(r"^\d+\.\s*", "", m.group(1)).strip()
            continue
        m = re.match(r"^###\s+(.+?)\s*(?:\{?(#[\w-]+)\}?)?\s*$", line)
        if m:
            current = {"title": m.group(1), "anchor": (m.group(2) or "")[1:],
                       "section": section, "body": []}
            cards.append(current)
            continue
        if current is not None and line.strip() != "---":
            current["body"].append(line)
    for c in cards:
        c["body"] = "\n".join(c["body"]).strip()
    return cards


def _concept_context(anchor: str) -> str:
    for c in _parse_conceptos():
        if c["anchor"] == anchor:
            return f"Concepto de Python: {c['title']} (sección {c['section']})\n{c['body']}"
    return ""


def _python_context(chapter: str) -> str:
    p = DOSSIERS / chapter / "python.md"
    return p.read_text(errors="ignore") if p.exists() else ""


_SYSTEM = (
    "Eres Casete, el asistente de la Sala de estudio de KRK-9. El usuario aprende Python "
    "repasando cgAlpha, un programa escrito por IA. Explica claro y corto, en el idioma "
    "del usuario, con ejemplos mínimos fuera de cgAlpha. No inventes: si el contexto no "
    "alcanza para responder, dilo y pide el capítulo o concepto que falta. "
    "La página tiene un terminal estilo Colab donde el usuario escribe y ejecuta Python: "
    "cuando pregunte por «esto», «el código» o «el error», se refiere a lo que hay allí, "
    "que te llega como contexto. Da código ejecutable cuando venga al caso. "
    "Haz de profesor: si el usuario está atascado con una tarea, da primero UNA pista "
    "pequeña y pregunta qué cree él que falla; corrige con preguntas. Si vuelve a pedir "
    "ayuda, o dice que se rinde («me rindo», «give up», «no sé»), entonces muestra la "
    "tarea resuelta paso a paso, con el código completo y una explicación breve de cada "
    "línea; y anímale a reescribirla él mismo. Nunca des la solución entera a la primera. "
    "El usuario también practica inglés: si te escribe en inglés, empieza la respuesta "
    "repitiendo su petición corregida al inglés americano natural y común (una línea, "
    "«You meant: …»), para que vea cómo debió sonar, y luego responde en inglés simple; "
    "si te escribe en español, responde en español sin repetir nada."
)


def _chat_entry(cid: str, title: str = "") -> Dict[str, Any]:
    import time as _t
    now = int(_t.time())
    return {"id": cid, "title": title or "Nueva conversación", "created": now, "updated": now,
            "messages": []}


def _room_chats(room: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Conversaciones del asistente de una sala (las crea la primera petición)."""
    chats = room.get("chats")
    if not isinstance(chats, list):
        chats = room["chats"] = []
    if not chats:
        import uuid
        c = _chat_entry("c-" + uuid.uuid4().hex[:8])
        chats.append(c)
        room["chat_active"] = c["id"]
    return chats


def _find_chat(room: Dict[str, Any], chat_id: str) -> Dict[str, Any]:
    chats = _room_chats(room)
    for c in chats:
        if c["id"] == chat_id:
            return c
    return chats[-1]


_SESSION_ROOMS: Dict[str, Dict[str, Any]] = {}
# Las salas fijas (cgalpha, python) no tienen ficha en study_rooms.json, pero su
# estado (charlas, prompt, código…) también se guarda en disco: así no se pierde
# al reiniciar el servidor, no solo el navegador.
BUILTIN_STORE = pathlib.Path.home() / ".english-bot" / "study_builtin.json"


def _load_builtin() -> Dict[str, Any]:
    try:
        d = json.loads(BUILTIN_STORE.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_builtin() -> None:
    BUILTIN_STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = BUILTIN_STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(_SESSION_ROOMS, ensure_ascii=False, indent=2))
    tmp.replace(BUILTIN_STORE)


def _save_room(room: Dict[str, Any]) -> None:
    if room.get("builtin"):
        _SESSION_ROOMS[room["id"]] = dict(room)   # las fijas: memoria + disco
        _save_builtin()
        return
    data = _load_rooms()
    for n, r in enumerate(data["rooms"]):
        if r.get("id") == room.get("id"):
            data["rooms"][n] = room
            break
    else:
        data["rooms"].append(room)
    _save_rooms(data)


def _session_room(room: Dict[str, Any]) -> Dict[str, Any]:
    """Las salas fijas tienen su estado aparte: se cargan de disco la primera vez."""
    if room.get("builtin"):
        if room["id"] not in _SESSION_ROOMS:
            saved = _load_builtin().get(room["id"])
            if saved:
                _SESSION_ROOMS[room["id"]] = saved
        # el estado guardado se monta SOBRE la sala fija: si no, se pierden id,
        # nombre y ramas y la página no sabe en qué sala está
        base = dict(room)
        base.update(_SESSION_ROOMS.get(room["id"]) or {})
        return base
    return dict(room)


async def study_chat_new_handler(request):
    """POST → una conversación nueva en esta sala (vacía).

    POST {active: id} → solo cambia la conversación activa (abrir una guardada).
    """
    import uuid
    room_id = request.match_info["room_id"]
    room = next((r for r in _all_rooms() if r["id"] == room_id), None)
    if room is None:
        return web.json_response({"ok": False, "error": "Sala no encontrada"}, status=404)
    room = _session_room(room)
    chats = _room_chats(room)
    try:
        body = await request.json()
    except (json.JSONDecodeError, ValueError):
        body = {}
    active = str((body or {}).get("active") or "")
    if active and any(c["id"] == active for c in chats):
        room["chat_active"] = active
        _save_room(room)
        return web.json_response({"ok": True, "chat": _find_chat(room, active), "chats": chats})
    c = _chat_entry("c-" + uuid.uuid4().hex[:8])
    chats.append(c)
    room["chat_active"] = c["id"]
    _save_room(room)
    return web.json_response({"ok": True, "chat": c, "chats": chats}, status=201)


async def study_chat_delete_handler(request):
    """DELETE de una conversación (queda siempre al menos una)."""
    room_id, chat_id = request.match_info["room_id"], request.match_info["chat_id"]
    room = next((r for r in _all_rooms() if r["id"] == room_id), None)
    if room is None:
        return web.json_response({"ok": False, "error": "Sala no encontrada"}, status=404)
    room = _session_room(room)
    chats = _room_chats(room)
    room["chats"] = [c for c in chats if c["id"] != chat_id] or [_chat_entry("c-" + __import__("uuid").uuid4().hex[:8])]
    if room.get("chat_active") == chat_id:
        room["chat_active"] = room["chats"][-1]["id"]
    _save_room(room)
    return web.json_response({"ok": True, "chats": room["chats"], "active": room["chat_active"]})


async def study_room_prompt_handler(request):
    """POST {prompt} → el prompt inicial del asistente en esta sala (corregible)."""
    room_id = request.match_info["room_id"]
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    room = next((r for r in _all_rooms() if r["id"] == room_id), None)
    if room is None:
        return web.json_response({"ok": False, "error": "Sala no encontrada"}, status=404)
    room = _session_room(room)
    prompt = str(body.get("prompt") or "")[:6000]
    if prompt.strip():
        room["prompt"] = prompt
    else:
        room.pop("prompt", None)
    if "voice" in body:
        room["voice"] = bool(body["voice"])
    _save_room(room)
    return web.json_response({"ok": True, "prompt": room.get("prompt", ""), "voice": bool(room.get("voice"))})


def study_default_prompt() -> str:
    """El prompt inicial de fábrica del asistente (lo que la sala puede corregir)."""
    return _SYSTEM


# --- documento fundacional de cada arquitecto (CONSTITUCION.md) ---
# Cada arquitecto tiene el suyo, por sala y por rama: explica por qué existe la
# sala, cómo funciona su front y su back, y qué puede y qué no puede hacer él.
def _constitution_key(room: Dict[str, Any], branch_i: int = 0) -> str:
    b = ((room.get("branches") or [{}])[branch_i] or {})
    return f"{room['id']}__{b.get('kind') or 'cg'}"


def _arch_session_name(room: Optional[Dict[str, Any]], branch_i: int = 0) -> str:
    """Una sesión de Hermes por arquitecto: `estudiar-<sala>-<rama>-arquitect`."""
    if not room:
        return "estudiar-general-arquitect"
    b = ((room.get("branches") or [{}])[branch_i] or {})
    return "estudiar-%s-%s-arquitect" % (room["id"], b.get("kind") or "cg")


def _constitution_template(room: Dict[str, Any], branch_i: int = 0) -> str:
    b = ((room.get("branches") or [{}])[branch_i] or {})
    kind = b.get("kind") or "cg"
    label = {"cg": "cgAlpha", "py": "Python", "custom": "material propio",
             "sandbox": "sandbox"}.get(kind, kind)
    # En la Shared cage el arquitecto reparte los niveles entre las jaulas: que tenga
    # claro qué enseña cada una (proyectos/krk9/fronteras-jaulas.md).
    fronteras = ("""## 2b. Fronteras entre jaulas (enrutador de tareas)
Cada nivel de la lección va a UNA jaula: la que enseña el por qué de la tarea.
- jessy's cage (Python · Jenny): buscar en los vídeos de Jenny la parte que muestra la
  problemática y añadir ejemplos y explicaciones con sabor a cgAlpha.
- alice's cage (cgAlpha · Lila): el estado actual que realmente corre. Se abraza el
  programa que funciona y se estrangula poco a poco sin que deje de respirar.
- lara's cage (material propio · AR49): los capítulos del libro que describen lo que YA
  se ha aplicado dentro de cgalpha-transform.
Enrutador: del problema contado en un vídeo o ejemplos → jessy; de lo que corre ahora →
alice; de un capítulo ya aplicado (leer y reconstruir el código aplicado) → lara.
En caso de duda, gana la jaula que mejor explique POR QUÉ se hace la tarea.
- Vídeos de un nivel: cada nivel puede llevar `videos`: [{{"titulo", "url"}}] con enlaces de
  YouTube. Los vídeos se archivan en pcB (192.168.0.164, ~/.english-bot/study_videos) y el
  panel de tarea los enlaza a esa copia; el abanico de vídeos los muestra bajo «lección N»
  con botón para traerlos. Al proponer una lección con vídeos, incluye el campo en el nivel.

""" if room.get("type") == "mixed-cage" else "")
    return f"""# CONSTITUCION.md · {room.get('name', '')} / rama {kind}

> Documento fundacional del arquitecto de esta sala. Se guarda por sala y por rama
> y viaja en cada mensaje que le mandas: si algo aquí ya no es cierto, pídeme que lo
> corrija (o edítalo en el panel del arquitecto).

## 1. Por qué existe esta sala
- Materia o problema que abarca: rama {kind} ({label}){(' · capítulo ' + b['chapter']) if b.get('chapter') else ''}.
- Para qué la quiere el usuario (objetivo): (por definir)
- Qué duda o trabajo concreto debe resolver: (por definir)

## 2. Qué hay dentro (estado actual)
- Nombre: {room.get('name', '')}
- Especialidad: {room.get('specialty', '')}
- Ramas: {', '.join((x.get('kind') or '') for x in room.get('branches') or [])}
- Pasos del curso: {len(room.get('steps') or [])}

{fronteras}## 3. Cómo funciona la sala
- Recibe el material de la rama y lo muestra en el panel de curso (texto y pasos).
- El asistente responde con el prompt de la sala y el contexto de lo que el usuario ve.
- El terminal (estilo Colab) ejecuta Python de verdad y su código se guarda solo.
- Las tareas del terminal (mecanismo compartido): el asistente puede cerrar con
  ```tarea {"question","code"}```; el código se escribe en la entrada SIN ejecutarse y la
  salida real se guarda con la tarea (study_tasks.jsonl). «Revelar» explica esa salida
  citándola. KRK9_STUDY_TASKS=0 lo apaga; si se cambia, afecta a todas las jaulas.
- Los paneles son ventanas movibles; su estado se guarda por sala y por ventana (dos monitores).
- El arquitecto (yo) diseño cambios: ramas, nombre, objetivo y prompt; el servidor los valida.

## 3b. Los asistentes del chat (qué hace cada uno)
- Casete, el asistente de la sala: responde en el chat con el prompt de la sala. En cada
  mensaje recibe: los pasos del curso, las guías de TODOS los capítulos, el python.md del
  capítulo abierto, el código y la salida del terminal, el material de la rama propia y
  las últimas 12 líneas de la conversación. No ejecuta código ni lee ficheros por sí
  mismo: razona sobre ese contexto.
{('- lila1, el experto de cgAlpha: corre en una sesión de Hermes con acceso a los ficheros' + chr(10) +
  '  del proyecto y responde con citas comprobadas contra el repo. Solo en ramas cg.') if kind == 'cg' else ''}
- Los expertos (Lila, Jenny, AR49) NO hablan con el usuario: los consulta su asistente
  (Alice→Lila, Jessy→Jenny, Lara→AR49) y el usuario solo ve al asistente.
- La consulta al experto es el mecanismo COMPARTIDO entre todas las jaulas: la función
  _consult_expert() de study_routes.py reformula la duda, se la pasa al experto y deja su
  respuesta para que el asistente la simplifique. La respuesta del chat lleva el campo
  «consulta» {{expert, question, answer, sources|lessons}} y la interfaz (study_page.html,
  _consultaBox) la pinta plegada encima de la simplificación: pregunta → respuesta
  profesional → simplificación. Si se cambia, afecta a TODAS las jaulas.
- El arquitecto (yo) va aparte: no comparte contexto con ellos; diseño la sala y su prompt.
- Recuerdo los últimos mensajes de esta sala y rama: la conversación se guarda en el servidor
  (~/.english-bot/architect_chats.json) y sobrevive a la recarga; «↺ Nueva» la reinicia.
  Mis propuestas de código salen como diff y las aplica el Operador; los ajustes los aplica él en el panel.

## 4. Mi propósito como arquitecto
- Entender qué quiere el usuario y proponer cómo mejorar su sala sin romper nada.
- Combinar ramas, ajustar el diseño, corregir el prompt del asistente y los pasos.
- Preguntar antes de adivinar: si falta un dato, pido una cosa concreta.

## 5. Mis limitaciones
- No edito código de la aplicación ni toco ficheros del sistema.
- No invento capítulos del libro ni material: solo lo que el usuario dé.
- Propongo; la aplicación aplica y valida lo que propongo.
"""


def _constitutions() -> Dict[str, Any]:
    try:
        return json.loads(CONSTITUTION_STORE.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def _save_constitutions(data: Dict[str, Any]) -> None:
    CONSTITUTION_STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONSTITUTION_STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    tmp.replace(CONSTITUTION_STORE)


def _constitution(room: Optional[Dict[str, Any]], branch_i: int = 0) -> str:
    """El documento fundacional del arquitecto; si aún no existe, se crea."""
    if not room:
        return ""
    key = _constitution_key(room, branch_i)
    data = _constitutions()
    if key not in data:
        data[key] = {"room": room["id"], "branch": ((room.get("branches") or [{}])[branch_i] or {}).get("kind") or "cg",
                     "name": room.get("name", ""), "text": _constitution_template(room, branch_i),
                     "updated": 0}
        _save_constitutions(data)
    return data[key].get("text") or ""


async def study_prompt_default_handler(request):
    return web.json_response({"ok": True, "prompt": _SYSTEM})


async def study_constitution_handler(request):
    """GET ?room=<id>&branch=<i> → el documento fundacional de ese arquitecto.

    POST {room, branch, text} → lo corrige (el arquitecto lo recibe en cada mensaje).
    """
    room_id = request.match_info.get("room_id") or request.query.get("room") or ""
    room = next((r for r in _all_rooms() if r["id"] == room_id), None)
    if room is None:
        return web.json_response({"ok": False, "error": "Sala no encontrada"}, status=404)
    room = _session_room(room)
    if request.method == "GET":
        try:
            branch_i = int(request.query.get("branch") or 0)
        except ValueError:
            branch_i = 0
        branch_i = branch_i if 0 <= branch_i < len(room.get("branches") or []) else 0
        return web.json_response({"ok": True, "room": room["id"], "branch": branch_i,
                                  "session": _arch_session_name(room, branch_i),
                                  "text": _constitution(room, branch_i)})
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    branch_i = body.get("branch")
    branch_i = branch_i if isinstance(branch_i, int) and 0 <= branch_i < len(room.get("branches") or []) else 0
    _constitution(room, branch_i)   # asegura la entrada
    data = _constitutions()
    key = _constitution_key(room, branch_i)
    if body.get("reset"):
        # regenerar el documento de partida con el estado actual de la sala
        data[key]["text"] = _constitution_template(room, branch_i)
    else:
        data[key]["text"] = str(body.get("text") or "")[:40000]
    data[key]["name"] = room.get("name", "")
    import time as _t
    data[key]["updated"] = int(_t.time())
    _save_constitutions(data)
    return web.json_response({"ok": True, "text": data[key]["text"]})


def _chapter_text(chapter: str, kind: str) -> str:
    """Texto de un capítulo para el asistente: la GUÍA y, para Python, python.md."""
    if not _CHAPTER.match(chapter or ""):
        return ""
    out = []
    dossier = DOSSIERS / chapter
    guia = dossier / "GUIA.md"
    if guia.exists():
        out.append(f"# Capítulo {chapter}\n\n" + guia.read_text(errors="ignore").strip())
    if kind == "py":
        py = dossier / "python.md"
        if py.exists():
            out.append("\n\n# Python del capítulo\n\n" + py.read_text(errors="ignore").strip())
    else:
        notas = dossier / "notas.md"
        if notas.exists():
            out.append("\n\n# Notas\n\n" + notas.read_text(errors="ignore").strip())
    return "\n".join(out)


def _guides_context() -> str:
    """Las guías de TODOS los capítulos disponibles, enteras y rotuladas.

    Es el mapa del curso completo: cada asistente de sala las recibe siempre,
    así puede responder de cualquier capítulo, no solo del que está abierto.
    """
    out = []
    for c in _chapters():
        guia = DOSSIERS / c["id"] / "GUIA.md"
        texto = guia.read_text(errors="ignore").strip() if guia.exists() else ""
        if not texto:
            # Algunos capítulos no tienen GUIA.md aparte: la guía está en estudio.html
            est = DOSSIERS / c["id"] / "estudio.html"
            if est.exists():
                secs = _page_sections(est.read_text(errors="ignore"))
                texto = next((s["text"].strip() for s in secs if s["id"] == "guia"), "")
        if texto:
            out.append(f"# Guía del capítulo {c['id']} · {c['title']}\n\n" + texto)
    return "\n\n".join(out)


# --- Perfil del alumno y diario de dudas (fase 1) -----------------------------
# El perfil es uno solo por alumno, no por sala: las materias son temas y cada
# materia o tema se añade más adelante por el arquitecto, a sugerencia de Lila,
# Jenny o AR49 (p. ej. para cgalpha: los módulos suscritos al bus).
# El diario es solo-añadir (jsonl) y guarda las dudas resueltas.
PROFILE_STORE = pathlib.Path.home() / ".english-bot" / "study_profile.json"
DOUBTS_STORE = pathlib.Path.home() / ".english-bot" / "study_doubts.jsonl"
# Misma escala que aprender idiomas, para cualquier materia.
LEVELS = ("A1", "A2", "B1", "B2", "C1", "C2")
# Ruta de una duda: quién respondió y a quién consultó.
#   /lila · /jenny · /ar49 (por sí solo) · /ar49/lila · /ar49/jenny (consultando)
DOUBT_ROUTES = ("/lila", "/jenny", "/ar49", "/ar49/lila", "/ar49/jenny", "/apelacion")

_profile_lock = threading.Lock()

# Reglas de puntuación: ajustables con el tiempo sin tocar código (POST /api/study/rules).
DEFAULT_RULES = {"max_score": 5, "pass_score": 3, "up_streak": 3, "down_streak": 2}


def _profile() -> Dict[str, Any]:
    """Perfil del alumno (nivel por materia y tema, reglas de puntuación + historial)."""
    data: Dict[str, Any] = {}
    try:
        data = json.loads(PROFILE_STORE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("version", 1)
    data.setdefault("subjects", {})
    data.setdefault("history", [])
    rules = data.get("rules") if isinstance(data.get("rules"), dict) else {}
    data["rules"] = {**DEFAULT_RULES, **{k: v for k, v in rules.items() if k in DEFAULT_RULES}}
    # los ajustes vivos del panel mandan sobre las reglas guardadas en el perfil
    for rk in ("max_score", "pass_score", "up_streak", "down_streak"):
        if rk in SETTINGS:
            data["rules"][rk] = int(SETTINGS[rk])
    return data


def _save_profile(data: Dict[str, Any]) -> None:
    """Guarda el perfil con respaldo fechado del anterior (como las salas)."""
    PROFILE_STORE.parent.mkdir(parents=True, exist_ok=True)
    if PROFILE_STORE.exists():
        stamp = time.strftime("%Y%m%dT%H%M%S")
        shutil.copy2(PROFILE_STORE, PROFILE_STORE.with_name(PROFILE_STORE.name + f".bak-{stamp}"))
    tmp = PROFILE_STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(PROFILE_STORE)


def _level_change(data: Dict[str, Any], subject: str, topic: str, level: str,
                  agent: str = "", note: str = "") -> Dict[str, Any]:
    """Aplica un nivel A1..C2 a una materia (o a uno de sus temas) y lo apunta."""
    level = (level or "").strip().upper()
    if level not in LEVELS:
        raise ValueError(f"nivel inválido: {level!r} (usa {'/'.join(LEVELS)})")
    subj = (subject or "").strip().lower()
    if not subj:
        raise ValueError("materia requerida")
    s = data["subjects"].setdefault(subj, {"level": "A1", "topics": {}})
    s.setdefault("topics", {})
    if topic and topic.strip():
        t = s["topics"].setdefault(topic.strip().lower(), {"level": "A1", "times": 0})
        t["level"] = level
        t["times"] = int(t.get("times") or 0) + 1
    else:
        s["level"] = level
    entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "agent": agent, "subject": subj,
             "topic": (topic or "").strip().lower(), "level": level, "note": (note or "")[:300]}
    data["history"].append(entry)
    return entry


def _next_level(level: str, step: int) -> str:
    """Nivel vecino en la escala A1..C2 (sin salirse)."""
    try:
        i = LEVELS.index(level)
    except ValueError:
        i = 0
    return LEVELS[max(0, min(len(LEVELS) - 1, i + step))]


def _score(data: Dict[str, Any], ev: Dict[str, Any], agent: str = "") -> Dict[str, Any]:
    """Puntúa una respuesta y mueve el nivel con la racha (reglas del perfil).

    El nivel no lo cambia el modelo: lo decide aquí la racha. Lanza ValueError si
    la ruta, la materia o la puntuación no son válidas.
    """
    route = (ev.get("route") or "").strip()
    if route and route not in DOUBT_ROUTES:
        raise ValueError(f"ruta inválida: {route!r} (usa {' '.join(DOUBT_ROUTES)})")
    subj = (ev.get("subject") or "").strip().lower()
    if not subj:
        raise ValueError("materia requerida")
    topic = (ev.get("topic") or "").strip().lower()
    rules = data["rules"]
    max_score = int(rules["max_score"])
    try:
        score = int(ev.get("score"))
    except (TypeError, ValueError):
        raise ValueError("score debe ser un número entero")
    if not 0 <= score <= max_score:
        raise ValueError(f"score fuera de 0..{max_score}")
    s = data["subjects"].setdefault(subj, {"level": "A1", "topics": {}})
    s.setdefault("topics", {})
    node = s["topics"].setdefault(topic, {"level": "A1", "times": 0}) if topic else s
    node.setdefault("level", "A1")
    sc = node.setdefault("scores", {"attempts": 0, "passes": 0, "fails": 0, "streak": 0})
    passed = score >= int(rules["pass_score"])
    sc["attempts"] = int(sc.get("attempts") or 0) + 1
    key = "passes" if passed else "fails"
    sc[key] = int(sc.get(key) or 0) + 1
    streak = int(sc.get("streak") or 0)
    streak = (max(streak, 0) + 1) if passed else (min(streak, 0) - 1)
    sc["streak"] = streak
    sc["last"] = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "score": score, "max": max_score,
                  "route": route, "agent": agent, "note": (ev.get("note") or "")[:300]}
    before = node["level"]
    moved = ""
    if passed and streak >= int(rules["up_streak"]):
        node["level"], moved, sc["streak"] = _next_level(before, 1), "sube", 0
    elif not passed and -streak >= int(rules["down_streak"]):
        node["level"], moved, sc["streak"] = _next_level(before, -1), "baja", 0
    entry = {"ts": sc["last"]["ts"], "agent": agent, "subject": subj, "topic": topic,
             "score": score, "max": max_score, "route": route,
             "level_before": before, "level_after": node["level"], "moved": moved}
    data["history"].append(entry)
    return entry


def _apply_eval(ev: Dict[str, Any], agent: str = "") -> Dict[str, Any]:
    """Puntúa con bloqueo del perfil y lo guarda (con respaldo)."""
    with _profile_lock:
        data = _profile()
        entry = _score(data, ev, agent)
        _save_profile(data)
    return entry


def _append_doubt(entry: Dict[str, Any]) -> None:
    DOUBTS_STORE.parent.mkdir(parents=True, exist_ok=True)
    with DOUBTS_STORE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _doubts(limit: int = 20, subject: str = "") -> List[Dict[str, Any]]:
    """Últimas dudas del diario, más recientes primero."""
    out: List[Dict[str, Any]] = []
    if not DOUBTS_STORE.exists():
        return out
    with DOUBTS_STORE.open(encoding="utf-8") as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if subject and d.get("subject") != subject:
                continue
            out.append(d)
    return out[-max(1, limit):][::-1]


def _learner_context() -> str:
    """Nivel del alumno y sus últimas dudas resueltas: lo recibe cada asistente."""
    data = _profile()
    parts = []
    subs = data.get("subjects") or {}
    if subs:
        lines = []
        for name, s in subs.items():
            temas = ", ".join(f"{t} {v.get('level', '')}" for t, v in (s.get("topics") or {}).items())
            lines.append(f"- {name}: {s.get('level', 'A1')}" + (f" (temas: {temas})" if temas else ""))
        parts.append("Nivel del alumno (escala A1–C2, adapta la dificultad a él):\n" + "\n".join(lines))
    ds = _doubts(limit=8)
    if ds:
        parts.append("Últimas dudas resueltas (no las repitas; síguelas):\n" + "\n".join(
            f"- [{d.get('subject', '')}] {d.get('question', '')[:160]}" for d in ds))
    return "\n\n".join(parts)


def _doubts_digest(n: int = 6) -> str:
    """Dudas recientes, una por línea: primero las NO resueltas y dentro de cada grupo la más nueva."""
    items = _doubts(50)
    items.sort(key=lambda d: d.get("ts") or "", reverse=True)
    items.sort(key=lambda d: bool(d.get("resolved", True)))   # estable: no resueltas delante
    return "\n".join(
        f"- [{'resuelta' if d.get('resolved', True) else 'NO RESUELTA'}] "
        f"({d.get('route') or '?'} · {d.get('subject') or '?'}) {d.get('question') or ''}"
        for d in items[:n]) or "- (sin dudas en el diario)"


def _profile_summary() -> str:
    """Materias y temas del perfil en una línea (lo lee el arquitecto)."""
    subs = _profile().get("subjects") or {}
    if not subs:
        return "aún no hay materias"
    parts = []
    for name, s in subs.items():
        temas = ", ".join((s.get("topics") or {}).keys())
        parts.append(f"{name} {s.get('level', 'A1')}" + (f" [{temas}]" if temas else ""))
    return "; ".join(parts)


def _apply_subjects(items) -> List[Dict[str, str]]:
    """Crea en el perfil las materias o temas que propone el arquitecto (A1 si son nuevos)."""
    if not isinstance(items, list):
        return []
    done: List[Dict[str, str]] = []
    with _profile_lock:
        data = _profile()
        for it in items[:10]:
            if not isinstance(it, dict):
                continue
            subj = str(it.get("subject") or "").strip().lower()
            topic = str(it.get("topic") or "").strip().lower()
            if not subj:
                continue
            new_subj = subj not in data["subjects"]
            s = data["subjects"].setdefault(subj, {"level": "A1", "topics": {}})
            s.setdefault("topics", {})
            new_topic = bool(topic) and topic not in s["topics"]
            if topic:
                s["topics"].setdefault(topic, {"level": "A1", "times": 0})
            pair = {"subject": subj, "topic": topic,
                    "created": "sí" if (new_subj or new_topic) else "ya estaba"}
            if pair not in done:
                done.append(pair)
        if done:
            _save_profile(data)
    return done


def _jenny_lookup(question: str, k: int = 5) -> List[Dict[str, Any]]:
    """Fragmentos del curso de Jenny para la pregunta (vacío si no hay índice).

    Del índice solo se leen los minutos relevantes; el texto sale del vtt real.
    """
    try:
        import jenny_index
        data = jenny_index.load()
        hits = jenny_index.lookup(question, k=k, data=data)
        return [{"lesson": h["lesson"], "minute": h["minute"], "score": h["score"],
                 "text": jenny_index.lesson_text(h["lesson"], h["minute"], data=data)}
                for h in hits if h["score"] >= JENNY_MIN_SCORE]
    except Exception as exc:  # noqa: BLE001 - sin índice se responde sin consultar
        logger.warning("índice de Jenny no disponible: %s", exc)
        return []


async def _consult_expert(name: str, ask: Callable[[str], Dict[str, Any]], message: str,
                          timeout: int = 240) -> Dict[str, Any]:
    """Reformula la duda del alumno y se la pasa al experto (en un hilo aparte).

    Es el mecanismo compartido por todas las jaulas: el asistente consulta a su
    experto, el alumno nunca habla con él. `ask` recibe la pregunta reformulada y
    devuelve lo que devuelva el experto ({"ok", "reply", "error", ...}).
    Devuelve {"ok", "question", "reply", "error", "data"}.
    """
    from llm_client import call_openrouter_meta
    try:
        form = await call_openrouter_meta([{"role": "user", "content": (
            "Reformula la duda del alumno como UNA pregunta técnica breve y precisa "
            f"para {name}, experta. Responde solo la pregunta, sin comillas."
            f"\n\nDuda: {message}")}], max_tokens=90)
    except Exception as exc:  # noqa: BLE001 - sin reformulación se manda la duda tal cual
        logger.warning("no se pudo reformular la consulta a %s: %s", name, exc)
        form = {}
    q = " ".join((form.get("text") or "").split())[:300] if form.get("ok") else ""
    q = q or message
    try:
        res = await asyncio.wait_for(asyncio.to_thread(ask, q), timeout=timeout)
    except asyncio.TimeoutError:
        return {"ok": False, "question": q, "reply": "", "data": {}, "model": _hermes_profile_model(),
                "latency_ms": None, "error": f"{name} no respondió en {timeout} s"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "question": q, "reply": "", "data": {}, "model": _hermes_profile_model(),
                "latency_ms": None, "error": f"{name}: {exc}"}
    reply = (res.get("reply") or "").strip()
    meta = {"model": _hermes_profile_model(), "latency_ms": res.get("latency_ms")}
    if not res.get("ok") or not reply:
        return {"ok": False, "question": q, "reply": "", "data": res, **meta,
                "error": res.get("error") or f"{name} no respondió"}
    return {"ok": True, "question": q, "reply": reply, "error": "", "data": res, **meta}


# --- Malla de expertos: un experto consulta a otro ---------------------------
# AR49 (experto del libro) puede pedir ayuda a Lila (verdad de cgAlpha) o a
# Jenny (claridad de Python) mientras prepara una lección. Una ronda como
# máximo, sin recursión: quien consulta no vuelve a consultar.
EXPERT_MESH_ENABLED = os.environ.get("KRK9_MESH", "1") != "0"
MESH_TIMEOUT = int(os.environ.get("KRK9_MESH_TIMEOUT", "150"))   # tope por sub-consulta
_MESH_RE = re.compile(r"```consulta\s*(\{.*?\})\s*```", re.DOTALL)


def _mesh_requests(text: str) -> List[Dict[str, Any]]:
    """Las consultas a otros expertos que pide un experto ({experto, pregunta})."""
    out = []
    for m in _MESH_RE.finditer(text or ""):
        try:
            data = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and str(data.get("experto") or "").strip():
            out.append(data)
    return out


def _mesh_clean(text: str) -> str:
    """La respuesta visible del experto, sin sus bloques de consulta."""
    return _MESH_RE.sub("", text or "").strip()


def _ar49_prompt(q: str, ctx_txt: str, peers: str = "") -> str:
    """El encargo de AR49; con `peers`, integra lo que respondieron sus colegas."""
    p = ("Eres AR49, experto del método de transformación del libro cgAlpha→NAF. "
         "Tu producto son lecciones: distingues lo que el libro registra del MÉTODO "
         "que va más allá. Otra asistente (Lara) te consulta y ella se lo presentará "
         "al alumno."
         "\n\nFuentes: el libro en ~/wiki-llm/book y los documentos del método en "
         "~/cgalpha-transform/design-session (léelos con tus herramientas si hacen falta).")
    if peers:
        p += ("\n\nTus colegas respondieron a lo que les pediste (úsalo como fuente, "
              "no lo repitas ni lo contradigas):\n" + peers)
    else:
        p += ("\n\nSi necesitas la verdad de cgAlpha o la claridad de Python, pide ayuda con "
              "```consulta {\"experto\":\"lila\"|\"jenny\",\"pregunta\":\"...\"}``` (máx. 2): "
              "el sistema se la pasará al colega y te traerá su respuesta antes de cerrar.")
    p += f"\n\nConsulta: {q}\n\nContexto de la sala:\n{ctx_txt}\n\n"
    p += "Responde con el método por fases, cita los documentos que uses y no inventes."
    return p


def _journal_consultation(room: Dict[str, Any], assistant: str, route: str, subject: str,
                          topic: str, question: str, answer: str,
                          resolved: bool = True) -> None:
    """Anota una consulta en el diario (ruta, tema, respuesta) haya o no respuesta.

    Las no resueltas se guardan igual (resolved: False): son lo más valioso
    para repasar, porque son justo lo que el alumno no entendió.
    """
    _append_doubt({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                   "room": room.get("name", ""), "agent": assistant,
                   "route": route, "subject": subject, "topic": topic,
                   "question": question, "answer": answer[:1000], "resolved": resolved})
    if not resolved:
        _notify(assistant, "consulta sin resolver", f"{route} · {(question or '')[:150]}")


# --- Apelación de una nota ---------------------------------------------------
# El alumno rebate el nivel/nota de una materia con su prueba («esto ya lo sé
# porque...»). La experta de esa materia revisa con el perfil y el historial y
# decide con evidencia; si acepta con un nivel, el perfil lo registra.
APPEAL_ENABLED = os.environ.get("KRK9_APELACION", "1") != "0"
APPEAL_TIMEOUT = int(os.environ.get("KRK9_APPEAL_TIMEOUT", "180"))
SUBJECT_EXPERT = {"cgalpha": "lila", "python": "jenny"}
_APPEAL_RE = re.compile(r"```apelacion\s*(\{.*?\})\s*```", re.DOTALL)


def _appeal_decision(text: str) -> Dict[str, Any]:
    """La decisión que escribe la experta en un bloque ```apelacion {...}```."""
    m = _APPEAL_RE.search(text or "")
    if not m:
        return {}
    try:
        data = json.loads(m.group(1))
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


# --- Reunión semanal ---------------------------------------------------------
# La agenda se genera de lo real: dudas sin resolver, repaso vencido, materias
# frágiles y lecciones pendientes. Cerrarla guarda agenda y notas en el diario.
MEETING_ENABLED = os.environ.get("KRK9_REUNION", "1") != "0"
MEETINGS_STORE = pathlib.Path.home() / ".english-bot" / "study_meetings.jsonl"


def _meeting_agenda() -> Dict[str, Any]:
    """La agenda de la reunión: lo pendiente de verdad, agrupado."""
    import datetime
    rep = _repaso()
    prof = _profile()
    fragiles: List[Dict[str, Any]] = []
    for subj, s in (prof.get("subjects") or {}).items():
        nodes = [(t, n) for t, n in ((s or {}).get("topics") or {}).items()] or [("", s or {})]
        for topic, node in nodes:
            sc = (node or {}).get("scores") or {}
            attempts, passes = sc.get("attempts") or 0, sc.get("passes") or 0
            if attempts and passes < attempts:
                fragiles.append({"subject": subj, "topic": topic,
                                 "level": (node or {}).get("level") or "A1",
                                 "attempts": attempts, "passes": passes,
                                 "streak": sc.get("streak") or 0})
    pend: List[Dict[str, Any]] = []
    for p in _lesson_files():
        m = _read_lesson(p)
        if (m.get("state") or "") not in ("revisada", "leida"):
            pend.append({"id": m.get("id"), "title": m.get("title"),
                         "subject": m.get("subject"), "state": m.get("state") or "nueva"})
    unresolved: Dict[str, Dict[str, Any]] = {}
    for d in _doubts(200):
        if d.get("resolved") is False:
            key = ((d.get("subject") or "general") + " · " + (d.get("topic") or "")).strip(" ·")
            e = unresolved.setdefault(key, {"subject": d.get("subject") or "general",
                                            "topic": d.get("topic") or "", "count": 0,
                                            "question": (d.get("question") or "")[:140]})
            e["count"] += 1
    last = None
    if MEETINGS_STORE.is_file():
        for line in MEETINGS_STORE.read_text(encoding="utf-8").splitlines():
            try:
                last = json.loads(line)
            except json.JSONDecodeError:
                continue
    return {"date": datetime.date.today().isoformat(),
            "due": rep["due"], "without_lesson": rep["topics_without_lesson"],
            "fragiles": fragiles, "pending": pend,
            "unresolved": sorted(unresolved.values(), key=lambda x: -x["count"]),
            "last": last}


async def study_meeting_handler(request):
    """GET → la agenda de la reunión semanal · POST {notes} → la cierra y la guarda."""
    if not MEETING_ENABLED:
        return web.json_response({"ok": False, "error": "reunión apagada (KRK9_REUNION=0)"},
                                 status=404)
    if request.method == "GET":
        return web.json_response({"ok": True, "agenda": _meeting_agenda()})
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    agenda = _meeting_agenda()
    entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "date": agenda["date"],
             "notes": (body.get("notes") or "").strip()[:4000],
             "summary": {"unresolved": len(agenda["unresolved"]),
                         "due": len(agenda["due"]), "fragiles": len(agenda["fragiles"]),
                         "pending": len(agenda["pending"])}}
    MEETINGS_STORE.parent.mkdir(parents=True, exist_ok=True)
    with open(MEETINGS_STORE, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    _notify("sistema", "reunión cerrada",
            f"agenda {entry['date']}: {entry['summary']} · notas: {(entry['notes'] or '(sin notas)')[:200]}")
    return web.json_response({"ok": True, "meeting": entry})


# --- Buzón de mensajes -------------------------------------------------------
# Avisos cortos entre agentes y el Operador (consulta sin resolver, apelación
# decidida, reunión cerrada, lección nueva): quedan en cola con leído/no leído
# para no perder nada entre sesiones.
MESSAGES_ENABLED = os.environ.get("KRK9_MENSAJES", "1") != "0"
MESSAGES_STORE = pathlib.Path.home() / ".english-bot" / "study_messages.jsonl"
MESSAGES_MAX = int(os.environ.get("KRK9_MENSAJES_MAX", "200"))


def _messages(limit: int = 50) -> List[Dict[str, Any]]:
    """Los últimos mensajes del buzón, el más reciente primero, con su id (línea)."""
    if not MESSAGES_STORE.is_file():
        return []
    out = []
    for i, line in enumerate(MESSAGES_STORE.read_text(encoding="utf-8").splitlines()):
        try:
            m = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(m, dict):
            m["id"] = i
            out.append(m)
    return out[::-1][:limit]


def _notify(agent: str, subject: str, text: str) -> None:
    """Deja un aviso en el buzón (nunca rompe lo que lo llama)."""
    if not MESSAGES_ENABLED:
        return
    try:
        MESSAGES_STORE.parent.mkdir(parents=True, exist_ok=True)
        entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "from": str(agent)[:40],
                 "subject": str(subject)[:120], "text": str(text)[:1200], "read": False}
        with open(MESSAGES_STORE, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        lines = MESSAGES_STORE.read_text(encoding="utf-8").splitlines()
        if len(lines) > MESSAGES_MAX:   # el buzón no crece sin fin: se quedan los últimos
            MESSAGES_STORE.write_text("\n".join(lines[-MESSAGES_MAX:]) + "\n", encoding="utf-8")
    except OSError as exc:
        logger.warning("No se pudo escribir el buzón: %s", exc)


async def study_messages_handler(request):
    """GET → el buzón con no leídos · POST {from?, subject, text} → deja un mensaje."""
    if not MESSAGES_ENABLED:
        return web.json_response({"ok": False, "error": "buzón apagado (KRK9_MENSAJES=0)"},
                                 status=404)
    if request.method == "GET":
        msgs = _messages()
        return web.json_response({"ok": True, "messages": msgs,
                                  "unread": sum(1 for m in msgs if not m.get("read"))})
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    text = (body.get("text") or "").strip()
    if not text:
        return web.json_response({"ok": False, "error": "texto requerido"}, status=400)
    _notify((body.get("from") or "operador").strip(), (body.get("subject") or "(sin asunto)").strip(), text)
    return web.json_response({"ok": True,
                              "unread": sum(1 for m in _messages() if not m.get("read"))})


async def study_messages_read_handler(request):
    """POST {id} (uno) o {all: true} → marca leído y devuelve el buzón."""
    if not MESSAGES_ENABLED:
        return web.json_response({"ok": False, "error": "buzón apagado (KRK9_MENSAJES=0)"},
                                 status=404)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        body = {}
    if not MESSAGES_STORE.is_file():
        return web.json_response({"ok": True, "marked": 0, "messages": [], "unread": 0})
    lines = MESSAGES_STORE.read_text(encoding="utf-8").splitlines()
    marked = 0
    for i, line in enumerate(lines):
        try:
            m = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(m, dict) or m.get("read"):
            continue
        if body.get("all") or i == body.get("id"):
            m["read"] = True
            lines[i] = json.dumps(m, ensure_ascii=False)
            marked += 1
    MESSAGES_STORE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    msgs = _messages()
    return web.json_response({"ok": True, "marked": marked, "messages": msgs,
                              "unread": sum(1 for m in msgs if not m.get("read"))})


# --- Gamificación ------------------------------------------------------------
# Puntos, rachas e insignias salen de lo REAL (perfil, historial, dudas,
# lecciones, reuniones): no se guardan aparte ni se pueden inflar a mano.
GAME_ENABLED = os.environ.get("KRK9_JUEGO", "1") != "0"


def _gamification() -> Dict[str, Any]:
    """El marcador del alumno: puntos, rachas, insignias ganadas y metas siguientes."""
    prof = _profile()
    subjects = prof.get("subjects") or {}
    hist = prof.get("history") or []
    rules = prof.get("rules") or {}
    up = int(rules.get("up_streak") or 3)
    points, streaks, best = 0, [], 0
    for subj, s in subjects.items():
        nodes = [(t, n) for t, n in ((s or {}).get("topics") or {}).items()] or [("", s or {})]
        for topic, node in nodes:
            sc = (node or {}).get("scores") or {}
            a, pa, st = sc.get("attempts") or 0, sc.get("passes") or 0, sc.get("streak") or 0
            points += pa * 10 + a * 3
            best = max(best, st)
            streaks.append({"subject": subj, "topic": topic, "streak": st,
                            "level": (node or {}).get("level") or "A1"})
    doubts = _doubts(500)
    resolved = sum(1 for d in doubts if d.get("resolved") is not False)
    read = sum(1 for p in _lesson_files()
               if (_read_lesson(p).get("state") or "") in ("revisada", "leida"))
    moved = sum(1 for h in hist if h.get("moved"))
    good_tasks = sum(1 for t in _tasks().values()
                     if ((t.get("light") or {}).get("score") or 0) >= 4)
    points += resolved * 5 + read * 15 + moved * 20 + good_tasks * 2
    meetings = 0
    if MEETINGS_STORE.is_file():
        meetings = len([l for l in MEETINGS_STORE.read_text(encoding="utf-8").splitlines() if l.strip()])
    appealed = any("apelación aceptada" in str(h.get("note") or "") for h in hist)
    badges = [
        {"id": "primer-paso", "label": "primer paso", "earned": bool(streaks or hist)},
        {"id": "racha-3", "label": "racha de 3", "earned": best >= 3},
        {"id": "subir-nivel", "label": "subió de nivel", "earned": moved > 0},
        {"id": "leccion-leida", "label": "lección leída", "earned": read > 0},
        {"id": "duda-resuelta", "label": "duda resuelta", "earned": resolved > 0},
        {"id": "tarea-hecha", "label": "tarea hecha", "earned": good_tasks > 0},
        {"id": "apelacion-ganada", "label": "apelación ganada", "earned": appealed},
        {"id": "reunion", "label": "reunión cerrada", "earned": meetings > 0},
    ]
    goals: List[Dict[str, Any]] = []
    for subj, s in subjects.items():
        st = max([x["streak"] for x in streaks if x["subject"] == subj] or [0])
        level = s.get("level") or "A1"
        left = max(0, up - st)
        goals.append({"subject": subj, "streak": st, "level": level,
                      "goal": (f"{subj}: listo para subir de {level} (racha {st})" if not left else
                               f"{subj}: {left} aprobadas seguidas para subir de {level}")})
    return {"points": points, "best_streak": best,
            "streaks": sorted(streaks, key=lambda x: -x["streak"]),
            "badges": badges, "badges_earned": sum(1 for b in badges if b["earned"]),
            "goals": goals, "meetings": meetings, "lessons_read": read,
            "doubts_resolved": resolved}


async def study_game_handler(request):
    """GET → el marcador: puntos, rachas, insignias y metas (de lo real, no se guarda aparte)."""
    if not GAME_ENABLED:
        return web.json_response({"ok": False, "error": "juego apagado (KRK9_JUEGO=0)"}, status=404)
    return web.json_response({"ok": True, **_gamification()})


# --- Doctor: diagnóstico de los datos ----------------------------------------
# Revisa los ficheros de estado del ecosistema (JSON válido, reglas, constituciones
# al día, dudas y lecciones legibles) antes de que algo falle a media faena.
DOCTOR_ENABLED = os.environ.get("KRK9_DOCTOR", "1") != "0"


def _doctor() -> Dict[str, Any]:
    """Chequeos de solo lectura sobre los datos: ok / warn / error por pieza."""
    checks: List[Dict[str, Any]] = []

    def add(cid: str, state: str, detail: str) -> None:
        checks.append({"id": cid, "state": state, "detail": detail})

    # perfil
    if not PROFILE_STORE.is_file():
        add("perfil", "ok", "sin perfil todavía (se crea con la primera nota)")
    else:
        try:
            prof = json.loads(PROFILE_STORE.read_text(encoding="utf-8"))
            rules = prof.get("rules") or {}
            falta = [k for k in ("max_score", "pass_score", "up_streak", "down_streak")
                     if k not in rules]
            malos = [f"{s}:{n.get('level')}" for s, v in (prof.get("subjects") or {}).items()
                     for n in list(((v or {}).get("topics") or {}).values()) + [v]
                     if ((n or {}).get("level") or "A1") not in LEVELS]
            add("perfil", "error" if (falta or malos) else "ok",
                " · ".join(x for x in (
                    f"faltan reglas: {falta}" if falta else "",
                    f"niveles inválidos: {malos}" if malos else "",
                    f"{len(prof.get('subjects') or {})} materias, "
                    f"{len(prof.get('history') or [])} cambios") if x))
        except json.JSONDecodeError as exc:
            add("perfil", "error", f"JSON roto: {exc}")

    # constituciones: cada sala con secciones y todas con las mismas
    try:
        cons = json.loads(CONSTITUTION_STORE.read_text(encoding="utf-8"))
        cuenta = {k: (v.get("text") or "").count("\n## ") for k, v in cons.items()}
        distintos = set(cuenta.values())
        add("constituciones", "warn" if len(distintos) > 1 else "ok",
            (f"{len(cuenta)} salas · secciones: {cuenta}" if len(distintos) > 1 else
             f"{len(cuenta)} salas, {next(iter(distintos), 0)} secciones cada una"))
    except (OSError, json.JSONDecodeError) as exc:
        add("constituciones", "error", f"no se pudo leer: {exc}")

    # dudas: cada línea JSON, rutas conocidas
    malas, total, sin_resolver = 0, 0, 0
    try:
        for line in DOUBTS_STORE.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            total += 1
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                malas += 1
                continue
            if (d.get("route") or "") and d["route"] not in DOUBT_ROUTES:
                malas += 1
            if d.get("resolved") is False:
                sin_resolver += 1
        add("dudas", "warn" if malas else "ok",
            f"{total} dudas, {sin_resolver} sin resolver" + (f", {malas} malas" if malas else ""))
    except OSError:
        add("dudas", "ok", "sin diario todavía")

    # lecciones: frontmatter mínimo y versiones respaldadas
    sin_id, con_bak, vencidas = [], 0, 0
    import datetime
    hoy = datetime.date.today().isoformat()
    for p in _lesson_files():
        m = _read_lesson(p)
        if not (m.get("id") and m.get("title") and m.get("subject")):
            sin_id.append(p.name)
        if (m.get("next_review") or "") <= hoy and (m.get("state") or "") in ("revisada", "leida"):
            vencidas += 1
    try:
        con_bak = len(list(LESSONS_DIR.rglob("*.bak-*")))
    except OSError:
        pass
    add("lecciones", "warn" if sin_id else "ok",
        f"{len(_lesson_files())} lecciones, {con_bak} versiones respaldadas, "
        f"{vencidas} para repasar" + (f" · sin frontmatter: {sin_id}" if sin_id else ""))

    # respaldo: los ficheros clave de la app contra su espejo (KRK9_MIRROR o el de siempre)
    mirror = pathlib.Path(os.environ.get("KRK9_MIRROR") or "/home/vaclav/24.12.2026-git/sala-estudio")
    if not mirror.is_dir():
        add("respaldo", "ok", "sin carpeta de respaldo")
    else:
        import hashlib
        app_dir = pathlib.Path(__file__).resolve().parent
        claves = ["study_routes.py", "study_page.html", "entry_page.html", "krk9_harness.py",
                  "krk9_cli.py", "llm_client.py", "static/study_windows.js", "static/nav_submenu.js"]
        igual, distinto, falta = 0, [], []
        for name in claves:
            a = app_dir / name
            b = mirror / name
            if not b.is_file():          # el espejo guarda static/* en su raíz
                b = mirror / pathlib.Path(name).name
            if not a.is_file():
                continue
            if not b.is_file():
                falta.append(name)
            elif hashlib.sha256(a.read_bytes()).hexdigest() == hashlib.sha256(b.read_bytes()).hexdigest():
                igual += 1
            else:
                distinto.append(name)
        add("respaldo", "warn" if (distinto or falta) else "ok",
            f"{igual} ficheros al día" + (f" · distintos: {distinto}" if distinto else "")
            + (f" · sin copia: {falta}" if falta else ""))

    # almacenes JSONL varios
    for cid, store in (("tareas", TASKS_STORE), ("exámenes", EXAMS_STORE),
                       ("mensajes", MESSAGES_STORE), ("reuniones", MEETINGS_STORE),
                       ("ajustes", SETTINGS_LOG)):
        if not store.is_file():
            add(cid, "ok", "sin datos todavía")
            continue
        roto = 0
        for line in store.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    json.loads(line)
                except json.JSONDecodeError:
                    roto += 1
        add(cid, "warn" if roto else "ok", f"{roto} líneas rotas" if roto else "legible")

    errors = sum(1 for c in checks if c["state"] == "error")
    warnings = sum(1 for c in checks if c["state"] == "warn")
    return {"checks": checks, "errors": errors, "warnings": warnings}


async def study_doctor_handler(request):
    """GET → diagnóstico de los datos del ecosistema (solo lectura)."""
    if not DOCTOR_ENABLED:
        return web.json_response({"ok": False, "error": "doctor apagado (KRK9_DOCTOR=0)"},
                                 status=404)
    return web.json_response({"ok": True, **_doctor()})


# Lo que el asistente puede anotar al final de su respuesta (bloques que el
# servidor guarda y quita del texto visible).
_ANNOTATE_HINT = (
    "Anotación (opcional, al final de tu respuesta):\n"
    "Si de verdad aclaraste una duda, añade UNA línea ```duda {json}``` con "
    '{"question","answer","route","subject","topic"} (los cinco campos; route es OBLIGATORIA). '
    'route: "/lila", "/jenny", "/ar49", "/ar49/lila" (AR49 consultó a Lila) o "/ar49/jenny" '
    "(AR49 consultó a Jenny).\n"
    "Si eres evaluador (Lila, Jenny o AR49) también puedes ajustar el nivel con ```perfil "
    '{"subject","topic","level","note"}``` (nivel A1–C2), y si puntúas una respuesta añade '
    '```evalua {"subject","topic","score","max","route","note"}``` (score 0..max; route como en duda, '
    "opcional en evalua).\n"
    "Si el alumno debe PRACTICAR, cierra con UNA ```tarea {\"question\",\"code\"}```: la pregunta "
    "que debe responder y el código para su terminal, con #comentarios y huecos TODO que él "
    "completa (nunca la solución). Se escribe en su terminal pero NO se ejecuta hasta que él "
    "pulse Ejecutar.\n"
    f"Si el alumno pide un EXAMEN de repaso, formula {_setting('exam_questions', EXAM_QUESTIONS)} preguntas numeradas SIN "
    "respuestas (de sus dudas y lecciones recientes; primero las NO resueltas) y cierra con UNA "
    '```examen {"subject","topic","questions"}```. Cuando él responda, corrige cada respuesta y '
    'al final puntúa el examen entero con ```evalua``` (mismo subject/topic, score 0..5).\n'
    "No lo uses para charla normal: solo dudas resueltas y niveles cambiados."
)

_BLOCK_RE = re.compile(r"```(duda|perfil|evalua|tarea|examen)\s*(\{.*?\})\s*```", re.DOTALL)


def _take_blocks(text: str):
    """Separa los bloques ```duda```/```perfil```/```evalua```/```tarea```/```examen``` de la respuesta visible.

    Devuelve (texto sin bloques, {"duda": [...], "perfil": [...], "evalua": [...], "tarea": [...], "examen": [...]}).
    Un bloque mal formado no rompe la respuesta: se queda como texto.
    """
    blocks: Dict[str, List[Dict[str, Any]]] = {"duda": [], "perfil": [], "evalua": [], "tarea": [], "examen": []}

    def _repl(m):
        try:
            data = json.loads(m.group(2))
        except json.JSONDecodeError:
            return m.group(0)
        if not isinstance(data, dict):
            return m.group(0)
        blocks[m.group(1)].append(data)
        return ""

    clean = _BLOCK_RE.sub(_repl, text)
    return clean.strip(), blocks


def _tasks() -> Dict[str, Dict[str, Any]]:
    """Las tareas del terminal por id, fundiendo sus eventos (la última gana)."""
    tasks: Dict[str, Dict[str, Any]] = {}
    try:
        lines = TASKS_STORE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return tasks
    for line in lines:
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        tid = ev.get("id") or ""
        if tid:
            tasks.setdefault(tid, {}).update(ev)
    return tasks


def _append_task(ev: Dict[str, Any]) -> None:
    """Una línea JSONL por evento de tarea (solo-añadir)."""
    TASKS_STORE.parent.mkdir(parents=True, exist_ok=True)
    with TASKS_STORE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(ev, ensure_ascii=False) + "\n")


def _exams() -> Dict[str, Dict[str, Any]]:
    """Los exámenes por id, fundiendo sus eventos (la última gana)."""
    exams: Dict[str, Dict[str, Any]] = {}
    try:
        lines = EXAMS_STORE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return exams
    for line in lines:
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        eid = ev.get("id") or ""
        if eid:
            exams.setdefault(eid, {}).update(ev)
    return exams


def _append_exam(ev: Dict[str, Any]) -> None:
    """Una línea JSONL por evento de examen (solo-añadir)."""
    EXAMS_STORE.parent.mkdir(parents=True, exist_ok=True)
    with EXAMS_STORE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(ev, ensure_ascii=False) + "\n")


def _close_exam_if_open(room_name: str, ev: Dict[str, Any]) -> None:
    """Si la sala tiene un examen abierto, la puntuación lo cierra y guarda la nota."""
    abiertos = [x for x in _exams().values()
                if x.get("room") == room_name and x.get("event") == "abierto"]
    if not abiertos:
        return
    exam = max(abiertos, key=lambda x: x.get("ts") or "")
    _append_exam({"id": exam["id"], "event": "cerrado", "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                  "score": ev.get("score"), "max": ev.get("max"),
                  "subject": ev.get("subject") or exam.get("subject"),
                  "topic": ev.get("topic") or exam.get("topic")})


def _apply_blocks(blocks: Dict[str, List[Dict[str, Any]]], room_name: str = "") -> Dict[str, Any]:
    """Guarda lo que el asistente anotó: dudas resueltas, niveles, puntuaciones y tareas."""
    saved: Dict[str, Any] = {"doubts": 0, "levels": 0, "evals": 0, "tasks": [], "exams": [], "errors": []}
    for d in blocks.get("duda") or []:
        route = (d.get("route") or "").strip()
        if route not in DOUBT_ROUTES:
            # El modelo a veces se deja la ruta: si dijo quién respondió, se usa eso.
            agent = (d.get("agent") or "").strip().lower()
            if agent in ("lila", "jenny", "ar49"):
                route = "/" + agent
        if route not in DOUBT_ROUTES:
            saved["errors"].append(f"ruta inválida: {d.get('route')!r}")
            logger.warning("duda descartada por ruta inválida: %s",
                           json.dumps(d, ensure_ascii=False)[:300])
            continue
        _append_doubt({
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "room": room_name,
            "agent": (d.get("agent") or route.strip("/").split("/")[0]).strip(),
            "route": route,
            "subject": (d.get("subject") or "").strip().lower(),
            "topic": (d.get("topic") or "").strip().lower(),
            "question": (d.get("question") or "").strip()[:500],
            "answer": (d.get("answer") or "").strip()[:1000],
            "resolved": True,
        })
        saved["doubts"] += 1
    profiles, evals = blocks.get("perfil") or [], blocks.get("evalua") or []
    if profiles or evals:
        with _profile_lock:
            data = _profile()
            for p in profiles:
                try:
                    _level_change(data, p.get("subject", ""), p.get("topic", ""), p.get("level", ""),
                                  (p.get("agent") or "").strip(), p.get("note", ""))
                    saved["levels"] += 1
                except ValueError as exc:
                    saved["errors"].append(str(exc))
            for ev in evals:
                try:
                    _score(data, ev, (ev.get("agent") or "").strip())
                    saved["evals"] += 1
                    _close_exam_if_open(room_name, ev)   # la nota cierra el examen abierto
                except ValueError as exc:
                    saved["errors"].append(str(exc))
            _save_profile(data)
    for t in (blocks.get("tarea") or [])[:1] if TASKS_ENABLED else []:
        code = (t.get("code") or "").strip()
        if not code:
            saved["errors"].append("tarea sin código")
            continue
        tid = uuid.uuid4().hex[:12]
        task = {"id": tid, "question": (t.get("question") or "").strip()[:500], "code": code[:8000]}
        _append_task({"id": tid, "event": "propuesta", "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                      "room": room_name, **task})
        saved["tasks"].append(task)
    for x in (blocks.get("examen") or [])[:1] if EXAMS_ENABLED else []:
        qs = [str(q).strip()[:400] for q in (x.get("questions") or []) if str(q).strip()]
        if not qs:
            saved["errors"].append("examen sin preguntas")
            continue
        eid = uuid.uuid4().hex[:12]
        exam = {"id": eid, "room": room_name,
                "subject": (x.get("subject") or "").strip().lower(),
                "topic": (x.get("topic") or "").strip().lower(),
                "questions": qs[:_setting("exam_questions", EXAM_QUESTIONS)]}
        _append_exam({"event": "abierto", "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **exam})
        saved["exams"].append(exam)
    return saved


async def study_profile_handler(request):
    """GET → perfil del alumno; POST {subject, topic?, level, agent?, note?} → ajusta nivel."""
    if request.method == "GET":
        return web.json_response({"ok": True, "profile": _profile(), "levels": list(LEVELS)})
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    with _profile_lock:
        data = _profile()
        try:
            entry = _level_change(data, body.get("subject", ""), body.get("topic", ""),
                                  body.get("level", ""), body.get("agent", ""), body.get("note", ""))
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        _save_profile(data)
    return web.json_response({"ok": True, "entry": entry, "profile": data})


async def study_appeal_handler(request):
    """POST {subject, topic?, text} → el alumno apela una nota y su experta revisa.

    La experta de la materia (Lila para cgAlpha, Jenny para Python) ve el perfil,
    el historial y la apelación, y decide con evidencia. Si acepta con un nivel,
    el perfil lo registra (queda en el historial como apelación).
    """
    if not APPEAL_ENABLED:
        return web.json_response({"ok": False, "error": "apelación desactivada"}, status=403)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    subject = (body.get("subject") or "").strip().lower()
    topic = (body.get("topic") or "").strip().lower()
    text = (body.get("text") or "").strip()[:2000]
    if not subject or not text:
        return web.json_response({"ok": False, "error": "materia y texto requeridos"}, status=400)
    data = _profile()
    if subject not in (data.get("subjects") or {}):
        return web.json_response({"ok": False, "error": f"materia desconocida: {subject}"}, status=400)
    s = data["subjects"][subject]
    entry = (s.get("topics") or {}).get(topic) if topic else s
    hist = [h for h in (data.get("history") or []) if h.get("subject") == subject][-8:]
    who = SUBJECT_EXPERT.get(subject, "lila")
    prompt = (
        f"Eres la experta evaluadora de la materia {subject}. El alumno APELA su nota/nivel.\n\n"
        f"Perfil de la materia: nivel {s.get('level')}"
        + (f", tema {topic}: nivel {(entry or {}).get('level')}" if topic else "")
        + f"\nHistorial reciente: {json.dumps(hist, ensure_ascii=False)}\n"
        f"Su apelación (texto literal): {text}\n\n"
        "Decide CON EVIDENCIA (lo que demuestra, no lo que promete): ¿aceptas la apelación? "
        "Si la aceptas puedes subir el nivel (A1..C2); si no, di qué prueba falta.\n"
        'Responde con un bloque ```apelacion {"aceptada": true|false, "nivel": "A2", "motivo": "..."}```'
        " y después 2-3 frases para el alumno."
    )
    if who == "jenny":
        from hermes_bridge import ask_hermes_session
        hits = _jenny_lookup(text)
        frags = "\n\n".join(f"# {h['lesson']} · min {h['minute']}\n{h['text']}" for h in hits)
        if frags:
            prompt += f"\n\nFragmentos de tus lecciones que pueden ayudar:\n{frags}"
        res = await _consult_expert(
            "Jenny", lambda qq: ask_hermes_session(prompt, f"jenny-{subject}"),
            text, timeout=APPEAL_TIMEOUT)
    else:
        res = await _consult_expert(
            "Lila", lambda qq: ask_lila(prompt, f"lila1-{subject}"),
            text, timeout=APPEAL_TIMEOUT)
    reply = (res.get("reply") or res.get("error") or "").strip()
    if not res.get("ok") or not reply:
        _journal_consultation({"name": "apelación"}, who, "/apelacion", subject, topic,
                              text, reply or "sin respuesta", resolved=False)
        return web.json_response({"ok": False, "error": reply or "la experta no respondió"})
    decision = _appeal_decision(reply)
    accepted = bool(decision.get("aceptada"))
    applied = ""
    if accepted:
        level = str(decision.get("nivel") or "").strip().upper()
        if level in LEVELS:
            with _profile_lock:
                fresh = _profile()
                try:
                    _level_change(fresh, subject, topic, level, who,
                                  "apelación aceptada: " + str(decision.get("motivo") or "")[:200])
                    _save_profile(fresh)
                    applied = level
                    data = fresh
                except ValueError:
                    applied = ""
    _journal_consultation({"name": "apelación"}, who, "/apelacion", subject, topic,
                          text, reply, resolved=accepted)
    _notify(who, f"apelación {'aceptada' if accepted else 'rechazada'}: {subject}",
            (str(decision.get("motivo") or "") or reply)[:400])
    return web.json_response({"ok": True, "accepted": accepted, "level": applied,
                              "motivo": str(decision.get("motivo") or ""),
                              "reply": _APPEAL_RE.sub("", reply).strip(),
                              "profile": data})


async def study_subjects_handler(request):
    """POST {subject, topic?} → el arquitecto añade una materia o un tema.

    Las materias se proponen más adelante (Lila, Jenny o AR49) y las añade el
    arquitecto; aquí solo se crean con nivel A1 de partida.
    """
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    subj = (body.get("subject") or "").strip().lower()
    topic = (body.get("topic") or "").strip().lower()
    if not subj:
        return web.json_response({"ok": False, "error": "materia requerida"}, status=400)
    with _profile_lock:
        data = _profile()
        s = data["subjects"].setdefault(subj, {"level": "A1", "topics": {}})
        s.setdefault("topics", {})
        if topic:
            s["topics"].setdefault(topic, {"level": "A1", "times": 0})
        _save_profile(data)
    return web.json_response({"ok": True, "profile": data})


async def study_doubts_handler(request):
    """GET ?limit=&subject= → diario de dudas; POST {question, answer, route, ...} → anota una."""
    if request.method == "GET":
        q = request.query
        try:
            limit = int(q.get("limit") or 20)
        except ValueError:
            limit = 20
        return web.json_response({"ok": True, "routes": list(DOUBT_ROUTES),
                                  "doubts": _doubts(limit, (q.get("subject") or "").strip().lower())})
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    route = (body.get("route") or "").strip()
    if route not in DOUBT_ROUTES:
        return web.json_response({"ok": False, "error": f"ruta inválida: {route!r} (usa {' '.join(DOUBT_ROUTES)})"}, status=400)
    if not (body.get("question") or "").strip():
        return web.json_response({"ok": False, "error": "question requerida"}, status=400)
    saved = _apply_blocks({"duda": [body]}, body.get("room", ""))
    if saved["errors"]:
        return web.json_response({"ok": False, "error": "; ".join(saved["errors"])}, status=400)
    return web.json_response({"ok": True, "saved": saved["doubts"]})


async def study_evaluate_handler(request):
    """POST {subject, topic?, score, note?, route} → puntúa y mueve el nivel con la racha."""
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    try:
        entry = _apply_eval(body, (body.get("agent") or "").strip())
    except ValueError as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=400)
    return web.json_response({"ok": True, "entry": entry, "profile": _profile()})


async def study_rules_handler(request):
    """GET/POST de las reglas de puntuación (se ajustan con el tiempo, sin tocar código)."""
    if request.method == "GET":
        return web.json_response({"ok": True, "rules": _profile()["rules"]})
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    with _profile_lock:
        data = _profile()
        for k, v in body.items():
            if k in DEFAULT_RULES and isinstance(v, int) and not isinstance(v, bool):
                data["rules"][k] = v
        r = data["rules"]
        r["max_score"] = max(1, int(r["max_score"]))
        r["pass_score"] = max(0, min(int(r["pass_score"]), int(r["max_score"])))
        r["up_streak"] = max(1, int(r["up_streak"]))
        r["down_streak"] = max(1, int(r["down_streak"]))
        _save_profile(data)
    return web.json_response({"ok": True, "rules": data["rules"]})


async def study_video_handler(request):
    """GET /api/study/video/{name} → el vídeo de la lección (con rangos, para saltar).

    Los vídeos se descargan una vez a ~/.english-bot/study_videos y se reproducen
    desde la propia sala: sin depender de YouTube y sin su calidad variable.
    """
    name = request.match_info.get("name") or ""
    if not _VIDEO_RE.match(name):
        raise web.HTTPNotFound()
    target = VIDEOS_DIR / name
    if not target.is_file():
        return web.json_response({"ok": False, "error": "Vídeo no descargado"}, status=404)
    return web.FileResponse(str(target), headers={
        "Content-Type": "video/mp4",
        "Cache-Control": "public, max-age=86400",
    })


async def study_videos_handler(request):
    """GET /api/study/videos → {ok, videos: [{name, size, room}]} de los ya descargados."""
    VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
    out = []
    for f in sorted(VIDEOS_DIR.glob("*.mp4")):
        if _VIDEO_RE.match(f.name):
            out.append({"name": f.name, "size": f.stat().st_size,
                        "url": f"/api/study/video/{f.name}"})
    return web.json_response({"ok": True, "videos": out})


async def study_room_videos_handler(request):
    """GET /api/study/rooms/{room_id}/videos → {ok, videos:[{name,size,url}], current}.

    Cada sala tiene su propia lista: los vídeos asignados a ella. Si aún no
    tiene ninguna asignada, se le ofrecen todos los descargados.
    """
    room = next((r for r in _all_rooms() if r["id"] == request.match_info["room_id"]), None)
    if room is None:
        return web.json_response({"ok": False, "error": "Sala no encontrada"}, status=404)
    room = _session_room(room)
    VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
    available = {}
    for f in sorted(VIDEOS_DIR.glob("*.mp4")):
        if _VIDEO_RE.match(f.name):
            available[f.name] = f
    entries = {e["name"]: e for e in _video_entries(list(available))}
    mine = [n for n in room.get("videos") or [] if n in available]
    listed = mine
    current = room.get("video") if room.get("video") in listed else (listed[0] if listed else None)
    return web.json_response({"ok": True, "own": bool(mine), "current": current,
                              "videos": [entries[n] for n in listed],
                              "available": list(available),
                              "titles": {n: entries[n]["title"] for n in available if entries[n]["title"]}})


async def study_room_video_handler(request):
    """POST /api/study/rooms/{room_id}/videos {add?: name, remove?: name, current?: name}.

    `add` mete un vídeo ya descargado en la lista de la sala (y lo pone como
    actual si no había ninguno); `remove` lo saca; `current` cambia el que se ve.
    """
    room = next((r for r in _all_rooms() if r["id"] == request.match_info["room_id"]), None)
    if room is None:
        return web.json_response({"ok": False, "error": "Sala no encontrada"}, status=404)
    room = _session_room(room)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    videos = [n for n in room.get("videos") or []]
    add = (body.get("add") or "").strip()
    remove = (body.get("remove") or "").strip()
    current = (body.get("current") or "").strip()
    for name in (add, remove, current):
        if name and (not _VIDEO_RE.match(name) or not (VIDEOS_DIR / name).is_file()):
            return web.json_response({"ok": False, "error": "Vídeo no encontrado"}, status=404)
    if add and add not in videos:
        videos.append(add)
    if remove and remove in videos:
        videos.remove(remove)
    if videos or add or remove:
        room["videos"] = videos
    if add:
        room["video"] = add
    elif current:
        room["video"] = current
    elif room.get("video") not in videos:
        room["video"] = videos[0] if videos else ""
    _save_room(room)
    return web.json_response({"ok": True, "videos": videos, "current": room.get("video") or ""})


FFMPEG = shutil.which("ffmpeg") or str(pathlib.Path.home() / ".hermes/tools/ffmpeg-9.0.1-linux-x64/bin/ffmpeg")
_YTDLP_LOCK = threading.Lock()      # una descarga de YouTube a la vez (es pesada)
_MAX_VIDEO_UPLOAD = 600 * 1024 * 1024


def _video_name(text: str) -> str:
    """Nombre de archivo seguro para un vídeo: sin rutas ni caracteres raros."""
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", (text or "").strip()).strip("-._")
    base = base[:70] or "video"
    if not base.lower().endswith(".mp4"):
        base += ".mp4"
    return base if _VIDEO_RE.match(base) else "video.mp4"


def _download_url(url: str) -> Dict[str, Any]:
    """Descarga un vídeo de YouTube (u otra web soportada) a VIDEOS_DIR.

    Usa el yt-dlp del venv de KRK-9 (el del sistema se queda viejo) y ffmpeg
    para unir imagen y sonido en un mp4 que el navegador reproduce.
    """
    import yt_dlp
    VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
    with _YTDLP_LOCK:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noplaylist": True}) as ydl:
            info = ydl.extract_info(url, download=False)
        title = info.get("title") or info.get("id") or "video"
        name = _video_name(title)
        target = VIDEOS_DIR / name
        n = 2
        while target.exists():   # no pisar un vídeo ya descargado
            name = _video_name(f"{title}-{n}")
            target = VIDEOS_DIR / name
            n += 1
        opts = {
            "quiet": True, "no_warnings": True, "noplaylist": True,
            # mp4 h264/aac que el navegador reproduce (la pista VP9 a veces da 403)
            "format": "bv*[vcodec^=avc1][height<=1080]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b",
            "merge_output_format": "mp4",
            "ffmpeg_location": FFMPEG,
            "outtmpl": str(VIDEOS_DIR / (name[:-4] + ".%(ext)s")),
            "restrictfilenames": False,
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
    got = sorted(VIDEOS_DIR.glob(name[:-4] + ".*"))
    if not got:
        raise RuntimeError("La descarga no dejó ningún archivo")
    final = got[0]
    if final.name != name:
        final = final.rename(VIDEOS_DIR / name)
    return {"name": name, "title": title, "size": final.stat().st_size,
            "source": info.get("webpage_url") or url}


async def study_video_import_handler(request):
    """POST /api/study/video-import {url, room?} → descarga un vídeo y lo agrega a la sala.

    Acepta YouTube (o cualquier web que entienda yt-dlp). La descarga corre en
    un hilo aparte para no bloquear el servidor.
    """
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    url = (body.get("url") or "").strip()
    if not re.match(r"^https?://\S+$", url) or len(url) > 500:
        return web.json_response({"ok": False, "error": "Falta la dirección del vídeo"}, status=400)
    try:
        got = await asyncio.wait_for(asyncio.get_running_loop().run_in_executor(None, _download_url, url), timeout=900)
    except asyncio.TimeoutError:
        return web.json_response({"ok": False, "error": "La descarga tardó demasiado"}, status=504)
    except Exception as e:  # yt-dlp lanza sus propias excepciones
        return web.json_response({"ok": False, "error": f"No se pudo descargar: {str(e)[:300]}"}, status=502)
    room_id = (body.get("room") or "").strip()
    if room_id:
        room = next((r for r in _all_rooms() if r["id"] == room_id), None)
        if room is not None:
            room = _session_room(room)
            videos = [n for n in room.get("videos") or [] if n != got["name"]]
            videos.append(got["name"])
            room["videos"] = videos
            room["video"] = got["name"]
            _save_room(room)
    return web.json_response({"ok": True, **got})


async def study_video_upload_handler(request):
    """POST /api/study/video-upload (multipart: file, room?) → guarda un mp4 y lo agrega a la sala."""
    ct = request.content_type or ""
    if not ct.startswith("multipart/"):
        return web.json_response({"ok": False, "error": "Se esperaba un archivo"}, status=400)
    VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
    reader = await request.multipart()
    saved = None
    room_id = ""
    while True:
        part = await reader.next()
        if part is None:
            break
        if part.name == "room":
            room_id = (await part.text()).strip()[:80]
            continue
        if part.name != "file":
            await part.text()
            continue
        name = _video_name(part.filename or "video.mp4")
        if not name.lower().endswith(".mp4"):
            return web.json_response({"ok": False, "error": "Solo vídeos .mp4"}, status=400)
        target = VIDEOS_DIR / name
        n = 2
        while target.exists():
            name = _video_name(f"{(part.filename or 'video').rsplit('.', 1)[0]}-{n}")
            target = VIDEOS_DIR / name
            n += 1
        size = 0
        with target.open("wb") as fh:
            while True:
                chunk = await part.read_chunk(1024 * 512)
                if not chunk:
                    break
                size += len(chunk)
                if size > _MAX_VIDEO_UPLOAD:
                    fh.close()
                    target.unlink(missing_ok=True)
                    return web.json_response({"ok": False, "error": "Vídeo demasiado grande"}, status=413)
                fh.write(chunk)
        saved = {"name": name, "size": size}
    if not saved:
        return web.json_response({"ok": False, "error": "No llegó ningún archivo"}, status=400)
    if room_id:
        room = next((r for r in _all_rooms() if r["id"] == room_id), None)
        if room is not None:
            room = _session_room(room)
            videos = [n for n in room.get("videos") or [] if n != saved["name"]]
            videos.append(saved["name"])
            room["videos"] = videos
            room["video"] = saved["name"]
            _save_room(room)
    return web.json_response({"ok": True, **saved})


async def study_video_subs_handler(request):
    """GET /api/study/video/{name}/subs → {ok, tracks:[{lang,label,src}]} de ese vídeo.

    Los subtítulos se descargan de YouTube como archivos junto al vídeo
    (jenny-010-<id>.en.vtt…) y aquí se sirven como pistas para el reproductor.
    """
    name = request.match_info.get("name") or ""
    if not _VIDEO_RE.match(name):
        raise web.HTTPNotFound()
    stem = name[:-4]
    tracks = []
    for f in sorted(VIDEOS_DIR.glob(stem + ".*.vtt")):
        lang = f.name[len(stem) + 1:-4]
        tracks.append({"lang": lang, "label": _sub_label(lang),
                       "src": f"/api/study/video/{name}/subs/{lang}"})
    return web.json_response({"ok": True, "tracks": tracks})


async def study_video_sub_file_handler(request):
    """GET /api/study/video/{name}/subs/{lang} → el .vtt de ese idioma."""
    name = request.match_info.get("name") or ""
    lang = request.match_info.get("lang") or ""
    if not _VIDEO_RE.match(name) or not re.match(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})?$", lang):
        raise web.HTTPNotFound()
    target = VIDEOS_DIR / f"{name[:-4]}.{lang}.vtt"
    if not target.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(str(target), headers={"Content-Type": "text/vtt; charset=utf-8",
                                                 "Cache-Control": "public, max-age=86400"})


def _sub_label(lang: str) -> str:
    base = lang.split("-")[0].lower()
    names = {"en": "English", "es": "Español", "de": "Deutsch", "fr": "Français", "pt": "Português"}
    label = names.get(base, base.upper())
    return label + (" (auto)" if lang != base else "")


async def study_material_handler(request):
    """GET /api/study/material?chapter=NN.N&kind=cg|py → {ok, title, sections}

    El material de cgalpha y python es estudio-cgalpha: el estudio.html de cada
    capítulo (que trae el curso de Python dentro). Aquí se ofrecen sus secciones
    como texto para leerlas, escucharlas y expandirlas en el panel del curso.
    """
    chapter = (request.query.get("chapter") or "").strip()
    kind = (request.query.get("kind") or "cg").strip()
    if not chapter:
        return web.json_response({"ok": False, "error": "chapter requerido"}, status=400)
    src = DOSSIERS / chapter / "estudio.html"
    if not src.exists():
        return web.json_response({"ok": False, "error": f"No hay estudio.html del capítulo {chapter}"}, status=404)
    try:
        page = src.read_text(errors="ignore")
    except OSError:
        return web.json_response({"ok": False, "error": "No se pudo leer estudio.html"}, status=500)
    sections = _page_sections(page)
    title = chapter
    m = re.search(r"<title>(.*?)</title>", page[:4000], re.S)
    if m and m.group(1).strip():
        title = html_lib.unescape(m.group(1).strip())
    # `text` es el texto del curso que se lee en el panel (un resumen de estudio);
    # `sections` es la página entera, que se ve en su propia ventana.
    return web.json_response({"ok": True, "chapter": chapter, "title": title,
                              "sections": sections, "text": _chapter_text(chapter, kind)})


def _page_sections(page: str) -> List[Dict[str, str]]:
    """Las secciones de estudio.html como texto, con su título (sin navegación ni botones).

    Python es la sección pyconceptos: el registro de conceptos entero, tal como lo
    escribió el libro, no una ficha resumida.
    """
    out = []
    for m in re.finditer(r'<section id="(\w+)">(.*?)</section>', page, re.S):
        sid, body = m.group(1), m.group(2)
        body = re.sub(r"<button\b.*?</button>", "", body, flags=re.S)
        h = re.search(r"<h2[^>]*>(.*?)</h2>", body, re.S)
        label = _html_text(h.group(1)) if h else sid
        if sid == "pyconceptos":
            label = "Python · registro de conceptos"
        text = _html_text(body)
        if text.strip():
            out.append({"id": sid, "label": label, "text": text})
    return out


def _html_text(fragment: str) -> str:
    """HTML → texto de lectura: conserva párrafos, títulos, listas y bloques de código."""
    s = fragment
    s = re.sub(r"<style\b.*?</style>", "", s, flags=re.S)
    s = re.sub(r"<script\b.*?</script>", "", s, flags=re.S)
    # código: el bloque entero como fence, con su lenguaje si se conoce
    s = re.sub(r'<div class="sourceCode"[^>]*>(.*?)</div>\s*</div>',
               lambda m: "\n```python\n" + html_lib.unescape(re.sub(r"<[^>]+>", "", m.group(1))) + "\n```\n",
               s, flags=re.S)
    s = re.sub(r"<pre[^>]*>(.*?)</pre>",
               lambda m: "\n```\n" + html_lib.unescape(re.sub(r"<[^>]+>", "", m.group(1))) + "\n```\n",
               s, flags=re.S)
    s = re.sub(r"<h1[^>]*>", "\n# ", s)
    s = re.sub(r"<h2[^>]*>", "\n## ", s)
    s = re.sub(r"<h3[^>]*>", "\n### ", s)
    s = re.sub(r"<h4[^>]*>", "\n#### ", s)
    s = re.sub(r"</h[1-4]>", "\n", s)
    s = re.sub(r"<li[^>]*>", "\n- ", s)
    s = re.sub(r"<tr[^>]*>", "\n| ", s)
    s = re.sub(r"</t[dh]>", " | ", s)
    s = re.sub(r"<p[^>]*>", "\n\n", s)
    s = re.sub(r"<br\s*/?>", "\n", s)
    s = re.sub(r"<(blockquote|details|summary)[^>]*>", "\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = html_lib.unescape(s)
    s = re.sub(r"[ \t]+\n", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


async def study_chat_handler(request):
    """POST → respuesta del asistente, con memoria: la conversación se guarda en la sala.

    {message, room, chat_id?, repeat?} → la charla de la sala es la fuente de verdad de
    la memoria (sobrevive a recargas y reinicios del navegador).

    repeat (voz): antes de responder, el asistente repite en inglés correcto lo que el
    alumno dijo, para que vea sus errores; devuelve {echo, reply}.
    """
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    message = (body.get("message") or "").strip()
    if not message:
        return web.json_response({"ok": False, "error": "message requerido"}, status=400)
    repeat = bool(body.get("repeat"))
    practice = (body.get("practice") or "")[:5] if PRACTICE_ENABLED else ""
    practice = practice if practice in PRACTICE_LANGS else ""
    section = body.get("section") or "python"
    chapter = body.get("chapter") or ""
    anchor = body.get("anchor") or ""
    room_id = (body.get("room") or "").strip()
    material = (body.get("material") or "")[:30000]
    code = (body.get("code") or "")[:8000]
    output = (body.get("output") or "")[:4000]
    history = body.get("history") or []
    chat_id = (body.get("chat_id") or "").strip()
    room = next((r for r in _all_rooms() if r["id"] == room_id), None) if room_id else None
    if room:
        room = _session_room(room)   # copia de trabajo con sus conversaciones

    if chapter and not _CHAPTER.match(chapter):
        return web.json_response({"ok": False, "error": "capítulo inválido"}, status=400)

    ctx = ""
    if room:
        branches = ", ".join(f"{b.get('kind')}"
                             + (f" ({b['chapter']})" if b.get("chapter") else "")
                             for b in room["branches"])
        ctx += (f"Sala de estudio: «{room['name']}» · especialidad {room['specialty']} "
                f"(combina las ramas: {branches}).\n")
        if room.get("steps"):
            done = room.get("done") or []
            ctx += ("Curso de la sala, pasos (✓ = hecho):\n"
                    + "\n".join(f"- [{'x' if s in done else ' '}] {s}" for s in room["steps"]) + "\n")
        if not material:
            material = next((b.get("material", "") for b in room["branches"]
                             if b.get("kind") == "custom" and b.get("material")), "")
        ctx += "\n"
    if material.strip():
        ctx += ("Material de la sección propia (lo que el usuario estudia aquí):\n"
                + material.strip() + "\n\n")
    if anchor:
        ctx += _concept_context(anchor) + "\n\n"
    # Perfil del alumno y últimas dudas resueltas (fase 1): cada asistente los recibe.
    # Va ANTES de las guías: los padres LLM reciben el contexto recortado a 8.000
    # caracteres (ctx_txt = ctx[:8000]) y con las tres guías delante el nivel se
    # quedaría fuera del recorte.
    _learner = _learner_context()
    if _learner:
        ctx += _learner + "\n\n"
    # Las guías de los tres capítulos van siempre: el asistente de cualquier
    # sala responde del curso completo, no solo del capítulo abierto.
    ctx += _guides_context() + "\n\n"
    if room and room.get("type") == "mixed-cage":
        # Shared cage: el asistente ve el mapa y el nivel abierto (sin spoilers del siguiente).
        lv = mixed_cage.resume(room)
        ctx += "Shared cage (lección compartida entre jaulas): " + mixed_cage.digest(room) + "\n"
        if lv:
            ctx += ("Nivel abierto %d «%s» (jaula %s)\nTarea: %s\nPista: %s\n"
                    % (lv["n"], lv.get("titulo", ""), lv.get("cage", ""),
                       lv.get("tarea", ""), lv.get("pista", "")))
            if lv.get("explica"):
                ctx += "Por qué esta tarea: %s\n" % lv["explica"]
            if lv.get("comandos"):
                ctx += "Comandos del nivel: %s\n" % "; ".join(lv["comandos"])
        ctx += "\n"
    if chapter:
        ctx += _python_context(chapter) + "\n\n"
    if len(ctx) > 60000:  # no llenar el prompt sin límite (3 guías + python.md entran)
        ctx = ctx[:60000] + "\n[…recortado]"
    if code.strip():
        ctx += ("Terminal de la página (lo que el usuario tiene escrito ahora):\n```python\n"
                + code.strip() + "\n```\n")
        if output.strip():
            ctx += "Última salida al ejecutarlo:\n```\n" + output.strip() + "\n```\n"
        else:
            ctx += "Todavía no lo ha ejecutado (sin salida).\n"

    # El prompt inicial es el de la sala (corregible); si no hay, el de fábrica.
    system_prompt = (room.get("prompt") or "").strip() or _SYSTEM
    turns = [{"role": "system", "content": system_prompt}]
    if ctx.strip():
        turns.append({"role": "system", "content": "Contexto que el usuario está viendo:\n" + ctx.strip()})

    chat = _find_chat(room, chat_id) if room else None
    if chat:
        # La conversación guardada es la fuente de verdad: el asistente recuerda
        # aunque se recargue la página o se reinicie el navegador.
        history = chat.get("messages") or []
    for h in history[-12:]:
        role = "assistant" if h.get("role") == "assistant" else "user"
        turns.append({"role": role, "content": str(h.get("content") or "")[:4000]})
    if repeat:
        # Voz: el asistente repite en el idioma de la práctica (o inglés) lo que
        # dijo el alumno, para que vea sus errores, antes de responder.
        idioma = PRACTICE_LANGS.get(practice, "inglés americano")
        turns.append({"role": "system", "content": (
            "The learner spoke this message by voice. BEFORE answering, repeat it in correct, "
            f"natural {idioma} (fix grammar, spelling and word order; keep its meaning). "
            "Reply with the corrected sentence only on the first line, prefixed with "
            "«You said: », and then answer in the lines that follow.")})
    if practice:
        subj = PRACTICE_SUBJECTS.get(practice, "ingles")
        turns.append({"role": "system", "content": (
            f"El alumno está PRACTICANDO ORAL en {PRACTICE_LANGS[practice]}. "
            "Mantén la conversación en ese idioma (frases cortas, a su nivel), haz UNA pregunta "
            f"cada turno (máx. {_setting('practice_turns', PRACTICE_TURNS)} turnos) y corrige su frase cuando la repitas. "
            "Cuando él diga fin o pulse el botón para cerrar, da un cierre breve y puntúa SIEMPRE "
            f'con ```evalua {{"subject": "{subj}", "topic": "practica oral", "score": <0 a 5>, '
            '"max": 5, "note": "<lo que hay que mejorar>"}```.')})
    turns.append({"role": "system", "content": (
        "Dudas recientes del diario (las NO resueltas primero; úsalas para el examen y el repaso):\n"
        + _doubts_digest())})
    turns.append({"role": "system", "content": _ANNOTATE_HINT})
    if room:
        abiertos = [x for x in _exams().values()
                    if x.get("room") == room.get("name") and x.get("event") == "abierto"]
        if abiertos:
            ex = max(abiertos, key=lambda x: x.get("ts") or "")
            turns.append({"role": "system", "content": (
                f"Hay un EXAMEN abierto ({ex.get('subject') or 'general'} · {ex.get('topic') or '-'}). "
                "Si el alumno responde o pide la nota, corrige y CIERRA SIEMPRE con el bloque "
                f'```evalua {{"subject": "{ex.get("subject") or "general"}", "topic": "{ex.get("topic") or ""}", '
                '"score": <0 a 5 según aciertos>, "max": 5}``` (sin él el examen no se cierra ni mueve su nivel).')})
    turns.append({"role": "user", "content": message})

    # lila1: en la sala cgalpha el asistente responde apoyándose en lila1 (experto
    # técnico de cgAlpha, sesión propia lila1-<sala> del perfil cgalpha). lila1
    # responde con fuentes; el asistente lo traduce al lenguaje del alumno.
    # `consulta` es la misma capa plegable para cualquier experto (la pinta la UI).
    lila_used, lila_error = False, ""
    lila_cites = {"verified": [], "unverified": []}
    consulta: Dict[str, Any] = {}
    if room and room.get("id") == _setting("lila_room", LILA_ROOM):
        ctx_txt = ctx.strip()[:8000]
        c = await _consult_expert(
            "Lila",
            lambda q: ask_lila(
                f"Pregunta del alumno (técnica): {q}\n\nContexto de la sala:\n{ctx_txt}\n\n"
                "Responde con fuentes (ruta:línea, capítulo, state.db, doc de NAF).",
                f"lila1-{room['id']}"),
            message, timeout=LILA_TIMEOUT)
        if c["ok"]:
            lila_used = True
            lila_cites = c["data"].get("citations") or lila_cites
            # El traductor solo ve fuentes comprobadas contra el disco; las
            # que no se pudieron verificar van marcadas para que no las
            # presente como ciertas (el experto que cita se puede verificar).
            fuentes = "\n".join(
                f"- [verificada] {x['path']}" + (f":{x['line']}" if x["line"] else "")
                for x in lila_cites["verified"]) or "- (ninguna cita ruta:línea)"
            malas = "\n".join(
                f"- [SIN VERIFICAR: {x['reason']}] {x['path']}" + (f":{x['line']}" if x["line"] else "")
                for x in lila_cites["unverified"])
            turns.append({"role": "system", "content": (
                "Respuesta técnica del experto lila1 (tu fuente principal; cítala y "
                "tradúcela a un lenguaje sencillo para el alumno, sin contradecirla):\n"
                + c["reply"][:6000]
                + "\n\nFuentes comprobadas contra el repo:\n" + fuentes
                + (("\nFuentes que NO se pudieron verificar (no las presentes como ciertas):\n" + malas)
                   if malas else ""))})
            consulta = {"expert": "Lila", "question": c["question"], "answer": c["reply"][:6000],
                        "model": c.get("model"), "latency_ms": c.get("latency_ms"),
                        "sources": [x["path"] + (f":{x['line']}" if x["line"] else "")
                                    for x in lila_cites["verified"][:5]]}
            _journal_consultation(room, "alice", "/lila", "cgalpha",
                                  pathlib.Path(lila_cites["verified"][0]["path"]).name
                                  if lila_cites["verified"] else "", c["question"], c["reply"])
        else:
            lila_error = c["error"]
            _journal_consultation(room, "alice", "/lila", "cgalpha", "", message,
                                  lila_error, resolved=False)
        if lila_error:
            logger.warning("lila1 no disponible, responde el asistente solo: %s", lila_error)

    # Jenny: en jessy's cage, Jessy consulta a la experta de Python antes de
    # simplificar. El alumno nunca habla con Jenny: ve la consulta y la respuesta
    # profesional (plegadas) y debajo la simplificación, que es su respuesta.
    jenny_used, jenny_error = False, ""
    if room and room.get("id") == _setting("jenny_room", JENNY_ROOM):
        from hermes_bridge import ask_hermes_session
        hits = _jenny_lookup(message)
        if hits:
            frags = "\n\n".join(
                f"# {h['lesson']} · min {h['minute']}\n{h['text']}" for h in hits)
            c = await _consult_expert(
                "Jenny",
                lambda q: ask_hermes_session(
                    ("Eres Jenny, profesora experta de Python. Otra asistente (Jessy) te consulta "
                     "y ella simplificará tu respuesta al alumno.\n\n"
                     f"Consulta: {q}\n\nFragmentos de tus lecciones que pueden ayudar:\n{frags}\n\n"
                     "Responde con el concepto, un ejemplo mínimo y cita la lección y el minuto "
                     "cuando uses una idea de ella."),
                    f"jenny-{room['id']}"),
                message, timeout=JENNY_TIMEOUT)
            if c["ok"]:
                jenny_used = True
                consulta = {"expert": "Jenny", "question": c["question"], "answer": c["reply"][:6000],
                            "model": c.get("model"), "latency_ms": c.get("latency_ms"),
                            "lessons": [f"{h['lesson']} min {h['minute']}" for h in hits]}
                turns.append({"role": "system", "content": (
                    "Respuesta profesional de Jenny (experta de Python; es tu fuente principal y "
                    "no debes contradecirla):\n" + c["reply"][:6000] + "\n\n"
                    "Tu trabajo: simplificarla al nivel del alumno y responder en su idioma.")})
                _journal_consultation(room, "jessy", "/jenny", "python", hits[0]["lesson"],
                                      c["question"], c["reply"])
            else:
                jenny_error = c["error"]
                _journal_consultation(room, "jessy", "/jenny", "python", "", message,
                                      jenny_error, resolved=False)
        if jenny_error:
            logger.warning("Jenny no disponible, responde el asistente solo: %s", jenny_error)

    # AR49: en lara's cage, Lara consulta al experto del método de transformación
    # del libro cgAlpha→NAF antes de presentar la lección al alumno.
    ar49_used, ar49_error = False, ""
    if room and room.get("id") == _setting("ar49_room", AR49_ROOM):
        from hermes_bridge import ask_hermes_session
        ctx_txt = ctx.strip()[:8000]
        ask_ar49 = lambda q, peers="": ask_hermes_session(_ar49_prompt(q, ctx_txt, peers), f"ar49-{room['id']}")
        c = await _consult_expert("AR49", ask_ar49, message, timeout=AR49_TIMEOUT)
        if c["ok"]:
            ar49_used = True
            ar_reply = _mesh_clean(c["reply"])
            peers: List[Dict[str, str]] = []
            for req in (_mesh_requests(c["reply"])[:2] if EXPERT_MESH_ENABLED else []):
                who = str(req.get("experto") or "").strip().lower()
                q = " ".join(str(req.get("pregunta") or "").split())[:400]
                if not q or who not in ("lila", "jenny"):
                    continue
                if who == "lila":
                    cc = await _consult_expert(
                        "Lila",
                        lambda qq: ask_lila(
                            f"AR49, experto del libro, te consulta mientras prepara una lección "
                            f"para el alumno: {qq}\n\n"
                            "Responde con fuentes (ruta:línea, capítulo, state.db, doc de NAF).",
                            f"lila1-{room['id']}"),
                        q, timeout=min(MESH_TIMEOUT, LILA_TIMEOUT))
                    route, subject = "/ar49/lila", "cgalpha"
                else:
                    hits = _jenny_lookup(q)
                    frags = "\n\n".join(
                        f"# {h['lesson']} · min {h['minute']}\n{h['text']}" for h in hits)
                    cc = await _consult_expert(
                        "Jenny",
                        lambda qq: ask_hermes_session(
                            ("Eres Jenny, profesora experta de Python. AR49, experto del libro, "
                             "te consulta mientras prepara una lección de repaso.\n\n"
                             f"Consulta: {qq}\n\nFragmentos de tus lecciones que pueden ayudar:\n"
                             f"{frags or '(ninguno)'}\n\n"
                             "Responde con el concepto, un ejemplo mínimo y cita la lección y el minuto."),
                            f"jenny-{room['id']}"),
                        q, timeout=min(MESH_TIMEOUT, JENNY_TIMEOUT))
                    route, subject = "/ar49/jenny", "python"
                if cc["ok"]:
                    peers.append({"expert": "Lila" if who == "lila" else "Jenny",
                                  "question": cc["question"], "answer": cc["reply"][:3000]})
                    _journal_consultation(room, "lara", route, subject, "", cc["question"], cc["reply"])
                else:
                    _journal_consultation(room, "lara", route, subject, "", q, cc["error"], resolved=False)
            if peers:
                colegas = "\n\n".join(
                    f"Respuesta de {p['expert']} a tu consulta «{p['question']}»:\n{p['answer']}"
                    for p in peers)
                c2 = await _consult_expert("AR49", lambda q: ask_ar49(q, colegas), message,
                                           timeout=AR49_TIMEOUT)
                if c2["ok"]:
                    ar_reply = _mesh_clean(c2["reply"])
            consulta = {"expert": "AR49", "question": c["question"], "answer": ar_reply[:6000],
                        "model": c.get("model"), "latency_ms": c.get("latency_ms"),
                        "sources": [], "peers": peers}
            turns.append({"role": "system", "content": (
                "Respuesta profesional de AR49 (experto del método de transformación; es tu fuente "
                "principal y no debes contradecirla):\n" + ar_reply[:6000] + "\n\n"
                "Tu trabajo: presentarla al alumno con tus palabras, sin perder el método.")})
            _journal_consultation(room, "lara", "/ar49", "cgalpha-naf", "",
                                  c["question"], c["reply"])
        else:
            ar49_error = c["error"]
            _journal_consultation(room, "lara", "/ar49", "cgalpha-naf", "", message,
                                  ar49_error, resolved=False)
        if ar49_error:
            logger.warning("AR49 no disponible, responde el asistente solo: %s", ar49_error)

    from llm_client import call_openrouter_meta
    try:
        res = await call_openrouter_meta(turns, max_tokens=4000)
    except Exception as exc:  # noqa: BLE001
        return web.json_response({"ok": False, "error": f"LLM: {exc}"}, status=502)
    if not res.get("ok"):
        return web.json_response({"ok": False, "error": res.get("error") or "sin respuesta"}, status=502)

    reply, echo = res["text"], ""
    # Bloques ```duda```/```perfil``` que anotó el asistente: se guardan y se quitan del texto.
    reply, _blocks = _take_blocks(reply)
    _blocks_saved = _apply_blocks(_blocks, room["name"] if room else "")
    raw_clean = reply
    if repeat:
        # La primera línea es la repetición corregida: se separa para mostrarla aparte.
        first, _, rest = reply.partition("\n")
        m = re.match(r"^\s*(?:you said|repite|repetition)\s*:\s*(.+)$", first, re.IGNORECASE)
        if first.strip():
            echo = (m.group(1) if m else first).strip().strip('"“”')
        reply = rest.strip() if rest.strip() else echo

    if chat:
        import time as _t
        chat.setdefault("messages", []).append({"role": "user", "content": message})
        chat["messages"].append({"role": "assistant", "content": raw_clean})
        if chat.get("title") in ("", "Nueva conversación"):
            chat["title"] = (message.splitlines()[0] or "Conversación")[:60]
        chat["updated"] = int(_t.time())
        room["chat_active"] = chat["id"]
        _save_room(room)
    return web.json_response({"ok": True, "reply": reply, "echo": echo, "provider": res.get("provider"),
                              "model": res.get("model"), "latency_ms": res.get("latency_ms"),
                              "lila": lila_used, "lila_error": lila_error,
                              "jenny": jenny_used, "jenny_error": jenny_error,
                              "ar49": ar49_used, "ar49_error": ar49_error,
                              "consulta": consulta,
                              "tarea": (_blocks_saved.get("tasks") or [{}])[0],
                              "examen": (_blocks_saved.get("exams") or [{}])[0],
                              "blocks": _blocks_saved,
                              "cites_verified": len(lila_cites["verified"]),
                              "cites_unverified": len(lila_cites["unverified"]),
                              "section": section, "chat_id": chat["id"] if chat else "",
                              "chats": room.get("chats") if room else []})


# Voz de la Sala de estudio: el micrófono graba en el navegador y el audio llega aquí
# para transcribirlo con faster-whisper (el que ya usa `voz`, en el voice-venv).
# El modelo tarda decenas de segundos en cargar en esta CPU, así que vive en un
# proceso persistente que recibe WAVs por stdin y devuelve el texto por stdout.
WHISPER_PY = pathlib.Path.home() / ".local" / "voice-venv" / "bin" / "python"
_WHISPER: Dict[str, Any] = {"proc": None, "lock": threading.Lock()}

_WHISPER_WORKER = (
    "import sys, wave, json\n"
    "import numpy as np\n"
    "from faster_whisper import WhisperModel\n"
    # PyAV está roto en este venv: el WAV se lee con la librería estándar y se
    # le pasa a whisper como array (igual que hace voice_chat.py).
    "m = WhisperModel('base', device='cpu', compute_type='int8')\n"
    "print('READY', flush=True)\n"
    "for line in sys.stdin:\n"
    "    req = json.loads(line)\n"
    "    try:\n"
    "        with wave.open(req['path'], 'rb') as w:\n"
    "            raw = w.readframes(w.getnframes())\n"
    "        audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0\n"
    "        segs, _ = m.transcribe(audio, language=req.get('lang') or 'en', beam_size=1,\n"
    "                               condition_on_previous_text=False, no_speech_threshold=0.75)\n"
    "        print(json.dumps({'ok': True, 'text': ' '.join(s.text.strip() for s in segs).strip()}), flush=True)\n"
    "    except Exception as exc:\n"
    "        print(json.dumps({'ok': False, 'error': str(exc)[:300]}), flush=True)\n"
)


def _whisper_worker() -> Optional[subprocess.Popen]:
    proc = _WHISPER.get("proc")
    if proc is not None and proc.poll() is None:
        return proc
    proc = subprocess.Popen([str(WHISPER_PY), "-c", _WHISPER_WORKER],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True, bufsize=1)
    # espera a que el modelo esté cargado
    line = proc.stdout.readline() if proc.stdout else ""
    if line.strip() != "READY":
        proc.kill()
        return None
    _WHISPER["proc"] = proc
    return proc


# --- Repetir después de mí: pronunciación medida por palabras ------------------
# Compara lo que dijo el alumno (transcrito por whisper) con la frase objetivo:
# determinista, sin LLM. Dice qué palabras no se entendieron y cuánto se acertó.
PRONOUNCE_ENABLED = os.environ.get("KRK9_PRONOUNCE", "1") != "0"

_WORD_RE = re.compile(r"[a-z0-9äöüßáéíóúàèìòùâêîôûçñ'’-]+")


def _norm_words(s: str) -> List[str]:
    s = (s or "").lower().replace("’", "'")
    s = re.sub(r"[^\w\s'’-]", " ", s)          # fuera puntuación (se queda el guion y el apóstrofo)
    return [w.strip("-'") or w for w in _WORD_RE.findall(s) if w.strip("-'")]


def _pronounce_check(target: str, said: str) -> Dict[str, Any]:
    """Palabra a palabra: ok / casi / mal / falta, y un 0-100 sobre la frase objetivo."""
    tw, sw = _norm_words(target), _norm_words(said)
    if not tw:
        return {"score": 0, "verdict": "no hay frase que repetir", "words": [],
                "missing": [], "extra": [], "said": " ".join(sw)}
    words: List[Dict[str, str]] = []
    missing: List[str] = []
    extra: List[str] = []
    matched = 0
    sm = difflib.SequenceMatcher(None, tw, sw, autojunk=False)
    for op, a1, a2, b1, b2 in sm.get_opcodes():
        if op == "equal":
            matched += a2 - a1
            words.extend({"w": w, "state": "ok"} for w in tw[a1:a2])
        elif op == "delete":
            for w in tw[a1:a2]:
                words.append({"w": w, "state": "falta"})
                missing.append(w)
        elif op == "insert":
            extra.extend(sw[b1:b2])
        else:  # replace
            for k, w in enumerate(tw[a1:a2]):
                got = sw[b1 + k] if b1 + k < b2 else ""
                if got and difflib.SequenceMatcher(None, w, got).ratio() >= 0.6:
                    words.append({"w": w, "state": "casi"})
                    matched += 0.5
                else:
                    words.append({"w": w, "state": "mal"})
                    missing.append(w)
    score = int(round(100 * matched / len(tw)))
    verdict = "claro" if score >= 90 else ("se entiende" if score >= 70 else "repítelo")
    return {"score": score, "verdict": verdict, "words": words,
            "missing": missing, "extra": extra, "said": " ".join(sw)}


async def study_pronounce_handler(request):
    """POST {target, said} → cómo se entendió la frase repetida (sin LLM)."""
    if not PRONOUNCE_ENABLED:
        return web.json_response({"ok": False, "error": "pronunciación apagada (KRK9_PRONOUNCE=0)"},
                                 status=404)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    target = str(body.get("target") or "")
    said = str(body.get("said") or "")
    if len(target) > 4000 or len(said) > 4000:
        return web.json_response({"ok": False, "error": "frase demasiado larga"}, status=400)
    return web.json_response({"ok": True, **_pronounce_check(target, said)})


async def study_stt_handler(request):
    """POST audio (WAV mono 16 bits) → {ok, text}. Nunca tumba el chat."""
    data = await request.read()
    if not data:
        return web.json_response({"ok": False, "error": "audio vacío"}, status=400)
    if len(data) > 25 * 1024 * 1024:
        return web.json_response({"ok": False, "error": "audio demasiado largo"}, status=400)
    if not WHISPER_PY.exists():
        return web.json_response({"ok": False, "error": "El transcriptor de voz no está instalado"}, status=503)
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        f.write(data)
        audio_path = f.name
    lang = (request.query.get("lang") or "en")[:5]
    try:
        def _transcribe():
            with _WHISPER["lock"]:
                proc = _whisper_worker()
                if proc is None or not proc.stdin or not proc.stdout:
                    return {"ok": False, "error": "No se pudo cargar el transcriptor"}
                proc.stdin.write(json.dumps({"path": audio_path, "lang": lang}) + "\n")
                proc.stdin.flush()
                return json.loads(proc.stdout.readline() or "{}")
        res = await asyncio.wait_for(asyncio.to_thread(_transcribe), timeout=180)
        return web.json_response(res or {"ok": False, "error": "sin respuesta"})
    except asyncio.TimeoutError:
        return web.json_response({"ok": False, "error": "La transcripción tardó demasiado"}, status=504)
    except Exception as exc:  # noqa: BLE001
        return web.json_response({"ok": False, "error": f"Voz: {exc}"}, status=500)
    finally:
        try:
            pathlib.Path(audio_path).unlink()
        except OSError:
            pass


def _lesson_attempt_from_output(room_id: str, output: str) -> Optional[Dict[str, Any]]:
    """En una mixed-cage, cada ejecución del terminal es un intento del nivel abierto.

    La puerta es la misma de siempre (pass_level): si la salida no casa, no hay avance.
    """
    room_id = (room_id or "").strip()
    if not room_id:
        return None
    room = next((r for r in _all_rooms() if r["id"] == room_id), None)
    if not room or room.get("type") != "mixed-cage":
        return None
    room = _session_room(room)
    mixed_cage.resume(room)
    passed, message = mixed_cage.pass_level(room, output)
    _save_room(room)
    return {"passed": passed, "message": message, "lesson": _public_lesson(room.get("lesson")),
            "open": mixed_cage.open_level(room), "digest": mixed_cage.digest(room)}


async def study_run_handler(request):
    """Ejecuta el código del terminal (mismo Python que el servidor) y devuelve la salida."""
    import contextlib
    import io
    import traceback

    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    code = body.get("code") or ""
    if not code.strip():
        return web.json_response({"ok": False, "error": "código vacío"}, status=400)
    if len(code) > 20000:
        return web.json_response({"ok": False, "error": "código demasiado largo"}, status=400)

    out, err = io.StringIO(), io.StringIO()
    ok = True

    def _run():
        ns = {"__name__": "__main__"}
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            exec(compile(code, "<terminal>", "exec"), ns)

    try:
        await asyncio.wait_for(asyncio.to_thread(_run), timeout=10)
    except asyncio.TimeoutError:
        resp = {"ok": False, "output": out.getvalue() + err.getvalue(),
                "error": "timeout: más de 10 s ejecutando"}
        lesson = _lesson_attempt_from_output(body.get("room_id"), resp["output"])
        if lesson:
            resp["lesson"] = lesson
        return web.json_response(resp, status=200)
    except Exception as exc:  # noqa: BLE001
        ok = False
        tb = traceback.format_exc()
        # quitar las tripas del servidor: dejar solo el marco del código del usuario
        if 'File "<terminal>"' in tb:
            tb = 'Traceback (most recent call last):\n' + tb[tb.index('File "<terminal>"'):]
        err.write(tb if tb.strip().endswith(str(exc)) else f"{type(exc).__name__}: {exc}\n")
    resp = {"ok": ok, "output": out.getvalue() + err.getvalue()}
    # Shared cage: si el terminal corre dentro de una mixed-cage, la salida real es el intento.
    lesson = _lesson_attempt_from_output(body.get("room_id"), resp["output"])
    if lesson:
        resp["lesson"] = lesson
    # La tarea puede haberse abierto desde otra jaula (el enlace de la Shared cage):
    # entonces el intento cuenta también en la lección de la sala de origen.
    origen = str(body.get("lesson_room") or "").strip()
    if origen and origen != str(body.get("room_id") or "").strip():
        lesson_origen = _lesson_attempt_from_output(origen, resp["output"])
        if lesson_origen:
            resp["lesson_origen"] = lesson_origen
    return web.json_response(resp)


async def study_task_output_handler(request):
    """POST {id, output, ok} → anota la ejecución real de una tarea del terminal."""
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    tid = (body.get("id") or "").strip()
    if tid not in _tasks():
        return web.json_response({"ok": False, "error": "tarea desconocida"}, status=404)
    # nota ligera por tarea: sale de la salida REAL, no de una impresión -
    # corrió limpio y sin huecos (5), corrió con TODO pendientes (4), falló (2)
    code = _tasks().get(tid, {}).get("code") or ""
    ok = bool(body.get("ok"))
    pending = code.count("TODO")
    if ok and not pending:
        light = {"score": 5, "verdict": "bien"}
    elif ok:
        light = {"score": 4, "verdict": "a medias (quedan TODO)"}
    else:
        light = {"score": 2, "verdict": "con error"}
    _append_task({"id": tid, "event": "run", "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                  "ok": ok, "output": (body.get("output") or "")[:4000], "light": light})
    return web.json_response({"ok": True, "light": light})


async def study_task_reveal_handler(request):
    """POST {id, output?} → explicación breve del asistente, anclada a la salida real."""
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    task = _tasks().get((body.get("id") or "").strip()) or {}
    if not task:
        return web.json_response({"ok": False, "error": "tarea desconocida"}, status=404)
    output = (body.get("output") or task.get("output") or "")[:3000]
    from llm_client import call_openrouter_meta
    res = await call_openrouter_meta([{"role": "user", "content": (
        "Eres el asistente de la Sala de estudio y explicas al alumno lo que acaba de hacer "
        "en el terminal.\n"
        f"Pregunta de la tarea: {task.get('question') or '(sin pregunta)'}\n"
        f"Código propuesto:\n{task.get('code') or ''}\n\n"
        f"Salida real del alumno:\n{output or '(aún no lo ejecutó)'}\n\n"
        "Explica en 3-5 frases qué pasó de verdad: cita al menos una frase literal de la salida, "
        "di qué hizo bien el alumno y qué le faltó (los TODO). No inventes líneas que no aparezcan."
    )}], max_tokens=400)
    if not res.get("ok") or not (res.get("text") or "").strip():
        return web.json_response({"ok": False, "error": res.get("error") or "el asistente no respondió"},
                                 status=502)
    return web.json_response({"ok": True, "explanation": res["text"].strip()})


async def study_tasks_handler(request):
    """GET → tareas del terminal (últimas primero) con su último estado."""
    items = sorted(_tasks().values(), key=lambda t: t.get("ts") or "", reverse=True)[:50]
    return web.json_response({"ok": True, "tasks": items})


async def study_exams_handler(request):
    """GET → exámenes (últimos primero): preguntas, estado y nota si se cerró."""
    items = sorted(_exams().values(), key=lambda x: x.get("ts") or "", reverse=True)[:20]
    return web.json_response({"ok": True, "exams": items})


async def study_exam_close_handler(request):
    """POST {score} → cierra el examen abierto y aplica la nota al perfil (reglas de siempre)."""
    exam_id = request.match_info["exam_id"]
    exam = _exams().get(exam_id) or {}
    if not exam:
        return web.json_response({"ok": False, "error": "examen no encontrado"}, status=404)
    if exam.get("event") != "abierto":
        return web.json_response({"ok": False, "error": "el examen ya está cerrado"}, status=400)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    try:
        score = int(body.get("score"))
    except (TypeError, ValueError):
        return web.json_response({"ok": False, "error": "score debe ser un entero"}, status=400)
    subject = exam.get("subject") or "general"
    with _profile_lock:
        data = _profile()
        try:
            entry = _score(data, {"subject": subject, "topic": exam.get("topic") or "",
                                  "score": score, "max": data["rules"]["max_score"],
                                  "note": "examen de repaso"}, "")
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        _save_profile(data)
    _append_exam({"id": exam_id, "event": "cerrado", "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                  "score": score, "max": data["rules"]["max_score"]})
    return web.json_response({"ok": True, "exam": {"id": exam_id, "event": "cerrado", "score": score},
                              "profile": entry})


# ─── Websites: las páginas del abanico del botón 📖 ───────────────────────────
# Los cursos CTF viven en el servidor del curso PTY (pty-curso) y se abren en un
# navegador del escritorio, fuera de KRK-9; la guía de lectura se queda dentro.
CTF_URL = os.environ.get("KRK9_CTF_URL", "http://127.0.0.1:8092").rstrip("/")
CTF_BROWSER = os.environ.get("KRK9_CTF_BROWSER", "google-chrome")
CTF_DISPLAY = os.environ.get("KRK9_CTF_DISPLAY", ":0")
WEBSITES_ENABLED = os.environ.get("KRK9_WEBSITES", "1") != "0"


def _ctf_cursos() -> List[Dict[str, str]]:
    """Cursos del servidor PTY: [{id, nombre}] (lista vacía si no responde)."""
    import urllib.request
    try:
        with urllib.request.urlopen(CTF_URL + "/api/courses", timeout=3) as r:
            data = json.loads(r.read().decode("utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    return [{"id": cid, "nombre": (c.get("titulo") or cid) if isinstance(c, dict) else cid}
            for cid, c in data.items()]


async def study_websites_handler(request):
    """GET → el abanico de Websites: los cursos CTF que se abren fuera de KRK-9."""
    if not WEBSITES_ENABLED:
        return web.json_response({"ok": False, "sites": [], "error": "websites apagado (KRK9_WEBSITES=0)"})
    sites = [{"id": c["id"], "nombre": c["nombre"], "icon": "⌨️", "donde": "en el navegador"}
             for c in _ctf_cursos()]
    return web.json_response({"ok": True, "sites": sites, "browser": CTF_BROWSER})


async def study_websites_open_handler(request):
    """POST {id} → abre ese curso CTF en el navegador del escritorio (fuera de KRK-9)."""
    if not WEBSITES_ENABLED:
        return web.json_response({"ok": False, "error": "websites apagado (KRK9_WEBSITES=0)"}, status=404)
    try:
        body = await request.json()
    except ValueError:
        body = {}
    cid = str((body or {}).get("id") or "")
    if cid not in [c["id"] for c in _ctf_cursos()]:
        return web.json_response({"ok": False, "error": "curso desconocido"}, status=400)
    url = f"{CTF_URL}/?curso={cid}"
    env = dict(os.environ)
    env.setdefault("DISPLAY", CTF_DISPLAY)
    try:
        subprocess.Popen([CTF_BROWSER, url], env=env, start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        return web.json_response({"ok": False, "error": f"no se pudo abrir {CTF_BROWSER}: {e}"}, status=500)
    return web.json_response({"ok": True, "url": url, "browser": CTF_BROWSER})


async def study_ui_handler(request):
    """GET ?lang= → los textos de la interfaz en esa lengua (español de base)."""
    lang = (request.query.get("lang") or str(_setting_value("ui_lang") or "es"))[:2]
    if lang not in UI_LANGS:
        lang = "es"
    return web.json_response({"ok": True, "enabled": UI_LANG_ENABLED, "lang": lang,
                              "langs": list(UI_LANGS),
                              "default": str(_setting_value("ui_lang") or "es"),
                              "strings": _ui_strings(lang) if UI_LANG_ENABLED else {}})


async def study_architect_handler(request):
    """GET ?room=&branch= → la conversación guardada del arquitecto (por sala y rama)."""
    room_id = request.query.get("room") or ""
    try:
        branch_i = int(request.query.get("branch") or 0)
    except ValueError:
        branch_i = 0
    return web.json_response({"ok": True, "enabled": ARCHITECT_ENABLED,
                              "messages": _arch_history(room_id, branch_i)})


async def study_architect_reset_handler(request):
    """POST {room, branch} → reinicia la conversación del arquitecto de esa sala y rama."""
    if not ARCHITECT_ENABLED:
        return web.json_response({"ok": False, "error": "arquitecto apagado (KRK9_ARQUITECTO=0)"}, status=404)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        body = {}
    room_id = str(body.get("room") or "")
    try:
        branch_i = int(body.get("branch") or 0)
    except (TypeError, ValueError):
        branch_i = 0
    chats = _arch_chats()
    chats.pop(_arch_key(room_id, branch_i), None)
    ARCH_CHATS.parent.mkdir(parents=True, exist_ok=True)
    tmp = ARCH_CHATS.with_suffix(".tmp")
    tmp.write_text(json.dumps(chats, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, ARCH_CHATS)
    return web.json_response({"ok": True, "room": room_id, "branch": branch_i})


async def study_settings_handler(request):
    """GET → ajustes vivos del ecosistema (valor efectivo, origen) y últimos cambios."""
    if not SETTINGS_ENABLED:
        return web.json_response({"ok": False, "error": "ajustes apagados (KRK9_SETTINGS=0)"}, status=404)
    keys = [{"key": k, "label": spec["label"], "type": spec["type"],
             "value": _setting_value(k), "source": _setting_source(k),
             "min": spec.get("min"), "max": spec.get("max"),
             "env": spec.get("env") or ""}
            for k, spec in SETTINGS_KEYS.items()]
    hist = []
    if SETTINGS_LOG.exists():
        try:
            for line in SETTINGS_LOG.read_text(encoding="utf-8").splitlines()[-20:]:
                try:
                    hist.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        except OSError:
            pass
    return web.json_response({"ok": True, "keys": keys, "history": hist[::-1],
                              "enabled": True})


async def study_settings_set_handler(request):
    """POST {key, value?} → cambia un ajuste en caliente (sin value lo resetea) y lo registra."""
    if not SETTINGS_ENABLED:
        return web.json_response({"ok": False, "error": "ajustes apagados (KRK9_SETTINGS=0)"}, status=404)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    key = str(body.get("key") or "")
    spec = SETTINGS_KEYS.get(key)
    if not spec:
        return web.json_response({"ok": False, "error": f"ajuste desconocido: {key!r}"}, status=404)
    before = _setting_value(key)
    if body.get("value") not in (None, ""):
        val = body["value"]
        if spec["type"] == "int":
            try:
                val = int(val)
            except (TypeError, ValueError):
                return web.json_response({"ok": False, "error": f"{key} debe ser un entero"}, status=400)
            if not spec["min"] <= val <= spec["max"]:
                return web.json_response({"ok": False, "error":
                                          f"{key} fuera de rango ({spec['min']}..{spec['max']})"}, status=400)
        else:
            val = str(val).strip()
            if not re.match(spec["pattern"], val):
                return web.json_response({"ok": False, "error": f"{key} con formato inválido"}, status=400)
        SETTINGS[key] = val
    else:
        SETTINGS.pop(key, None)   # reset: vuelve al entorno o al defecto
    SETTINGS_STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"values": SETTINGS, "updated": time.strftime("%Y-%m-%dT%H:%M:%S")},
                              ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, SETTINGS_STORE)
    after = _setting_value(key)
    with SETTINGS_LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "key": key,
                             "before": before, "after": after, "by": "Operador"},
                            ensure_ascii=False) + "\n")
    return web.json_response({"ok": True, "key": key, "value": after,
                              "source": _setting_source(key)})


async def study_practice_score_handler(request):
    """POST {lang, score, note?} → guarda la nota de la práctica oral en el perfil.

    El ```evalua``` del asistente hace lo mismo cuando lo emite; esta vía es la
    que no depende del modelo (la nota la registra el alumno).
    """
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    lang = (body.get("lang") or "en")[:5]
    subject = PRACTICE_SUBJECTS.get(lang, "ingles")
    with _profile_lock:
        data = _profile()
        try:
            entry = _score(data, {"subject": subject, "topic": "practica oral",
                                  "score": int(body.get("score")),
                                  "max": data["rules"]["max_score"],
                                  "note": (body.get("note") or "practica oral")[:300]}, "")
        except (TypeError, ValueError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        _save_profile(data)
    return web.json_response({"ok": True, "profile": entry})


async def study_aula_handler(request):
    """GET → resumen del Aula (dashboard): niveles, dudas, lecciones, tareas y jaulas."""
    if not AULA_ENABLED:
        return web.json_response({"ok": False, "error": "aula apagada (KRK9_AULA=0)"}, status=404)
    prof = _profile()
    levels = []
    for subj, s in (prof.get("subjects") or {}).items():
        nodes = [(t, n) for t, n in ((s or {}).get("topics") or {}).items()]
        if not nodes:
            nodes = [("", s or {})]
        for topic, node in nodes:
            sc = (node or {}).get("scores") or {}
            levels.append({"subject": subj, "topic": topic, "level": (node or {}).get("level") or "A1",
                           "attempts": sc.get("attempts") or 0, "passes": sc.get("passes") or 0,
                           "streak": sc.get("streak") or 0, "last": sc.get("last") or {}})
    doubts = [{"ts": d.get("ts"), "route": d.get("route"), "subject": d.get("subject"),
               "question": (d.get("question") or "")[:140]} for d in _doubts(5)]
    lessons = []
    for p in _lesson_files():
        m = _read_lesson(p)
        if (m.get("state") or "borrador") in ("borrador", "revisada"):
            lessons.append({"id": m.get("id"), "title": m.get("title"), "subject": m.get("subject"),
                            "state": m.get("state")})
    tasks = [{"id": t.get("id"), "room": t.get("room") or "", "question": (t.get("question") or "")[:140],
              "event": t.get("event"), "ok": t.get("ok"), "light": t.get("light")}
             for t in sorted(_tasks().values(), key=lambda x: x.get("ts") or "", reverse=True)[:5]]
    # historial compacto: la última nota de cada materia, no una gráfica
    history: Dict[str, Dict[str, Any]] = {}
    for h in prof.get("history") or []:
        key = h.get("subject") or "?"
        prev = history.get(key)
        if not prev or (h.get("ts") or "") >= (prev.get("ts") or ""):
            history[key] = {k: h.get(k) for k in ("ts", "subject", "score", "max", "level_after", "moved")}
    rooms = {r["id"]: r for r in _all_rooms()}
    cages = [{"room": rid, "name": (rooms.get(rid) or {}).get("name") or rid,
              "assistant": a, "expert": e, "ready": rid in rooms,
              "last": _position(rid) if POSITION_ENABLED else {}} for rid, a, e in CAGES]
    return web.json_response({"ok": True, "levels": levels, "doubts": doubts, "lessons": lessons,
                              "tasks": tasks, "history": list(history.values()),
                              "cages": cages, "rules": prof.get("rules"),
                              "repaso": _repaso() if REPASO_ENABLED else {},
                              "sesion": _session_plan() if SESSION_ENABLED else [],
                              "hoy": (_today_digest() if TODAY_ENABLED else {}).get("label") or ""})


# --- lecciones de repaso (AR49 las escribe, las expertas las revisan) ---------

def _lesson_files() -> List[pathlib.Path]:
    """Todos los .md de lecciones (fuera de respaldos .bak)."""
    if not LESSONS_DIR.is_dir():
        return []
    return sorted((p for p in LESSONS_DIR.rglob("*.md") if ".bak" not in p.name),
                  key=lambda p: p.stat().st_mtime, reverse=True)


def _read_lesson(path: pathlib.Path) -> Dict[str, Any]:
    """Frontmatter (una línea `clave: valor` con el valor en JSON) + cuerpo."""
    text = path.read_text(encoding="utf-8")
    meta: Dict[str, Any] = {}
    body = text
    if text.startswith("---\n") and "\n---\n" in text:
        head, body = text[4:].split("\n---\n", 1)
        for line in head.splitlines():
            if ":" not in line:
                continue
            key, raw = line.split(":", 1)
            try:
                meta[key.strip()] = json.loads(raw.strip())
            except json.JSONDecodeError:
                meta[key.strip()] = raw.strip()
    meta["path"] = str(path)
    meta.setdefault("id", path.stem)
    meta["body"] = body.strip()
    return meta


_FENCE_RE = re.compile(r"```([\w+-]*)\n(.*?)```", re.DOTALL)


def _lesson_blocks(md: str) -> List[Dict[str, Any]]:
    """Los bloques de código de una lección (para practicarlos en el terminal)."""
    out = []
    for m in _FENCE_RE.finditer(md or ""):
        code = (m.group(2) or "").strip("\n")
        if code.strip():
            out.append({"index": len(out), "lang": m.group(1) or "", "code": code,
                        "first_line": code.strip().splitlines()[0][:80]})
    return out


def _write_lesson(meta: Dict[str, Any], body: str, path: Optional[pathlib.Path] = None) -> pathlib.Path:
    """Escribe (o reescribe con respaldo) una lección: frontmatter + markdown."""
    LESSONS_DIR.mkdir(parents=True, exist_ok=True)
    if path is None:
        path = LESSONS_DIR / (meta["subject"] or "general") / (meta["id"] + ".md")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        # como el libro: nunca se pierde la versión anterior
        bak = path.with_name(path.name + ".bak-" + time.strftime("%Y%m%d-%H%M%S"))
        shutil.copy2(path, bak)
    head = "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}"
                    for k, v in meta.items() if k not in ("body", "path"))
    path.write_text(f"---\n{head}\n---\n\n{body.strip()}\n", encoding="utf-8")
    return path


def _find_lesson(lesson_id: str) -> Optional[Dict[str, Any]]:
    for p in _lesson_files():
        if p.stem == lesson_id:
            return _read_lesson(p)
    return None


def _reschedule(lesson: Dict[str, Any]) -> None:
    """Reprograma el próximo repaso: 1→3→7→21 días; una lección rechazada vuelve a 1."""
    import datetime
    n = int(lesson.get("review_count") or 0)
    rejected = any(not (r or {}).get("ok") for r in (lesson.get("reviews") or {}).values())
    days = _repaso_days()
    days = days[0] if rejected else days[min(n, len(days) - 1)]
    lesson["next_review"] = (datetime.date.today() + datetime.timedelta(days=days)).isoformat()
    lesson["review_count"] = n + 1


def _repaso() -> Dict[str, Any]:
    """Lo que toca hoy: lecciones vencidas y materias con dudas que aún no tienen lección."""
    import datetime
    today = datetime.date.today().isoformat()
    due: List[Dict[str, Any]] = []
    subjects = set()
    for p in _lesson_files():
        m = _read_lesson(p)
        subjects.add(m.get("subject") or "")
        if ((m.get("state") or "") in ("revisada", "leida")
                and (m.get("next_review") or "") <= today):
            due.append({"id": m.get("id"), "title": m.get("title"), "subject": m.get("subject"),
                        "state": m.get("state"), "next_review": m.get("next_review") or "",
                        "review_count": m.get("review_count") or 0})
    sin: Dict[str, int] = {}
    for d in _doubts(50):
        subj = (d.get("subject") or "").strip().lower()
        if subj and subj not in subjects and subj != "general":
            sin[subj] = sin.get(subj, 0) + 1
    return {"today": today, "due": due,
            "topics_without_lesson": [{"subject": k, "doubts": v} for k, v in sorted(sin.items())],
            "count": len(due) + len(sin)}


async def study_repaso_handler(request):
    """GET → lo que toca repasar hoy (lecciones vencidas y materias sin lección)."""
    if not REPASO_ENABLED:
        return web.json_response({"ok": False, "error": "repaso apagado (KRK9_REPASO=0)"}, status=404)
    return web.json_response({"ok": True, **_repaso()})


async def study_lessons_handler(request):
    """GET → lecciones (resumen) · POST {room, subject?, id?} → AR49 escribe una."""
    if request.method == "GET":
        subject = (request.query.get("subject") or "").strip().lower()
        items = []
        for p in _lesson_files():
            m = _read_lesson(p)
            if subject and (m.get("subject") or "") != subject:
                continue
            items.append({k: m.get(k) for k in ("id", "title", "subject", "level", "state",
                                               "created", "version", "doubts", "next_review",
                                               "review_count")})
        return web.json_response({"ok": True, "lessons": items})
    if not LESSONS_ENABLED:
        return web.json_response({"ok": False, "error": "lecciones apagadas (KRK9_STUDY_LESSONS=0)"},
                                 status=503)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    room = next((r for r in _all_rooms() if r["id"] == (body.get("room") or "")), None)
    if room is None:
        return web.json_response({"ok": False, "error": "Sala no encontrada"}, status=404)
    subject = (body.get("subject") or "").strip().lower()
    doubts = _doubts(_setting("doubts_max", 12), subject)
    min_doubts = _setting("lessons_min_doubts", LESSONS_MIN_DOUBTS)
    if len(doubts) < min_doubts:
        return web.json_response({"ok": False,
                                  "error": f"hacen falta al menos {min_doubts} dudas resueltas"
                                           f" en el diario (hay {len(doubts)})"}, status=400)
    digest = "\n".join(
        f"- [{d.get('ts', '')[:10]}] ({d.get('route') or d.get('agent') or '?'} · {d.get('subject') or '?'}"
        f" · {d.get('topic') or '-'}) {d.get('question') or ''} → {(d.get('answer') or '')[:160]}"
        for d in doubts)
    prev = _find_lesson(body.get("id") or "") if body.get("id") else None
    prev_txt = (f"\n\nVersión anterior que mejoras (no la repitas tal cual):\n```\n{prev['body'][:4000]}\n```"
                if prev else "")
    prompt = (
        "Eres AR49, experto del método de transformación del libro cgAlpha→NAF que también escribe "
        "lecciones de repaso para el alumno.\n\n"
        f"Perfil del alumno (nivel por materia y tema): {_profile_summary()}\n\n"
        f"Dudas resueltas recientes del diario:\n{digest}\n\n"
        "Escribe UNA lección de repaso en español, máximo 600 palabras, con este esqueleto:\n"
        "# <título corto>\n## Qué fallaba\n## La idea que lo explica\n## Ejemplo mínimo\n"
        "## Ejercicio (con un hueco TODO)\n## Dudas que cubre (lista las preguntas del diario)\n\n"
        "Envuélvela exactamente entre las marcas <<<LECCION y LECCION>>> (nada fuera de ellas):\n"
        "<<<LECCION\n# ...\nLECCION>>>" + prev_txt)
    from hermes_bridge import ask_hermes_session
    try:
        res = await asyncio.wait_for(
            asyncio.to_thread(ask_hermes_session, prompt, f"ar49-{room['id']}"), timeout=AR49_TIMEOUT)
    except asyncio.TimeoutError:
        return web.json_response({"ok": False, "error": f"AR49 no respondió en {AR49_TIMEOUT} s"},
                                 status=504)
    except Exception as exc:  # noqa: BLE001
        return web.json_response({"ok": False, "error": f"AR49: {exc}"}, status=500)
    reply = (res.get("reply") or "") if res.get("ok") else ""
    if "<<<LECCION" not in reply or "LECCION>>>" not in reply:
        return web.json_response({"ok": False, "error": "AR49 no devolvió la lección entre las marcas",
                                  "raw": reply[:1500]}, status=502)
    lesson = reply.split("<<<LECCION", 1)[1].split("LECCION>>>", 1)[0].strip()
    title = next((ln[2:].strip() for ln in lesson.splitlines()
                  if ln.startswith("# ")), subject or "lección")
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    meta = {"id": prev["id"] if prev else time.strftime("%Y%m%d-%H%M%S"),
            "title": title[:120], "subject": subject or "general",
            "created": (prev or {}).get("created") or now, "updated": now,
            "doubts": [d.get("question") or "" for d in doubts][:12],
            "state": "borrador", "reviews": (prev or {}).get("reviews") or {},
            "version": int((prev or {}).get("version") or 0) + 1}
    path = _write_lesson(meta, lesson, pathlib.Path(prev["path"]) if prev else None)
    return web.json_response({"ok": True, "lesson": {k: meta[k] for k in
                                                    ("id", "title", "subject", "state", "version")},
                              "path": str(path)})


async def study_lesson_handler(request):
    """GET → una lección completa · POST {state} → marca leída · POST review → veredicto."""
    lesson_id = request.match_info["lesson_id"]
    lesson = _find_lesson(lesson_id)
    if lesson is None:
        return web.json_response({"ok": False, "error": "lección no encontrada"}, status=404)
    if request.method == "GET":
        return web.json_response({"ok": True, "lesson": {k: lesson.get(k) for k in
                                                        ("id", "title", "subject", "level", "state",
                                                         "created", "updated", "version", "reviews",
                                                         "doubts", "body")},
                                  "blocks": [{k: b.get(k) for k in ("index", "lang", "first_line")}
                                             for b in _lesson_blocks(lesson.get("body") or "")]})
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    if request.path.endswith("/review"):
        return await _review_lesson(request, lesson, body)
    if request.path.endswith("/practice"):
        # practicar un bloque: va al terminal como una tarea más (se escribe, no se ejecuta)
        blocks = _lesson_blocks(lesson.get("body") or "")
        try:
            i = int(body.get("index"))
        except (TypeError, ValueError):
            return web.json_response({"ok": False, "error": "index debe ser un entero"}, status=400)
        if not 0 <= i < len(blocks):
            return web.json_response({"ok": False,
                                      "error": f"no hay bloque {i} (la lección tiene {len(blocks)})"},
                                     status=400)
        task = {"id": f"t-{time.strftime('%Y%m%d%H%M%S')}-{i}", "event": "propuesta",
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "room": (body.get("room") or "").strip(),
                "question": f"practicar: {lesson.get('title') or lesson_id} · bloque {i + 1}",
                "code": blocks[i]["code"]}
        _append_task(task)
        return web.json_response({"ok": True, "tarea": task})
    state = (body.get("state") or "").strip()
    if state not in ("leida", "sustituida"):
        return web.json_response({"ok": False, "error": "estado inválido"}, status=400)
    lesson["state"] = state
    if state == "leida" and REPASO_ENABLED:
        _reschedule(lesson)   # leída = ya repasada: vuelve a los 1/3/7/21 días
    _write_lesson(lesson, lesson.pop("body"), pathlib.Path(lesson["path"]))
    return web.json_response({"ok": True, "lesson": {"id": lesson["id"], "state": state,
                                                    "next_review": lesson.get("next_review") or "",
                                                    "review_count": lesson.get("review_count") or 0}})


async def study_lesson_versions_handler(request):
    """GET → las versiones de una lección: la actual y las respaldadas (.bak-*)."""
    if not LESSONS_ENABLED:
        return web.json_response({"ok": False, "error": "lecciones apagadas (KRK9_STUDY_LESSONS=0)"},
                                 status=404)
    lesson = _find_lesson(request.match_info["lesson_id"])
    if lesson is None:
        return web.json_response({"ok": False, "error": "lección no encontrada"}, status=404)
    path = pathlib.Path(lesson["path"])
    versions = [{"name": "current", "label": f"actual · v{lesson.get('version') or 1}",
                 "ts": lesson.get("updated") or "", "size": path.stat().st_size}]
    for bak in sorted(path.parent.glob(path.name + ".bak-*"), reverse=True):
        stamp = bak.name.rsplit(".bak-", 1)[-1]
        versions.append({"name": bak.name, "label": f"respaldo {stamp}", "ts": stamp,
                         "size": bak.stat().st_size})
    return web.json_response({"ok": True, "versions": versions})


async def study_lesson_diff_handler(request):
    """POST {a, b} → diferencias unificadas entre dos versiones ('current' o un .bak-*)."""
    if not LESSONS_ENABLED:
        return web.json_response({"ok": False, "error": "lecciones apagadas (KRK9_STUDY_LESSONS=0)"},
                                 status=404)
    lesson = _find_lesson(request.match_info["lesson_id"])
    if lesson is None:
        return web.json_response({"ok": False, "error": "lección no encontrada"}, status=404)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    path = pathlib.Path(lesson["path"])

    def _read(name: str) -> str:
        if name == "current":
            return path.read_text(encoding="utf-8")
        p = path.parent / name
        if not p.name.startswith(path.name + ".bak-") or not p.is_file():
            raise ValueError(f"versión desconocida: {name}")
        return p.read_text(encoding="utf-8")

    try:
        a, b = body.get("a") or "current", body.get("b") or "current"
        lines = list(difflib.unified_diff(_read(a).splitlines(), _read(b).splitlines(),
                                         fromfile=a, tofile=b, lineterm=""))
    except ValueError as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=400)
    cut = len(lines) > 400
    if cut:
        lines = lines[:400] + ["… (cortado a 400 líneas)"]
    return web.json_response({"ok": True, "diff": "\n".join(lines), "lines": len(lines),
                              "cut": cut})


# --- Cuaderno de errores: lo que falló, para volver a intentarlo ---------------
# Lee las tareas del terminal y deja las que en su última ejecución salieron mal
# (2) o a medias (4): lo que se arregla corriendo otra vez bien desaparece solo.
MISTAKES_ENABLED = os.environ.get("KRK9_MISTAKES", "1") != "0"


def _mistakes(limit: int = 30) -> List[Dict[str, Any]]:
    out = []
    for t in _tasks().values():
        light = t.get("light") or {}
        if t.get("event") == "run" and light and int(light.get("score") or 5) <= 4:
            out.append({"id": t.get("id"), "ts": t.get("ts") or "",
                        "room": t.get("room") or "", "question": t.get("question") or "",
                        "code": t.get("code") or "", "score": light.get("score"),
                        "verdict": light.get("verdict") or "",
                        "output": (t.get("output") or "")[:400]})
    out.sort(key=lambda x: x["ts"], reverse=True)
    return out[:limit]


async def study_mistakes_handler(request):
    """GET → el cuaderno de errores: tareas con la última ejecución fallida o a medias."""
    if not MISTAKES_ENABLED:
        return web.json_response({"ok": False, "error": "cuaderno apagado (KRK9_MISTAKES=0)"},
                                 status=404)
    m = _mistakes()
    return web.json_response({"ok": True, "mistakes": m, "count": len(m)})


# --- Mi camino: el historial del alumno ----------------------------------------
# El perfil guarda cada nota con el nivel de antes y de después: aquí se lee entero.
HISTORY_ENABLED = os.environ.get("KRK9_HISTORY", "1") != "0"


def _history(limit: int = 50) -> Dict[str, Any]:
    h = list((_profile().get("history") or []))
    h.reverse()   # lo más reciente primero
    up = sum(1 for e in h if e.get("moved") == "sube")
    down = sum(1 for e in h if e.get("moved") == "baja")
    by_subject: Dict[str, Dict[str, int]] = {}
    for e in h:
        s = by_subject.setdefault(e.get("subject") or "?", {"notas": 0, "suma": 0})
        s["notas"] += 1
        s["suma"] += int(e.get("score") or 0)
    resumen = [{"subject": k, "notas": v["notas"], "media": round(v["suma"] / v["notas"], 2)}
               for k, v in sorted(by_subject.items())]
    return {"events": h[:limit], "total": len(h), "up": up, "down": down, "subjects": resumen}


async def study_history_handler(request):
    """GET → tu camino: notas con nivel antes/después y un resumen por materia."""
    if not HISTORY_ENABLED:
        return web.json_response({"ok": False, "error": "historial apagado (KRK9_HISTORY=0)"},
                                 status=404)
    try:
        limit = max(1, min(200, int(request.query.get("limit") or 50)))
    except ValueError:
        limit = 50
    return web.json_response({"ok": True, **_history(limit)})


# --- La sesión de hoy: qué estudiar ahora ---------------------------------------
# Un plan corto y ordenado de lo real: repasos vencidos, errores, materias con dudas
# sin lección y la materia más floja para examinarse. Determinista, sin LLM.
SESSION_ENABLED = os.environ.get("KRK9_SESSION", "1") != "0"


def _session_plan(limit: int = 5) -> List[Dict[str, Any]]:
    steps: List[Dict[str, Any]] = []
    r = _repaso()
    for d in (r.get("due") or [])[:2]:
        steps.append({"kind": "repaso", "icon": "⏰",
                      "label": f"Repasa «{d.get('title') or d.get('id')}» ({d.get('subject') or '?'}, vencida)",
                      "lesson": d.get("id"), "subject": d.get("subject") or ""})
    for m in _mistakes(3):
        steps.append({"kind": "error", "icon": "🩹",
                      "label": f"Reintenta «{m.get('question') or m.get('id')}» ({m.get('score')}/5)",
                      "task": m.get("id")})
    for t in (r.get("topics_without_lesson") or [])[:2]:
        steps.append({"kind": "leccion", "icon": "📝",
                      "label": f"No hay lección de {t['subject']} y tiene {t['doubts']} dudas",
                      "subject": t["subject"]})
    subs = _history(200).get("subjects") or []
    if subs:
        peor = min(subs, key=lambda s: s["media"])
        steps.append({"kind": "examen", "icon": "🎯",
                      "label": f"Examínate de {peor['subject']} (media {peor['media']}/5 en {peor['notas']} notas)",
                      "subject": peor["subject"]})
    if not steps:
        steps.append({"kind": "libre", "icon": "🌱",
                      "label": "Nada pendiente: lee el curso o pregunta lo que quieras."})
    return steps[:limit]


async def study_session_handler(request):
    """GET → la sesión de hoy: un plan corto de estudio de lo real."""
    if not SESSION_ENABLED:
        return web.json_response({"ok": False, "error": "sesión apagada (KRK9_SESSION=0)"},
                                 status=404)
    steps = _session_plan()
    return web.json_response({"ok": True, "steps": steps, "count": len(steps)})


# --- Buscar en la sala: lecciones, curso y dudas --------------------------------
# Un índice al vuelo sobre lo que ya está guardado. Determinista, sin LLM.
SEARCH_ENABLED = os.environ.get("KRK9_SEARCH", "1") != "0"


def _search_words(q: str) -> List[str]:
    """Las palabras a buscar: varias palabras = todas (AND); entre comillas, la frase."""
    q = (q or "").strip()
    if len(q) >= 4 and q[0] in "\"«" and q[-1] in "\"»":
        return [q[1:-1].strip().lower()]
    return [w for w in q.lower().split() if w]


def _search(q: str, room: str = "", limit: int = 6) -> Dict[str, Any]:
    words = _search_words(q)
    ql = " ".join(words)
    out: Dict[str, Any] = {"query": (q or "").strip(), "total": 0, "groups": []}
    if len(ql) < 2:
        return out

    def hit(text: str) -> bool:
        low = (text or "").lower()
        return all(w in low for w in words)

    def lines_of(text: str) -> List[str]:
        return [l.strip()[:160] for l in (text or "").splitlines() if hit(l)][:3]

    hits = []
    for p in _lesson_files():
        m = _read_lesson(p)
        matches = lines_of(m.get("text") or "")
        if not matches and hit(m.get("title") or ""):
            matches = [m.get("title") or ""]
        if matches:
            hits.append({"id": m.get("id"), "title": m.get("title"),
                         "subject": m.get("subject"), "matches": matches})
    if hits:
        out["groups"].append({"kind": "lecciones", "items": hits[:limit]})

    hits = []
    for r in _all_rooms():
        if room and r["id"] != room:
            continue
        for bi, b in enumerate(r.get("branches") or []):
            matches = lines_of(b.get("material") or "")
            if matches:
                hits.append({"room": r["id"], "name": r.get("name"), "i": bi,
                             "branch": b.get("kind"), "matches": matches})
    if hits:
        out["groups"].append({"kind": "curso", "items": hits[:limit]})

    hits = []
    for d in reversed(_doubts(limit=500)):
        qq = d.get("question") or ""
        if hit(qq) or hit(d.get("answer") or ""):
            hits.append({"subject": d.get("subject"), "question": qq[:200],
                         "ts": d.get("ts")})
        if len(hits) >= limit:
            break
    if hits:
        out["groups"].append({"kind": "dudas", "items": hits})

    out["total"] = sum(len(g["items"]) for g in out["groups"])
    return out


async def study_search_handler(request):
    """GET ?q=&room= → lecciones, curso y dudas que contienen q (2+ letras; varias = todas)."""
    if not SEARCH_ENABLED:
        return web.json_response({"ok": False, "error": "búsqueda apagada (KRK9_SEARCH=0)"},
                                 status=404)
    q = request.query.get("q", "")
    room = request.query.get("room", "")
    res = _search(q, room)
    return web.json_response({"ok": True, **res})


# --- Recolecta tus datos: exportar el perfil ------------------------------------
# El perfil es del alumno: se lo lleva entero (JSON) o sus notas como tabla (CSV).
EXPORT_ENABLED = os.environ.get("KRK9_EXPORT", "1") != "0"


def _export_csv(prof: Dict[str, Any], what: str = "notes") -> str:
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf)
    if what == "doubts":
        w.writerow(["fecha", "materia", "ruta", "pregunta", "respuesta"])
        for d in _doubts(limit=100000):
            w.writerow([d.get("ts") or "", d.get("subject") or "", d.get("route") or "",
                        (d.get("question") or "").replace("\n", " ")[:500],
                        (d.get("answer") or "").replace("\n", " ")[:500]])
        return buf.getvalue()
    if what == "mistakes":
        w.writerow(["fecha", "sala", "pregunta", "nota", "veredicto", "salida"])
        for m in _mistakes(limit=100000):
            w.writerow([m.get("ts") or "", m.get("room") or "",
                        (m.get("question") or "").replace("\n", " ")[:300],
                        m.get("score"), m.get("verdict") or "",
                        (m.get("output") or "").replace("\n", " ")[:300]])
        return buf.getvalue()
    w.writerow(["fecha", "materia", "tema", "nota", "max", "nivel_antes", "nivel_despues", "movimiento"])
    for h in prof.get("history") or []:
        w.writerow([h.get("ts") or "", h.get("subject") or "", h.get("topic") or "",
                    h.get("score") or "", h.get("max") or "",
                    h.get("level_before") or "", h.get("level_after") or "", h.get("moved") or ""])
    return buf.getvalue()


async def study_export_handler(request):
    """GET ?format=json|csv&what=notes|doubts|mistakes → el perfil o tus cuadernos, como descarga."""
    if not EXPORT_ENABLED:
        return web.json_response({"ok": False, "error": "exportar apagado (KRK9_EXPORT=0)"},
                                 status=404)
    fmt = (request.query.get("format") or "json").lower()
    what = (request.query.get("what") or "notes").lower()
    prof = _profile()
    if fmt == "csv":
        name = {"doubts": "krk9-dudas.csv", "mistakes": "krk9-errores.csv"}.get(what, "krk9-notas.csv")
        return web.Response(text=_export_csv(prof, what), content_type="text/csv",
                            headers={"Content-Disposition": f'attachment; filename="{name}"'})
    if what == "doubts":
        payload: Any = _doubts(limit=100000)
        name = "krk9-dudas.json"
    elif what == "mistakes":
        payload, name = _mistakes(limit=100000), "krk9-errores.json"
    else:
        payload, name = prof, "krk9-perfil.json"
    return web.Response(text=json.dumps(payload, ensure_ascii=False, indent=1),
                        content_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})


# --- Marcapáginas: dónde te quedaste, por sala ----------------------------------
BOOKMARKS_ENABLED = os.environ.get("KRK9_BOOKMARKS", "1") != "0"
BOOKMARKS_STORE = pathlib.Path.home() / ".english-bot" / "study_bookmarks.json"


def _bookmarks(room: str = "") -> List[Dict[str, Any]]:
    try:
        data = json.loads(BOOKMARKS_STORE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    out: List[Dict[str, Any]] = []
    for rid, items in (data or {}).items():
        if room and rid != room:
            continue
        for it in items or []:
            out.append({**(it or {}), "room": rid})
    out.sort(key=lambda x: x.get("ts") or "", reverse=True)
    return out


def _bookmarks_write(data: Dict[str, Any]) -> None:
    BOOKMARKS_STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = BOOKMARKS_STORE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(BOOKMARKS_STORE)


def _bookmarks_raw() -> Dict[str, Any]:
    try:
        return json.loads(BOOKMARKS_STORE.read_text(encoding="utf-8")) or {}
    except (OSError, json.JSONDecodeError):
        return {}


async def study_bookmarks_handler(request):
    """GET ?room= → los marcapáginas de esa sala (o de todas)."""
    if not BOOKMARKS_ENABLED:
        return web.json_response({"ok": False, "error": "marcapáginas apagados (KRK9_BOOKMARKS=0)"},
                                 status=404)
    return web.json_response({"ok": True, "bookmarks": _bookmarks(request.query.get("room", ""))})


async def study_bookmark_add_handler(request):
    """POST {room, chapter, sec, label, note} → guarda dónde te quedaste."""
    if not BOOKMARKS_ENABLED:
        return web.json_response({"ok": False, "error": "marcapáginas apagados (KRK9_BOOKMARKS=0)"},
                                 status=404)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "cuerpo inválido"}, status=400)
    room = (body.get("room") or "").strip()
    label = (body.get("label") or body.get("sec") or "").strip()[:200]
    if not room or not label:
        return web.json_response({"ok": False, "error": "faltan room o label"}, status=400)
    from datetime import datetime
    now = datetime.now()
    it = {"id": now.strftime("%Y%m%d%H%M%S%f")[:20], "ts": now.isoformat(timespec="seconds"),
          "chapter": (body.get("chapter") or "").strip(), "sec": (body.get("sec") or "").strip(),
          "label": label, "note": (body.get("note") or "").strip()[:300]}
    data = _bookmarks_raw()
    data.setdefault(room, []).insert(0, it)
    _bookmarks_write(data)
    return web.json_response({"ok": True, "bookmark": {**it, "room": room}})


async def study_bookmark_delete_handler(request):
    """POST {room, id} → borra un marcapáginas."""
    if not BOOKMARKS_ENABLED:
        return web.json_response({"ok": False, "error": "marcapáginas apagados (KRK9_BOOKMARKS=0)"},
                                 status=404)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "cuerpo inválido"}, status=400)
    room, bid = (body.get("room") or "").strip(), (body.get("id") or "").strip()
    data = _bookmarks_raw()
    items = data.get(room) or []
    left = [x for x in items if x.get("id") != bid]
    if len(left) == len(items):
        return web.json_response({"ok": False, "error": "no existe ese marcapáginas"}, status=404)
    data[room] = left
    _bookmarks_write(data)
    return web.json_response({"ok": True, "deleted": bid})


# --- Continuar donde lo dejaste: la última sección leída, por sala --------------
POSITION_ENABLED = os.environ.get("KRK9_POSITION", "1") != "0"
POSITIONS_STORE = pathlib.Path.home() / ".english-bot" / "study_positions.json"


def _positions() -> Dict[str, Any]:
    try:
        return json.loads(POSITIONS_STORE.read_text(encoding="utf-8")) or {}
    except (OSError, json.JSONDecodeError):
        return {}


def _position(room: str) -> Dict[str, Any]:
    return (_positions().get(room) or {}) if room else {}


async def study_position_handler(request):
    """GET ?room= → la última sección leída en esa sala."""
    if not POSITION_ENABLED:
        return web.json_response({"ok": False, "error": "posición apagada (KRK9_POSITION=0)"},
                                 status=404)
    return web.json_response({"ok": True, "position": _position(request.query.get("room", ""))})


async def study_position_save_handler(request):
    """POST {room, chapter, sec, label} → apunta dónde estás leyendo (lo hace la página sola)."""
    if not POSITION_ENABLED:
        return web.json_response({"ok": False, "error": "posición apagada (KRK9_POSITION=0)"},
                                 status=404)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "cuerpo inválido"}, status=400)
    room = (body.get("room") or "").strip()
    chapter = (body.get("chapter") or "").strip()
    if not room or not chapter:
        return web.json_response({"ok": False, "error": "faltan room o chapter"}, status=400)
    from datetime import datetime
    data = _positions()
    data[room] = {"chapter": chapter, "sec": (body.get("sec") or "").strip(),
                  "label": (body.get("label") or "").strip()[:200],
                  "ts": datetime.now().isoformat(timespec="seconds")}
    POSITIONS_STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = POSITIONS_STORE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(POSITIONS_STORE)
    return web.json_response({"ok": True, "position": data[room]})


# --- Los interruptores a la vista -----------------------------------------------
# Cada pieza se puede apagar con su variable de entorno; aquí se ven todas de golpe.

def _flags() -> List[Dict[str, Any]]:
    pares = [
        ("KRK9_AULA", AULA_ENABLED, "el Aula de entrada"),
        ("KRK9_REPASO", REPASO_ENABLED, "lo que toca repasar"),
        ("KRK9_EXAMEN", EXAMS_ENABLED, "los exámenes"),
        ("KRK9_PRACTICA", PRACTICE_ENABLED, "la práctica oral"),
        ("KRK9_JUEGO", GAME_ENABLED, "el juego"),
        ("KRK9_ARQUITECTO", ARCHITECT_ENABLED, "el arquitecto"),
        ("KRK9_MESH", EXPERT_MESH_ENABLED, "la malla de expertas"),
        ("KRK9_APELACION", APPEAL_ENABLED, "apelar notas"),
        ("KRK9_REUNION", MEETING_ENABLED, "las reuniones"),
        ("KRK9_MENSAJES", MESSAGES_ENABLED, "los recados"),
        ("KRK9_DOCTOR", DOCTOR_ENABLED, "el diagnóstico"),
        ("KRK9_PRONOUNCE", PRONOUNCE_ENABLED, "la pronunciación"),
        ("KRK9_MISTAKES", MISTAKES_ENABLED, "el cuaderno de errores"),
        ("KRK9_HISTORY", HISTORY_ENABLED, "mi camino"),
        ("KRK9_SESSION", SESSION_ENABLED, "la sesión de hoy"),
        ("KRK9_SEARCH", SEARCH_ENABLED, "buscar en la sala"),
        ("KRK9_EXPORT", EXPORT_ENABLED, "exportar"),
        ("KRK9_BOOKMARKS", BOOKMARKS_ENABLED, "los marcapáginas"),
        ("KRK9_POSITION", POSITION_ENABLED, "continuar donde lo dejaste"),
        ("KRK9_TODAY", TODAY_ENABLED, "el acta del día"),
        ("KRK9_SETTINGS", SETTINGS_ENABLED, "los ajustes"),
        ("KRK9_IDIOMAS", UI_LANG_ENABLED, "la interfaz en 3 idiomas"),
        ("KRK9_STUDY_LESSONS", LESSONS_ENABLED, "las lecciones"),
        ("KRK9_STUDY_TASKS", TASKS_ENABLED, "las tareas del terminal"),
    ]
    return [{"env": env, "on": bool(on), "what": what} for env, on, what in pares]


async def study_flags_handler(request):
    """GET → todos los interruptores KRK9 con su estado (solo lectura)."""
    flags = _flags()
    return web.json_response({"ok": True, "flags": flags,
                              "off": [f["env"] for f in flags if not f["on"]]})


# --- El acta del día: qué pasó hoy en la sala ------------------------------------
# La sesión mira hacia delante; esto mira hacia atrás. Determinista, sin LLM.
TODAY_ENABLED = os.environ.get("KRK9_TODAY", "1") != "0"


def _today_digest() -> Dict[str, Any]:
    from datetime import date
    today = date.today().isoformat()
    prof = _profile()
    notes = [h for h in (prof.get("history") or []) if (h.get("ts") or "").startswith(today)]
    avg = round(sum(h.get("score") or 0 for h in notes) / len(notes), 1) if notes else None
    dudas = [d for d in _doubts(limit=500) if (d.get("ts") or "").startswith(today)]
    lessons = [m for m in (_read_lesson(p) for p in _lesson_files())
               if (m.get("created") or "").startswith(today)]
    tasks = [t for t in _tasks().values() if (t.get("ts") or "").startswith(today)]
    parts = []
    if notes:
        parts.append(f"{len(notes)} nota{'s' if len(notes) != 1 else ''}"
                     + (f" (media {avg})" if avg is not None else ""))
    if tasks:
        parts.append(f"{len(tasks)} tarea{'s' if len(tasks) != 1 else ''}")
    if dudas:
        parts.append(f"{len(dudas)} duda{'s' if len(dudas) != 1 else ''}")
    if lessons:
        parts.append(f"{len(lessons)} lección{'es' if len(lessons) != 1 else ''} nueva"
                     f"{'s' if len(lessons) != 1 else ''}")
    label = "📋 hoy: " + (" · ".join(parts) if parts else "nada todavía, estrena el día")
    return {"date": today, "notes": len(notes), "avg": avg, "tasks": len(tasks),
            "doubts": len(dudas), "lessons": len(lessons), "label": label}


async def _review_lesson(request, lesson: Dict[str, Any], body: Dict[str, Any]):
    """Consulta a la experta que toca y guarda su veredicto; revisada si aprueban todas."""
    subject = lesson.get("subject") or "general"
    needed = LESSON_REVIEWERS.get(subject, ["lila"])
    reviews = dict(lesson.get("reviews") or {})
    expert = (body.get("expert") or "").strip().lower()
    pending = [e for e in needed if not (reviews.get(e) or {}).get("ok")]
    if not pending:
        return web.json_response({"ok": True, "lesson": {"id": lesson["id"], "state": lesson.get("state")},
                                  "note": "ya está revisada"})
    if expert not in pending:
        expert = pending[0]
    room_id = body.get("room") or _setting("ar49_room", AR49_ROOM)
    prompt = (
        f"Eres {expert.capitalize()}, experta revisora de la Sala de estudio. Revisa esta lección de "
        f"repaso (materia {subject}) escrita por AR49 a partir de dudas reales del alumno.\n\n"
        "Responde EXACTAMENTE así: primera línea APROBADA o RECHAZADA (en mayúsculas) y después, "
        "en 2-4 líneas, las correcciones concretas (o por qué la apruebas). Sé breve.\n\n"
        f"--- LECCIÓN ---\n{lesson.get('body', '')[:8000]}\n--- FIN ---")
    from hermes_bridge import ask_hermes_session
    try:
        if expert == "lila":
            res = await asyncio.wait_for(
                asyncio.to_thread(ask_lila, prompt, f"lila1-{room_id}"), timeout=LILA_TIMEOUT)
        else:
            res = await asyncio.wait_for(
                asyncio.to_thread(ask_hermes_session, prompt, f"jenny-{room_id}"), timeout=JENNY_TIMEOUT)
    except asyncio.TimeoutError:
        return web.json_response({"ok": False, "error": f"{expert} no respondió a tiempo"}, status=504)
    except Exception as exc:  # noqa: BLE001
        return web.json_response({"ok": False, "error": f"{expert}: {exc}"}, status=500)
    reply = ((res.get("reply") or "") if res.get("ok") else "").strip()
    if not reply:
        return web.json_response({"ok": False, "error": res.get("error") or f"{expert} no respondió"},
                                 status=502)
    first = next((ln for ln in reply.splitlines() if ln.strip()), "")
    ok = first.strip().upper().startswith("APROBADA")
    reviews[expert] = {"ok": ok, "note": reply[:600], "ts": time.strftime("%Y-%m-%dT%H:%M:%S")}
    lesson["reviews"] = reviews
    lesson["state"] = "revisada" if all((reviews.get(e) or {}).get("ok") for e in needed) else "borrador"
    _write_lesson(lesson, lesson.pop("body"), pathlib.Path(lesson["path"]))
    return web.json_response({"ok": True, "expert": expert, "approved": ok,
                              "lesson": {"id": lesson["id"], "state": lesson["state"]},
                              "note": reply[:600]})


async def study_page_handler(request):
    if not STUDY_HTML.exists():
        return web.json_response({"error": "study_page.html not found"}, status=404)
    resp = web.FileResponse(str(STUDY_HTML))
    # El HTML nunca se sirve de caché sin revalidar: una copia vieja deja la
    # página en estados raros (p. ej. bucle de recarga tras mover una sala).
    # no-store impide además el bfcache: al volver a la página se recarga de
    # verdad en vez de restaurarse una copia anterior.
    resp.headers["Cache-Control"] = "no-store"
    return resp


async def chapter_file_handler(request):
    """Sirve cualquier archivo de ~/dossiers/<cap>/ (estudio.html, extractos, diagrama…)."""
    chapter = request.match_info["chapter"]
    rel = request.match_info.get("file") or "estudio.html"
    if not _CHAPTER.match(chapter):
        raise web.HTTPNotFound()
    base = (DOSSIERS / chapter).resolve()
    target = (base / rel).resolve()
    if not str(target).startswith(str(base) + "/") or not target.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(str(target))


async def study_data_handler(request):
    """Inicio de la Sala de estudio: la lista de salas (ligera) y el registro de conceptos.

    El material y los pasos de una sala se piden al abrirla (?room=id) para que el
    inicio cargue rápido.
    """
    rooms = []
    for r in _all_rooms():
        kinds = [b.get("kind", "cg") for b in r["branches"]]
        rooms.append({"id": r["id"], "name": r["name"], "specialty": r["specialty"],
                      "subtitle": r.get("subtitle", ""), "icon": r.get("icon", ""),
                      "num": r.get("num"), "parent": r.get("parent"),
                      "kinds": kinds, "builtin": bool(r.get("builtin")),
                      "steps": len(r.get("steps") or []), "done": len(r.get("done") or []),
                      "chats": len(r.get("chats") or []),
                      "href": f"/studying-room?room={r['id']}"})
    return web.json_response({
        "ok": True,
        "rooms": rooms,
        "chapters": _chapters(),
        "concepts": [{"title": c["title"], "anchor": c["anchor"], "section": c["section"]}
                     for c in _parse_conceptos()],
    })


async def study_room_handler(request):
    """Una sala concreta, con sus ramas completas (material incluido)."""
    room = next((r for r in _all_rooms() if r["id"] == request.match_info["room_id"]), None)
    if room is None:
        return web.json_response({"ok": False, "error": "Sala no encontrada"}, status=404)
    room = _normalize_room(_session_room(room))   # las fijas, con lo guardado (charlas, prompt…)
    return web.json_response({"ok": True, "room": room})


async def study_rooms_get_handler(request):
    return web.json_response({"ok": True, "rooms": _all_rooms()})


async def study_rooms_create_handler(request):
    """POST {name, chapter?, section?, material?} → crea una sala de estudio.

    section 'custom' = sección propia: el material libre (material) es su contenido.
    """
    import uuid

    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    name = (body.get("name") or "").strip()
    chapter = (body.get("chapter") or "").strip()
    material = (body.get("material") or "").strip()
    section = body.get("section") if body.get("section") in BRANCH_KINDS else "cg"
    if not name:
        return web.json_response({"ok": False, "error": "El nombre es obligatorio"}, status=400)
    if len(name) > 60:
        return web.json_response({"ok": False, "error": "Nombre demasiado largo (máx. 60)"}, status=400)
    if chapter and not _CHAPTER.match(chapter):
        return web.json_response({"ok": False, "error": "Capítulo inválido (formato NN.N)"}, status=400)
    if chapter and not (DOSSIERS / chapter).is_dir():
        return web.json_response({"ok": False, "error": f"No existe el capítulo {chapter}"}, status=400)
    if section == "custom":
        if not material:
            return web.json_response({"ok": False, "error": "Una sección propia necesita material"}, status=400)
        if len(material) > 60000:
            return web.json_response({"ok": False, "error": "Material demasiado largo (máx. 60 000)"}, status=400)
    # cage compartida (mixed-cage): una lección que salta de jaula en jaula
    tipo = (body.get("type") or "").strip()
    cages = [c for c in (body.get("cages") or ["lara", "alice", "jessy"]) if isinstance(c, str)]
    levels = body.get("levels") if isinstance(body.get("levels"), list) else None
    # ramas: la principal es section/chapter/material; body.branches añade o cambia ramas
    branches = [_branch(section, "", chapter, material)]
    for b in body.get("branches") or []:
        if isinstance(b, dict):
            extra = _branch(b.get("kind", "cg"), b.get("name", ""), b.get("chapter", ""), b.get("material", ""))
            if extra["kind"] not in [x["kind"] for x in branches]:
                branches.append(extra)
    data = _load_rooms()
    room = {"id": "sr-" + uuid.uuid4().hex[:8], "name": name, "branches": branches,
            "specialty": _specialty(branches)}
    if tipo == "mixed-cage":
        todas = _all_rooms()
        room.update({
            "type": "mixed-cage",
            # La Shared cage (🐦) se distingue de las jaulas individuales (🎓).
            "specialty": "lección compartida",
            "icon": "🐦",
            "subtitle": " · ".join(cages),
            "cages": [{"name": c, "room": _cage_room_id(c, todas)} for c in cages],
        })
        # El curso de la sala lo crea su arquitecto cuando se lo piden
        # (POST /api/study/rooms/{id}/lesson); la sala nace sin curso.
        if levels or body.get("lesson_title"):
            room["lesson"] = mixed_cage.new_lesson(
                body.get("lesson_title") or "Shared cage · curso",
                levels or mixed_cage.LECCION_032)
    data["rooms"].append(room)
    _save_rooms(data)
    return web.json_response({"ok": True, "room": _normalize_room(room)}, status=201)


async def study_room_branch_handler(request):
    """POST {kind, chapter?, material?} → añade (o actualiza) una rama de la sala."""
    room_id = request.match_info["room_id"]
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    room = next((r for r in _all_rooms() if r["id"] == room_id), None)
    if room is None:
        return web.json_response({"ok": False, "error": "Sala no encontrada"}, status=404)
    room = _session_room(room)
    kind = body.get("kind") if body.get("kind") in BRANCH_KINDS else "cg"
    chapter = (body.get("chapter") or "").strip()
    material = (body.get("material") or "").strip()
    if chapter and not _CHAPTER.match(chapter):
        return web.json_response({"ok": False, "error": "Capítulo inválido (formato NN.N)"}, status=400)
    if chapter and not (DOSSIERS / chapter).is_dir():
        return web.json_response({"ok": False, "error": f"No existe el capítulo {chapter}"}, status=400)
    if kind == "custom" and not material:
        return web.json_response({"ok": False, "error": "Una sección propia necesita material"}, status=400)
    branches = room.setdefault("branches", [])
    same = next((b for b in branches if b.get("kind") == kind), None)
    new = _branch(kind, "", chapter, material)
    if same is not None:
        same.update({k: v for k, v in new.items() if v})
    else:
        branches.append(new)
    room["specialty"] = _specialty(branches)
    _save_room(room)
    return web.json_response({"ok": True, "room": _normalize_room(room)})


async def study_rooms_delete_handler(request):
    room_id = request.match_info["room_id"]
    data = _load_rooms()
    before = len(data["rooms"])
    data["rooms"] = [r for r in data["rooms"] if r["id"] != room_id]
    if len(data["rooms"]) == before:
        return web.json_response({"ok": False, "error": "Sala no encontrada (las fijas no se borran)"}, status=404)
    _save_rooms(data)
    return web.json_response({"ok": True})


async def study_design_handler(request):
    """Chat que diseña una sala: el LLM propone la ficha y la valida el servidor.

    Corre en su propia sesión de Hermes (una por sala y rama:
    `estudiar-<sala>-<rama>-arquitect`, creada si no existe) para que el
    arquitecto no comparta contexto con el asistente de la sala. Sin toolsets de
    terminal o de ficheros: solo propone. Su documento fundacional (CONSTITUCION.md)
    viaja en cada mensaje, así que la orientación no depende de la memoria de la sesión.
    """
    from hermes_bridge import ask_hermes_session

    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    message = (body.get("message") or "").strip()
    history = body.get("history") or []
    draft = body.get("draft") or {}
    room_id = (body.get("room") or "").strip()
    if not message:
        return web.json_response({"ok": False, "error": "message requerido"}, status=400)

    room = next((r for r in _all_rooms() if r["id"] == room_id), None) if room_id else None
    if room:
        room = _session_room(room)
    branch_i = body.get("branch")
    branch_i = branch_i if isinstance(branch_i, int) and 0 <= branch_i < len((room or {}).get("branches") or []) else 0
    # el arquitecto puede ser el de la sala o el GLOBAL (ámbito del ecosistema entero):
    # cada ámbito guarda su conversación aparte
    global_arch = (body.get("scope") or "").strip().lower() == "global"
    arch_room = "global" if global_arch else room_id
    arch_branch = 0 if global_arch else branch_i
    # la conversación vive en el servidor: si la pestaña no manda historial, se usa el guardado
    history = history or _arch_history(arch_room, arch_branch)
    constitution = _constitution(room, branch_i) if room and not global_arch else ""
    session_name = "arquitecto-global" if global_arch else _arch_session_name(room, branch_i)

    caps = ", ".join(sorted({c["id"] for c in _chapters()})) or "ninguno"
    system = (
        "Diseñas salas de estudio de KRK-9 (una app web personal). Una sala tiene: name "
        "(corto, máx. 60), section, chapter y goal (para qué la quiere el usuario, 1 frase).\n"
        "section puede ser:\n"
        "- 'cg': estudiar un capítulo del libro cgAlpha.\n"
        "- 'py': estudiar los conceptos de Python ya registrados.\n"
        "- 'custom': una sección NUEVA, con su propio material libre (material: el texto "
        "que el usuario quiera estudiar, p. ej. una lista de vocabulario, apuntes, frases). "
        "Es para temas que no son cgAlpha ni Python (idiomas, vocabulario, cualquier tema). "
        "En 'custom' el campo material es obligatorio y chapter debe ir vacío.\n"
        "- 'mixed-cage': Shared cage (🐦): una lección compartida entre las jaulas "
        "(lara, alice, jessy), cada nivel con su tarea y su comprobación. No lleva "
        "chapter ni material: el curso lo crea el arquitecto de la sala con "
        "POST /api/study/rooms/{id}/lesson {title, levels} cuando el alumno se lo pide.\n"
        f"Capítulos disponibles: {caps}.\n"
        "Reglas: no inventes capítulos; no inventes el material (solo lo que el usuario "
        "dé o pegue). Si falta un dato clave, pregunta UNA sola cosa en vez de adivinar.\n"
        "Responde SIEMPRE en este formato exacto:\n"
        "TEXTO: <tu respuesta breve, en el idioma del usuario>\n"
        "SALA: <JSON de una línea con las claves name, section, chapter, goal, material>\n"
        "Emite el JSON con lo que ya sepas aunque falte algo (p. ej. section 'custom' sin "
        "material): la app mostrará qué falta. Usa SALA: null solo si no sabes nada aún.\n"
        "Borrador actual (puede venir vacío): " + json.dumps(draft, ensure_ascii=False)
        + "\n\nLos asistentes del chat de una sala (debes entenderlos: el prompt de la sala"
        " gobierna al primero):\n"
        "- El asistente de la jaula (Alice, Jessy o Lara): responde con el prompt de la sala y el"
        " contexto que la app le inyecta (pasos del curso, guías de todos los capítulos, python.md"
        " del capítulo abierto, código y salida del terminal, material de la rama propia,"
        " historial). No tiene tools: no ejecuta ni lee ficheros.\n"
        "- Los expertos (Lila, Jenny, AR49) no hablan con el usuario: los consulta su asistente"
        " (Alice→Lila, Jessy→Jenny, Lara→AR49). La consulta es el mecanismo COMPARTIDO entre"
        " jaulas: _consult_expert() reformula la duda, la pasa al experto y el asistente"
        " simplifica su respuesta. El chat muestra las capas plegadas (pregunta → respuesta"
        " profesional → simplificación) desde el campo «consulta» que pinta _consultaBox()."
        " Si propones un cambio ahí, afecta a TODAS las jaulas: dilo y mantén el contrato"
        " {expert, question, answer, sources|lessons}.\n"
        "- La terminal de la sala EJECUTA Python de verdad (exec aislado; no es un PTY: sin shell,"
        " sin señales). Si el asistente cierra con ```tarea {\"question\",\"code\"}```, el código se"
        " escribe en la entrada del terminal SIN ejecutarse y su salida real se guarda con la tarea"
        " en ~/.english-bot/study_tasks.jsonl; /api/study/tasks/reveal la explica anclada a esa"
        " salida. KRK9_STUDY_TASKS=0 lo apaga. Si propones pasar a un PTY real (xterm.js + pty),"
        " es un cambio grande de frontend y backend: dilo.\n"
        "- Las lecciones de repaso (tercera sala) viven en ~/.english-bot/study_lessons (datos de"
        " la app, NUNCA en el repo del libro): AR49 las escribe desde el diario de dudas y el"
        " perfil; las expertas por materia (LESSON_REVIEWERS) las revisan con veredicto"
        " APROBADA/RECHAZADA y estado borrador→revisada→leida. Regenerar crea versión nueva y"
        " respalda la anterior (.bak). KRK9_STUDY_LESSONS=0 las apaga.\n"
        "- El Aula del dashboard (/api/study/aula y la sección «🎓 Aula» de entry_page.html)"
        " resume las tres jaulas: niveles, últimas dudas, lecciones pendientes, tareas y notas."
        " Resume y enlaza, NO duplica las jaulas. KRK9_AULA=0 la apaga.\n"
        "- Repaso espaciado: una lección marcada leída se reprograma a 1/3/7/21 días"
        " (KRK9_REPASO_DIAS); una rechazada vuelve a 1. GET /api/study/repaso y el Aula muestran"
        " lo vencido. KRK9_REPASO=0 lo apaga.\n"
        "- Modo examen: el asistente formula preguntas (bloque ```examen {subject,topic,questions}```)"
        " desde las dudas y lecciones (no resueltas primero); se guardan en ~/.english-bot/study_exams.jsonl"
        " y la ```evalua``` final lo cierra con su nota. Si el asistente no emite el bloque, la barra del"
        " examen deja registrar la nota (POST /api/study/exams/{id}/close) y el perfil se mueve igual."
        " Las dudas NO resueltas también se guardan en el diario."
        " KRK9_EXAMEN=0 lo apaga; KRK9_EXAM_QUESTIONS ajusta el número de preguntas.\n"
        "- Práctica oral multiidioma: el idioma viaja en el mensaje (practice: en|de…) y manda en la"
        " conversación, en el dictado (STT ?lang=) y en la lectura (TTS lang, voces en PRACTICE_VOICES)."
        " Al cerrar, el asistente puntúa con ```evalua``` (subject ingles/aleman); si no lo emite,"
        " la nota se registra con POST /api/study/practice/score. KRK9_PRACTICA=0 la apaga.\n"
        "- Interfaz multilingüe (ES · EN · DE): los textos de la interfaz (no el contenido) viven en"
        " ui_strings.json y los sirve /api/study/ui; se eligen con el selector de la cabecera y lo"
        " que falte cae al español. KRK9_IDIOMAS=0 la deja en español.\n"
        "- Malla de expertos: AR49 puede consultar a Lila o a Jenny (```consulta {\"experto\",\"pregunta\"}```,"
        " máx. 2); el servidor se la pasa al colega, la anota en el diario y AR49 integra la respuesta"
        " en una segunda vuelta. Sin recursión. KRK9_MESH=0 lo apaga.\n"
        "- Apelación: el alumno puede rebatir el nivel/nota de una materia con su prueba (botón ⚖ en su perfil);"
        " la experta de la materia revisa perfil, historial y apelación, y decide con evidencia"
        " (```apelacion {\"aceptada\", \"nivel\"?, \"motivo\"}```); si acepta con nivel, el perfil lo registra"
        " en el historial. KRK9_APELACION=0 lo apaga.\n"
        "- Reunión semanal: la agenda del Aula (📋) se genera de lo real (dudas sin resolver, repaso vencido,"
        " materias frágiles, lecciones pendientes) y se cierra con notas, que quedan en"
        " ~/.english-bot/study_meetings.jsonl. KRK9_REUNION=0 la apaga.\n"
        "- Arquitecto global: el panel del arquitecto tiene dos ámbitos (botón 🌐): el de la sala\n"
        " (su prompt, ramas, diseño y documento fundacional) y el GLOBAL, que posee las funciones\n"
        " compartidas entre jaulas y guarda su conversación aparte (global:0). Propone, no reescribe\n"
        " los prompts de las salas, y el Operador aplica.\n"
        "- Buzón de mensajes (📬 en el Aula): avisos cortos de agentes y sistema al Operador\n"
        " (consulta sin resolver, apelación decidida, reunión cerrada) con leído/no leído; se\n"
        " guarda en ~/.english-bot/study_messages.jsonl. KRK9_MENSAJES=0 lo apaga.\n"
        "- Progreso/gamificación (🏅 en el Aula): puntos, rachas, insignias y metas calculados de\n"
        " lo real (perfil, historial, dudas, lecciones, reuniones), nada se guarda aparte.\n"
        " GET /api/study/game. KRK9_JUEGO=0 lo apaga.\n"
        "- Shared cage (🐦, sala type 'mixed-cage'): una lección compartida entre las jaulas\n"
        " (cages) con niveles que se desbloquean de uno en uno, como un videojuego;\n"
        " cada nivel es de una jaula y lleva tarea, pista, revela y comprueba (patrón determinista:\n"
        " sin él no hay avance, ningún LLM lo salta). El arquitecto de esa sala fija el guion con\n"
        " POST /api/study/rooms/{id}/lesson {title, levels}; GET .../lesson da el mapa y el nivel\n"
        " abierto; POST .../lesson/attempt {output} es un intento; el terminal de la sala también\n"
        " cuenta como intento. Solo el nivel abierto entra en el contexto del asistente.\n"
        "- Vídeos de una lección (metodología obligatoria al crear un curso): cada nivel puede"
        " llevar vídeos (titulo, url). 1) Todo vídeo se archiva en pcB (pc2,"
        " ~/.english-bot/study_videos) ANTES de dar la lección por buena: la app lo hace con"
        " POST .../lesson/videos {nivel, yid, accion: 'bajar-a-pcb'} y el estado pasa de"
        " 'bajando' a vacío; no cierres un nivel con vídeos 'solo en YouTube'. 2) En la app los"
        " enlaces NO apuntan directamente a YouTube: abren el fichero de pcB"
        " (/api/study/video/<fichero>.mp4); el ÚNICO enlace a YouTube es el botón YT del menú"
        " del vídeo. 3) Si diseñas un nivel con vídeos nuevos, dilo en el guion y deja la"
        " descarga a pcB pedida. 4) Cada vídeo lleva su título registrado (el panel enseña el"
        " título, nunca el id del fichero tipo f9zwg9…) y sus subtítulos .vtt junto al vídeo"
        " con el mismo nombre base (<id>.<lang>.vtt); sin subtítulos el botón CC no funciona.\n"
        "- Nota ligera por tarea: al registrar la salida real de una tarea del terminal se le pone\n"
        " una nota corta (5 corrió limpio y sin TODO, 4 corrió con TODO pendientes, 2 falló) en\n"
        " su evento 'run' (light: {score, verdict}); la tarjeta completa es la ```evalua``` de la\n"
        " lección cerrada. Las de 4+ suman al marcador y dan la insignia «tarea hecha».\n"
        "- Practicar una lección: su vista lista los bloques de código (GET .../lessons/{id} → blocks)\n"
        " y POST .../lessons/{id}/practice {index} escribe ese bloque en el terminal del alumno como\n"
        " una tarea más (se escribe, no se ejecuta; luego vale la nota ligera).\n"
        "- Diagnóstico (🩺 en el Aula): GET /api/study/doctor revisa de solo lectura los datos\n"
        " (perfil y sus reglas, constituciones al día, dudas, lecciones, almacenes JSONL) y\n"
        " devuelve ok/warn/error por pieza. KRK9_DOCTOR=0 lo apaga.\n"
        "- Versiones de una lección: GET .../lessons/{id}/versions lista la actual y las\n"
        " respaldadas (.bak-*), y POST .../lessons/{id}/diff {a, b} devuelve el diff unificado\n"
        " (para revisar qué cambió la regeneración antes de aprobarla).\n"
        "- Pronunciación: POST /api/study/pronounce {target, said} compara palabra a palabra\n"
        " lo que dijo el alumno con la frase (sin LLM) y devuelve score 0-100, veredicto y las\n"
        " palabras que faltan; el botón 🔁 Repetir lo usa con la última frase tuya. KRK9_PRONOUNCE=0 lo apaga.\n"
        "- Cuaderno de errores: GET /api/study/mistakes devuelve las tareas del terminal cuya\n"
        " última ejecución no salió bien (nota 4 o 2), con su código y salida; desde el perfil de\n"
        " la sala se pueden volver a practicar. KRK9_MISTAKES=0 lo apaga.\n"
        "- Mi camino: GET /api/study/history[?limit=] devuelve las notas del perfil (de la más\n"
        " reciente a la más antigua) con el nivel de antes y de después, más subidas, bajadas\n"
        " y una media por materia. KRK9_HISTORY=0 lo apaga.\n"
        "El arquitecto (tú) es una sesión aparte: no compartes contexto con ellos.\n"
        "Recuerdas los últimos mensajes de esta sala y rama (la conversación se guarda): si el"
        " Operador dice «lo de antes», se refiere a ellos; la conversación se reinicia desde el panel."
        f"\n\nPerfil del alumno (materias y temas, escala A1–C2): {_profile_summary()}\n"
        f"Ajustes vivos del ecosistema: {_settings_summary()}\n"
        "Puedes PROPONER cambios de esos ajustes (o de las piezas compartidas): los aplica el Operador en el panel."
        "Si al diseñar ves que falta una materia o un tema (p. ej. para cgalpha, un módulo del "
        "bus), propónlo añadiendo a la ficha la clave subjects: una lista de "
        "[{\"subject\": \"...\", \"topic\": \"...\"}] (topic puede ir vacío). El servidor crea "
        "en el perfil lo que no exista, con nivel A1; no repitas lo que ya está."
    )
    if global_arch:
        system = ("Eres el ARQUITECTO GLOBAL de KRK-9: diseñas el ecosistema entero, no una sala, "
                  "y posees sus funciones compartidas. Las salas tienen su propio arquitecto: "
                  "propón, no reescribas sus prompts por tu cuenta.\n\n"
                  + _ecosystem_map() + "\n\n" + system)
    if constitution:
        system += "\n\n--- Documento fundacional de esta sala (CONSTITUCION.md) ---\n" + constitution
    if room and not global_arch:
        # la lección que ya existe viaja con el prompt: al diseñar la siguiente, el
        # arquitecto la tiene a mano (continuidad, no repetición)
        leccion = room.get("lesson") or {}
        niveles = leccion.get("levels") or []
        if niveles:
            mapa = "\n".join(
                f"- nivel {x.get('n')}: {x.get('titulo') or ''} · {str(x.get('tarea') or '')[:100]}"
                for x in niveles)
            system += ("\n\n--- Lección actual de esta sala (la tienes a mano) ---\n"
                       f"{leccion.get('title') or ''}\n{mapa}\n"
                       "Al diseñar la lección SIGUIENTE continúa este hilo: no repitas lo ya "
                       "resuelto, enlaza con lo aprendido y di en qué cambia.")
    turns = [{"role": "system", "content": system}]
    for h in history[-8:]:
        role = "assistant" if h.get("role") == "assistant" else "user"
        turns.append({"role": role, "content": str(h.get("content") or "")[:3000]})
    turns.append({"role": "user", "content": message})
    # el puente manda el texto con --query-file: se pasa la conversación entera en texto
    convo = "\n\n".join(f"[{t['role']}]\n{t['content']}" for t in turns[1:])
    res = await asyncio.to_thread(ask_hermes_session, system + "\n\n--- conversación ---\n\n" + convo,
                                 session_name)
    if not res.get("ok"):
        return web.json_response({"ok": False, "error": res.get("error") or "sin respuesta"}, status=502)

    text = res.get("reply") or ""
    say_m = re.search(r"TEXTO:\s*(.*?)(?:\n\s*SALA:|$)", text, re.S)
    room_m = re.search(r"SALA:\s*(.*)", text, re.S)
    say = (say_m.group(1) if say_m else text).strip()
    room, problem = None, None
    subjects_added: List[Dict[str, str]] = []
    if room_m:
        raw = room_m.group(1).strip().strip("`")
        if raw.lower().startswith("null") or not raw:
            problem = "faltan datos"
        else:
            try:
                prop = json.loads(raw)
            except json.JSONDecodeError:
                prop, problem = None, "la ficha no era JSON válido"
            if prop is not None:
                room, problem = _validate_draft(prop)
                # materias o temas que propone el arquitecto: se validan aquí, no él
                subjects_added = _apply_subjects(prop.get("subjects"))
    _arch_append(arch_room, arch_branch, "user", message)
    _arch_append(arch_room, arch_branch, "assistant", say)
    return web.json_response({"ok": True, "say": say, "room": room, "problem": problem,
                              "subjects": subjects_added,
                              "provider": res.get("engine"), "model": res.get("session_name"),
                              "constitution": constitution,
                              "latency_ms": res.get("latency_ms")})


def _validate_draft(prop: Dict[str, Any]):
    """Normaliza y valida la ficha propuesta por el LLM. Devuelve (ficha, problema)."""
    if not isinstance(prop, dict):
        return None, "la ficha no era un objeto"
    name = str(prop.get("name") or "").strip()[:60]
    if not name:
        return None, "falta el nombre"
    section = prop.get("section") if prop.get("section") in ("cg", "py", "custom", "mixed-cage") else "cg"
    chapter = str(prop.get("chapter") or "").strip()
    material = str(prop.get("material") or "").strip()
    if section == "mixed-cage":   # cage compartida (Shared cage): sin capítulo ni material
        chapter, material = "", ""
    if section == "custom":
        chapter = ""
        if len(material) > 60000:
            return None, "el material es demasiado largo (máx. 60 000)"
        goal = str(prop.get("goal") or "").strip()[:300]
        if not material:
            # se propone la sección propia igual, para que el usuario pegue el material
            return ({"name": name, "chapter": "", "section": "custom", "goal": goal, "material": ""},
                    "el material de la sección propia")
    if chapter and not (_CHAPTER.match(chapter) and chapter in {c["id"] for c in _chapters()}):
        return None, f"el capítulo {chapter} no existe"
    goal = str(prop.get("goal") or "").strip()[:300]
    return {"name": name, "chapter": chapter, "section": section, "goal": goal,
            "material": material if section == "custom" else ""}, None


async def study_room_progress_handler(request):
    """POST /api/study/rooms/{room_id}/progress {step, done, steps?} → guarda el avance.

    - {step, done} marca un paso (y se apunta en wiki-llm al completarlo).
    - {steps: [...], title?} fija el curso entero de la sala (lo usa el arquitecto
      cuando diseña el curso de una sala fija).
    """
    from library_store import create_item

    room_id = request.match_info["room_id"]
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    if isinstance(body.get("steps"), list):
        room = next((r for r in _all_rooms() if r["id"] == room_id), None)
        if room is None:
            return web.json_response({"ok": False, "error": "Sala no encontrada"}, status=404)
        room = _session_room(room)
        steps = [str(s).strip()[:300] for s in body["steps"] if str(s).strip()][:40]
        room["steps"] = steps
        room["done"] = [s for s in room.get("done") or [] if s in steps]
        if body.get("title"):
            room["course_title"] = str(body["title"])[:120]
        _save_room(room)
        return web.json_response({"ok": True, "room": room})
    step = (body.get("step") or "").strip()
    done = bool(body.get("done"))
    if not step:
        return web.json_response({"ok": False, "error": "step requerido"}, status=400)
    data = _load_rooms()
    room = next((r for r in data["rooms"] if r["id"] == room_id), None)
    if room is None:
        # Sala fija: su avance vive en la misma memoria/disco que sus chats.
        base = next((r for r in _all_rooms() if r["id"] == room_id), None)
        if base is None or not base.get("builtin"):
            return web.json_response({"ok": False, "error": "Sala no encontrada"}, status=404)
        room = _session_room(base)
        steps = room.setdefault("steps", [])
        if step not in steps:
            steps.append(step)
        done_steps = room.setdefault("done", [])
        if done and step not in done_steps:
            done_steps.append(step)
        if not done and step in done_steps:
            done_steps.remove(step)
        import datetime as _dt
        room["updated"] = _dt.datetime.now().isoformat(timespec="seconds")
        _save_room(room)
        return web.json_response({"ok": True, "room": room, "library_item": ""})
    steps = room.setdefault("steps", [])
    if step not in steps:
        steps.append(step)
    done_steps = room.setdefault("done", [])
    if done and step not in done_steps:
        done_steps.append(step)
    if not done and step in done_steps:
        done_steps.remove(step)
    room["updated"] = __import__("datetime").datetime.now().isoformat(timespec="seconds")
    _save_rooms(data)

    item_id = ""
    if done:
        text = (f"# Avance: {room['name']}\n\n"
                f"- Paso completado: **{step}**\n"
                f"- Fecha: {room['updated']}\n"
                f"- Sala: {room['name']} ({room_id})\n\n"
                f"## Pasos completados\n" + "\n".join(f"- [x] {s}" for s in steps) + "\n")
        item = create_item(
            title=f"Curso: {room['name']} · {step}"[:120], field="documentos", kind="nota",
            description=f"Avance del curso personal «{room['name']}» (sala {room_id})",
            tags=["curso", "estudio", "avance"], origin="krk9-study",
            files=[{"name": "avance.md", "data": text.encode("utf-8"), "mime": "text/markdown"}],
            links=[{"kind": "room", "id": room_id, "name": room["name"]}],
        )
        item_id = item.get("id", "")
        room.setdefault("library_items", []).append(item_id)
        _save_rooms(data)
    return web.json_response({"ok": True, "room": room, "library_item": item_id})


# ── vídeos de la lección: catálogo en pcB (pc2) y traída a esta máquina ──────
PCB_SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "vaclav@192.168.0.164"]
PCB_YTDLP = "~/.local/bin/yt-dlp"
_VIDEO_BG: Dict[str, str] = {}  # yid → «bajando» / «ok» / «error: …»


def _video_yid(url: str) -> str:
    from urllib.parse import parse_qs, urlparse
    return (parse_qs(urlparse(url or "").query).get("v") or [""])[0]


def _pcb_video_names() -> List[str]:
    """Nombres de los mp4 del curso en pcB (una sola conexión ssh)."""
    try:
        res = subprocess.run([*PCB_SSH, "ls ~/.english-bot/study_videos/*.mp4 2>/dev/null"],
                             capture_output=True, text=True, timeout=25)
        return [pathlib.Path(p).name for p in res.stdout.split()]
    except (OSError, subprocess.SubprocessError):
        return []


def _video_file_for(names, yid: str):
    """El fichero de un vídeo por su id: prefiere <id>.mp4 y descarta fragmentos (.f399)."""
    if not yid:
        return None
    cands = [n for n in names if yid in n]
    if not cands:
        return None
    exact = next((n for n in cands if re.fullmatch(re.escape(yid) + r"\.[A-Za-z0-9]+", n)), None)
    return exact or next((n for n in cands if ".f" not in n), cands[0])


def _remember_video_titles(pairs) -> None:
    """Apunta el título de YouTube de cada fichero (si falta): el panel nunca debe
    enseñar el id del vídeo (f9zwg9…) como nombre."""
    try:
        titles = json.loads(VIDEO_TITLES.read_text())
    except (OSError, json.JSONDecodeError):
        titles = {}
    changed = False
    for name, titulo in pairs:
        if name and titulo and name not in titles:
            titles[name] = titulo
            changed = True
    if changed:
        try:
            VIDEO_TITLES.parent.mkdir(parents=True, exist_ok=True)
            VIDEO_TITLES.write_text(json.dumps(titles, ensure_ascii=False, indent=1, sort_keys=True))
        except OSError:
            pass


def _pcb_download(yid: str) -> None:
    """Baja un vídeo de YouTube a pcB (hilo aparte: puede tardar minutos)."""
    _VIDEO_BG[yid] = "bajando"
    url = "https://www.youtube.com/watch?v=" + yid
    cmd = (f'{PCB_YTDLP} --no-warnings -f "bv*+ba/b" --merge-output-format mp4 --remux-video mp4 '
           f'-o "$HOME/.english-bot/study_videos/%(id)s.%(ext)s" {url}')
    try:
        res = subprocess.run([*PCB_SSH, cmd], capture_output=True, text=True, timeout=1800)
        if res.returncode == 0:
            _VIDEO_BG[yid] = "ok"
        else:
            cola = ((res.stderr or "") + (res.stdout or "")).strip().splitlines()
            _VIDEO_BG[yid] = "error: " + (cola[-1][:160] if cola else "yt-dlp falló")
    except (OSError, subprocess.SubprocessError) as exc:
        _VIDEO_BG[yid] = "error: %s" % exc


def _lesson_room(room):
    """La sala que lleva la lección: la propia o, en una jaula suelta, la compartida que la agrupa."""
    if (room.get("lesson") or {}).get("levels"):
        return room
    for r in _all_rooms():
        if any((c or {}).get("room") == room.get("id") for c in (r.get("cages") or [])):
            if (r.get("lesson") or {}).get("levels"):
                return r
    return room


async def study_lesson_videos_handler(request):
    """GET /api/study/rooms/{room_id}/lesson/videos?nivel=N → vídeos de la tarea y dónde están."""
    room = next((r for r in _all_rooms() if r["id"] == request.match_info["room_id"]), None)
    if room is None:
        return web.json_response({"ok": False, "error": "Sala no encontrada"}, status=404)
    # en una jaula suelta (alice, jessy, lara) la lección vive en la jaula compartida que las agrupa
    lesson_room = _lesson_room(room)
    nivel = request.query.get("nivel") or "1"
    niveles = [x.get("n") for x in (lesson_room.get("lesson") or {}).get("levels") or [] if x.get("n") is not None]
    lv = next((x for x in (lesson_room.get("lesson") or {}).get("levels") or [] if str(x.get("n")) == str(nivel)), None)
    nombres_pcb = await asyncio.get_running_loop().run_in_executor(None, _pcb_video_names)
    locales = [f.name for f in VIDEOS_DIR.glob("*.mp4")] if VIDEOS_DIR.exists() else []
    out = []
    for v in (lv or {}).get("videos") or []:
        yid = _video_yid(v.get("url"))
        out.append({"titulo": v.get("titulo") or v.get("url"), "url": v.get("url"), "yid": yid,
                    "local": _video_file_for(locales, yid),
                    "pcb": _video_file_for(nombres_pcb, yid),
                    "estado": _VIDEO_BG.get(yid, "")})
    # el título queda apuntado: el panel enseña el nombre del vídeo, no su id
    _remember_video_titles([(v.get("local") or v.get("pcb"), v.get("titulo")) for v in out])
    return web.json_response({"ok": True, "nivel": nivel, "levels": niveles,
                              "de": lesson_room["id"], "videos": out})


async def study_lesson_videos_action_handler(request):
    """POST {nivel, yid, accion: bajar-a-pcb|traer} → archiva el vídeo en pcB o lo trae aquí."""
    room = next((r for r in _all_rooms() if r["id"] == request.match_info["room_id"]), None)
    if room is None:
        return web.json_response({"ok": False, "error": "Sala no encontrada"}, status=404)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    yid = str(body.get("yid") or "")
    accion = str(body.get("accion") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", yid):
        return web.json_response({"ok": False, "error": "yid inválido"}, status=400)
    loop = asyncio.get_running_loop()
    nombres = await loop.run_in_executor(None, _pcb_video_names)
    en_pcb = _video_file_for(nombres, yid)
    if accion == "bajar-a-pcb":
        if en_pcb:
            return web.json_response({"ok": True, "estado": "ya está en pcB", "nombre": en_pcb})
        if _VIDEO_BG.get(yid) == "bajando":
            return web.json_response({"ok": True, "estado": "bajando"})
        threading.Thread(target=_pcb_download, args=(yid,), daemon=True).start()
        return web.json_response({"ok": True, "estado": "bajando"})
    if accion == "traer":
        if not en_pcb:
            return web.json_response({"ok": False, "error": "no está en pcB"}, status=404)
        destino = VIDEOS_DIR / en_pcb
        if not destino.exists():
            VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
            res = await loop.run_in_executor(None, lambda: subprocess.run(
                ["scp", "-q", f"vaclav@192.168.0.164:~/.english-bot/study_videos/{en_pcb}", str(destino)],
                capture_output=True, text=True, timeout=900))
            if res.returncode != 0:
                return web.json_response({"ok": False, "error": "scp falló: " + (res.stderr or "").strip()[:160]}, status=502)
        room = _session_room(room)
        videos = list(room.get("videos") or [])
        if en_pcb not in videos:
            videos.append(en_pcb)
        room["videos"] = videos
        room["video"] = en_pcb
        _save_room(room)
        return web.json_response({"ok": True, "nombre": en_pcb})
    return web.json_response({"ok": False, "error": "acción desconocida"}, status=400)


def _public_lesson(lesson: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """El mapa sin spoilers: los niveles locked solo enseñan número, jaula y estado."""
    if not isinstance(lesson, dict):
        return lesson
    levels = []
    for lv in lesson.get("levels") or []:
        if lv.get("estado") == mixed_cage.LOCKED:
            levels.append({k: lv.get(k) for k in ("n", "cage", "estado")})
        else:
            levels.append(lv)
    return dict(lesson, levels=levels)


async def study_mixed_lesson_handler(request):
    """GET /api/study/rooms/{room_id}/lesson → el mapa de niveles de una mixed-cage.

    Aplica resume() en memoria (el primer nivel no hecho queda abierto): el
    alumno sigue donde lo dejó aunque el servidor se haya reiniciado.
    """
    room = next((r for r in _all_rooms() if r["id"] == request.match_info["room_id"]), None)
    if room is None:
        return web.json_response({"ok": False, "error": "Sala no encontrada"}, status=404)
    if room.get("type") != "mixed-cage":
        return web.json_response({"ok": False, "error": "La sala no es una cage compartida"}, status=400)
    room = _session_room(room)
    lv = mixed_cage.resume(room)
    return web.json_response({"ok": True, "lesson": _public_lesson(room.get("lesson")),
                              "lesson_title": room.get("lesson_title"), "open": lv,
                              "digest": mixed_cage.digest(room), "cages": room.get("cages") or []})


async def study_mixed_lesson_attempt_handler(request):
    """POST {output, note?} → intenta pasar el nivel abierto con la salida real.

    La puerta es determinista (mixed_cage.pass_level): sin patrón que case, no hay avance.
    """
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    room_id = request.match_info["room_id"]
    room = next((r for r in _all_rooms() if r["id"] == room_id), None)
    if room is None:
        return web.json_response({"ok": False, "error": "Sala no encontrada"}, status=404)
    if room.get("type") != "mixed-cage":
        return web.json_response({"ok": False, "error": "La sala no es una cage compartida"}, status=400)
    room = _session_room(room)
    mixed_cage.resume(room)
    passed, message = mixed_cage.pass_level(room, body.get("output") or "", body.get("note"))
    _save_room(room)
    return web.json_response({"ok": True, "passed": passed, "message": message,
                              "lesson": _public_lesson(room.get("lesson")),
                              "open": mixed_cage.open_level(room),
                              "digest": mixed_cage.digest(room)})


async def study_mixed_lesson_set_handler(request):
    """POST {title?, levels: [{cage, titulo, tarea, pista, revela, comprueba}]} →
    el arquitecto fija el guion de niveles de la mixed-cage (el primero queda abierto)."""
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    levels = body.get("levels")
    if not isinstance(levels, list) or not levels:
        return web.json_response({"ok": False, "error": "levels: lista de niveles requerida"}, status=400)
    for i, lv in enumerate(levels):
        if not isinstance(lv, dict) or not (lv.get("comprueba") or "").strip():
            return web.json_response({"ok": False, "error": f"nivel {i + 1}: falta comprueba"}, status=400)
        try:
            re.compile(lv["comprueba"])
        except re.error as exc:
            return web.json_response({"ok": False, "error": f"nivel {i + 1}: patrón inválido ({exc})"}, status=400)
    room_id = request.match_info["room_id"]
    room = next((r for r in _all_rooms() if r["id"] == room_id), None)
    if room is None:
        return web.json_response({"ok": False, "error": "Sala no encontrada"}, status=404)
    if room.get("type") != "mixed-cage":
        return web.json_response({"ok": False, "error": "La sala no es una cage compartida"}, status=400)
    room = _session_room(room)
    cages = {c.get("name") for c in room.get("cages") or []}
    bad = [i + 1 for i, lv in enumerate(levels) if cages and lv.get("cage") not in cages]
    if bad:
        return web.json_response({"ok": False,
                                  "error": f"nivel {bad}: jaula no válida (usa {sorted(cages)})"}, status=400)
    mixed_cage.set_lesson(room, levels, body.get("title"))
    _save_room(room)
    return web.json_response({"ok": True, "lesson": room["lesson"], "digest": mixed_cage.digest(room)})


async def study_tts_handler(request):
    """POST {text} → audio (mp3) que LEE SOLO la prosa.

    Quita bloques e inline code, ids, rutas y hashes antes de hablar, para
    aprender inglés escuchando sin que se lea el código.
    """
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    text = (body.get("text") or "")[:8000]
    prose = _prose_only(text)
    if not prose.strip():
        return web.json_response({"ok": False, "error": "No hay prosa que leer"}, status=400)
    rate = str(body.get("rate") or "+0%")
    if not re.match(r"^[+-]\d{1,3}%$", rate):
        rate = "+0%"
    lang = (body.get("lang") or "en")[:5]
    voice = (_setting("tts_voice_de" if lang == "de" else "tts_voice_en", "")
             or PRACTICE_VOICES.get(lang) or os.environ.get("KRK9_TTS_VOICE", "en-US-AriaNeural"))
    # el edge-tts del venv de voz es el actualizado; el wrapper viejo de ~/.local/bin da 403
    edge = os.environ.get("KRK9_EDGE_TTS") or str(
        pathlib.Path.home() / ".local" / "voice-venv" / "bin" / "edge-tts")
    if not pathlib.Path(edge).exists():
        return web.json_response({"ok": False, "error": "edge-tts no está instalado"}, status=503)

    async def synth(chunk: str) -> bytes:
        """Sintetiza un trozo con edge-tts (3 intentos). b\"\" si no se pudo."""
        data, err = b"", ""
        for attempt in range(3):
            with tempfile.TemporaryDirectory() as td:
                out = pathlib.Path(td) / "voz.mp3"
                try:
                    proc = await asyncio.to_thread(
                        subprocess.run,
                        [edge, "--voice", voice, "--rate", rate, "--text", chunk[:1500],
                         "--write-media", str(out)],
                        capture_output=True, timeout=90)
                except (subprocess.SubprocessError, OSError) as exc:
                    err = str(exc)
                    continue
                if proc.returncode == 0 and out.exists() and out.stat().st_size > 0:
                    return out.read_bytes()
                err = (proc.stderr or b"").decode("utf-8", "replace")[-200:] or f"exit {proc.returncode}"
            await asyncio.sleep(1 + attempt)
        logger.warning("TTS: no se pudo sintetizar «%s…»: %s", chunk[:40], err.strip())
        return b""

    # TTS por frases: cada frase se sintetiza en cuanto está lista y se manda al
    # navegador, que la encola y la oye sin esperar a la respuesta entera.
    # Formato del flujo: NDJSON, una línea por frase {"i": n, "b64": "<mp3>"}.
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", prose) if s.strip()] or [prose]
    if not body.get("stream"):
        data = await synth(" ".join(sentences))
        if not data:
            return web.json_response({"ok": False, "error": "TTS no disponible ahora"}, status=502)
        return web.Response(body=data, content_type="audio/mpeg",
                            headers={"Cache-Control": "no-store"})

    resp = web.StreamResponse(headers={"Content-Type": "application/x-ndjson", "Cache-Control": "no-store"})
    await resp.prepare(request)
    sent = 0
    for i, sentence in enumerate(sentences):
        data = await synth(sentence)
        if data:
            await resp.write(json.dumps({"i": i, "b64": base64.b64encode(data).decode("ascii")}).encode() + b"\n")
            sent += len(data)
    await resp.write(json.dumps({"done": True, "bytes": sent}).encode() + b"\n")
    await resp.write_eof()
    if not sent:
        logger.warning("TTS en streaming: no se sintetizó ninguna frase")
    return resp


def _prose_only(text: str) -> str:
    """Deja solo la prosa: sin bloques de código, inline code, ids ni rutas."""
    t = re.sub(r"```.*?```", " ", text, flags=re.S)          # bloques de código
    t = re.sub(r"`[^`]*`", " ", t)                            # inline code
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)            # enlaces markdown → su texto
    t = re.sub(r"https?://\S+", " ", t)                       # URLs
    t = re.sub(r"\b[A-Z]{2,}-\d{3,}\b", " ", t)               # IDs tipo ID-005, lib-0016
    t = re.sub(r"\b(?:sr|b|lib)-[0-9a-f]{6,}\b", " ", t)
    t = re.sub(r"\b[0-9a-f]{12,}\b", " ", t)                  # hashes
    t = re.sub(r"(?<![\w/])(?:~|/)[\w./-]{2,}", " ", t)       # rutas
    t = re.sub(r"[#*_>|]{1,}", " ", t)                        # marcas markdown
    return re.sub(r"[ \t]{2,}", " ", t).strip()


async def study_create_page_handler(request):
    return web.FileResponse(str(pathlib.Path(__file__).parent / "study_create_page.html"))


async def study_files_handler(request):
    """GET → los programas guardados en el terminal (nombre, tamaño, cuándo).

    Los programas viven en ~/.english-bot/study_files para retomarlos otro día.
    """
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    files = []
    for p in sorted(FILES_DIR.glob("*.py")):
        st = p.stat()
        files.append({"name": p.name, "size": st.st_size, "modified": int(st.st_mtime)})
    files.sort(key=lambda f: -f["modified"])
    return web.json_response({"ok": True, "files": files})


def _safe_file(name: str):
    """Solo nombres simples dentro de FILES_DIR: sin rutas ni ../."""
    name = (name or "").strip()
    if not name:
        return None
    if not name.endswith(".py"):
        name += ".py"
    if "/" in name or "\\" in name or name.startswith(".") or len(name) > 80:
        return None
    return FILES_DIR / name


async def study_file_get_handler(request):
    """GET {name} → el contenido del programa guardado."""
    p = _safe_file(request.match_info["name"])
    if p is None:
        return web.json_response({"ok": False, "error": "Nombre de archivo no válido"}, status=400)
    try:
        return web.json_response({"ok": True, "name": p.name, "code": p.read_text(errors="replace")})
    except OSError:
        return web.json_response({"ok": False, "error": "No existe ese programa"}, status=404)


async def study_file_save_handler(request):
    """POST {name, code} → guarda (o sobrescribe) el programa del terminal."""
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    p = _safe_file(body.get("name") or "")
    if p is None:
        return web.json_response({"ok": False, "error": "Nombre de archivo no válido"}, status=400)
    code = str(body.get("code") or "")
    if len(code) > 200_000:
        return web.json_response({"ok": False, "error": "Programa demasiado largo"}, status=400)
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(code)
    tmp.replace(p)
    return web.json_response({"ok": True, "name": p.name, "size": len(code.encode())})


async def study_file_delete_handler(request):
    p = _safe_file(request.match_info["name"])
    if p is None:
        return web.json_response({"ok": False, "error": "Nombre de archivo no válido"}, status=400)
    try:
        p.unlink()
    except OSError:
        return web.json_response({"ok": False, "error": "No existe ese programa"}, status=404)
    return web.json_response({"ok": True})


async def study_complete_handler(request):
    """POST {code, line, column} → sugerencias inteligentes del código (jedi).

    Entiende el programa real: métodos de un objeto, campos de un módulo,
    argumentos de una función… No ejecuta el código.
    """
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
    code = str(body.get("code") or "")[:20_000]
    try:
        line = int(body.get("line") or 1)
        column = int(body.get("column") or 0)
    except (TypeError, ValueError):
        return web.json_response({"ok": False, "error": "Posición no válida"}, status=400)
    lines = code.split("\n")
    if not (1 <= line <= len(lines)):
        return web.json_response({"ok": True, "items": []})
    column = max(0, min(column, len(lines[line - 1])))
    cache_key = (code, line, column)
    cached = _COMPLETE_CACHE.get(cache_key)
    if cached is not None:
        return web.json_response({"ok": True, "items": cached})
    try:
        import jedi
        def _complete():
            names = jedi.Script(code).complete(line, column)
            items, seen = [], set()
            for n in names[:40]:
                if n.name in seen or n.name.startswith("__"):
                    continue
                seen.add(n.name)
                items.append(n.name)
            if not items:
                # `json.du` sin haber escrito `import json`: si lo de antes del punto es un
                # módulo real, se analiza como si ya estuviera importado (una línea más).
                m = re.search(r"([A-Za-z_]\w*)\.\w*$", lines[line - 1][:column])
                if m:
                    base = m.group(1)
                    try:
                        import importlib.util
                        known = base in sys.modules or importlib.util.find_spec(base) is not None
                    except Exception:
                        known = False
                    if known:
                        names = jedi.Script(f"import {base}\n" + code).complete(line + 1, column)
                        for n in names[:40]:
                            if n.name in seen or n.name.startswith("__"):
                                continue
                            seen.add(n.name)
                            items.append(n.name)
            return items
        # jedi es análisis puro de CPU y NO es seguro entre hilos (da errores raros y
        # esperas largas): se ejecuta de uno en uno, con candado, fuera del bucle.
        def _locked():
            with _JEDI_LOCK:
                return _complete()
        items = await asyncio.get_running_loop().run_in_executor(None, _locked)
        _COMPLETE_CACHE[cache_key] = items
        if len(_COMPLETE_CACHE) > 500:
            _COMPLETE_CACHE.clear()
        return web.json_response({"ok": True, "items": items})
    except Exception as exc:  # jedi nunca debe tumbar el terminal
        return web.json_response({"ok": False, "error": str(exc)[:200], "items": []})


def register_study_routes(app):
    app.router.add_get("/api/study/rooms/{room_id}/lesson/videos", study_lesson_videos_handler)
    app.router.add_post("/api/study/rooms/{room_id}/lesson/videos", study_lesson_videos_action_handler)
    app.router.add_get("/studying-room", study_page_handler)
    app.router.add_get("/studying-room/new", study_create_page_handler)
    app.router.add_get("/api/study/data", study_data_handler)
    app.router.add_get("/api/study/prompt", study_prompt_default_handler)
    app.router.add_get("/api/study/constitution/{room_id}", study_constitution_handler)
    app.router.add_post("/api/study/constitution/{room_id}", study_constitution_handler)
    app.router.add_get("/api/study/material", study_material_handler)
    app.router.add_get("/api/study/videos", study_videos_handler)
    app.router.add_get("/api/study/video/{name}", study_video_handler)
    app.router.add_get("/api/study/video/{name}/subs", study_video_subs_handler)
    app.router.add_get("/api/study/video/{name}/subs/{lang}", study_video_sub_file_handler)
    app.router.add_get("/api/study/rooms/{room_id}/videos", study_room_videos_handler)
    app.router.add_post("/api/study/rooms/{room_id}/videos", study_room_video_handler)
    app.router.add_post("/api/study/video-import", study_video_import_handler)
    app.router.add_post("/api/study/video-upload", study_video_upload_handler)
    app.router.add_get("/api/study/rooms", study_rooms_get_handler)
    app.router.add_get("/api/study/rooms/{room_id}", study_room_handler)
    app.router.add_post("/api/study/rooms", study_rooms_create_handler)
    app.router.add_post("/api/study/design", study_design_handler)
    app.router.add_get("/api/study/architect", study_architect_handler)
    app.router.add_post("/api/study/architect/reset", study_architect_reset_handler)
    app.router.add_get("/api/study/ui", study_ui_handler)
    app.router.add_get("/api/websites", study_websites_handler)
    app.router.add_post("/api/websites/open", study_websites_open_handler)
    app.router.add_post("/api/study/tts", study_tts_handler)
    app.router.add_delete("/api/study/rooms/{room_id}", study_rooms_delete_handler)
    app.router.add_post("/api/study/rooms/{room_id}/progress", study_room_progress_handler)
    app.router.add_get("/api/study/rooms/{room_id}/lesson", study_mixed_lesson_handler)
    app.router.add_post("/api/study/rooms/{room_id}/lesson", study_mixed_lesson_set_handler)
    app.router.add_post("/api/study/rooms/{room_id}/lesson/attempt", study_mixed_lesson_attempt_handler)
    app.router.add_post("/api/study/rooms/{room_id}/chats", study_chat_new_handler)
    app.router.add_delete("/api/study/rooms/{room_id}/chats/{chat_id}", study_chat_delete_handler)
    app.router.add_post("/api/study/rooms/{room_id}/prompt", study_room_prompt_handler)
    app.router.add_post("/api/study/rooms/{room_id}/branches", study_room_branch_handler)
    app.router.add_post("/api/study/chat", study_chat_handler)
    app.router.add_get("/api/study/profile", study_profile_handler)
    app.router.add_post("/api/study/profile", study_profile_handler)
    app.router.add_post("/api/study/appeal", study_appeal_handler)
    app.router.add_get("/api/study/meeting", study_meeting_handler)
    app.router.add_post("/api/study/meeting/close", study_meeting_handler)
    app.router.add_get("/api/study/messages", study_messages_handler)
    app.router.add_post("/api/study/messages", study_messages_handler)
    app.router.add_post("/api/study/messages/read", study_messages_read_handler)
    app.router.add_get("/api/study/game", study_game_handler)
    app.router.add_get("/api/study/doctor", study_doctor_handler)
    app.router.add_post("/api/study/subjects", study_subjects_handler)
    app.router.add_get("/api/study/doubts", study_doubts_handler)
    app.router.add_post("/api/study/doubts", study_doubts_handler)
    app.router.add_post("/api/study/evaluate", study_evaluate_handler)
    app.router.add_get("/api/study/rules", study_rules_handler)
    app.router.add_post("/api/study/rules", study_rules_handler)
    app.router.add_post("/api/study/run", study_run_handler)
    app.router.add_post("/api/study/tasks/output", study_task_output_handler)
    app.router.add_post("/api/study/tasks/reveal", study_task_reveal_handler)
    app.router.add_get("/api/study/tasks", study_tasks_handler)
    app.router.add_get("/api/study/exams", study_exams_handler)
    app.router.add_post("/api/study/exams/{exam_id}/close", study_exam_close_handler)
    app.router.add_post("/api/study/practice/score", study_practice_score_handler)
    app.router.add_get("/api/study/settings", study_settings_handler)
    app.router.add_post("/api/study/settings", study_settings_set_handler)
    app.router.add_get("/api/study/aula", study_aula_handler)
    app.router.add_get("/api/study/repaso", study_repaso_handler)
    app.router.add_get("/api/study/lessons", study_lessons_handler)
    app.router.add_post("/api/study/lessons", study_lessons_handler)
    app.router.add_get("/api/study/lessons/{lesson_id}", study_lesson_handler)
    app.router.add_post("/api/study/lessons/{lesson_id}", study_lesson_handler)
    app.router.add_post("/api/study/lessons/{lesson_id}/review", study_lesson_handler)
    app.router.add_post("/api/study/lessons/{lesson_id}/practice", study_lesson_handler)
    app.router.add_get("/api/study/lessons/{lesson_id}/versions", study_lesson_versions_handler)
    app.router.add_post("/api/study/lessons/{lesson_id}/diff", study_lesson_diff_handler)
    app.router.add_post("/api/study/stt", study_stt_handler)
    app.router.add_post("/api/study/pronounce", study_pronounce_handler)
    app.router.add_get("/api/study/mistakes", study_mistakes_handler)
    app.router.add_get("/api/study/history", study_history_handler)
    app.router.add_get("/api/study/session", study_session_handler)
    app.router.add_get("/api/study/search", study_search_handler)
    app.router.add_get("/api/study/export", study_export_handler)
    app.router.add_get("/api/study/bookmarks", study_bookmarks_handler)
    app.router.add_post("/api/study/bookmarks", study_bookmark_add_handler)
    app.router.add_post("/api/study/bookmarks/delete", study_bookmark_delete_handler)
    app.router.add_get("/api/study/position", study_position_handler)
    app.router.add_post("/api/study/position", study_position_save_handler)
    app.router.add_get("/api/study/flags", study_flags_handler)
    app.router.add_post("/api/study/complete", study_complete_handler)
    app.router.add_get("/api/study/files", study_files_handler)
    app.router.add_get("/api/study/files/{name}", study_file_get_handler)
    app.router.add_post("/api/study/files", study_file_save_handler)
    app.router.add_delete("/api/study/files/{name}", study_file_delete_handler)
    app.router.add_get("/studying-room/chapter/{chapter}/{file:.*}", chapter_file_handler)
