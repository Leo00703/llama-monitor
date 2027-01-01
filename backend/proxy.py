"""HTTP proxy to the running llama-server (plan 4.7/4.9).

Forwards /proxy/* requests to http://<bound host>:<port>/* (#112: a
NIC-bound server is not reachable on loopback), injecting the
preset's saved generation defaults into request bodies. Fields explicitly
present in the request body always win over saved defaults (setdefault).
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, AsyncIterator, Callable, Optional

import httpx

from .config import server_client_host, validate_local_host

log = logging.getLogger("llama-monitor.proxy")

PROPS_TTL = 60.0
# After a failed /props read, don't retry for this long: every proxied
# generation calls server_params(), and without a negative TTL each request
# to a server that is loading a model / hung waited out the 5 s timeout.
PROPS_RETRY = 5.0

# paths where generation defaults are injected. This set is ALSO the
# analytics `is_generation` gate (main.py) — keep it the single source.
# (#194) extended to the other generation endpoints: the OpenAI-style
# completions/chat aliases and the Responses API (whose server-side
# converter copies the whole request body, so these keys pass through
# as-is). Token-counting endpoints (/v1/messages/count_tokens,
# /v1/responses/input_tokens) are NOT generations — passthrough only.
INJECT_PATHS = {
    "completion", "completions", "v1/completions",
    "chat/completions", "v1/chat/completions",
    "v1/responses", "v1/messages",
}

# Anthropic /v1/messages (#194): the server-side converter
# (server_chat_convert_anthropic_to_oai) builds the chat body field by
# field — anything else in the body is dropped, never rejected. Only
# these keys survive as-is; `stop` is renamed to `stop_sequences`; the
# remaining known saved keys ride along under the converter's
# `extra_params` pass-through (user-supplied extra_params keys win).
ANTHROPIC_DIRECT = {"temperature", "top_p", "top_k", "max_tokens"}
ANTHROPIC_RENAMES = {"stop": "stop_sequences"}
# n_predict is the /completion shadow of max_tokens (dual-write, #130);
# injecting it into a converted body races the real max_tokens.
_INJECT_SHADOWS = {"n_predict"}

# request fields a server accepts even though /props may not list them
EXTRA_FIELDS = {
    "stop", "grammar", "json_schema", "logit_bias", "dry_sequence_breakers",
    "cache_prompt", "n_return_sequences", "add_bos", "add_eos",
}

PROXY_SKIP_REQUEST_HEADERS = {
    "host", "content-length", "connection", "accept-encoding", "keep-alive",
    "upgrade", "transfer-encoding", "te", "trailer", "proxy-authorization",
    "proxy-authenticate", "authorization", "content-type",
    # the panel's own credential authenticates the caller to the PANEL — it
    # must never travel on to llama-server (a different trust domain: an
    # external / NIC-bound server, or one logging request headers)
    "x-panel-token",
}

PROXY_SKIP_RESPONSE_HEADERS = {
    "content-encoding", "content-length", "transfer-encoding",
    "connection", "keep-alive",
}

REQUEST_TIMEOUT = httpx.Timeout(600.0, connect=10.0)
STREAM_TIMEOUT = httpx.Timeout(None, connect=10.0)
PROPS_TIMEOUT = httpx.Timeout(5.0, connect=2.0)
MAX_PROXY_RESPONSE_BYTES = 64 * 1024 * 1024


class ProxyResponseTooLarge(Exception):
    """The upstream response exceeded the panel's bounded buffer."""


async def read_bounded_bytes(chunks: AsyncIterator[bytes]) -> bytes:
    total = 0
    parts: list[bytes] = []
    try:
        async for chunk in chunks:
            total += len(chunk)
            if total > MAX_PROXY_RESPONSE_BYTES:
                raise ProxyResponseTooLarge("upstream response is too large")
            parts.append(chunk)
    finally:
        aclose = getattr(chunks, "aclose", None)
        if aclose is not None:
            try:
                await aclose()
            except (OSError, RuntimeError):
                # Cleanup must not hide the actual overflow/read failure.
                pass
    return b"".join(parts)


