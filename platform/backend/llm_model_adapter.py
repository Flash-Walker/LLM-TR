"""Real LLM reducer adapter — offline implementation (LT-WO-16A).

This module is the *only* backend module allowed to read provider credentials
and perform model HTTP requests.  It is imported lazily and used only when a
caller explicitly selects the real reducer adapter **and** passes the explicit
``allow_real_model`` opt-in; the default reducer remains the deterministic
mock and never reads external provider configuration or touches the network.

Configuration sources (never the repository):

* an external provider file (default: ``%USERPROFILE%\\.llm_probe\\providers.json``,
  overridable via ``--providers-config`` / ``LLM_TR_REDUCER_PROVIDERS_CONFIG``;
  the file must live outside the repository);
* environment variables (``LLM_TR_REDUCER_*``; see constants below).

The external file uses the same provider-entry shape as the existing probe
configuration: a JSON object mapping an arbitrary provider label to an entry
with ``base_url``, ``model`` and a credential field, plus optional
``temperature``/``max_tokens``/``timeout``.  Provider labels, credential field
values, raw provider metadata, headers and endpoint URLs are **never printed,
logged, or written into run artifacts**.  Only allowlisted non-secret fields
(model name, token counts, latency, HTTP status, finish reason, hashes, generic
transport/config-source labels) are recorded.

Every ``generate()`` call records an allowlisted ``last_call`` description.  It
never retries, never raises on transport/HTTP/response-shape errors (those are
recorded fail-closed and surfaced as an empty raw response so the reducer's
parser/validator fail closed and retain artifacts), and redacts credential-like
values from returned text and error messages.

No network request is made at import time or by constructing configuration
objects; this work order tests only with injected fake transports and a local
loopback fake HTTP server.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional

ADAPTER_NAME = "real-model-adapter"
ADAPTER_KIND = "real-model"
# Generic provider label: real provider/entry labels are deliberately never
# exposed in artifacts, logs, health, or CLI output.
ADAPTER_PROVIDER = "external-config"
ADAPTER_VERSION = "lt-wo-16a-real-model-adapter-1"
CALL_SCHEMA = "llm-tr-reducer-model-call-1"

CONFIG_SOURCE_FILE = "providers-file"
CONFIG_SOURCE_ENV = "environment"
CONFIG_SOURCES = ("auto", CONFIG_SOURCE_FILE, CONFIG_SOURCE_ENV)

ENV_MODEL = "LLM_TR_REDUCER_MODEL"
ENV_BASE_URL = "LLM_TR_REDUCER_BASE_URL"
ENV_API_KEY = "LLM_TR_REDUCER_API_KEY"
ENV_TEMPERATURE = "LLM_TR_REDUCER_TEMPERATURE"
ENV_MAX_TOKENS = "LLM_TR_REDUCER_MAX_TOKENS"
ENV_TIMEOUT_SECONDS = "LLM_TR_REDUCER_TIMEOUT_SECONDS"
ENV_PROVIDERS_CONFIG = "LLM_TR_REDUCER_PROVIDERS_CONFIG"

DEFAULT_PROVIDERS_PATH = Path.home() / ".llm_probe" / "providers.json"
DEFAULT_TEMPERATURE = 0.0
DEFAULT_MAX_TOKENS = 4096
DEFAULT_TIMEOUT_SECONDS = 180.0
REDACTED = "[REDACTED]"
REPO_ROOT = Path(__file__).resolve().parents[2]


class ModelAdapterError(RuntimeError):
    """Fail-closed adapter configuration error (messages contain no secrets)."""

    def __init__(self, message: str, *, code: str = "ADAPTER_CONFIG_INVALID", details: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = details


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def default_providers_path() -> Path:
    """Path of the external provider file (metadata only; never read here)."""

    return DEFAULT_PROVIDERS_PATH


def is_inside_repo(path: str | Path) -> bool:
    resolved = Path(path).expanduser().resolve()
    root = REPO_ROOT.resolve()
    return resolved == root or root in resolved.parents


def sanitize_url(url: str) -> str:
    """Return a harmless scheme://host[:port]/path rendering (no userinfo/query/fragment)."""

    try:
        parts = urllib.parse.urlsplit(str(url))
    except ValueError:
        return "[endpoint]"
    if not parts.scheme or not parts.hostname:
        return "[endpoint]"
    try:
        port = parts.port
    except ValueError:
        port = None
    host = parts.hostname
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = f"{host}:{port}" if port else host
    path = parts.path or ""
    return f"{parts.scheme}://{netloc}{path}"


