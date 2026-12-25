"""
helminth.providers -- streaming provider adapters.

Every adapter exposes:
  stream_chat(provider, api_key, model, messages, tools, custom_url) -> Iterator[dict]

Each yielded dict is one of:
  {"type": "token",    "text": str}
  {"type": "tool_call","id": str, "name": str, "arguments": str}
  {"type": "usage",    "prompt": int, "completion": int}
  {"type": "done"}
  {"type": "error",    "message": str}
"""

import ipaddress
import json
import re
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator
from urllib.parse import urlparse

import requests

_SECRET_PATTERNS = [
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-+/=]{8,}", re.IGNORECASE),
    re.compile(r"((?:x-api-key|x-goog-api-key|authorization)\s*[:=]\s*)([^\s,;\"']{6,})", re.IGNORECASE),
    re.compile(r"\b(sk-(?:or-|ant-|proj-)?)[A-Za-z0-9._\-+/=]{6,}\b"),
    re.compile(r"\b(sk_(?:live|test)_)[A-Za-z0-9._\-]{6,}\b"),
    re.compile(r"\b(AIza)[0-9A-Za-z_\-]{20,}\b"),
    re.compile(r"\b(ghp_|github_pat_)[0-9A-Za-z_]{16,}\b"),
    re.compile(r"\b(gsk_|xai-|csk-|pplx-|fw_|r8_)[A-Za-z0-9._\-]{12,}\b"),
    re.compile(r'("(?:api_key|apiKey|api-key|access_token|token)"\s*:\s*")[^"]{6,}(")', re.IGNORECASE),
    re.compile(r"([?&](?:api_key|key|token|access_token)=)[^&\s\"']{6,}", re.IGNORECASE),
    re.compile(r"\b([A-Z][A-Z0-9_]*(?:API_KEY|TOKEN|SECRET)=)([^\s\"']{6,})"),
]


def redact_secrets(text: str) -> str:
    """Redact API key / bearer token patterns from log and error text."""
    if not text:
        return text
    redacted = text
    for pat in _SECRET_PATTERNS:
        if pat.groups == 2 and pat.pattern.startswith('("'):
            redacted = pat.sub(r"\1[REDACTED]\2", redacted)
        else:
            redacted = pat.sub(r"\1[REDACTED]", redacted)
    return redacted


def _strip_url_query(url: str) -> str:
    """Return URL without query string or fragment so secrets aren't cached."""
    parsed = urlparse(url)
    return parsed._replace(query="", fragment="").geturl()

LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
BLOCKED_METADATA_HOSTS = {"169.254.169.254", "metadata.google.internal", "metadata.goog"}
MAX_DEBUG_LOG_BYTES = 5 * 1024 * 1024
MAX_RETRY_AFTER_SECONDS = 120


def validate_custom_url(url: str) -> str:
    """Validate a user-supplied custom endpoint URL.

    Requires https:// for remote hosts; allows http:// only for loopback addresses
    (e.g., local Ollama/vLLM servers). Blocks control chars/whitespace, embedded
    credentials, link-local IPs (including IPv6-mapped IPv4), and cloud metadata hosts.
    """
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("Custom endpoint URL cannot be empty.")
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned):
        raise ValueError("Custom endpoint URL must not contain whitespace or control characters.")
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("https", "http"):
        raise ValueError(f"Unsupported URL scheme '{parsed.scheme}'. Use https://.")
    if not parsed.hostname:
        raise ValueError("Custom endpoint URL must include a hostname.")
    if parsed.username or parsed.password:
        raise ValueError("Custom endpoint URL must not contain embedded credentials.")

    host = parsed.hostname.lower().rstrip(".")
    if host in BLOCKED_METADATA_HOSTS:
        raise ValueError(f"Refusing cloud metadata endpoint host '{host}'.")

    is_loopback = host in LOOPBACK_HOSTS
    try:
        ip = ipaddress.ip_address(host)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if ip.is_link_local or str(ip) in BLOCKED_METADATA_HOSTS:
            raise ValueError(f"Refusing link-local/metadata endpoint IP '{host}'.")
        if ip.is_loopback:
            is_loopback = True
    except ValueError as e:
        if "Refusing" in str(e):
            raise

    if parsed.scheme == "http" and not is_loopback:
        raise ValueError(
            "Plain HTTP custom endpoints are only allowed for localhost/127.0.0.1/::1. "
            "Use https:// for remote endpoints to protect your API key."
        )
    return cleaned

