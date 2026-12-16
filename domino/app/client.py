"""Read-only Home Assistant client.

The Supervisor token is sent as a WebSocket auth message or an Authorization
header and is never written to disk, the database, or a log line. Every call
goes through the allow-list first.
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from .allowlist import check_rest, check_supervisor, check_ws
from .logging_redact import REDACT


class HaError(RuntimeError):
    """A Home Assistant call failed. The message never includes the token."""


class HaClient:
    def __init__(
        self,
        *,
        ws_url: str,
        rest_url: str,
        supervisor_url: str | None,
        token: str,
        direct: bool = False,
    ):
        if not token:
            raise HaError("No access token is set")
        self.ws_url = ws_url
        self.rest_url = rest_url.rstrip("/")
        self.supervisor_url = supervisor_url.rstrip("/") if supervisor_url else None
        self.direct = direct
        self._token = token
        self.ha_version = ""
        self._ws = None
        self._http: httpx.AsyncClient | None = None
        self._next_id = 1
        REDACT.add(token)

    @classmethod
    def from_env(cls) -> "HaClient":
        token = os.environ.get("SUPERVISOR_TOKEN", "")
        if not token:
            raise HaError("SUPERVISOR_TOKEN is not set")
        return cls(
            ws_url=os.environ.get("HSM_WS_URL", "ws://supervisor/core/websocket"),
            rest_url=os.environ.get("HSM_REST_URL", "http://supervisor/core/api"),
            supervisor_url=os.environ.get("HSM_SUPERVISOR_URL", "http://supervisor"),
            token=token,
            direct=False,
        )

    @classmethod
    def for_home_assistant(cls, url: str | None = None, token: str | None = None) -> "HaClient":
        """Connect to Core directly. The token is a long-lived access token.

        ``url`` and ``token`` default to the ``HA_URL`` and ``HA_TOKEN``
        environment variables. The token stays in memory for the connection.
        It is not logged or written to disk. The URL must not carry
        credentials, a query, or a fragment, so a token cannot hide in it.
        """
        base = url if url is not None else os.environ.get("HA_URL", "")
        secret = token if token is not None else os.environ.get("HA_TOKEN", "")
        REDACT.add(secret)
        if not str(base).strip():
            raise HaError("HA_URL is not set")
        if not secret:
            raise HaError("HA_TOKEN is not set")
        ws_url, rest_url = _standalone_urls(str(base).strip())
        return cls(
            ws_url=ws_url,
            rest_url=rest_url,
            supervisor_url=None,
            token=secret,
            direct=True,
        )

    async def __aenter__(self) -> "HaClient":
        import websockets

        self._http = httpx.AsyncClient(timeout=30)
        # The default 1 MiB cap closes the socket (1009) on a real entity registry.
        self._ws = await websockets.connect(
            self.ws_url,
            open_timeout=10,
            close_timeout=5,
            max_size=_ws_max_size(),
        )
        hello = json.loads(await asyncio.wait_for(self._ws.recv(), 10))
        if hello.get("type") != "auth_required":
            raise HaError("Home Assistant did not ask for authentication")
        self.ha_version = str(hello.get("ha_version") or "")
        await self._ws.send(json.dumps({"type": "auth", "access_token": self._token}))
        auth = json.loads(await asyncio.wait_for(self._ws.recv(), 10))
        if auth.get("type") != "auth_ok":
            raise HaError("Home Assistant rejected the access token")
        if auth.get("ha_version"):
            self.ha_version = str(auth["ha_version"])
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._ws is not None:
            await self._ws.close()
        if self._http is not None:
            await self._http.aclose()

    async def ws(self, command: str, **params: Any) -> Any:
        check_ws(command)
        if self._ws is None:
            raise HaError("WebSocket is not connected")
        message_id = self._next_id
        self._next_id += 1
        await self._ws.send(json.dumps({"id": message_id, "type": command, **params}))
        while True:
            raw = await asyncio.wait_for(self._ws.recv(), 30)
            message = json.loads(raw)
            if message.get("id") != message_id:
                continue
            if not message.get("success", False):
                code = (message.get("error") or {}).get("code") or "error"
                raise HaError(f"{command} failed ({code})")
            return message.get("result")

    def rest_target(self, path: str) -> str:
        check_rest(path)
        if self.direct:
            return self.rest_url + path
        return self.rest_url + _core_suffix(path)

    async def rest_get(self, path: str) -> Any:
        return await self._get(self.rest_target(path), path)

    async def supervisor_get(self, path: str) -> Any:
        check_supervisor(path)
        if not self.supervisor_url:
            raise HaError("Installed apps are not available without the Supervisor")
        body = await self._get(self.supervisor_url + path, path)
        if isinstance(body, dict) and body.get("result") == "error":
            raise HaError(f"GET {path} was refused")
        if isinstance(body, dict) and "data" in body and "result" in body:
            return body["data"]
        return body

    async def _get(self, url: str, label: str) -> Any:
        if self._http is None:
            raise HaError("HTTP client is not open")
        try:
            response = await self._http.get(
                url,
                headers={"Authorization": f"Bearer {self._token}", "Accept": "application/json"},
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise HaError(f"GET {label} failed ({exc.response.status_code})") from None
        except httpx.HTTPError:
            raise HaError(f"GET {label} failed") from None
        if not response.content:
            return None
        return response.json()


def _ws_max_size() -> int | None:
    """Incoming frame cap. Unset means unlimited. ``HSM_WS_MAX_SIZE`` is bytes."""
    raw = os.environ.get("HSM_WS_MAX_SIZE", "").strip().lower()
    if raw in {"", "none", "unlimited"}:
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    if value <= 0:
        return None
    return value


def open_client() -> HaClient:
    """The Supervisor client, or a direct client when HA_URL or HA_TOKEN is set."""
    if os.environ.get("HA_URL") or os.environ.get("HA_TOKEN"):
        return HaClient.for_home_assistant()
    return HaClient.from_env()


def _standalone_urls(base: str) -> tuple[str, str]:
    parsed = urlsplit(base)
    if (
        parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.scheme not in {"http", "https"}
        or not parsed.hostname
    ):
        raise HaError("HA_URL must be an http or https address without credentials or a query")
    path = parsed.path.rstrip("/")
    rest = urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))
    ws_scheme = "wss" if parsed.scheme == "https" else "ws"
    ws = urlunsplit((ws_scheme, parsed.netloc, f"{path}/api/websocket", "", ""))
    return ws, rest


def _core_suffix(path: str) -> str:
    """Map a Core path (/api/...) onto the Supervisor proxy (/core/api/...)."""
    parsed = urlsplit(path)
    if parsed.scheme or parsed.netloc or not path.startswith("/api/"):
        raise HaError("REST path is not allow-listed")
    suffix = path[len("/api") :]
    return urlunsplit(("", "", suffix, "", ""))
