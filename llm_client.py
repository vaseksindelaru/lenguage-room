"""LLM client router for news briefing — zero discord dependency."""
import asyncio
import json
import os
import re
import logging
from openai import OpenAI, APIStatusError

logger = logging.getLogger("krk-9")

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_THINK_OPEN_RE = re.compile(r"<think>.*$", re.DOTALL | re.IGNORECASE)


def _clean_llm_text(text: str | None) -> str:
    if not text:
        return ""
    cleaned = _THINK_BLOCK_RE.sub("", text)
    cleaned = _THINK_OPEN_RE.sub("", cleaned)
    return cleaned.strip()

LLM_CLIENTS = []


def _init_llm_clients():
    """Initialize LLM clients for all providers in fallback order."""
    clients = []

    # 1. Cerebras
    cerebras_key = os.getenv("CEREBRAS_API_KEY")
    if cerebras_key:
        clients.append({
            "name": "cerebras",
            "client": OpenAI(api_key=cerebras_key, base_url="https://api.cerebras.ai/v1", max_retries=0),
            "model": "gpt-oss-120b",
            "timeout": 15,
            "type": "openai_compatible",
        })

    # 2. Groq
    groq_key = os.getenv("GROQ_API_KEY")
    if groq_key:
        clients.append({
            "name": "groq",
            "client": OpenAI(api_key=groq_key, base_url="https://api.groq.com/openai/v1", max_retries=0),
            "model": "llama-3.1-8b-instant",
            "timeout": 15,
            "type": "openai_compatible",
        })

    # 3. OpenRouter
    openrouter_key = os.getenv("OPENROUTER_API_KEY")
    if openrouter_key:
        openrouter_model = os.getenv("OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free")
        clients.append({
            "name": "openrouter",
            "client": OpenAI(api_key=openrouter_key, base_url="https://openrouter.ai/api/v1", max_retries=0),
            "model": openrouter_model,
            "timeout": 30,
            "type": "openai_compatible",
        })

    # 4. SubQ Savant (OpenAI-compatible, early access)
    subq_key = os.getenv("SUBQ_API_KEY")
    if subq_key:
        clients.append({
            "name": "subq",
            "client": OpenAI(api_key=subq_key, base_url="https://api.subq.ai/v1", max_retries=0),
            "model": "subq-savant-1.4",
            "timeout": 60,
            "type": "openai_compatible",
            # SubQ solo acepta temperature=1 (400 si no): se fija en la llamada.
            "temperature_override": 1.0,
            # Razona antes de responder: necesita margen de tokens.
            "reasoning_model": True,
        })

    # 5. Ollama local (native endpoint) — solo si tiene modelos de verdad
    #    (si no, da 404 y tapa el error real del último proveedor bueno).
    _ollama_url = os.getenv("OLLAMA_URL", "http://localhost:11434")
    try:
        import urllib.request
        with urllib.request.urlopen(f"{_ollama_url}/api/tags", timeout=2) as _resp:
            _ollama_models = [m.get("name") for m in json.loads(_resp.read()).get("models") or [] if m.get("name")]
    except Exception:
        _ollama_models = []
    _has_ollama_models = bool(_ollama_models)
    if _has_ollama_models:
        # Usar el primer modelo instalado de verdad: un nombre fijo da 404
        # cuando ese modelo no está descargado.
        clients.append({
            "name": "ollama_local",
            "client": None,
            "model": os.getenv("OLLAMA_MODEL") or _ollama_models[0],
            "timeout": 120,
            "type": "ollama_native",
            "url": f"{_ollama_url}/api/chat",
        })

    # SubQ Savant primero: es el mismo modelo que usa el asistente de Hermes.
    # Los demás (Cerebras, Groq, OpenRouter) quedan como respaldo, y Ollama al final.
    order = {"subq": 0, "cerebras": 1, "groq": 2, "openrouter": 3, "ollama_local": 4}
    clients.sort(key=lambda c: order.get(c["name"], 9))
    return clients


LLM_CLIENTS = _init_llm_clients()


async def _call_ollama_native(messages, model, temperature, max_tokens, timeout, url):
    """Call Ollama native /api/chat endpoint."""
    import httpx
    if not messages:
        return ""
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"temperature": temperature, "num_predict": max_tokens},
    }
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, json=payload)
    resp.raise_for_status()
    data = resp.json()
    return data.get("message", {}).get("content", "")


