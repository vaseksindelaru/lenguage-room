"""Integración real con Google Drive vía rclone (solo stdlib, sin contraseñas).

Reutiliza /home/vaclav/bin/rclone sin alterar remotos existentes (p. ej.
cgalpha-r2 en ~/.config/rclone/rclone.conf).

Token y seguridad:
- Preferencia: ~/.english-bot/gdrive/rclone.conf (dir 700, archivo 600).
- Compatibilidad: si el Operador configuró [gdrive] en ~/.config/rclone/rclone.conf,
  también lo detecta (al desconectar solo borra el remoto gdrive).
- Nunca pide, lee, registra ni devuelve contraseñas o tokens en la API o logs.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger("gdrive_rclone")

REMOTE_NAME = (os.environ.get("GDRIVE_REMOTE") or "gdrive").strip()
DEDICATED_DIR = Path.home() / ".english-bot" / "gdrive"
DEDICATED_CONF = DEDICATED_DIR / "rclone.conf"
DEFAULT_CONF = Path.home() / ".config" / "rclone" / "rclone.conf"
MAX_IMPORT_BYTES = 20 * 1024 * 1024  # 20 MB
EXPORT_FORMATS = "txt,csv"

GOOGLE_DOC_EXPORTS: Dict[str, str] = {
    "application/vnd.google-apps.document": "txt",
    "application/vnd.google-apps.spreadsheet": "csv",
    "application/vnd.google-apps.presentation": "txt",
}

SUPPORTED_EXTS = {".txt", ".md", ".csv", ".json", ".py", ".rst", ".html", ".htm", ".docx", ".pdf"}

_FILE_ID_RE = re.compile(r"^[a-zA-Z0-9_\-]{8,128}$")
_TOKEN_LEAK_RE = re.compile(
    r'(access_token|refresh_token|client_secret|authorization)\s*["\'=:]\s*["\']?[^\s"\',}]+',
    re.IGNORECASE,
)


class DriveError(Exception):
    """Error controlado al interactuar con Google Drive vía rclone."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class DriveNotConfiguredError(DriveError):
    def __init__(self, message: str = "Google Drive no está conectado. Inicia la autorización primero."):
        super().__init__(message, status=400)


class DriveAuthError(DriveError):
    def __init__(self, message: str = "Token de Google Drive caducado o inválido. Vuelve a conectar."):
        super().__init__(message, status=401)


class DriveTooLargeError(DriveError):
    def __init__(self, message: str):
        super().__init__(message, status=413)


def _rclone_bin() -> Optional[str]:
    env_bin = os.environ.get("RCLONE_BIN", "").strip()
    if env_bin and Path(env_bin).is_file():
        return env_bin
    preferred = Path("/home/vaclav/bin/rclone")
    if preferred.is_file():
        return str(preferred)
    return shutil.which("rclone")


def _sanitize(text: str, max_len: int = 320) -> str:
    """Elimina cualquier posible fragmento de token antes de exponer o loguear."""
    clean = _TOKEN_LEAK_RE.sub(r"\1=[REDACTED]", str(text or ""))
    clean = re.sub(r"Bearer\s+\S+", "Bearer [REDACTED]", clean, flags=re.IGNORECASE)
    return clean.strip()[:max_len]


def _ensure_secure_perms(path: Path, is_dir: bool = False) -> None:
    try:
        if path.exists():
            os.chmod(path, 0o700 if is_dir else 0o600)
    except OSError:
        pass


