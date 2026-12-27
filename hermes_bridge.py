"""Puente KRK-9 ⇄ Hermes: el asistente delega en una sesión de Hermes.

Limitaciones deliberadas (por diseño, no por descuido):
- SIN herramientas de terminal ni de edición de ficheros: el asistente no
  puede modificar su propio código ni el de KRK-9.
- Solo web, skills, todo, memory y session_search.
- Corre en un directorio vacío (~/.english-bot/hermes_chat) para que no haya
  AGENTS.md ni reglas del proyecto que amplíen permisos.
- Una consulta por llamada, sin estado: cada petición es una sesión nueva.

Uso desde krk9_assistant: mensajes que empiezan por `/hermes <texto>`.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Dict

WORKDIR = Path.home() / ".english-bot" / "hermes_chat"
HERMES = os.environ.get("KRK9_HERMES_BIN", "hermes")
PROFILE = os.environ.get("KRK9_HERMES_PROFILE", "muse")
MODEL = os.environ.get("KRK9_HERMES_MODEL", "subq")          # alias → subq-savant-1.4
# NUNCA añadir 'terminal' o 'file' aquí: el asistente no edita código.
TOOLSETS = os.environ.get("KRK9_HERMES_TOOLSETS", "web,skills,todo,memory,session_search")
TIMEOUT = int(os.environ.get("KRK9_HERMES_TIMEOUT", "300"))


def ask_hermes(text: str) -> Dict[str, Any]:
    """Envía texto a una sesión de Hermes y devuelve la respuesta.

    Bloquea (subprocess); el llamador debe ejecutarlo en un hilo.
    """
    text = (text or "").strip()
    if not text:
        return {"ok": False, "error": "El mensaje para Hermes está vacío."}

    WORKDIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(str(WORKDIR), 0o700)
    except OSError:
        pass

    # La consulta va en un fichero: nada se interpreta por la shell.
    qfile = WORKDIR / f".query-{uuid.uuid4().hex[:8]}.txt"
    qfile.write_text(text, encoding="utf-8")
    try:
        os.chmod(str(qfile), 0o600)
    except OSError:
        pass

    cmd = [HERMES, "-p", PROFILE, "chat", "--query-file", str(qfile),
           "--oneshot", "-Q", "-m", MODEL, "-t", TOOLSETS, "--source", "krk9"]
    t0 = time.time()
    try:
        proc = subprocess.run(cmd, cwd=str(WORKDIR), capture_output=True,
                              text=True, timeout=TIMEOUT)
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        # El CLI añade al final una línea 'session_id: …'
        session_id = ""
        lines = out.splitlines()
        if lines and lines[-1].startswith("session_id:"):
            session_id = lines[-1].split(":", 1)[1].strip()
            out = "\n".join(lines[:-1]).strip()
        if proc.returncode != 0 and not out:
            return {"ok": False, "error": (err or out or f"Hermes terminó con código {proc.returncode}")[:600],
                    "latency_ms": int((time.time() - t0) * 1000)}
        return {"ok": True, "reply": out, "session_id": session_id,
                "latency_ms": int((time.time() - t0) * 1000),
                "engine": f"hermes:{PROFILE}:{MODEL}", "toolsets": TOOLSETS}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"Hermes no respondió en {TIMEOUT}s.",
                "latency_ms": int((time.time() - t0) * 1000)}
    except FileNotFoundError:
        return {"ok": False, "error": f"No encuentro el ejecutable '{HERMES}'."}
    finally:
        try:
            qfile.unlink()
        except OSError:
            pass


def status() -> Dict[str, Any]:
    return {
        "bin": HERMES, "profile": PROFILE, "model": MODEL,
        "toolsets": TOOLSETS.split(","), "workdir": str(WORKDIR),
        "timeout": TIMEOUT,
    }


def ask_hermes_session(text: str, session_name: str, timeout: int = TIMEOUT) -> Dict[str, Any]:
    """Envia texto a una sesion de Hermes con nombre (la crea si no existe).

    Cada nombre es una conversacion propia que sobrevive entre llamadas:
    `--continue <nombre>` reabre la ultima y `--create-if-missing` la crea la
    primera vez. Igual que ask_hermes, bloquea: el llamador lo corre en un hilo.
    """
    text = (text or "").strip()
    if not text:
        return {"ok": False, "error": "El mensaje para Hermes está vacío."}

    WORKDIR.mkdir(parents=True, exist_ok=True)
    qfile = WORKDIR / f".query-{uuid.uuid4().hex[:8]}.txt"
    qfile.write_text(text, encoding="utf-8")
    try:
        os.chmod(str(qfile), 0o600)
    except OSError:
        pass

    cmd = [HERMES, "-p", PROFILE, "chat", "--query-file", str(qfile),
           "--oneshot", "-Q", "-m", MODEL, "-t", TOOLSETS, "--source", "krk9",
           "--continue", session_name, "--create-if-missing"]
    t0 = time.time()
    try:
        proc = subprocess.run(cmd, cwd=str(WORKDIR), capture_output=True,
                              text=True, timeout=timeout)
        err = (proc.stderr or "").strip()
        if proc.returncode != 0 and "creation overrides are unsupported on resume" in err:
            # La sesión ya existía: al reanudar Hermes no deja cambiar -t ni el
            # modelo (la sesión conserva los suyos). Se reintenta sin esos flags.
            retry = list(cmd)
            for flag in ("-t", "-m"):
                if flag in retry:
                    i = retry.index(flag)
                    del retry[i:i + 2]
            proc = subprocess.run(retry, cwd=str(WORKDIR), capture_output=True,
                                  text=True, timeout=timeout)
            err = (proc.stderr or "").strip()
        out = (proc.stdout or "").strip()
        session_id = ""
        lines = out.splitlines()
        if lines and lines[-1].startswith("session_id:"):
            session_id = lines[-1].split(":", 1)[1].strip()
            out = "\n".join(lines[:-1]).strip()
        if proc.returncode != 0 and not out:
            return {"ok": False, "error": (err or out or f"Hermes terminó con código {proc.returncode}")[:600],
                    "latency_ms": int((time.time() - t0) * 1000)}
        return {"ok": True, "reply": out, "session_id": session_id, "session_name": session_name,
                "latency_ms": int((time.time() - t0) * 1000),
                "engine": f"hermes:{PROFILE}:{MODEL}", "toolsets": TOOLSETS}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"Hermes no respondió en {timeout}s.",
                "latency_ms": int((time.time() - t0) * 1000)}
    except FileNotFoundError:
        return {"ok": False, "error": f"No encuentro el ejecutable '{HERMES}'."}
    finally:
        try:
            qfile.unlink()
        except OSError:
            pass