# Models that require Nemotron force_nonempty_content workaround
NEMOTRON_MODELS = ("nvidia/nemotron",)
DEBUG_LOG = Path.home() / ".helminth" / "debug.log"
MODEL_CACHE_DIR = Path.home() / ".helminth" / "model_cache"
MODEL_CACHE_TTL_SECONDS = 6 * 60 * 60


# --- Helpers -----------------------------------------------------------------

def _iter_sse(response: requests.Response, raw_lines: list[str] | None = None) -> Iterator[dict]:
    """Yield parsed data dicts from an SSE stream."""
    for raw in response.iter_lines():
        if not raw:
            continue
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="replace")
        if raw_lines is not None and len(raw_lines) < 200:
            raw_lines.append(raw)
        if raw.startswith("data:"):
            payload = raw[5:].strip()
            if payload == "[DONE]":
                return
            try:
                yield json.loads(payload)
            except json.JSONDecodeError:
                pass


def _accumulate_tool_calls(tool_call_chunks: dict, delta_tcs: list):
    """Merge streaming tool-call delta chunks into accumulator dict."""
    for tc_delta in delta_tcs:
        idx = tc_delta.get("index", 0)
        if idx not in tool_call_chunks:
            tool_call_chunks[idx] = {
                "id": tc_delta.get("id", ""),
                "name": tc_delta.get("function", {}).get("name", ""),
                "arguments": "",
            }
        fn = tc_delta.get("function", {})
        if fn.get("name") and not tool_call_chunks[idx]["name"]:
            tool_call_chunks[idx]["name"] = fn["name"]
        if tc_delta.get("id") and not tool_call_chunks[idx]["id"]:
            tool_call_chunks[idx]["id"] = tc_delta["id"]
        tool_call_chunks[idx]["arguments"] += fn.get("arguments", "")


def _append_debug_log(provider: str, model: str, raw_body: str, structured_prefix: str = ""):
    DEBUG_LOG.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if DEBUG_LOG.exists() and DEBUG_LOG.stat().st_size > MAX_DEBUG_LOG_BYTES:
        DEBUG_LOG.write_text("", encoding="utf-8")
    timestamp = datetime.now(timezone.utc).isoformat()
    safe_body = redact_secrets(raw_body)
    with DEBUG_LOG.open("a", encoding="utf-8") as handle:
        if structured_prefix:
            handle.write(f"[{timestamp}] {redact_secrets(structured_prefix)} — {provider}/{model}\n")
        else:
            handle.write(f"[{timestamp}] provider={provider} model={model}\n")
        handle.write(safe_body)
        if not safe_body.endswith("\n"):
            handle.write("\n")
        handle.write("\n")
    try:
        from .config import restrict_file_permissions
        restrict_file_permissions(DEBUG_LOG)
    except Exception:
        pass

def _handle_http_error(e: requests.HTTPError, provider: str, model: str) -> dict:
    response = getattr(e, "response", None)
    raw_text = redact_secrets(response.text if response is not None else str(e))
    
    err_event = {"type": "error", "message": raw_text, "raw_body": raw_text}
    structured_prefix = ""
    
    if response is not None:
        err_event["code"] = response.status_code
        try:
            data = response.json()
            if isinstance(data, list) and len(data) > 0 and isinstance(data[0], dict):
                data = data[0]
            if "error" in data:
                err = data["error"]
                
                # Check for Anthropic format vs OpenRouter format
                metadata = err.get("metadata", {})
                if not isinstance(metadata, dict):
                    metadata = {}
                    
                err_event["provider_error_code"] = metadata.get("provider_error_code") or err.get("type") or err.get("code")
                err_event["limit_source"] = metadata.get("limit_source")
                raw_retry = metadata.get("retry_after_seconds")
                if raw_retry is None and "Retry-After" in response.headers:
                    raw_retry = response.headers["Retry-After"]
                if raw_retry is not None and not isinstance(raw_retry, bool):
                    try:
                        parsed_retry = int(raw_retry)
                        if parsed_retry > 0:
                            err_event["retry_after_seconds"] = min(parsed_retry, MAX_RETRY_AFTER_SECONDS)
                        else:
                            err_event["retry_after_seconds"] = None
                    except (TypeError, ValueError):
                        err_event["retry_after_seconds"] = None
                else:
                    err_event["retry_after_seconds"] = None

                err_event["raw_message"] = redact_secrets(str(metadata.get("raw") or err.get("message") or ""))
                err_event["remedy_hint"] = metadata.get("remedy_hint")
                        
                prefix_parts = [str(response.status_code)]
                if err_event.get("provider_error_code"):
                    prefix_parts.append(str(err_event["provider_error_code"]))
                if err_event.get("limit_source"):
                    prefix_parts.append(f"({err_event['limit_source']})")
                if err_event.get("retry_after_seconds"):
                    prefix_parts.append(f"retry_after={err_event['retry_after_seconds']}s")
                    
                structured_prefix = " ".join(prefix_parts)
        except Exception:
            pass
            
    _append_debug_log(provider, model, raw_text, structured_prefix)
    return err_event