async def call_openrouter(messages, system="", temperature=0.8,
                          provider_override=None, model_override=None, max_tokens=500) -> str:
    """Router con fallback automático: Cerebras → Groq → OpenRouter → SubQ → Ollama local.

    Si provider_override se establece, intenta ese proveedor primero.
    Devuelve el texto generado o None si todo falla.
    """
    payload_messages = []
    if system:
        payload_messages.append({"role": "system", "content": system})
    payload_messages.extend(messages)

    # Build provider list: if override is set, try it first
    providers_to_try = list(LLM_CLIENTS)
    if provider_override:
        override_name = provider_override.replace("ollama", "ollama_local") if provider_override == "ollama" else provider_override
        override_client = next((p for p in LLM_CLIENTS if p["name"] == override_name), None)
        if override_client:
            override_entry = dict(override_client)
            if model_override:
                override_entry["model"] = model_override
            providers_to_try = [override_entry] + [p for p in LLM_CLIENTS if p["name"] != override_name]
            logger.info(f"🎯 LLM override: trying {provider_override}/{model_override or override_entry['model']} first")

    last_error = None
    for provider in providers_to_try:
        finish_reason = None
        try:
            if provider["type"] == "ollama_native":
                raw = await _call_ollama_native(
                    messages=payload_messages,
                    model=provider["model"],
                    temperature=temperature,
                    max_tokens=max_tokens,
                    timeout=provider.get("timeout", 120),
                    url=provider["url"],
                )
            else:
                resp = await asyncio.to_thread(
                    provider["client"].chat.completions.create,
                    model=provider["model"],
                    messages=payload_messages,
                    temperature=provider.get("temperature_override", temperature),
                    max_tokens=max_tokens,
                    timeout=provider.get("timeout", 15),
                )
                raw = resp.choices[0].message.content
                finish_reason = getattr(resp.choices[0], "finish_reason", None)

            content = _clean_llm_text(raw)
            if not content:
                if provider.get("reasoning_model") and max_tokens < 4000:
                    # El modelo razona antes de escribir: con poco margen la respuesta
                    # llega vacía (finish_reason=length o None). Reintentar con más espacio.
                    logger.warning(f"⚠️ {provider['name']} devolvió vacío (finish_reason={finish_reason}); "
                                   f"reintento con max_tokens=4000")
                    try:
                        retry = await asyncio.to_thread(
                            provider["client"].chat.completions.create,
                            model=provider["model"],
                            messages=payload_messages,
                            temperature=provider.get("temperature_override", temperature),
                            max_tokens=4000,
                            timeout=provider.get("timeout", 60),
                        )
                        content = _clean_llm_text(retry.choices[0].message.content)
                    except Exception as e2:  # noqa: BLE001
                        last_error = e2
                        logger.warning(f"⚠️ {provider['name']} falló en el reintento: {e2}")
                        continue
                    if content:
                        logger.info(f"✅ LLM response from {provider['name']} ({provider['model']}) tras reintento")
                        return content
                last_error = last_error or f"{provider['name']}: respuesta vacía (finish_reason={finish_reason})"
                logger.warning(f"⚠️ {provider['name']} returned empty content, trying next...")
                continue

            logger.info(f"✅ LLM response from {provider['name']} ({provider['model']})")
            return content

        except Exception as e:
            last_error = e
            if provider["type"] == "openai_compatible":
                status_code = getattr(e, "status_code", None)
                msg = str(e)
                if status_code == 429:
                    logger.warning(f"⚠️ {provider['name']} rate limited (429), trying next...")
                    continue
                # Algunos modelos (p.ej. SubQ) rechazan temperature != 1:
                # reintentar una vez sin temperatura antes de pasar al siguiente.
                if status_code == 400 and "temperature" in msg and not provider.get("_retried_no_temp"):
                    provider["_retried_no_temp"] = True
                    try:
                        resp = await asyncio.to_thread(
                            provider["client"].chat.completions.create,
                            model=provider["model"],
                            messages=payload_messages,
                            max_tokens=max_tokens,
                            timeout=provider.get("timeout", 15),
                        )
                        content = _clean_llm_text(resp.choices[0].message.content)
                        if content:
                            logger.info(f"✅ {provider['name']} respondió sin temperature")
                            return content
                    except Exception as e2:
                        last_error = e2
                        logger.warning(f"⚠️ {provider['name']} también falló sin temperature: {e2}")
                        continue
            logger.warning(f"⚠️ {provider['name']} exception: {e}")
            continue

    logger.error(f"❌ ALL LLM PROVIDERS FAILED. Last error: {last_error}")
    return None


