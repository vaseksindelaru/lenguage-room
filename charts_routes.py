"""Página Charts: cotizaciones de valores y su relación con IBBEX.

- /charts                        página (canvas puro, sin librerías externas)
- /api/charts/quote              proxy del histórico de Yahoo Finance (con caché)
- /api/charts/symbols            lista de valores guardada (GET/POST/DELETE)
- /api/charts/to-ibbex           envía el gráfico como fuente a un subproyecto de IBBEX
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List

from aiohttp import web

CHARTS_HTML = Path(__file__).parent / "charts_page.html"
CHARTS_STATE = Path.home() / ".english-bot" / "charts.json"
YAHOO_HOSTS = (
    "https://query2.finance.yahoo.com/v8/finance/chart/{symbol}",
    "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
)
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
HEADERS = {"User-Agent": UA, "Accept": "application/json, text/plain, */*",
           "Accept-Language": "en-US,en;q=0.9"}
CACHE_TTL = 300  # segundos
CACHE_FILE = Path.home() / ".english-bot" / "charts_cache.json"
YAHOO_429_COOLDOWN = 90  # segundos sin reintentar si Yahoo responde 429
_cache: Dict[str, tuple[float, dict]] = {}
_yahoo_cooldown_until: float = 0.0

DEFAULT_SYMBOLS: List[Dict[str, str]] = [
    {"symbol": "IBM", "name": "IBM"},
]


def _load_symbols() -> List[Dict[str, str]]:
    if CHARTS_STATE.exists():
        try:
            data = json.loads(CHARTS_STATE.read_text(encoding="utf-8"))
            syms = data.get("symbols")
            if isinstance(syms, list) and syms:
                return syms
        except Exception:
            pass
    return [dict(s) for s in DEFAULT_SYMBOLS]


def _save_symbols(symbols: List[Dict[str, str]]) -> None:
    CHARTS_STATE.parent.mkdir(parents=True, exist_ok=True)
    CHARTS_STATE.write_text(json.dumps({"symbols": symbols}, ensure_ascii=False, indent=2), encoding="utf-8")


def _is_429(err: Any) -> bool:
    code = getattr(err, "code", None)
    return code == 429 or "429" in str(err)


def _read_disk_cache(key: str) -> dict | None:
    if not CACHE_FILE.exists():
        return None
    try:
        disk = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        val = disk.get(key)
        return val if isinstance(val, dict) else None
    except Exception:
        return None


def _fallback_from_cache(symbol: str, range_: str, interval: str) -> dict | None:
    """Si Yahoo limita, sirve lo que haya en caché para ese valor.

    Primero la clave exacta; si no, otra temporalidad del mismo símbolo
    (se recorta a la ventana pedida). Se marca stale_cache/approx_range.
    """
    exact = _read_disk_cache(f"{symbol}|{range_}|{interval}")
    if exact is not None:
        return {**exact, "stale_cache": True}
    if not CACHE_FILE.exists():
        return None
    try:
        disk = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None
    candidates = {k: v for k, v in disk.items()
                  if k.startswith(f"{symbol}|") and isinstance(v, dict) and v.get("close")}
    if interval in ("60m", "15m"):
        # Los datos diarios no representan una ventana de horas: no se sirven como si lo fueran.
        candidates = {k: v for k, v in candidates.items() if k.endswith(f"|{interval}")}
    if not candidates:
        return None
    # Preferir la temporalidad más larga (más datos) y recortar a la ventana
    key = max(candidates, key=lambda k: len(candidates[k].get("close") or []))
    data = dict(candidates[key])
    want = {"1d": 7, "5d": 5, "1mo": 22, "3mo": 64, "6mo": 128, "1y": 252, "5y": 260, "max": 10**9}.get(range_, 22)
    n = len(data.get("close") or [])
    if n > want:
        for f in ("time", "open", "high", "low", "close", "volume"):
            if isinstance(data.get(f), list):
                data[f] = data[f][-want:]
    data["stale_cache"] = True
    data["approx_range"] = True
    data["cached_range"] = key.split("|", 1)[1]
    return data


def _fetch_quote(
    symbol: str,
    range_: str,
    interval: str,
    *,
    max_attempts: int = 2,
    timeout: int = 8,
    fail_fast_429: bool = False,
) -> dict:
    """Obtiene histórico/precio de Yahoo Finance respetando caché y 429."""
    global _yahoo_cooldown_until
    key = f"{symbol}|{range_}|{interval}"
    now = time.time()
    hit = _cache.get(key)
    if hit and now - hit[0] < CACHE_TTL:
        return hit[1]
    if fail_fast_429 and now < _yahoo_cooldown_until:
        cached = _read_disk_cache(key)
        if cached is not None:
            return {**cached, "stale_cache": True}
        wait_s = max(1, int(_yahoo_cooldown_until - now))
        raise ValueError(f"Yahoo Finance 429 en cooldown ({wait_s}s restantes); sin caché previa")
    qs = "?" + urllib.parse.urlencode({"range": range_, "interval": interval})
    raw, last_err = None, None
    attempts = max(1, int(max_attempts))
    for attempt in range(attempts):
        host = YAHOO_HOSTS[attempt % len(YAHOO_HOSTS)]
        url = host.format(symbol=urllib.parse.quote(symbol)) + qs
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            break
        except Exception as e:  # 429 / red: se espera y se reintenta (o sale rápido)
            last_err = e
            if _is_429(e):
                _yahoo_cooldown_until = time.time() + YAHOO_429_COOLDOWN
                if fail_fast_429:
                    break
            if attempt + 1 < attempts:
                time.sleep(1.5 * (attempt + 1))
    if raw is None:
        # Yahoo limita: probar el endpoint ligero "spark" (solo si no estamos en fail-fast 429)
        if not (fail_fast_429 and _is_429(last_err)):
            try:
                spark_url = ("https://query1.finance.yahoo.com/v7/finance/spark?"
                             + urllib.parse.urlencode({"symbols": symbol, "range": range_, "interval": interval}))
                req = urllib.request.Request(spark_url, headers=HEADERS)
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    spark = json.loads(resp.read().decode("utf-8"))
                res = ((spark.get("spark") or {}).get("result") or [])[0]
                resp0 = (res.get("response") or [])[0]
                meta = resp0.get("meta") or {}
                ts = resp0.get("timestamp") or []
                closes = resp0.get("indicators", {}).get("quote", [{}])[0].get("close") or []
                data = {
                    "symbol": meta.get("symbol", symbol), "currency": meta.get("currency", "USD"),
                    "exchange": meta.get("fullExchangeName", ""),
                    "name": meta.get("shortName") or meta.get("symbol") or symbol,
                    "price": meta.get("regularMarketPrice"), "prev": None,
                    "time": ts, "open": closes, "high": closes, "low": closes,
                    "close": closes, "volume": [None] * len(closes), "partial": True,
                }
                _cache[key] = (time.time(), data)
                return data
            except Exception as e:
                if _is_429(e):
                    _yahoo_cooldown_until = time.time() + YAHOO_429_COOLDOWN
                    last_err = e
        # Última salida: servir la caché en disco aunque esté vieja o de otra
        # temporalidad (Yahoo limita con frecuencia las descargas en vivo).
        cached = _fallback_from_cache(symbol, range_, interval)
        if cached is not None:
            return cached
        wait_s = max(1, int(_yahoo_cooldown_until - time.time())) if _yahoo_cooldown_until else 0
        extra = f" (reintenta en {wait_s}s)" if wait_s > 0 else ""
        raise ValueError(f"Yahoo Finance no responde: {last_err}{extra}")
    result = (raw.get("chart") or {}).get("result") or []
    if not result:
        raise ValueError((raw.get("chart") or {}).get("error") or "sin datos")
    r = result[0]
    meta = r.get("meta") or {}
    ts = r.get("timestamp") or []
    q = ((r.get("indicators") or {}).get("quote") or [{}])[0]
    data = {
        "symbol": meta.get("symbol", symbol),
        "currency": meta.get("currency", "USD"),
        "exchange": meta.get("fullExchangeName", ""),
        "name": meta.get("shortName") or meta.get("symbol") or symbol,
        "price": meta.get("regularMarketPrice"),
        "prev": meta.get("chartPreviousClose"),
        "time": ts,
        "open": q.get("open") or [],
        "high": q.get("high") or [],
        "low": q.get("low") or [],
        "close": q.get("close") or [],
        "volume": q.get("volume") or [],
    }
    _cache[key] = (time.time(), data)
    try:
        disk = json.loads(CACHE_FILE.read_text(encoding="utf-8")) if CACHE_FILE.exists() else {}
        disk[key] = data
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        CACHE_FILE.write_text(json.dumps(disk, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return data


async def charts_page_handler(request: web.Request) -> web.StreamResponse:
    return web.FileResponse(CHARTS_HTML)


async def charts_quote_handler(request: web.Request) -> web.Response:
    symbol = (request.query.get("symbol") or "IBM").strip().upper()
    range_ = request.query.get("range") or "1mo"
    interval = request.query.get("interval") or "1d"
    if range_ not in {"1d", "5d", "1mo", "3mo", "6mo", "1y", "5y", "max"}:
        range_ = "1mo"
    if interval not in {"1d", "1wk", "1mo", "60m", "15m"}:  # 4h se agrega en el cliente
        interval = "1d"
    if not symbol.replace(".", "").replace("-", "").isalnum():
        return web.json_response({"error": "símbolo inválido"}, status=400)
    from aiohttp import web as _web
    loop = request.loop
    try:
        # _fetch_quote hace urllib bloqueante (reintentos + esperas): en un hilo.
        data = await loop.run_in_executor(
            None, lambda: _fetch_quote(symbol, range_, interval, fail_fast_429=True))
        return _web.json_response({"ok": True, "data": data})
    except Exception as e:  # noqa: BLE001 - se informa al cliente
        return _web.json_response({"error": str(e)}, status=502)


async def charts_symbols_handler(request: web.Request) -> web.Response:
    if request.method == "GET":
        return web.json_response({"ok": True, "symbols": _load_symbols()})
    body = await request.json()
    sym = (body.get("symbol") or "").strip().upper()
    name = (body.get("name") or "").strip()
    if not sym or not sym.replace(".", "").replace("-", "").isalnum():
        return web.json_response({"error": "símbolo inválido"}, status=400)
    symbols = _load_symbols()
    if body.get("delete"):
        symbols = [s for s in symbols if s.get("symbol") != sym]
    else:
        if not any(s.get("symbol") == sym for s in symbols):
            symbols.append({"symbol": sym, "name": name or sym})
    _save_symbols(symbols)
    return web.json_response({"ok": True, "symbols": symbols})


async def charts_to_ibbex_handler(request: web.Request) -> web.Response:
    """Guarda el gráfico (resumen numérico) como fuente de un subproyecto IBBEX."""
    import ideas_store
    body = await request.json()
    project_id = (body.get("project_id") or "ib").strip()
    sub_id = (body.get("sub_id") or "").strip()
    symbol = (body.get("symbol") or "").strip().upper()
    range_ = body.get("range") or "1mo"
    if not sub_id or not symbol:
        return web.json_response({"error": "Faltan subproyecto o símbolo"}, status=400)
    try:
        d = _fetch_quote(symbol, range_, "1d")
    except Exception as e:  # noqa: BLE001
        return web.json_response({"error": str(e)}, status=502)
    closes = [c for c in d["close"] if c is not None]
    if not closes:
        return web.json_response({"error": "sin precios"}, status=502)
    first, last = closes[0], closes[-1]
    pct = (last - first) / first * 100 if first else 0
    hi, lo = max(closes), min(closes)
    note = (body.get("note") or "").strip()
    lines = [
        f"# Gráfico {d['symbol']} ({d['name']}) · {range_}",
        "",
        f"- Fuente: Yahoo Finance ({d['exchange']}), {d['currency']}",
        f"- Último precio: {last:.2f} {d['currency']}",
        f"- Primer cierre del periodo: {first:.2f}",
        f"- Variación del periodo: {pct:+.2f} %",
        f"- Máximo / mínimo del periodo: {hi:.2f} / {lo:.2f}",
        f"- Cierres: {', '.join(f'{c:.2f}' for c in closes[-40:])}",
    ]
    if note:
        lines += ["", "## Nota del Operador", note]
    content = "\n".join(lines)
    try:
        source = ideas_store.add_subproject_source(
            project_id, sub_id, name=f"chart-{d['symbol']}-{range_}.md",
            source_type="note", content=content)
        return web.json_response({"ok": True, "source": source})
    except KeyError as e:
        return web.json_response({"error": str(e)}, status=404)
    except Exception as e:  # noqa: BLE001
        return web.json_response({"error": str(e)}, status=500)


def register_charts_routes(app, cors=None) -> None:
    routes = [
        app.router.add_get("/charts", charts_page_handler),
        app.router.add_get("/api/charts/quote", charts_quote_handler),
        app.router.add_get("/api/charts/symbols", charts_symbols_handler),
        app.router.add_post("/api/charts/symbols", charts_symbols_handler),
        app.router.add_post("/api/charts/to-ibbex", charts_to_ibbex_handler),
    ]
    if cors is not None:
        for r in routes:
            cors.add(r)