# --------------------------------------------------------------------------- #
# Redaction
# --------------------------------------------------------------------------- #

# Patterns deliberately stop at JSON/string delimiters (quotes, braces,
# brackets, commas, semicolons) so redacting a JSON model response keeps it
# syntactically valid while removing headers/credentials and field names.
_AUTH_HEADER_RE = re.compile(r"(?i)authorization\s*[:=]\s*(?:bearer\s+)?[^\s\"',;}]+")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=\-]{4,}")
_SECRET_ASSIGN_RE = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|secret|password|credential)\b\s*[:=]\s*[\"']?[^\s\"',;}]+"
)
_SK_TOKEN_RE = re.compile(r"\bsk-[A-Za-z0-9._\-]{8,}\b")
_URL_RE = re.compile(r"(?i)https?://[^\s\"'<>)\]]+")


def redact_text(value: Any, secrets: Iterable[str] = ()) -> tuple[str, int]:
    """Replace exact secrets and common credential patterns with ``[REDACTED]``."""

    text = "" if value is None else str(value)
    count = 0
    for secret in secrets:
        if secret and secret in text:
            count += text.count(secret)
            text = text.replace(secret, REDACTED)
    # Replace the whole credential construct (including field/header names) so
    # neither secret values nor credential field/header names are echoed.
    for pattern, replacement in (
        (_AUTH_HEADER_RE, REDACTED),
        (_BEARER_RE, REDACTED),
        (_SECRET_ASSIGN_RE, REDACTED),
        (_SK_TOKEN_RE, REDACTED),
    ):
        text, replaced = pattern.subn(replacement, text)
        count += replaced
    return text, count


def _safe_scalar_text(value: Any, secrets: Iterable[str], *, limit: int = 200) -> Optional[str]:
    if value is None:
        return None
    text, _ = redact_text(str(value), secrets)
    text = " ".join(text.split())
    return text[:limit]


# --------------------------------------------------------------------------- #
# Configuration (external file or environment)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class RealModelConfig:
    """Loaded real-model settings.  Secret/endpoint fields are excluded from repr."""

    model: str
    base_url: str = field(repr=False)
    api_key: str = field(repr=False)
    temperature: float = DEFAULT_TEMPERATURE
    max_tokens: int = DEFAULT_MAX_TOKENS
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    config_source: str = CONFIG_SOURCE_FILE

    def public_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "timeout_seconds": self.timeout_seconds,
            "config_source": self.config_source,
        }


def _coerce_float(value: Any, *, default: float, name: str, minimum: float, maximum: float) -> float:
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    if isinstance(value, bool):
        raise ModelAdapterError(f"invalid numeric setting for {name}", code="ADAPTER_CONFIG_INVALID")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ModelAdapterError(f"invalid numeric setting for {name}", code="ADAPTER_CONFIG_INVALID") from exc
    if not (minimum <= parsed <= maximum):
        raise ModelAdapterError(f"numeric setting for {name} is out of range", code="ADAPTER_CONFIG_INVALID")
    return parsed


