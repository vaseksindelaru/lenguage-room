"""Conexión con Google Calendar (OAuth 2.0 + Calendar API v3).

- Token propio en ~/.english-bot/gcalendar/token.json (permisos 600).
- Usa el mismo cliente OAuth de escritorio que Drive
  (~/.english-bot/gdrive/oauth-client.txt: client_id / client_secret).
- Autoriza por bucle local (http://127.0.0.1:<puerto>/), como rclone.
- Solo lectura por defecto (calendar.readonly).
"""
from __future__ import annotations

import json
import threading
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

TOKEN_DIR = Path.home() / ".english-bot" / "gcalendar"
TOKEN_PATH = TOKEN_DIR / "token.json"
CLIENT_PATH = Path.home() / ".english-bot" / "gdrive" / "oauth-client.txt"
REDIRECT_PORT = 53684
REDIRECT_URI = f"http://127.0.0.1:{REDIRECT_PORT}/"
READ_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
WRITE_SCOPE = "https://www.googleapis.com/auth/calendar.events"
# Se pide el mínimo: lectura del calendario y escritura solo de eventos.
SCOPE = f"{READ_SCOPE} {WRITE_SCOPE}"
AUTH_URL = "https://accounts.google.com/o/oauth2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
CAL_API = "https://www.googleapis.com/calendar/v3"
_TZ = "Europe/Madrid"

_pending: Dict[str, Any] = {"url": "", "state": "", "thread": None, "error": "", "done": False}


def _client() -> tuple[str, str]:
    if not CLIENT_PATH.exists():
        raise RuntimeError("Falta el cliente OAuth (~/.english-bot/gdrive/oauth-client.txt)")
    cid = csec = ""
    for line in CLIENT_PATH.read_text().splitlines():
        if line.startswith("client_id="):
            cid = line.split("=", 1)[1].strip()
        elif line.startswith("client_secret="):
            csec = line.split("=", 1)[1].strip()
    if not cid or not csec:
        raise RuntimeError("El cliente OAuth está incompleto (client_id/client_secret)")
    return cid, csec


def _load_token() -> Optional[dict]:
    if TOKEN_PATH.exists():
        try:
            return json.loads(TOKEN_PATH.read_text())
        except Exception:
            return None
    return None


def _save_token(tok: dict) -> None:
    TOKEN_DIR.mkdir(parents=True, exist_ok=True)
    TOKEN_DIR.chmod(0o700)
    TOKEN_PATH.write_text(json.dumps(tok, indent=2))
    TOKEN_PATH.chmod(0o600)


def _refresh(tok: dict) -> dict:
    cid, csec = _client()
    r = requests.post(TOKEN_URL, data={
        "client_id": cid, "client_secret": csec,
        "grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
    }, timeout=20)
    if r.status_code != 200:
        raise RuntimeError(f"No se pudo renovar el token: {r.status_code}")
    data = r.json()
    tok.update({"access_token": data["access_token"],
                "expiry": datetime.now(timezone.utc).timestamp() + data.get("expires_in", 3599)})
    _save_token(tok)
    return tok


def _access_token() -> str:
    tok = _load_token()
    if not tok:
        raise RuntimeError("Google Calendar no está conectado")
    if float(tok.get("expiry") or 0) < datetime.now(timezone.utc).timestamp() + 60:
        tok = _refresh(tok)
    return tok["access_token"]


def status() -> Dict[str, Any]:
    tok = _load_token()
    return {
        "connected": bool(tok and tok.get("refresh_token")),
        "scope": SCOPE,
        "token_path": str(TOKEN_PATH),
        "auth_pending": bool(_pending.get("thread") and _pending["thread"].is_alive()),
        "auth_url": _pending.get("url", "") if _pending.get("thread") and _pending["thread"].is_alive() else "",
        "error": _pending.get("error", ""),
    }


