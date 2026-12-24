"""Correos: Gmail a través de himalaya (IMAP/SMTP ya configurados).

No pide contraseñas: reutiliza el perfil `gmail` de ~/.config/himalaya.
"""
from __future__ import annotations

import json
import shlex
import shutil
import subprocess
from typing import Any, Dict, List, Optional

HIMALAYA = shutil.which("himalaya") or "/home/vaclav/.local/bin/himalaya"
ACCOUNT = "gmail"
_TIMEOUT = 60


def available() -> bool:
    return bool(HIMALAYA) and subprocess.run([HIMALAYA, "--version"], capture_output=True).returncode == 0


def _run(args: List[str], timeout: int = _TIMEOUT) -> subprocess.CompletedProcess:
    # himalaya exige la cuenta ANTES de la consulta: <cmd> <sub> -a gmail <flags/query>
    full = [HIMALAYA, *args[:2], "-a", ACCOUNT, *args[2:]]
    return subprocess.run(full, capture_output=True, text=True, timeout=timeout)


def list_mailboxes() -> List[str]:
    # himalaya v2: `mailbox list --json` (el viejo `folder list` ya no existe)
    proc = subprocess.run([HIMALAYA, "mailbox", "list", "-a", ACCOUNT, "--json"],
                          capture_output=True, text=True, timeout=_TIMEOUT)
    if proc.returncode != 0:
        return []
    try:
        data = json.loads(proc.stdout[proc.stdout.find("{"):])
    except ValueError:
        return []
    return [m.get("id") or m.get("name") for m in data.get("mailboxes", []) if (m.get("id") or m.get("name"))]


def list_envelopes(mailbox: str = "inbox", page_size: int = 25, page: int = 1,
                   query: str = "") -> List[Dict[str, Any]]:
    args: List[str] = ["envelope", "list" if not query else "search", "-m", mailbox,
                       "-s", str(max(1, min(page_size, 100))), "-p", str(max(1, page)), "--json"]
    if query:
        args.extend(shlex.split(query))
    proc = _run(args)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "himalaya falló").strip()[:300])
    text = proc.stdout.strip()
    start = text.find("{")
    data = json.loads(text[start:]) if start >= 0 else {"envelopes": []}
    out = []
    for e in data.get("envelopes", []):
        frm = (e.get("from") or [{}])[0]
        out.append({
            "id": e.get("id"),
            "subject": e.get("subject") or "(sin asunto)",
            "from": f"{frm.get('name') or ''} <{frm.get('email') or ''}>".strip(),
            "date": e.get("date") or "",
            "unread": not (e.get("flags") or []),
            "size": e.get("size") or 0,
        })
    return out


def _hdr_value(val: Any) -> str:
    """Convierte un valor de cabecera de himalaya (--json) en texto legible."""
    if isinstance(val, str):
        return val
    if isinstance(val, dict):
        if "Text" in val:
            return str(val["Text"] or "")
        if "DateTime" in val:
            dt = val["DateTime"] or {}
            return f"{dt.get('year')}-{dt.get('month'):02d}-{dt.get('day'):02d} {dt.get('hour'):02d}:{dt.get('minute'):02d}"
        if "Address" in val:
            lst = ((val["Address"] or {}).get("List") or [])
            return ", ".join((a.get("name") or a.get("address") or "") for a in lst if isinstance(a, dict))
        if "Received" in val:
            return "received"
        return json.dumps(val)[:120]
    return str(val)


def _body_text(part: Dict[str, Any]) -> str:
    body = part.get("body")
    if isinstance(body, dict) and "Text" in body:
        return body["Text"] or ""
    return ""


def read_message(msg_id: str, mailbox: str = "inbox") -> Dict[str, Any]:
    proc = _run(["message", "read", "-m", mailbox, str(msg_id), "--json"])
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "himalaya falló").strip()[:300])
    text = proc.stdout.strip()
    start = text.find("{")
    data = json.loads(text[start:]) if start >= 0 else {}
    parts = data.get("parts") or []
    headers: Dict[str, str] = {}
    if parts:
        for h in parts[0].get("headers") or []:
            name = str(h.get("name", "")).lower()
            if name in ("subject", "from", "to", "date"):
                headers[name] = _hdr_value(h.get("value"))
    for idx in data.get("text_body") or []:
        if 0 <= idx < len(parts):
            body = _body_text(parts[idx])
            if body.strip():
                return {"id": str(msg_id), "subject": headers.get("subject", ""),
                        "from": headers.get("from", ""), "date": headers.get("date", ""),
                        "body": body[:20000], "html": False}
    for idx in data.get("html_body") or []:
        if 0 <= idx < len(parts):
            body = _body_text(parts[idx])
            if body.strip():
                return {"id": str(msg_id), "subject": headers.get("subject", ""),
                        "from": headers.get("from", ""), "date": headers.get("date", ""),
                        "body": body[:20000], "html": True}
    return {"id": str(msg_id), "subject": headers.get("subject", ""), "from": headers.get("from", ""),
            "date": headers.get("date", ""), "body": "(sin texto legible: solo adjuntos o HTML)",
            "html": False}