def _coerce_int(value: Any, *, default: int, name: str, minimum: int, maximum: int) -> int:
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    if isinstance(value, bool):
        raise ModelAdapterError(f"invalid integer setting for {name}", code="ADAPTER_CONFIG_INVALID")
    try:
        parsed = int(str(value).strip()) if isinstance(value, str) else int(value)
    except (TypeError, ValueError) as exc:
        raise ModelAdapterError(f"invalid integer setting for {name}", code="ADAPTER_CONFIG_INVALID") from exc
    if isinstance(value, float) and not value.is_integer():
        raise ModelAdapterError(f"invalid integer setting for {name}", code="ADAPTER_CONFIG_INVALID")
    if not (minimum <= parsed <= maximum):
        raise ModelAdapterError(f"integer setting for {name} is out of range", code="ADAPTER_CONFIG_INVALID")
    return parsed


def _validate_config_strings(*, model: str, base_url: str, api_key: str) -> tuple[str, str, str]:
    model = str(model or "").strip()
    base_url = str(base_url or "").strip()
    api_key = str(api_key or "").strip()
    if not model or len(model) > 256 or any(ord(ch) < 32 or ord(ch) == 127 for ch in model):
        raise ModelAdapterError("real model configuration has an invalid model name", code="ADAPTER_CONFIG_INVALID")
    if not base_url or len(base_url) > 2048 or any(ord(ch) < 32 or ord(ch) == 127 for ch in base_url):
        raise ModelAdapterError("real model configuration has an invalid endpoint", code="ADAPTER_CONFIG_INVALID")
    try:
        parsed = urllib.parse.urlsplit(base_url)
        port = parsed.port  # noqa: F841 - validates port syntax
    except ValueError as exc:
        raise ModelAdapterError("real model configuration has an invalid endpoint", code="ADAPTER_CONFIG_INVALID") from exc
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ModelAdapterError("real model configuration endpoint must use http or https", code="ADAPTER_CONFIG_INVALID")
    if parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
        raise ModelAdapterError(
            "real model configuration endpoint must not embed credentials, query strings or fragments",
            code="ADAPTER_CONFIG_INVALID",
        )
    if not api_key or len(api_key) > 8192 or any(ord(ch) < 32 or ord(ch) == 127 for ch in api_key):
        raise ModelAdapterError("real model configuration has an invalid credential", code="ADAPTER_CONFIG_INVALID")
    return model, base_url, api_key


def _entry_value(entry: Mapping[str, Any], *names: str) -> Any:
    for name in names:
        if name in entry:
            return entry.get(name)
    return None