def _cache_path(provider: str) -> Path:
    return MODEL_CACHE_DIR / f"{provider}.json"


def _load_model_cache(provider: str) -> dict | None:
    path = _cache_path(provider)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    models = data.get("models")
    if not isinstance(models, list):
        return None
    return data


def _save_model_cache(provider: str, payload: dict):
    MODEL_CACHE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    cache_file = _cache_path(provider)
    cache_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    try:
        from .config import restrict_file_permissions
        restrict_file_permissions(cache_file)
    except Exception:
        cache_file.chmod(0o600)


def _parse_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _cache_age_seconds(payload: dict) -> float | None:
    fetched_at = _parse_timestamp(payload.get("fetched_at"))
    if fetched_at is None:
        return None
    return (datetime.now(timezone.utc) - fetched_at).total_seconds()


def _is_cache_fresh(payload: dict) -> bool:
    age = _cache_age_seconds(payload)
    return age is not None and age < MODEL_CACHE_TTL_SECONDS


def _float_or_none(value) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _make_model_entry(
    provider: str,
    model_id: str,
    display_name: str | None = None,
    free: bool = False,
    pricing: dict | None = None,
    order: int | None = None,
) -> dict:
    label = f"{provider} · {model_id}"
    if display_name and display_name != model_id:
        label += f" — {display_name}"
    if free:
        label += " (free)"
    entry = {
        "provider": provider,
        "id": model_id,
        "label": label,
        "free": free,
    }
    if display_name:
        entry["display_name"] = display_name
    if pricing is not None:
        entry["pricing"] = pricing
    if order is not None:
        entry["order"] = order
    return entry


def _sort_openrouter_models(models: list[dict]) -> list[dict]:
    if not any(model.get("pricing") for model in models):
        return models

    def sort_key(model: dict):
        pricing = model.get("pricing") or {}
        prompt = _float_or_none(pricing.get("prompt"))
        completion = _float_or_none(pricing.get("completion"))
        if prompt is None and completion is None:
            return (1, float("inf"), model.get("order", 0), model.get("id", ""))
        total = (prompt or 0.0) + (completion or 0.0)
        free = prompt == 0 and completion == 0
        return (0 if free else 1, total, model.get("order", 0), model.get("id", ""))

    return sorted(models, key=sort_key)


def _request_json(url: str, headers: dict) -> dict:
    resp = requests.get(url, headers=headers, timeout=60, allow_redirects=False)
    if 300 <= resp.status_code < 400:
        raise ValueError(f"Refusing redirect ({resp.status_code}) from provider endpoint.")
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict):
        raise ValueError("unexpected model list payload")
    return data


def fetch_openai_compat_models(provider: str, api_key: str, models_url: str) -> list[dict]:
    data = _request_json(
        models_url,
        {"Authorization": f"Bearer {api_key}"},
    )
    models = []
    for index, item in enumerate(data.get("data", [])):
        model_id = item.get("id")
        if not model_id:
            continue
        models.append(_make_model_entry(provider, model_id, order=index))
    return models


def fetch_anthropic_models(api_key: str) -> list[dict]:
    data = _request_json(
        "https://api.anthropic.com/v1/models",
        {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        },
    )
    models = []
    for index, item in enumerate(data.get("data", [])):
        model_id = item.get("id")
        if not model_id:
            continue
        display_name = item.get("display_name") or model_id
        models.append(_make_model_entry("anthropic", model_id, display_name=display_name, order=index))
    return models


