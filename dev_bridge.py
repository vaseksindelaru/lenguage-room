"""Puente de desarrollo KRK-9: Hermes cambia código y el cambio queda funcionando.

Flujo (lo inicia el asistente cuando el operador lo pide con /dev <texto>):

1. Se guarda el commit actual (punto de retorno).
2. Hermes trabaja SOBRE EL REPO con terminal y edición de archivos.
3. Sus cambios se commitean LOCALMENTE (nunca push: eso lo decide el operador).
4. Compilación de los .py tocados y reinicio del servidor.
5. Se comprueba /health. Si algo falla: git reset --hard al punto de retorno,
   reinicio con el código bueno y el informe lo dice.
6. El informe se guarda como fuente del proyecto krk9 en KRK-9.

Cada petición corre en segundo plano (hilo), así el servidor no se bloquea;
el estado se escribe en ~/.english-bot/krk9_builds/<id>/build.json.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

REPO = Path("/home/vaclav/discord-english-room")
BUILDS = Path.home() / ".english-bot" / "krk9_builds"
HERMES = os.environ.get("KRK9_HERMES_BIN", "hermes")
PROFILE = os.environ.get("KRK9_HERMES_PROFILE", "muse")
MODEL = os.environ.get("KRK9_HERMES_MODEL", "subq")
TOOLSETS = "web,terminal,file,skills,todo,memory"
TIMEOUT = int(os.environ.get("KRK9_DEV_TIMEOUT", "1500"))
PROJECT_ID = "krk"

_LOCK = threading.Lock()
_RUNNING: set[str] = set()


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _sh(cmd: list[str], cwd: Path = REPO, timeout: int = 60) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
        return p.returncode, ((p.stdout or "") + (p.stderr or "")).strip()
    except subprocess.TimeoutExpired:
        return 124, "tiempo de espera agotado"
    except FileNotFoundError as e:
        return 127, str(e)


def _write(bdir: Path, data: Dict[str, Any]) -> None:
    tmp = bdir / ".build.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(bdir / "build.json")


def get_build(build_id: str) -> Optional[Dict[str, Any]]:
    p = BUILDS / build_id / "build.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def list_builds(limit: int = 10) -> list[Dict[str, Any]]:
    if not BUILDS.is_dir():
        return []
    items = []
    for d in sorted(BUILDS.iterdir(), key=lambda x: x.name, reverse=True)[:limit]:
        b = get_build(d.name)
        if b:
            items.append(b)
    return items


def _server_health() -> bool:
    code, _ = _sh(["curl", "-s", "-m", "5", "-o", "/dev/null", "-w", "%{http_code}", "http://localhost:8081/health"], timeout=15)
    return code == 0


def _restart_server() -> tuple[bool, str]:
    _sh(["bash", "-c", "fuser -k 8081/tcp 2>/dev/null; sleep 2"], timeout=30)
    subprocess.Popen(
        ["bash", "-c", "cd /home/vaclav/discord-english-room && nohup ./venv/bin/python audio_server.py > /tmp/krk9-server.log 2>&1 &"],
        start_new_session=True,
    )
    for _ in range(20):
        time.sleep(1)
        if _server_health():
            return True, "servidor sano"
    return False, "el servidor no respondió tras reiniciar"


def _tag_project_source(name: str, content: str) -> str:
    try:
        import ideas_store
        # Si ya hay una fuente con el mismo nombre, se reemplaza.
        data = ideas_store.load_store()
        proj = [p for p in data.get("projects", []) if p["id"] == PROJECT_ID]
        for s in (proj[0].get("sources") or []) if proj else []:
            if s.get("name") == name:
                ideas_store.remove_project_source(PROJECT_ID, s["id"])
        src = ideas_store.add_project_source(PROJECT_ID, name=name, source_type="local", content=content)
        return src["id"]
    except Exception as e:  # noqa: BLE001
        return f"error: {e}"


def _run_build(build_id: str, request_text: str, uid: str, session_id: str) -> None:
    bdir = BUILDS / build_id
    data = get_build(build_id) or {}
    data.update({"status": "running", "started": _now()})
    _write(bdir, data)

    code, head_before = _sh(["git", "rev-parse", "HEAD"])
    head_before = head_before if code == 0 else ""

    query = (
        "Trabajas dentro del repositorio de KRK-9 (/home/vaclav/discord-english-room). "
        f"El operador pide este cambio: {request_text}\n\n"
        "Reglas: - Haz el cambio completo y mínimo: toca solo lo necesario, sin refactors de paso. "
        "El stack es aiohttp + HTML/JS sin bundler. "
        "- Verifícalo con salida real (py_compile, node --check, curl si aplica). "
        "- NO hagas git push ni git commit: el puente se encarga de commitear y de revertir si algo falla. "
        "- Al final escribe un informe breve en " + str(bdir / "report.md") +
        " con: qué cambiaste (archivos y líneas), cómo lo verificaste, y qué queda pendiente."
    )
    qfile = bdir / "query.txt"
    qfile.write_text(query, encoding="utf-8")

    cmd = [HERMES, "-p", PROFILE, "chat", "--query-file", str(qfile), "--oneshot", "-Q",
           "-m", MODEL, "-t", TOOLSETS, "--source", "krk9-dev", "--in", str(REPO)]
    cmd = _jail(cmd, bdir)
    data["jailed"] = cmd[0] == "bwrap"
    t0 = time.time()
    proc = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True, timeout=TIMEOUT)
    hermes_out = ((proc.stdout or "") + (proc.stderr or "")).strip()[-3000:]
    data["hermes_exit"] = proc.returncode
    data["hermes_output_tail"] = hermes_out
    data["hermes_ms"] = int((time.time() - t0) * 1000)

    # Si Hermes falló, el build no es un éxito aunque haya tocado algo.
    if proc.returncode != 0:
        data.update({"status": "fallido", "finished": _now(),
                     "error": f"Hermes terminó con código {proc.returncode}: {hermes_out[-600:] or 'sin salida'}"})
        _revert(head_before, data)
        _write(bdir, data)
        _notify(uid, session_id, build_id, data)
        return

    # Cambios hechos por Hermes (sin commitear todavía).
    code, changed = _sh(["git", "status", "--porcelain"])
    # Porcelain: dos caracteres de estado (XY) y la ruta empieza justo después.
    data["changed_files"] = [l[2:].strip() for l in changed.splitlines() if l.strip()] if code == 0 else []

    report_text = ""
    rp = bdir / "report.md"
    if rp.exists():
        report_text = rp.read_text(encoding="utf-8", errors="ignore")

    if not data["changed_files"]:
        data.update({"status": "sin_cambios", "finished": _now(),
                     "summary": "Hermes no modificó ningún archivo."})
        _write(bdir, data)
        _notify(uid, session_id, build_id, data)
        return

    # Commit local (sin push) para poder revertir.
    _sh(["bash", "-c", "git add -A && git -c user.name='KRK-9 dev-bridge' -c user.email='krk9@localhost' commit -q -m " + json.dumps(f"dev-bridge: {request_text[:60]}")])
    code, head_after = _sh(["git", "rev-parse", "HEAD"])
    data["commit"] = head_after if code == 0 else ""

    # Compilación de los .py tocados.
    py_files = [f for f in data["changed_files"] if f.endswith(".py")]
    if py_files:
        code, out = _sh(["./venv/bin/python", "-m", "py_compile", *py_files], timeout=120)
        if code != 0:
            data.update({"status": "fallido", "error": f"py_compile: {out[-800:]}", "finished": _now()})
            _revert(head_before, data)
            _write(bdir, data)
            _notify(uid, session_id, build_id, data)
            return

    # Reinicio y comprobación real del servidor.
    ok, msg = _restart_server()
    data["server"] = msg
    if not ok:
        data.update({"status": "fallido", "error": msg, "finished": _now()})
        _revert(head_before, data)
        _write(bdir, data)
        _notify(uid, session_id, build_id, data)
        return

    data.update({"status": "ok", "finished": _now(),
                 "summary": (report_text.strip().splitlines() or ["Cambio aplicado"])[0][:200]})
    # El informe completo se enlaza al proyecto krk9.
    full = (f"# Cambio aplicado · {data['started']}\n\nPetición: {request_text}\n\n"
            f"Commit local: {data.get('commit')} (sin push)\n"
            f"Archivos: {', '.join(data['changed_files'])}\n\n{report_text or hermes_out}\n")
    data["source_id"] = _tag_project_source(f"dev-bridge-{build_id}.md", full)
    _write(bdir, data)
    _notify(uid, session_id, build_id, data)


def _jail(cmd: list[str], bdir: Path) -> list[str]:
    """Envuelve el comando en bwrap: escribir SOLO en el repo (y artefactos).

    El resto del sistema queda de solo lectura (se puede leer todo).
    Si bwrap no está disponible, se ejecuta sin jaula y se anota.
    """
    if os.environ.get("KRK9_DEV_JAIL", "1") != "1" or not Path("/usr/bin/bwrap").exists():
        return cmd
    profile_dir = Path.home() / ".hermes" / "profiles" / PROFILE
    args = [
        "bwrap",
        "--ro-bind", "/", "/",
        "--dev", "/dev",
        "--proc", "/proc",
        "--tmpfs", "/tmp",
        # Único lugar de escritura para el código: el repo de KRK-9.
        "--bind", str(REPO), str(REPO),
        # Artefactos del build (query.txt / report.md), no código.
        "--bind", str(bdir), str(bdir),
    ]
    if profile_dir.exists():
        # La sesión de Hermes necesita escribir su historial en su propio perfil.
        args += ["--bind", str(profile_dir), str(profile_dir)]
    installs = Path.home() / ".hermes" / "installs"
    if installs.exists():
        # Sus locks del runtime (pm) se abren en escritura al arrancar.
        args += ["--bind", str(installs), str(installs)]
    args += ["--die-with-parent", "--chdir", str(REPO), *cmd]
    return args


def _revert(head: str, data: Dict[str, Any]) -> None:
    if head:
        _sh(["git", "reset", "--hard", head])
    ok, msg = _restart_server()
    data["revert"] = f"revertido a {head[:8]} · {msg}"


def _notify(uid: str, session_id: str, build_id: str, data: Dict[str, Any]) -> None:
    try:
        import assistant_store
        st = data.get("status")
        text = (f"🛠 Puente de desarrollo {build_id}: {st}. "
                + (data.get("summary") or data.get("error") or "")[:300]
                + (f" · commit {data.get('commit', '')[:8]} (sin push)" if data.get("commit") else "")
                + (f" · {data.get('revert')}" if data.get("revert") else ""))
        assistant_store.append_message(uid, "assistant", text,
                                       {"provider": "dev-bridge", "build_id": build_id},
                                       session_id=session_id or None)
    except Exception:
        pass


def request_change(text: str, uid: str, session_id: str = "") -> Dict[str, Any]:
    """Arranca un cambio en segundo plano y devuelve el id del build."""
    text = (text or "").strip()
    if not text:
        raise ValueError("Falta el texto del cambio: /dev <qué quieres>")
    build_id = f"b{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"
    bdir = BUILDS / build_id
    bdir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(str(bdir), 0o700)
    except OSError:
        pass
    _write(bdir, {"id": build_id, "request": text, "uid": uid, "session_id": session_id,
                  "created": _now(), "status": "queued"})
    with _LOCK:
        _RUNNING.add(build_id)
    # Proceso INDEPENDIENTE (start_new_session): el reinicio del servidor no lo mata.
    worker = REPO / "dev_bridge_worker.py"
    if worker.exists():
        subprocess.Popen(
            [str(REPO / "venv/bin/python"), str(worker), build_id, uid, session_id or ""],
            cwd=str(REPO), start_new_session=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    else:  # respaldo: hilo dentro del servidor
        threading.Thread(target=_run_build, args=(build_id, text, uid, session_id), daemon=True).start()
    return {"build_id": build_id, "status": "queued"}


def status(build_id: str = "") -> Dict[str, Any]:
    if build_id:
        return get_build(build_id) or {"status": "desconocido"}
    return {"builds": list_builds(), "running": sorted(_RUNNING)}