def load_real_model_config(
    *,
    provider: Optional[str] = None,
    providers_config: Optional[str | Path] = None,
    config_source: str = "auto",
    model: Optional[str] = None,
    temperature: Optional[float] = None,
    max_tokens: Optional[int] = None,
    timeout_seconds: Optional[float] = None,
    env: Optional[Mapping[str, str]] = None,
) -> RealModelConfig:
    """Resolve real-model settings from environment or an external provider file.

    Error messages are intentionally generic: they never echo credential values,
    provider labels, provider-entry metadata, file contents or endpoint URLs.
    """

    source_requested = str(config_source or "auto").strip().lower()
    if source_requested == "env":
        source_requested = CONFIG_SOURCE_ENV
    if source_requested not in CONFIG_SOURCES:
        raise ModelAdapterError("invalid configuration source option", code="ADAPTER_CONFIG_INVALID")
    env_map: Mapping[str, str] = os.environ if env is None else env
    env_model_present = any(str(env_map.get(key) or "").strip() for key in (ENV_MODEL, ENV_BASE_URL, ENV_API_KEY))
    if source_requested == "auto":
        source = CONFIG_SOURCE_ENV if env_model_present else CONFIG_SOURCE_FILE
    elif source_requested == CONFIG_SOURCE_ENV:
        source = CONFIG_SOURCE_ENV
    else:
        source = CONFIG_SOURCE_FILE

    entry: Mapping[str, Any] = {}
    if source == CONFIG_SOURCE_FILE:
        chosen = providers_config if providers_config is not None else env_map.get(ENV_PROVIDERS_CONFIG)
        path = Path(str(chosen)).expanduser() if chosen else DEFAULT_PROVIDERS_PATH
        try:
            resolved = path.resolve()
        except OSError as exc:
            raise ModelAdapterError("external provider configuration path cannot be resolved", code="ADAPTER_CONFIG_INVALID") from exc
        if is_inside_repo(resolved):
            raise ModelAdapterError(
                "provider configuration must live outside the repository; repository files are never read for credentials",
                code="ADAPTER_CONFIG_INSIDE_REPO",
            )
        if not resolved.is_file():
            raise ModelAdapterError("external provider configuration file is missing", code="ADAPTER_CONFIG_MISSING")
        try:
            raw = resolved.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise ModelAdapterError("external provider configuration file is not readable", code="ADAPTER_CONFIG_MISSING") from exc
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ModelAdapterError("external provider configuration is not valid JSON", code="ADAPTER_CONFIG_INVALID") from exc
        if not isinstance(data, dict):
            raise ModelAdapterError("external provider configuration must be a JSON object", code="ADAPTER_CONFIG_INVALID")
        selected = str(provider or "").strip()
        if not selected:
            raise ModelAdapterError(
                "a provider entry must be selected for providers-file configuration",
                code="ADAPTER_CONFIG_MISSING",
            )
        candidate_entry = data.get(selected)
        if not isinstance(candidate_entry, dict):
            raise ModelAdapterError(
                "requested provider entry was not found in the external configuration",
                code="ADAPTER_PROVIDER_NOT_FOUND",
            )
        entry = candidate_entry
        raw_model = _entry_value(entry, "model")
        raw_base_url = _entry_value(entry, "base_url")
        raw_api_key = _entry_value(entry, "api_key")
        if not raw_base_url or not raw_api_key or (raw_model is None and model is None):
            raise ModelAdapterError(
                "selected provider entry is missing required endpoint/model/credential fields",
                code="ADAPTER_CONFIG_MISSING",
            )
        temp_value = _entry_value(entry, "temperature")
        max_value = _entry_value(entry, "max_tokens")
        timeout_value = _entry_value(entry, "timeout_seconds", "timeout")
        config_source_value = CONFIG_SOURCE_FILE
    else:
        raw_model = env_map.get(ENV_MODEL)
        raw_base_url = env_map.get(ENV_BASE_URL)
        raw_api_key = env_map.get(ENV_API_KEY)
        if not raw_base_url or not raw_api_key or (not raw_model and model is None):
            raise ModelAdapterError(
                "real model environment configuration is incomplete (model, endpoint and credential are required)",
                code="ADAPTER_CONFIG_MISSING",
            )
        temp_value = env_map.get(ENV_TEMPERATURE)
        max_value = env_map.get(ENV_MAX_TOKENS)
        timeout_value = env_map.get(ENV_TIMEOUT_SECONDS)
        config_source_value = CONFIG_SOURCE_ENV

    effective_model = model if model is not None else raw_model
    model_name, base_url, api_key = _validate_config_strings(model=effective_model, base_url=raw_base_url, api_key=raw_api_key)
    resolved_temperature = _coerce_float(temperature if temperature is not None else temp_value, default=DEFAULT_TEMPERATURE, name="temperature", minimum=0.0, maximum=2.0)
    resolved_max_tokens = _coerce_int(max_tokens if max_tokens is not None else max_value, default=DEFAULT_MAX_TOKENS, name="max_tokens", minimum=1, maximum=1_000_000)
    resolved_timeout = _coerce_float(timeout_seconds if timeout_seconds is not None else timeout_value, default=DEFAULT_TIMEOUT_SECONDS, name="timeout_seconds", minimum=0.1, maximum=3600.0)
    return RealModelConfig(
        model=model_name,
        base_url=base_url,
        api_key=api_key,
        temperature=resolved_temperature,
        max_tokens=resolved_max_tokens,
        timeout_seconds=resolved_timeout,
        config_source=config_source_value,
    )