def fetch_gemini_models(api_key: str) -> list[dict]:
    data = _request_json(
        "https://generativelanguage.googleapis.com/v1beta/models",
        {"x-goog-api-key": api_key},
    )
    models = []
    for index, item in enumerate(data.get("models", [])):
        methods = item.get("supportedGenerationMethods") or []
        if "generateContent" not in methods:
            continue
        name = item.get("name") or ""
        model_id = name.removeprefix("models/")
        if not model_id:
            continue
        display_name = item.get("displayName") or model_id
        entry = _make_model_entry("gemini", model_id, display_name=display_name, order=index)
        entry["standard_chat"] = "deep-research" not in model_id.lower()
        models.append(entry)
    return models


def fetch_openrouter_models(api_key: str) -> list[dict]:
    data = _request_json(
        "https://openrouter.ai/api/v1/models",
        {"Authorization": f"Bearer {api_key}"},
    )
    models = []
    for index, item in enumerate(data.get("data", [])):
        model_id = item.get("id")
        if not model_id:
            continue
        pricing = item.get("pricing") or {}
        prompt = _float_or_none(pricing.get("prompt"))
        completion = _float_or_none(pricing.get("completion"))
        free = prompt == 0 and completion == 0 and prompt is not None and completion is not None
        
        supported_parameters = item.get("supported_parameters", [])
        tool_use = "tools" in supported_parameters if isinstance(supported_parameters, list) else True
        
        entry = _make_model_entry("openrouter", model_id, free=free, pricing=pricing, order=index)
        entry["tool_use"] = tool_use
        models.append(entry)
    return _sort_openrouter_models(models)



def get_live_model_catalog(
    provider: str,
    api_key: str,
    custom_url: str = "",
    force_refresh: bool = False,
) -> tuple[list[dict], str]:
    cache = _load_model_cache(provider)
    if cache and not force_refresh and _is_cache_fresh(cache):
        return deepcopy(cache["models"]), "cache-hit"

    if not api_key:
        if cache and cache.get("models"):
            return deepcopy(cache["models"]), "cache-fallback"
        return [], "no-key"

    try:
        from .config import PROVIDERS
        info = PROVIDERS.get(provider, {})
        
        if provider == "openrouter":
            source_url = info.get("models_url", "https://openrouter.ai/api/v1/models")
            models = fetch_openrouter_models(api_key)
        elif provider == "anthropic":
            source_url = info.get("models_url", "https://api.anthropic.com/v1/models")
            models = fetch_anthropic_models(api_key)
        elif provider == "gemini":
            source_url = info.get("models_url", "https://generativelanguage.googleapis.com/v1beta/models")
            models = fetch_gemini_models(api_key)
        elif provider == "custom":
            validated_base = validate_custom_url(custom_url)
            source_url = validated_base.rstrip("/") + "/models"
            models = fetch_openai_compat_models(provider, api_key, source_url)
        else:
            # Fallback to OpenAI-compatible for all other registered providers (e.g. openai, xai, groq, mistral)
            if not info:
                raise ValueError(f"unknown provider '{provider}'")
            source_url = info.get("models_url", "")
            if not source_url:
                raise ValueError(f"missing models_url for provider '{provider}'")
            models = fetch_openai_compat_models(provider, api_key, source_url)
    except Exception:
        if cache and cache.get("models"):
            return deepcopy(cache["models"]), "cache-fallback"
        return [], "fetch-failed"

    payload = {
        "provider": provider,
        "source_url": _strip_url_query(source_url),
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "models": models,
    }
    _save_model_cache(provider, payload)
    return deepcopy(models), "live"


# --- OpenAI-compatible (OpenRouter / OpenAI / Gemini OAI-compat) -------------

