"""Curso de cgalpha en un pseudo-terminal real (PTY).

Frontend: static/index.html con xterm.js. Backend: aiohttp + el módulo pty de la
stdlib. Un PTY por conexión WebSocket, con bash como shell.

Protocolo del WebSocket:
- texto que empieza por '{' → trama de control JSON (p. ej. {"type":"resize"}),
- cualquier otro mensaje → bytes crudos que se escriben en el PTY,
- la salida del PTY vuelve en tramas binarias (xterm las pinta tal cual).

Uso:  python3 pty_curso.py         (http://localhost:8092)
"""
from __future__ import annotations

import asyncio
import fcntl
import json
import os
import pty
import re
import shutil
import signal
import struct
import termios
from pathlib import Path

from aiohttp import web

PROGRAM = os.environ.get("PTY_PROGRAM", "cgalpha")
PORT = int(os.environ.get("PTY_PORT", "8092"))
HERE = Path(__file__).resolve().parent
SHELL = os.environ.get("PTY_SHELL") or "/bin/bash"
COURSES = json.loads((HERE / "courses.json").read_text(encoding="utf-8"))
ANSI = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07]*\x07|\r")

# Al abrir el terminal: si el programa objetivo no está, se avisa en el propio terminal.
AVISO = (
    f"\x1b[33mNo se encontró el programa objetivo. Los pasos didácticos se pueden ejecutar "
    f"igualmente, pero algunas salidas serán distintas. Para obtener el efecto completo, "
    f"instala {PROGRAM} en el entorno del backend.\x1b[0m\r\n"
)


def _resize(master: int, cols: int, rows: int) -> None:
    fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


async def index(request: web.Request) -> web.StreamResponse:
    return web.FileResponse(HERE / "static" / "index.html")


async def courses(request: web.Request) -> web.Response:
    return web.json_response(COURSES)


async def terminal(request: web.Request) -> web.WebSocketResponse:
    ws = web.WebSocketResponse()
    await ws.prepare(request)
    curso = COURSES.get(request.query.get("curso") or "cgalpha") or COURSES["cgalpha"]
    pasos = curso.get("pasos") or []

    env = dict(os.environ)
    env["TERM"] = "xterm-256color"
    pid, master = pty.fork()
    if pid == 0:  # hijo: el PTY ya es su terminal de control
        try:
            os.chdir(curso.get("cwd") or os.path.expanduser("~"))
            os.execvpe(SHELL, [SHELL, "-i"], env)
        finally:
            os._exit(1)

    loop = asyncio.get_running_loop()
    if shutil.which(PROGRAM) is None:
        os.write(master, AVISO.encode())
    cwd = curso.get("cwd")
    if cwd:
        # El .bashrc del usuario hace cd "$HOME" al arrancar: se vuelve al directorio del curso.
        os.write(master, f'cd "{cwd}"\r'.encode())

    # Estado del curso: qué nivel está activo y la salida limpia desde el último desbloqueo.
    paso = 0
    max_paso = 0   # nivel más alto alcanzado: volver atrás no cierra lo ya abierto
    buf = ""

    def comprobar(trozo: str) -> int | None:
        nonlocal buf, paso, max_paso
        buf = (buf + trozo)[-200_000:]
        while paso < len(pasos):
            patron = pasos[paso].get("comprueba")
            if not patron or not re.search(patron, buf, re.IGNORECASE | re.MULTILINE):
                return None
            paso += 1
            max_paso = max(max_paso, paso)
            buf = ""
            return paso
        return None

    async def pty_to_ws() -> None:
        while True:
            try:
                data = await loop.run_in_executor(None, os.read, master, 65536)
            except OSError:
                return
            if not data:
                return
            if ws.closed:
                return
            await ws.send_bytes(data)
            nuevo = comprobar(ANSI.sub("", data.decode(errors="replace")))
            if nuevo is not None:
                await ws.send_str(json.dumps({"type": "paso", "paso": nuevo}))

    async def ws_to_pty() -> None:
        nonlocal paso, max_paso, buf
        async for msg in ws:
            if msg.type == web.WSMsgType.TEXT:
                text = msg.data
                if text.startswith("{"):
                    try:
                        frame = json.loads(text)
                    except ValueError:
                        continue
                    if frame.get("type") == "resize":
                        _resize(master, int(frame.get("cols") or 80),
                                int(frame.get("rows") or 24))
                    elif frame.get("type") == "atras":
                        # Volver un nivel: se reabre el anterior con el buffer limpio.
                        paso = max(0, paso - 1)
                        buf = ""
                        await ws.send_str(json.dumps({"type": "paso", "paso": paso}))
                    elif frame.get("type") == "adelante":
                        # Regresar a un nivel ya abierto antes (nunca más allá de max_paso).
                        paso = min(max_paso, paso + 1)
                        buf = ""
                        await ws.send_str(json.dumps({"type": "paso", "paso": paso}))
                    continue
                os.write(master, text.encode())
            elif msg.type == web.WSMsgType.BINARY:
                os.write(master, msg.data)
            else:
                break

    reader = asyncio.create_task(pty_to_ws())
    writer = asyncio.create_task(ws_to_pty())
    try:
        await asyncio.wait({reader, writer}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        # Sin procesos zombie: se cierra el shell y su grupo, y se recoge el hijo.
        for t in (reader, writer):
            t.cancel()
        try:
            os.killpg(pid, signal.SIGHUP)
        except ProcessLookupError:
            pass
        try:
            os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            pass
        await asyncio.sleep(0.2)
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            os.waitpid(pid, 0)
        except ChildProcessError:
            pass
        try:
            os.close(master)
        except OSError:
            pass
    return ws


def make_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_get("/api/courses", courses)
    app.router.add_get("/ws", terminal)
    app.router.add_static("/static/", HERE / "static")
    return app


if __name__ == "__main__":
    web.run_app(make_app(), host="127.0.0.1", port=PORT, print=lambda *a: None)