# --------------------------------------------------------------------------- #
# Default HTTP transport (OpenAI-compatible chat completions)
# --------------------------------------------------------------------------- #


def default_transport(url: str, payload: Mapping[str, Any], headers: Mapping[str, str], timeout: float) -> tuple[int, bytes | str]:
    """POST JSON to an OpenAI-compatible endpoint and return ``(status, body)``.

    Never logs headers/body; used only when a real reducer call is explicitly
    authorized.  Tests inject a fake transport or point at a local loopback
    fake server.
    """

    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=dict(headers), method="POST")
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1"):
        # Offline tests / local fake providers must never be routed via a proxy.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=timeout) as response:  # noqa: S310
            status = int(getattr(response, "status", 200))
            body = response.read()
        return status, body
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - explicit real-model opt-in
        status = int(getattr(response, "status", 200))
        body = response.read()
    return status, body


def _allowed_usage(usage: Any) -> dict[str, Any]:
    result = {"prompt_tokens": None, "completion_tokens": None, "total_tokens": None, "available": False}
    if not isinstance(usage, Mapping):
        return result
    for target, keys in (
        ("prompt_tokens", ("prompt_tokens", "input_tokens")),
        ("completion_tokens", ("completion_tokens", "output_tokens")),
        ("total_tokens", ("total_tokens",)),
    ):
        for key in keys:
            value = usage.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                result[target] = value
                break
    result["available"] = any(result[key] is not None for key in ("prompt_tokens", "completion_tokens", "total_tokens"))
    return result