def _openai_compat_stream(
    provider: str,
    api_key: str,
    model: str,
    messages: list,
    tools: list,
    base_url: str,
    extra_headers: dict | None = None,
    extra_body: dict | None = None,
) -> Iterator[dict]:
    payload: dict = {
        "model": model,
        "messages": messages,
        "stream": True,
        "temperature": 0.7,
        "max_tokens": 8096,
    }
    if tools:
        payload["tools"] = tools
    if extra_body:
        payload.update(extra_body)

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    if extra_headers:
        headers.update(extra_headers)

    try:
        resp = requests.post(
            base_url, headers=headers, json=payload,
            stream=True, timeout=120, allow_redirects=False,
        )
        if 300 <= resp.status_code < 400:
            yield {"type": "error", "message": f"Refusing redirect ({resp.status_code}) from provider endpoint."}
            return
        resp.raise_for_status()
    except requests.HTTPError as e:
        yield _handle_http_error(e, provider, model)
        return

    tool_call_chunks: dict[int, dict] = {}
    usage_emitted = False
    saw_content = False
    saw_tool_call = False
    raw_lines: list[str] = []

    for chunk in _iter_sse(resp, raw_lines):

        if not usage_emitted and chunk.get("usage"):
            u = chunk["usage"]
            yield {
                "type": "usage",
                "prompt": u.get("prompt_tokens", 0),
                "completion": u.get("completion_tokens", 0),
            }
            usage_emitted = True

        choices = chunk.get("choices") or []
        if not choices:
            continue

        delta = choices[0].get("delta", {})
        finish = choices[0].get("finish_reason")

        if delta.get("content"):
            saw_content = True
            yield {"type": "token", "text": delta["content"]}

        if delta.get("reasoning"):
            saw_content = True
            yield {"type": "token", "text": delta["reasoning"]}

        if delta.get("tool_calls"):
            _accumulate_tool_calls(tool_call_chunks, delta["tool_calls"])

        if finish in ("tool_calls", "stop", "length"):
            for tc in tool_call_chunks.values():
                saw_tool_call = True
                yield {"type": "tool_call", **tc}
            tool_call_chunks.clear()

    # Flush any tool calls that accumulated but never received a finish chunk
    # (some providers omit the finish event on the last SSE frame)
    for tc in tool_call_chunks.values():
        saw_tool_call = True
        yield {"type": "tool_call", **tc}
    tool_call_chunks.clear()

    if not saw_content and not saw_tool_call:
        raw_body = "\n".join(raw_lines)
        _append_debug_log(provider, model, raw_body)
        yield {"type": "empty_response", "raw_body": raw_body}
        return

    yield {"type": "done"}


# --- Anthropic native --------------------------------------------------------

def _anthropic_stream(
    provider: str,
    api_key: str,
    model: str,
    messages: list,
    tools: list,
) -> Iterator[dict]:
    """Native Anthropic Messages API with streaming."""

    anthropic_tools = []
    for t in tools:
        fn = t.get("function", {})
        anthropic_tools.append({
            "name": fn["name"],
            "description": fn.get("description", ""),
            "input_schema": fn.get("parameters", {}),
        })

    system_content = ""
    conv_messages = []
    for m in messages:
        if m["role"] == "system":
            system_content = m["content"]
        elif m["role"] == "tool":
            conv_messages.append({
                "role": "user",
                "content": [{
                    "type": "tool_result",
                    "tool_use_id": m["tool_call_id"],
                    "content": m["content"],
                }],
            })
        elif m["role"] == "assistant" and m.get("tool_calls"):
            content_blocks = []
            if m.get("content"):
                content_blocks.append({"type": "text", "text": m["content"]})
            for tc in m["tool_calls"]:
                try:
                    inp = json.loads(tc["function"]["arguments"] or "{}")
                except Exception:
                    inp = {}
                content_blocks.append({
                    "type": "tool_use",
                    "id": tc["id"],
                    "name": tc["function"]["name"],
                    "input": inp,
                })
            conv_messages.append({"role": "assistant", "content": content_blocks})
        else:
            conv_messages.append(m)

    payload: dict = {
        "model": model,
        "max_tokens": 8096,
        "stream": True,
        "messages": conv_messages,
    }
    if system_content:
        payload["system"] = system_content
    if anthropic_tools:
        payload["tools"] = anthropic_tools

    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
        "accept": "text/event-stream",
    }

    try:
        resp = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers=headers, json=payload, stream=True, timeout=120,
            allow_redirects=False,
        )
        if 300 <= resp.status_code < 400:
            yield {"type": "error", "message": f"Refusing redirect ({resp.status_code}) from Anthropic endpoint."}
            return
        resp.raise_for_status()
    except requests.HTTPError as e:
        yield _handle_http_error(e, provider, model)
        return

    current_tool: dict | None = None
    input_buf = ""
    usage_emitted = False
    saw_content = False
    saw_tool_call = False
    raw_lines: list[str] = []

    for chunk in _iter_sse(resp, raw_lines):
        event_type = chunk.get("type", "")

        if event_type == "message_start":
            usage = chunk.get("message", {}).get("usage", {})
            if usage and not usage_emitted:
                yield {
                    "type": "usage",
                    "prompt": usage.get("input_tokens", 0),
                    "completion": usage.get("output_tokens", 0),
                }
                usage_emitted = True

        elif event_type == "content_block_start":
            block = chunk.get("content_block", {})
            if block.get("type") == "tool_use":
                current_tool = {
                    "id": block.get("id", ""),
                    "name": block.get("name", ""),
                    "arguments": "",
                }
                input_buf = ""

        elif event_type == "content_block_delta":
            delta = chunk.get("delta", {})
            if delta.get("type") == "text_delta":
                saw_content = True
                yield {"type": "token", "text": delta.get("text", "")}
            elif delta.get("type") == "input_json_delta" and current_tool:
                input_buf += delta.get("partial_json", "")

        elif event_type == "content_block_stop":
            if current_tool:
                current_tool["arguments"] = input_buf
                saw_tool_call = True
                yield {"type": "tool_call", **current_tool}
                current_tool = None
                input_buf = ""

        elif event_type == "message_delta":
            usage = chunk.get("usage", {})
            if usage and not usage_emitted:
                yield {
                    "type": "usage",
                    "prompt": 0,
                    "completion": usage.get("output_tokens", 0),
                }

        elif event_type == "message_stop":
            break

    if not saw_content and not saw_tool_call:
        raw_body = "\n".join(raw_lines)
        _append_debug_log(provider, model, raw_body)
        yield {"type": "empty_response", "raw_body": raw_body}
        return

    yield {"type": "done"}