class ProxyOffline(Exception):
    """Raised when no llama-server port is known or it cannot be reached."""


class ServerProxy:
    def __init__(
        self,
        get_port: Callable[[], Optional[int]],
        get_launch: Callable[[], Optional[dict[str, Any]]],
    ) -> None:
        self._get_port = get_port
        self._get_launch = get_launch
        self._params: Optional[dict[str, Any]] = None
        self._params_at: float = 0.0
        self._params_failed_at: float = 0.0

    # ------------------------------------------------------------------
    # live server params (for the defaults UI + injection allow-list)
    # ------------------------------------------------------------------

    def _upstream_host(self, launch: Optional[dict[str, Any]]) -> Optional[str]:
        """Validate once and return the numeric address that may be dialed."""
        if launch is None:
            launch = self._get_launch()
        if launch is None:
            launch = {}
        if not isinstance(launch, dict) or launch.get("connection_error"):
            return None
        if "host" in launch:
            host = launch.get("host")
            if not isinstance(host, str) or not host.strip():
                return None
        else:
            host = launch.get("host") or "127.0.0.1"
        try:
            return validate_local_host(host)
        except Exception:
            log.warning("refusing non-local upstream host")
            return None

    def base_url(self) -> Optional[str]:
        port = self._get_port()
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            return None
        # (#112) Dial the actual launch's validated numeric address. A
        # hostname is never resolved a second time by the HTTP client.
        host = self._upstream_host(self._get_launch() or {})
        if host is None:
            return None
        return f"http://{server_client_host(host)}:{port}"

    def auth_header(self) -> dict[str, str]:
        """Authorization header for validated local upstream polls only."""
        api_key = self._server_api_key()
        return {"Authorization": f"Bearer {api_key}"} if api_key else {}

    def _server_api_key(self) -> str:
        launch = self._get_launch()
        if not isinstance(launch, dict) or self._upstream_host(launch) is None:
            return ""
        api_key = launch.get("api_key")
        return api_key.strip() if isinstance(api_key, str) else ""

    async def server_params(self) -> Optional[dict[str, Any]]:
        """default_generation_settings.params from the live server, cached."""
        base = self.base_url()
        if base is None:
            return None
        now = time.monotonic()
        if self._params is not None and now - self._params_at < PROPS_TTL:
            return self._params
        if self._params_failed_at and now - self._params_failed_at < PROPS_RETRY:
            return self._params
        try:
            async with httpx.AsyncClient(timeout=PROPS_TIMEOUT) as client:
                resp = await client.get(f"{base}/props", headers=self.auth_header())
                resp.raise_for_status()
                data = resp.json()
            params = data.get("default_generation_settings", {}).get("params")
            self._params = params if isinstance(params, dict) else None
            self._params_at = now
            self._params_failed_at = 0.0
            return self._params
        except Exception:
            # keep serving stale params while the server is unreachable
            self._params_failed_at = now
            return self._params

    def invalidate_props_cache(self) -> None:
        self._params = None
        self._params_at = 0.0
        self._params_failed_at = 0.0

    # ------------------------------------------------------------------
    # request plumbing
    # ------------------------------------------------------------------

    def _saved_generation(self) -> dict[str, Any]:
        launch = self._get_launch() or {}
        if not isinstance(launch, dict):
            return {}
        gen = launch.get("generation")
        return gen if isinstance(gen, dict) else {}

    async def _injected(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        if path not in INJECT_PATHS:
            return body
        out = dict(body)
        saved = self._saved_generation()
        if not saved:
            return out
        params = await self.server_params()
        known = (set(params) | EXTRA_FIELDS) if params else None

        def allowed(key: str) -> bool:
            return known is None or key in known

        if path == "v1/messages":
            for src, dst in ANTHROPIC_RENAMES.items():
                if src in saved and src not in out and dst not in out and allowed(src):
                    out[dst] = saved[src]
            for key in ANTHROPIC_DIRECT:
                if key in saved and key not in out and allowed(key):
                    out[key] = saved[key]
            rest = {k: v for k, v in saved.items()
                    if k not in out and k not in ANTHROPIC_DIRECT
                    and k not in ANTHROPIC_RENAMES and k not in _INJECT_SHADOWS
                    and allowed(k)}
            if rest:
                user_extra = out.get("extra_params")
                out["extra_params"] = {**rest,
                                       **(user_extra if isinstance(user_extra, dict) else {})}
            return out
        for key, value in saved.items():
            if key in out:
                continue  # explicit request field wins
            if not allowed(key):
                continue  # this server build does not know the field
            out[key] = value
        return out

    def _forward_headers(self, headers: dict[str, str], inject_key: bool = True,
                         ) -> dict[str, str]:
        # (#94) The caller's own Authorization is always stripped; when the
        # key injection is refused (open remote caller) it is forwarded
        # verbatim instead, so clients that hold the key keep working.
        caller_auth = next((v for k, v in headers.items()
                            if k.lower() == "authorization"), "")
        fwd = {
            k: v for k, v in headers.items()
            if k.lower() not in PROXY_SKIP_REQUEST_HEADERS
        }
        api_key = self._server_api_key()
        if api_key and inject_key:
            fwd["authorization"] = f"Bearer {api_key}"
        elif caller_auth:
            fwd["authorization"] = caller_auth
        return fwd

    async def request(
        self,
        method: str,
        path: str,
        body: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        query: str = "",
        inject_key: bool = True,
    ) -> tuple[int, dict[str, str], bytes]:
        """Non-streaming forward. Returns (status, headers, content)."""
        base = self.base_url()
        if base is None:
            raise ProxyOffline("llama-server is not running")
        path = path.lstrip("/")
        if body is not None:
            body = await self._injected(path, body)
            headers = {**(headers or {}), "content-type": "application/json"}
        url = f"{base}/{path}" + (f"?{query}" if query else "")
        content = json.dumps(body).encode() if body is not None else None
        try:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
                req = client.build_request(
                    method, url, content=content,
                    headers=self._forward_headers(headers or {}, inject_key),
                )
                resp = await client.send(req, stream=True)
                try:
                    content = await read_bounded_bytes(resp.aiter_bytes())
                finally:
                    await resp.aclose()
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise ProxyOffline(str(exc)) from exc
        out_headers = {
            k: v for k, v in resp.headers.items()
            if k.lower() not in PROXY_SKIP_RESPONSE_HEADERS
        }
        return resp.status_code, out_headers, content

    async def stream(
        self,
        method: str,
        path: str,
        body: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        query: str = "",
        inject_key: bool = True,
    ) -> tuple[int, dict[str, str], AsyncIterator[bytes]]:
        """Streaming forward (SSE): sends the upstream request first and
        returns (status, headers, body-iterator) so the caller can mirror
        the real status before committing to 200 + event-stream — a bare
        generator locked the route into a fixed 200 and lost failures
        (#100). The caller must consume (or abandon) the returned iterator
        to release the upstream connection."""
        base = self.base_url()
        if base is None:
            raise ProxyOffline("llama-server is not running")
        path = path.lstrip("/")
        if body is not None:
            body = await self._injected(path, body)
            headers = {**(headers or {}), "content-type": "application/json"}
        url = f"{base}/{path}" + (f"?{query}" if query else "")
        content = json.dumps(body).encode() if body is not None else None
        client = httpx.AsyncClient(timeout=STREAM_TIMEOUT)
        try:
            req = client.build_request(method, url, content=content,
                                       headers=self._forward_headers(headers or {}, inject_key))
            resp = await client.send(req, stream=True)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            await client.aclose()
            raise ProxyOffline(str(exc)) from exc
        except BaseException:
            # (#117) server died while reading headers (RemoteProtocolError),
            # malformed status line, or mid-send cancellation: never leak the
            # manually-built client — close it and let the route translate.
            await client.aclose()
            raise
        out_headers = {
            k: v for k, v in resp.headers.items()
            if k.lower() not in PROXY_SKIP_RESPONSE_HEADERS
        }

        async def body_iter() -> AsyncIterator[bytes]:
            try:
                async for chunk in resp.aiter_bytes():
                    yield chunk
            finally:
                await resp.aclose()
                await client.aclose()

        return resp.status_code, out_headers, body_iter()