class RealModelAdapter:
    """OpenAI-compatible real-model adapter with allowlisted call recording.

    Explicit opt-in is enforced by callers (``reducer.py`` / ``RunService``):
    this class itself is only constructed when the real adapter is selected and
    allowed.  The configured credential is stored only in memory and is never
    exposed by ``repr``/``str``/``info``/``last_call`` or written to artifacts.
    """

    name = ADAPTER_NAME
    kind = ADAPTER_KIND
    provider = ADAPTER_PROVIDER
    version = ADAPTER_VERSION
    is_mock = False

    def __init__(
        self,
        *,
        provider: Optional[str] = None,
        providers_config: Optional[str | Path] = None,
        config_source: str = "auto",
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        timeout_seconds: Optional[float] = None,
        transport: Optional[Callable[[str, Mapping[str, Any], Mapping[str, str], float], Any]] = None,
        env: Optional[Mapping[str, str]] = None,
    ) -> None:
        self._config = load_real_model_config(
            provider=provider,
            providers_config=providers_config,
            config_source=config_source,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout_seconds=timeout_seconds,
            env=env,
        )
        self.model = self._config.model
        self.config_source = self._config.config_source
        self._transport = transport or default_transport
        self._transport_kind = "injected-transport" if transport is not None else "urllib-http"
        self.last_call: Optional[dict[str, Any]] = None
        self.call_count = 0

    def __repr__(self) -> str:
        return f"RealModelAdapter(model={self.model!r}, config_source={self.config_source!r}, is_mock=False)"

    __str__ = __repr__

    def info(self) -> dict[str, Any]:
        """Allowlisted public metadata (no provider label, endpoint or credential)."""

        return {
            "name": self.name,
            "kind": self.kind,
            "provider": self.provider,
            "model": self.model,
            "mock": False,
            "version": self.version,
            "config_source": self.config_source,
            "transport": self._transport_kind,
        }

    def get_last_call(self) -> Optional[dict[str, Any]]:
        return copy.deepcopy(self.last_call) if self.last_call is not None else None

    # -- request/response helpers ------------------------------------------ #

    def _endpoint(self) -> str:
        base = self._config.base_url.rstrip("/")
        return base if base.endswith("/chat/completions") else base + "/chat/completions"

    def _secrets(self) -> list[str]:
        return [self._config.api_key, self._config.base_url.rstrip("/")]

    def _error_details(self, value: Any) -> tuple[str, int]:
        text, count = redact_text(value, self._secrets())
        # Never echo endpoints/hosts in error messages, even if the transport
        # exception rendered the URL in a variant form.
        text, urls = _URL_RE.subn("[endpoint]", text)
        return " ".join(text.split())[:500], count + urls

    def _base_call(self, *, call_id: str, prompt: str, started_at: str, t0: float, request: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "schema": CALL_SCHEMA,
            "call_id": call_id,
            "adapter": self.info(),
            "model": self.model,
            "config_source": self.config_source,
            "transport": self._transport_kind,
            "request": dict(request),
            "started_at": started_at,
            "finished_at": None,
            "latency_ms": None,
            "http_status": None,
            "status": "pending",
            "finish_reason": None,
            "truncated": False,
            "usage": _allowed_usage(None),
            "response_id": None,
            "response_model": None,
            "raw_output_sha256": None,
            "raw_output_bytes": None,
            "error": None,
            "redaction": {"applied": False, "count": 0},
        }

    def _finish_error(self, call: dict[str, Any], *, t0: float, started_at: str, code: str, message: Any, http_status: Optional[int] = None) -> str:
        safe_message, redaction_count = self._error_details(message)
        call["finished_at"] = utc_now()
        call["latency_ms"] = max(0, int(round((time.perf_counter() - t0) * 1000)))
        call["http_status"] = http_status
        call["status"] = "error"
        call["error"] = {"code": code, "message": safe_message}
        call["raw_output_sha256"] = sha256_text("")
        call["raw_output_bytes"] = 0
        call["redaction"] = {"applied": redaction_count > 0, "count": redaction_count}
        call["started_at"] = started_at
        self.last_call = call
        return ""

    def _finish_ok(
        self,
        call: dict[str, Any],
        *,
        t0: float,
        started_at: str,
        http_status: int,
        content: str,
        finish_reason: Any,
        usage: Any,
        response_id: Any,
        response_model: Any,
    ) -> str:
        redacted_output, redaction_count = redact_text(content, self._secrets())
        secrets_now = self._secrets()
        call["finished_at"] = utc_now()
        call["latency_ms"] = max(0, int(round((time.perf_counter() - t0) * 1000)))
        call["http_status"] = http_status
        call["status"] = "ok"
        call["finish_reason"] = _safe_scalar_text(finish_reason, secrets_now, limit=100)
        call["truncated"] = call["finish_reason"] == "length"
        call["usage"] = _allowed_usage(usage)
        call["response_id"] = _safe_scalar_text(response_id, secrets_now, limit=200)
        call["response_model"] = _safe_scalar_text(response_model, secrets_now, limit=200)
        call["raw_output_sha256"] = sha256_text(redacted_output)
        call["raw_output_bytes"] = len(redacted_output.encode("utf-8"))
        call["error"] = None
        call["redaction"] = {"applied": redaction_count > 0, "count": redaction_count}
        call["started_at"] = started_at
        self.last_call = call
        return redacted_output

    # -- generate ---------------------------------------------------------- #

    def generate(self, prompt: str, *, context: Optional[Mapping[str, Any]] = None) -> str:  # noqa: ARG002 - protocol signature
        """Call the model once.  Returns redacted text (empty string on failure).

        No retry is performed.  On transport/HTTP/response-shape failure the
        call is recorded as ``status="error"`` and ``""`` is returned; the
        reducer then fails closed (validation error ``MODEL_CALL_FAILED``) while
        still writing prompt/raw/call/candidate/validation artifacts.
        """

        self.call_count += 1
        call_id = "llmcall-" + secrets.token_hex(6)
        started_at = utc_now()
        t0 = time.perf_counter()
        prompt_text = prompt if isinstance(prompt, str) else str(prompt)
        request = {
            "model": self.model,
            "temperature": self._config.temperature,
            "max_tokens": self._config.max_tokens,
            "attempt": 1,
            "prompt_sha256": sha256_text(prompt_text),
            "prompt_bytes": len(prompt_text.encode("utf-8")),
        }
        call = self._base_call(call_id=call_id, prompt=prompt_text, started_at=started_at, t0=t0, request=request)
        endpoint = self._endpoint()
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt_text}],
            "temperature": self._config.temperature,
            "max_tokens": self._config.max_tokens,
        }
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {self._config.api_key}"}
        try:
            result = self._transport(endpoint, payload, headers, self._config.timeout_seconds)
        except urllib.error.HTTPError as exc:
            try:
                status = int(exc.code)
            except Exception:
                status = None
            # Error bodies can echo credentials or provider metadata; they are
            # deliberately never recorded.  Only status + generic message remain.
            return self._finish_error(call, t0=t0, started_at=started_at, code="MODEL_HTTP_ERROR", message=f"model endpoint returned HTTP {status}", http_status=status)
        except Exception as exc:  # noqa: BLE001 - fail closed, record redacted cause
            return self._finish_error(
                call,
                t0=t0,
                started_at=started_at,
                code="MODEL_TRANSPORT_ERROR",
                message=f"{type(exc).__name__}: {exc}",
                http_status=None,
            )

        if isinstance(result, Mapping):
            raw_status = result.get("status")
            raw_body = result.get("body", b"")
        elif isinstance(result, tuple) and len(result) == 2:
            raw_status, raw_body = result
        else:
            return self._finish_error(call, t0=t0, started_at=started_at, code="MODEL_TRANSPORT_ERROR", message="injected transport returned an unsupported result shape")
        try:
            http_status = int(raw_status)
        except (TypeError, ValueError):
            return self._finish_error(call, t0=t0, started_at=started_at, code="MODEL_TRANSPORT_ERROR", message="transport returned an invalid HTTP status")
        if http_status < 200 or http_status >= 300:
            return self._finish_error(call, t0=t0, started_at=started_at, code="MODEL_HTTP_ERROR", message=f"model endpoint returned HTTP {http_status}", http_status=http_status)

        if isinstance(raw_body, bytes):
            try:
                body_text = raw_body.decode("utf-8")
            except UnicodeDecodeError:
                return self._finish_error(call, t0=t0, started_at=started_at, code="MODEL_RESPONSE_INVALID_JSON", message="model response body is not valid UTF-8", http_status=http_status)
        elif isinstance(raw_body, str):
            body_text = raw_body
        else:
            return self._finish_error(call, t0=t0, started_at=started_at, code="MODEL_RESPONSE_INVALID_JSON", message="model response body has an unsupported type", http_status=http_status)

        try:
            response = json.loads(body_text)
        except (json.JSONDecodeError, TypeError):
            return self._finish_error(call, t0=t0, started_at=started_at, code="MODEL_RESPONSE_INVALID_JSON", message="model response body is not valid JSON", http_status=http_status)
        if not isinstance(response, dict):
            return self._finish_error(call, t0=t0, started_at=started_at, code="MODEL_RESPONSE_SCHEMA", message="model response must be a JSON object", http_status=http_status)
        choices = response.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            return self._finish_error(call, t0=t0, started_at=started_at, code="MODEL_RESPONSE_SCHEMA", message="model response has no usable choices[0]", http_status=http_status)
        choice = choices[0]
        message = choice.get("message")
        if not isinstance(message, dict) or not isinstance(message.get("content"), str):
            return self._finish_error(call, t0=t0, started_at=started_at, code="MODEL_CONTENT_NOT_TEXT", message="model response has no textual message content", http_status=http_status)
        return self._finish_ok(
            call,
            t0=t0,
            started_at=started_at,
            http_status=http_status,
            content=message["content"],
            finish_reason=choice.get("finish_reason"),
            usage=response.get("usage"),
            response_id=response.get("id"),
            response_model=response.get("model"),
        )


def build_real_model_adapter(**kwargs: Any) -> RealModelAdapter:
    """Factory used by explicit CLI/backend opt-in paths; no import-time I/O."""

    return RealModelAdapter(**kwargs)