# --- Public dispatch ---------------------------------------------------------

def stream_chat(
    provider: str,
    api_key: str,
    model: str,
    messages: list,
    tools: list,
    custom_url: str = "",
) -> Iterator[dict]:
    """
    Route to the correct adapter based on *provider*.
    Yields event dicts (see module docstring).
    """
    from .config import PROVIDERS

    if provider == "anthropic":
        yield from _anthropic_stream(provider, api_key, model, messages, tools)
        return

    info = PROVIDERS.get(provider, {})
    if provider == "custom":
        try:
            base_url = validate_custom_url(custom_url)
        except ValueError as e:
            yield {"type": "error", "message": f"Invalid custom endpoint URL: {e}"}
            return
    else:
        base_url = info.get("url", "")
    if not base_url:
        yield {"type": "error", "message": f"No URL configured for provider '{provider}'."}
        return

    extra_headers: dict = {}
    extra_body: dict = {}

    if provider == "openrouter":
        extra_headers["HTTP-Referer"] = "https://github.com/Abhiram301/helminth-code-agent"
        extra_headers["X-Title"] = "helminth"
        if any(nm in model for nm in NEMOTRON_MODELS):
            extra_body["chat_template_kwargs"] = {
                "enable_thinking": True,
                "force_nonempty_content": True,
            }

    yield from _openai_compat_stream(
        provider=provider,
        api_key=api_key,
        model=model,
        messages=messages,
        tools=tools,
        base_url=base_url,
        extra_headers=extra_headers,
        extra_body=extra_body,
    )


def check_stop_condition(
    provider: str,
    api_key: str,
    messages: list,
    stop_condition: str,
    custom_url: str = "",
) -> bool:
    """
    Asks the provider's default model if the stop condition is met.
    Returns True if YES, False if NO.
    """
    from .config import PROVIDERS
    
    info = PROVIDERS.get(provider, {})
    model = info.get("default_model", "")
    if not model:
        # Fallback if no default model available
        return False
        
    check_messages = list(messages)
    check_messages.append({
        "role": "user",
        "content": f"Given the conversation so far, has this condition been met: '{stop_condition}'? Answer only YES or NO."
    })
    
    # Run the stream, accumulating text
    answer = ""
    for event in stream_chat(
        provider=provider,
        api_key=api_key,
        model=model,
        messages=check_messages,
        tools=[],  # No tools for this check
        custom_url=custom_url,
    ):
        if event.get("type") == "token":
            answer += event.get("text", "")
            
    # Parse the answer
    answer = answer.strip().upper()
    # E.g. "YES", "YES.", "YES I think so", just look for YES vs NO
    if answer.startswith("YES"):
        return True
    return False