def start_auth() -> Dict[str, Any]:
    """Arranca el flujo OAuth en un hilo y devuelve la URL para el navegador."""
    if _pending.get("thread") and _pending["thread"].is_alive():
        return {"ok": True, "url": _pending["url"], "already_running": True}
    cid, _ = _client()
    params = {
        "client_id": cid,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",
    }
    url = AUTH_URL + "?" + urllib.parse.urlencode(params)
    _pending.update({"url": url, "error": "", "done": False})

    def on_code(code: str) -> None:
        try:
            cid2, csec = _client()
            r = requests.post(TOKEN_URL, data={
                "client_id": cid2, "client_secret": csec, "code": code,
                "grant_type": "authorization_code", "redirect_uri": REDIRECT_URI,
            }, timeout=20)
            if r.status_code != 200:
                raise RuntimeError(f"Google rechazó el código: {r.status_code} {r.text[:200]}")
            data = r.json()
            _save_token({
                "access_token": data["access_token"],
                "refresh_token": data.get("refresh_token", ""),
                "expiry": datetime.now(timezone.utc).timestamp() + data.get("expires_in", 3599),
                "scope": data.get("scope", SCOPE),
            })
            _pending["done"] = True
        except Exception as exc:  # noqa: BLE001
            _pending["error"] = str(exc)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            code = (q.get("code") or [""])[0]
            err = (q.get("error") or [""])[0]
            body = ("<h2>KRK-9: autorización recibida</h2><p>Ya puedes cerrar esta pestaña.</p>"
                    if code else f"<h2>KRK-9: no se autorizó</h2><p>{err or 'sin código'}</p>")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode())
            if code:
                on_code(code)
                threading.Thread(target=self.server.shutdown, daemon=True).start()

        def log_message(self, *args):
            pass

    def serve() -> None:
        try:
            srv = HTTPServer(("127.0.0.1", REDIRECT_PORT), Handler)
            srv.timeout = 300
            srv.serve_forever()
            srv.server_close()
        except Exception as exc:  # noqa: BLE001
            _pending["error"] = f"No se pudo escuchar en el puerto {REDIRECT_PORT}: {exc}"

    t = threading.Thread(target=serve, daemon=True)
    _pending["thread"] = t
    t.start()
    return {"ok": True, "url": url}


def disconnect() -> Dict[str, Any]:
    if TOKEN_PATH.exists():
        TOKEN_PATH.unlink()
    return {"ok": True}


def _api_get(path: str, params: Optional[dict] = None) -> dict:
    r = requests.get(f"{CAL_API}{path}", params=params or {},
                     headers={"Authorization": f"Bearer {_access_token()}"}, timeout=25)
    if r.status_code == 401:
        raise RuntimeError("Token de Calendar inválido. Vuelve a conectar.")
    if r.status_code != 200:
        raise RuntimeError(f"Calendar API {r.status_code}: {r.text[:200]}")
    return r.json()


def _api_post(path: str, body: dict) -> dict:
    r = requests.post(f"{CAL_API}{path}", json=body,
                      headers={"Authorization": f"Bearer {_access_token()}"}, timeout=25)
    if r.status_code == 401:
        raise RuntimeError("Token de Calendar inválido. Vuelve a conectar.")
    if r.status_code == 403:
        raise RuntimeError(
            "Calendar está conectado solo para lectura. Desconecta y vuelve a "
            "conectar en /calendar para permitir crear eventos.")
    if r.status_code not in (200, 201):
        raise RuntimeError(f"Calendar API {r.status_code}: {r.text[:200]}")
    return r.json()


def create_event(title: str, start: str, end: str, description: str = "",
                 calendar_id: str = "primary", all_day: bool = False) -> Dict[str, Any]:
    """Crea un evento. start/end en ISO ('2026-12-21T10:00') o fecha ('2026-12-21')."""
    if all_day or (len(start) == 10 and len(end) == 10):
        body = {"summary": title, "description": description,
                "start": {"date": start[:10]}, "end": {"date": end[:10]}}
    else:
        def iso(s: str) -> str:
            return s if len(s) > 16 else s + ":00"
        body = {"summary": title, "description": description,
                "start": {"dateTime": iso(start), "timeZone": _TZ},
                "end": {"dateTime": iso(end), "timeZone": _TZ}}
    data = _api_post(f"/calendars/{urllib.parse.quote(calendar_id)}/events", body)
    return {"id": data.get("id"), "title": data.get("summary"),
            "link": data.get("htmlLink", ""), "start": start, "end": end}


def list_calendars() -> List[Dict[str, str]]:
    data = _api_get("/users/me/calendarList")
    return [{"id": c["id"], "name": c.get("summary", c["id"]),
             "color": c.get("backgroundColor", ""),
             "primary": bool(c.get("primary"))} for c in data.get("items", [])]


def list_events(time_min: str, time_max: str, calendar_id: str = "primary",
                max_results: int = 100) -> List[Dict[str, Any]]:
    data = _api_get(f"/calendars/{urllib.parse.quote(calendar_id)}/events", {
        "timeMin": time_min, "timeMax": time_max, "singleEvents": "true",
        "orderBy": "startTime", "maxResults": str(max_results),
    })
    out = []
    for e in data.get("items", []):
        start = (e.get("start") or {}).get("dateTime") or (e.get("start") or {}).get("date") or ""
        end = (e.get("end") or {}).get("dateTime") or (e.get("end") or {}).get("date") or ""
        out.append({
            "id": e.get("id"), "title": e.get("summary", "(sin título)"),
            "start": start, "end": end, "all_day": bool((e.get("start") or {}).get("date")),
            "location": e.get("location", ""), "description": (e.get("description") or "")[:2000],
            "status": e.get("status", ""),
        })
    return out
