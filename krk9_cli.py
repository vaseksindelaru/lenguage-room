#!/usr/bin/env python3
"""krk9 CLI: la MISMA identidad del asistente, en el terminal (fase 22).

Habla con la app en marcha (POST /api/assistant/chat), así que los comandos
locales (/ayuda, /recados, /memoria, /estado...) y las respuestas del modelo son
exactamente los de la web: una identidad, dos entradas. No guarda estado propio:
el hilo es el mismo que el de la app para ese user_id.

Uso:
  python krk9_cli.py /ayuda            un mensaje y sale
  python krk9_cli.py "hola" --lang de
  python krk9_cli.py                  modo interactivo (/salir para terminar)

Variables: KRK9_URL (defecto http://localhost:8081), KRK9_UID (defecto cli-terminal).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

DEFAULT_URL = os.environ.get("KRK9_URL", "http://localhost:8081")
DEFAULT_UID = os.environ.get("KRK9_UID", "cli-terminal")


def ask(message: str, url: str, uid: str, session: str = "",
        lang: str = "", mode: str = "") -> dict:
    """Un turno contra la app: devuelve su respuesta ({ok, reply, ...})."""
    body = {"user_id": uid, "message": message}
    if session:
        body["session_id"] = session
    if lang:
        body["lang"] = lang
    if mode:
        body["mode"] = mode
    req = urllib.request.Request(
        url.rstrip("/") + "/api/assistant/chat",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _print(res: dict) -> str:
    """Imprime la respuesta y devuelve el session_id para el siguiente turno."""
    print(res.get("reply") or res.get("error") or "(sin respuesta)")
    return res.get("session_id") or ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="KRK-9 en el terminal (la misma identidad de la web)")
    ap.add_argument("texto", nargs="*", help="mensaje; si falta, modo interactivo")
    ap.add_argument("--url", default=DEFAULT_URL, help=f"la app (defecto {DEFAULT_URL})")
    ap.add_argument("--uid", default=DEFAULT_UID, help="el hilo del asistente (defecto cli-terminal)")
    ap.add_argument("--lang", default="", help="idioma objetivo (en, de, ...)")
    ap.add_argument("--mode", default="", choices=["", "eco", "inmersion", "correccion", "silencio"])
    args = ap.parse_args(argv)

    session = ""
    try:
        if args.texto:
            session = _print(ask(" ".join(args.texto), args.url, args.uid, session,
                                 args.lang, args.mode))
            return 0
        print(f"KRK-9 · {args.url} · hilo {args.uid} · /salir para terminar")
        for line in sys.stdin:
            message = line.strip()
            if not message:
                continue
            if message in ("/salir", "/exit", "/quit"):
                break
            session = _print(ask(message, args.url, args.uid, session, args.lang, args.mode))
        return 0
    except urllib.error.URLError as exc:
        print(f"la app no responde en {args.url}: {exc.reason}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