def _conf_has_remote(rclone: str, conf_path: Path) -> bool:
    if not conf_path.is_file():
        return False
    try:
        proc = subprocess.run(
            [rclone, "--config", str(conf_path), "listremotes"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except Exception:
        return False
    if proc.returncode != 0:
        return False
    target = f"{REMOTE_NAME}:"
    return any(line.strip() == target for line in proc.stdout.splitlines())


def resolve_config() -> Tuple[Optional[str], Optional[Path], bool, bool]:
    """Devuelve (rclone_bin, conf_path, is_dedicated, has_remote)."""
    rclone = _rclone_bin()
    if not rclone:
        return None, None, False, False
    if _conf_has_remote(rclone, DEDICATED_CONF):
        _ensure_secure_perms(DEDICATED_DIR, is_dir=True)
        _ensure_secure_perms(DEDICATED_CONF, is_dir=False)
        return rclone, DEDICATED_CONF, True, True
    if _conf_has_remote(rclone, DEFAULT_CONF):
        return rclone, DEFAULT_CONF, False, True
    return rclone, DEDICATED_CONF, True, False


def _validate_rel_path(raw: str) -> str:
    p = str(raw or "").replace("\\", "/").strip()
    if "\x00" in p:
        raise DriveError("Ruta inválida", status=400)
    p = p.lstrip("/")
    if not p:
        return ""
    parts = [seg for seg in p.split("/") if seg and seg != "."]
    if any(seg == ".." for seg in parts):
        raise DriveError("Ruta inválida (no se permite '..')", status=400)
    return "/".join(parts)


def _validate_file_id(raw: str) -> str:
    fid = str(raw or "").strip()
    if not _FILE_ID_RE.match(fid):
        raise DriveError("file_id inválido", status=400)
    return fid


def _looks_like_auth_failure(stderr: str) -> bool:
    low = (stderr or "").lower()
    return any(
        k in low
        for k in (
            "invalid_grant",
            "token expired",
            "oauth",
            "couldn't fetch token",
            "empty token",
            "unauthorized",
            "401",
            "not found in config",
            "didn't find section",
        )
    )


def _drive_url(file_id: str, mime_type: str = "") -> str:
    if mime_type == "application/vnd.google-apps.document":
        return f"https://docs.google.com/document/d/{file_id}/view"
    if mime_type == "application/vnd.google-apps.spreadsheet":
        return f"https://docs.google.com/spreadsheets/d/{file_id}/view"
    if mime_type == "application/vnd.google-apps.presentation":
        return f"https://docs.google.com/presentation/d/{file_id}/view"
    return f"https://drive.google.com/file/d/{file_id}/view"


def _run_rclone(args: List[str], *, conf_path: Path, rclone: str, timeout: int = 30) -> subprocess.CompletedProcess:
    cmd = [rclone, "--config", str(conf_path), *args]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise DriveError(f"rclone agotó el tiempo ({timeout}s)", status=504) from exc
    except Exception as exc:
        raise DriveError(f"No se pudo ejecutar rclone: {_sanitize(str(exc))}", status=502) from exc


def get_status() -> Dict[str, Any]:
    """Devuelve estado de conexión sin exponer jamás tokens ni secretos."""
    rclone, conf_path, is_dedicated, has_remote = resolve_config()
    if not rclone:
        return {
            "connected": False,
            "rclone_available": False,
            "account": "",
            "remote": REMOTE_NAME,
            "needs_reconnect": False,
            "error": "rclone no está instalado en /home/vaclav/bin/rclone ni en PATH.",
        }
    if not has_remote or conf_path is None:
        return {
            "connected": False,
            "rclone_available": True,
            "account": "",
            "remote": REMOTE_NAME,
            "config_path": str(DEDICATED_CONF),
            "config_scope": "dedicated",
            "needs_reconnect": False,
            "error": "Google Drive no está conectado (sin remoto 'gdrive').",
        }
    # Verifica token en vivo usando 'rclone about --json' (no imprime credenciales).
    proc = _run_rclone(["about", f"{REMOTE_NAME}:", "--json"], conf_path=conf_path, rclone=rclone, timeout=15)
    if proc.returncode != 0:
        err = _sanitize(proc.stderr or proc.stdout or f"rc={proc.returncode}")
        auth_bad = _looks_like_auth_failure(err)
        return {
            "connected": False,
            "rclone_available": True,
            "account": f"{REMOTE_NAME}:",
            "remote": REMOTE_NAME,
            "config_path": str(conf_path),
            "config_scope": "dedicated" if is_dedicated else "shared",
            "needs_reconnect": auth_bad,
            "error": (
                "Token de Google Drive caducado o revocado. Reconecta con rclone."
                if auth_bad
                else f"No se pudo verificar Google Drive: {err}"
            ),
        }
    quota: Dict[str, Any] = {}
    try:
        raw_q = json.loads(proc.stdout or "{}")
        if isinstance(raw_q, dict):
            quota = {k: raw_q[k] for k in ("total", "used", "free", "trashed") if k in raw_q}
    except json.JSONDecodeError:
        quota = {}
    return {
        "connected": True,
        "rclone_available": True,
        "account": f"{REMOTE_NAME}: (OAuth rclone)",
        "remote": REMOTE_NAME,
        "config_path": str(conf_path),
        "config_scope": "dedicated" if is_dedicated else "shared",
        "needs_reconnect": False,
        "quota": quota,
    }


def start_auth() -> Dict[str, Any]:
    """Prepara ~/.english-bot/gdrive/ (700) y devuelve el comando OAuth seguro.

    No solicita contraseñas ni intenta automatizar el login/2FA del navegador.
    El Operador ejecuta el comando en su terminal con acceso al navegador.
    """
    rclone, conf_path, _, has_remote = resolve_config()
    if not rclone:
        raise DriveError("rclone no está instalado en /home/vaclav/bin/rclone ni en PATH.", status=400)
    DEDICATED_DIR.mkdir(parents=True, exist_ok=True)
    _ensure_secure_perms(DEDICATED_DIR, is_dir=True)
    cmd = (
        f"{shlex.quote(rclone)} --config {shlex.quote(str(DEDICATED_CONF))} "
        f"config create {shlex.quote(REMOTE_NAME)} drive scope=drive.readonly "
        f"&& chmod 600 {shlex.quote(str(DEDICATED_CONF))}"
    )
    alt_cmd = (
        f"{shlex.quote(rclone)} --config {shlex.quote(str(DEDICATED_CONF))} "
        f"authorize drive"
    )
    return {
        "ok": True,
        "already_connected": bool(has_remote),
        "remote": REMOTE_NAME,
        "config_path": str(DEDICATED_CONF),
        "active_config_path": str(conf_path) if has_remote and conf_path else None,
        "scope": "drive.readonly",
        "command": cmd,
        "headless_hint": alt_cmd,
        "instructions": [
            "1. Ejecuta el comando en una terminal de este equipo (abrirá tu navegador para OAuth).",
            "2. Inicia sesión en Google y acepta solo lectura (drive.readonly); si hay 2FA, hazlo en el navegador.",
            "3. El token se guarda únicamente en ~/.english-bot/gdrive/rclone.conf (permisos 600), sin tocar cgalpha-r2.",
            "4. Vuelve a KRK-9 y pulsa «↻ Comprobar conexión».",
        ],
    }


def disconnect_auth() -> Dict[str, Any]:
    """Desconecta Google Drive borrando solo su configuración/remoto."""
    removed: List[str] = []
    if DEDICATED_CONF.exists():
        DEDICATED_CONF.unlink()
        removed.append(str(DEDICATED_CONF))
    rclone = _rclone_bin()
    if rclone and _conf_has_remote(rclone, DEFAULT_CONF):
        proc = _run_rclone(["config", "delete", REMOTE_NAME], conf_path=DEFAULT_CONF, rclone=rclone, timeout=15)
        if proc.returncode != 0:
            raise DriveError(f"No se pudo borrar el remoto '{REMOTE_NAME}': {_sanitize(proc.stderr)}", status=500)
        removed.append(f"{DEFAULT_CONF}[{REMOTE_NAME}]")
    return {"ok": True, "disconnected": True, "removed": removed}


def _require_connected() -> Tuple[str, Path]:
    rclone, conf_path, _, has_remote = resolve_config()
    if not rclone:
        raise DriveNotConfiguredError("rclone no está disponible en el servidor.")
    if not has_remote or conf_path is None:
        raise DriveNotConfiguredError(
            "Google Drive no está conectado todavía. Usa «Conectar Drive» para autorizar con tu navegador."
        )
    return rclone, conf_path


def list_files(path: str = "", q: str = "", types: str = "") -> Dict[str, Any]:
    """Lista carpetas y archivos de Google Drive con filtros opcionales."""
    rclone, conf_path = _require_connected()
    rel = _validate_rel_path(path)
    remote_path = f"{REMOTE_NAME}:{rel}"
    proc = _run_rclone(
        ["lsjson", "--drive-export-formats", EXPORT_FORMATS, remote_path],
        conf_path=conf_path,
        rclone=rclone,
        timeout=30,
    )
    if proc.returncode != 0:
        err = _sanitize(proc.stderr or proc.stdout or f"rc={proc.returncode}")
        if _looks_like_auth_failure(err):
            raise DriveAuthError("Token de Google Drive caducado o inválido. Vuelve a conectar.")
        raise DriveError(f"Error listando Google Drive: {err}", status=502)
    try:
        raw_items = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError as exc:
        raise DriveError("rclone devolvió JSON inválido al listar Drive.", status=502) from exc

    query = (q or "").strip().lower()
    wanted_exts = {
        ("." + t.strip().lower().lstrip("."))
        for t in (types or "").split(",")
        if t.strip()
    }
    want_gdocs = "gdoc" in {t.strip().lower() for t in (types or "").split(",") if t.strip()}
    wanted_exts.discard(".gdoc")

    items: List[Dict[str, Any]] = []
    for it in raw_items:
        if not isinstance(it, dict):
            continue
        name = str(it.get("Name") or "")
        is_dir = bool(it.get("IsDir"))
        mime = str(it.get("MimeType") or "")
        fid = str(it.get("ID") or "")
        item_path = f"{rel}/{name}".lstrip("/") if rel else name
        size = it.get("Size")
        export_as = GOOGLE_DOC_EXPORTS.get(mime, "")
        ext = Path(name).suffix.lower()
        if export_as and not ext:
            ext = f".{export_as}"

        if query and query not in name.lower():
            continue
        if not is_dir and (wanted_exts or want_gdocs):
            ext_match = ext in wanted_exts if wanted_exts else False
            gdoc_match = bool(export_as) and want_gdocs
            if not (ext_match or gdoc_match):
                continue

        supported = is_dir or bool(export_as) or (ext in SUPPORTED_EXTS)
        items.append({
            "id": fid,
            "name": name,
            "path": item_path,
            "is_dir": is_dir,
            "size": size if isinstance(size, int) else -1,
            "mime_type": mime,
            "mod_time": str(it.get("ModTime") or ""),
            "export_as": export_as,
            "supported": supported,
            "url": _drive_url(fid, mime) if fid else "",
        })

    items.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
    return {"ok": True, "path": rel, "count": len(items), "items": items}


def import_file(
    spec: Any,
    extract_fn: Callable[[str, bytes], str],
) -> Dict[str, Any]:
    """Descarga un archivo de Drive (o exporta Google Doc/Sheet/Slide) y extrae su texto."""
    rclone, conf_path = _require_connected()
    if isinstance(spec, str):
        fid = _validate_file_id(spec)
        rel_path = ""
        hint_name = ""
        mime = ""
    elif isinstance(spec, dict):
        raw_id = str(spec.get("id") or spec.get("file_id") or "").strip()
        raw_path = str(spec.get("path") or "").strip()
        fid = _validate_file_id(raw_id) if raw_id else ""
        rel_path = _validate_rel_path(raw_path) if raw_path else ""
        hint_name = str(spec.get("name") or "").strip()
        mime = str(spec.get("mime_type") or "").strip()
        raw_size = spec.get("size")
        if isinstance(raw_size, int) and raw_size > MAX_IMPORT_BYTES:
            raise DriveTooLargeError(
                f"El archivo '{hint_name or fid}' supera el límite de {MAX_IMPORT_BYTES // (1024 * 1024)} MB."
            )
    else:
        raise DriveError("Especificación de archivo inválida", status=400)

    if not fid and not rel_path:
        raise DriveError("Indica file_id o path del archivo de Drive", status=400)

    with tempfile.TemporaryDirectory(prefix="krk9-gdrive-") as tmp:
        tmp_dir = Path(tmp)
        if fid:
            proc = _run_rclone(
                [
                    "backend", "copyid", f"{REMOTE_NAME}:", fid, f"{tmp_dir}/",
                    "--drive-export-formats", EXPORT_FORMATS,
                ],
                conf_path=conf_path,
                rclone=rclone,
                timeout=90,
            )
        else:
            dest_name = Path(rel_path).name
            proc = _run_rclone(
                [
                    "copyto", f"{REMOTE_NAME}:{rel_path}", str(tmp_dir / dest_name),
                    "--drive-export-formats", EXPORT_FORMATS,
                ],
                conf_path=conf_path,
                rclone=rclone,
                timeout=90,
            )
        if proc.returncode != 0:
            err = _sanitize(proc.stderr or proc.stdout or f"rc={proc.returncode}")
            if _looks_like_auth_failure(err):
                raise DriveAuthError("Token de Google Drive caducado o inválido. Vuelve a conectar.")
            raise DriveError(f"No se pudo descargar desde Drive: {err}", status=502)

        files = [p for p in tmp_dir.iterdir() if p.is_file()]
        if not files:
            raise DriveError("Drive no devolvió ningún archivo (puede ser un tipo no exportable).", status=400)
        target = files[0]
        fsize = target.stat().st_size
        if fsize > MAX_IMPORT_BYTES:
            raise DriveTooLargeError(
                f"El archivo '{target.name}' ({fsize // (1024 * 1024)} MB) supera el límite de 20 MB."
            )
        raw = target.read_bytes()
        text = extract_fn(target.name, raw)
        final_name = target.name or hint_name or fid or "Google Drive document"
        return {
            "file_id": fid,
            "name": final_name,
            "content": text,
            "raw_bytes": raw,
            "size": fsize,
            "mime_type": mime,
            "url": _drive_url(fid, mime) if fid else "",
        }