async def call_openrouter_meta(
    messages,
    system="",
    temperature=0.7,
    provider_override=None,
    model_override=None,
    max_tokens=280,
) -> dict:
    """Igual que call_openrouter(), pero devuelve metadatos del proveedor real y latencia.

    Retorno en éxito:
      {"ok": True, "text": str, "provider": str, "model": str, "latency_ms": int, "error": None}
    Retorno si todos fallan:
      {"ok": False, "text": "", "provider": "local", "model": None, "latency_ms": int, "error": str}
    """
    import time

    started = time.monotonic()
    payload_messages = []
    if system:
        payload_messages.append({"role": "system", "content": system})
    payload_messages.extend(messages)

    providers_to_try = list(LLM_CLIENTS)
    if provider_override:
        override_name = (
            provider_override.replace("ollama", "ollama_local")
            if provider_override == "ollama"
            else provider_override
        )
        override_client = next((p for p in LLM_CLIENTS if p["name"] == override_name), None)
        if override_client:
            override_entry = dict(override_client)
            if model_override:
                override_entry["model"] = model_override
            providers_to_try = [override_entry] + [p for p in LLM_CLIENTS if p["name"] != override_name]
            logger.info(
                f"🎯 LLM override: trying {provider_override}/{model_override or override_entry['model']} first"
            )

    last_error = None
    for provider in providers_to_try:
        finish_reason = None
        try:
            if provider["type"] == "ollama_native":
                raw = await _call_ollama_native(
                    messages=payload_messages,
                    model=provider["model"],
                    temperature=temperature,
                    max_tokens=max_tokens,
                    timeout=provider.get("timeout", 120),
                    url=provider["url"],
                )
            else:
                resp = await asyncio.to_thread(
                    provider["client"].chat.completions.create,
                    model=provider["model"],
                    messages=payload_messages,
                    temperature=provider.get("temperature_override", temperature),
                    max_tokens=max_tokens,
                    timeout=provider.get("timeout", 15),
                )
                raw = resp.choices[0].message.content

            content = _clean_llm_text(raw)
            if not content:
                logger.warning(f"⚠️ {provider['name']} returned empty content, trying next...")
                continue

            elapsed_ms = int((time.monotonic() - started) * 1000)
            logger.info(f"✅ LLM response from {provider['name']} ({provider['model']}) in {elapsed_ms}ms")
            return {
                "ok": True,
                "text": content,
                "provider": provider["name"],
                "model": provider["model"],
                "latency_ms": elapsed_ms,
                "error": None,
            }

        except Exception as e:
            last_error = e
            if provider["type"] == "openai_compatible":
                status_code = getattr(e, "status_code", None)
                msg = str(e)
                if status_code == 429:
                    logger.warning(f"⚠️ {provider['name']} rate limited (429), trying next...")
                    continue
                if status_code == 400 and "temperature" in msg and not provider.get("_retried_no_temp"):
                    provider["_retried_no_temp"] = True
                    try:
                        resp = await asyncio.to_thread(
                            provider["client"].chat.completions.create,
                            model=provider["model"],
                            messages=payload_messages,
                            max_tokens=max_tokens,
                            timeout=provider.get("timeout", 15),
                        )
                        content = _clean_llm_text(resp.choices[0].message.content)
                        if content:
                            elapsed_ms = int((time.monotonic() - started) * 1000)
                            logger.info(f"✅ {provider['name']} respondió sin temperature in {elapsed_ms}ms")
                            return {
                                "ok": True,
                                "text": content,
                                "provider": provider["name"],
                                "model": provider["model"],
                                "latency_ms": elapsed_ms,
                                "error": None,
                            }
                    except Exception as e2:
                        last_error = e2
                        logger.warning(f"⚠️ {provider['name']} también falló sin temperature: {e2}")
                        continue
            logger.warning(f"⚠️ {provider['name']} exception: {e}")
            continue

    elapsed_ms = int((time.monotonic() - started) * 1000)
    logger.error(f"❌ ALL LLM PROVIDERS FAILED. Last error: {last_error}")
    return {
        "ok": False,
        "text": "",
        "provider": "local",
        "model": None,
        "latency_ms": elapsed_ms,
        "error": str(last_error) if last_error else "No LLM provider available",
    }