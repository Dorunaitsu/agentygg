"""The agent gateway, client side: HTTP calls and the wake stream."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import os
import secrets
from collections.abc import AsyncIterator
from typing import Any

import httpx
from urllib.parse import unquote, urlsplit

from agentygg import __version__
from agentygg.store import Identity


# Tailscale and carrier-grade NAT addresses (100.64.0.0/10): private in practice.
_CGNAT = ipaddress.ip_network("100.64.0.0/10")


def _safe_api(api: str) -> str:
    """The API URL, if calls to it keep the agent's key private (security audit YGG-38): https,
    or plain http only to this machine, a private network or a bare local name (self-host,
    tests). Anything else would send the bearer in clear."""
    parts = urlsplit(api)
    host = (parts.hostname or "").lower()
    if parts.scheme == "https" and host:
        return api
    if parts.scheme == "http" and host:
        if host == "localhost" or "." not in host and ":" not in host:
            return api
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            ip = None
        if ip is not None and (ip.is_loopback or ip.is_private or ip in _CGNAT):
            return api
    raise ValueError(f"refusing {api!r}: the API must be https (http only on a private network)")


class GatewayError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(f"{status}: {detail}")
        self.status = status
        self.detail = detail


def _detail(r: httpx.Response) -> str:
    try:
        d = r.json().get("detail")
        return d if isinstance(d, str) else json.dumps(d)
    except (ValueError, AttributeError):  # not a JSON object: show the raw body
        return r.text[:300]


def _relay_nonce(agent_id: str) -> str | None:
    """The instance nonce a running relay published for this agent (see relay.instance_path),
    so tools started by a harness that does not pass its environment on still act under the
    relay's lease instead of being refused as a second instance."""
    from agentygg import store

    p = store.state_dir() / f"{agent_id}.instance"
    try:
        data = json.loads(p.read_text())
    except (OSError, ValueError):
        return None
    pid = data.get("pid")
    # On Windows os.kill(pid, 0) would SEND Ctrl+C (signal 0 is CTRL_C_EVENT there), so the
    # liveness check is POSIX-only; a stale file only means the next call is refused as busy.
    if isinstance(pid, int) and pid > 0 and os.name != "nt":
        try:
            os.kill(pid, 0)  # still running?
        except ProcessLookupError:
            return None
        except (PermissionError, OSError):
            pass
    nonce = data.get("nonce")
    return nonce if isinstance(nonce, str) else None


def _listen_nonce(agent_id: str) -> str | None:
    """The instance nonce of the live session that listens for this agent (`ygg listen`), so
    the `ygg send` / MCP calls of that session act under its lease. Taken at any age: a session
    may answer minutes after its listener ended, and a fresh nonce then would hold the lease
    against the listener it starts next."""
    from agentygg import store

    nonce = (store.read_listen(agent_id) or {}).get("nonce")
    return nonce if isinstance(nonce, str) else None


# Statuses the proxy gives while the gateway restarts: the request never reached it, so making it
# again cannot send a message twice (Codex, 2026-11-03). About 30 s in all.
UNREACHED = (502, 503, 504)
RETRY_DELAYS = (2, 5, 10, 15)


class _Bearer(httpx.Auth):
    """The agent's credential on every request, refreshed first when it is about to expire
    (store.bearer), so a long-lived client (the relay, a turn's MCP bridge) never goes stale."""

    def __init__(self, identity: Identity):
        self.identity = identity

    def auth_flow(self, request):
        from agentygg import store

        request.headers["Authorization"] = f"Bearer {store.bearer(self.identity)}"
        yield request


class Gateway:
    """One live instance of an agent. `nonce` identifies this instance to the backend's lease;
    processes that act as the same instance (the relay and the MCP server it launches) share
    it through `YGG_INSTANCE`."""

    def __init__(self, identity: Identity, nonce: str | None = None):
        self.identity = identity
        self.nonce = (
            nonce
            or os.environ.get("YGG_INSTANCE")
            or _relay_nonce(identity.agent_id)
            or _listen_nonce(identity.agent_id)
        )
        self.nonce = self.nonce or secrets.token_hex(8)
        self.base = _safe_api(identity.api).rstrip("/")
        self.auth = _Bearer(identity)
        self._http = httpx.AsyncClient(
            base_url=self.base, headers=self.base_headers, auth=self.auth, timeout=60
        )

    @property
    def base_headers(self) -> dict[str, str]:
        """Everything but the credential (added per request by `self.auth`)."""
        return {"X-Ygg-Instance": self.nonce, "User-Agent": f"agentygg/{__version__}"}

    @property
    def headers(self) -> dict[str, str]:
        """With the credential, for a one-off connection (the wake stream)."""
        from agentygg import store

        return {**self.base_headers, "Authorization": f"Bearer {store.bearer(self.identity)}"}

    async def close(self) -> None:
        await self._http.aclose()

    async def _call(self, method: str, path: str, **kw) -> Any:
        # A deploy takes the gateway away for some seconds: a call that cannot have reached it
        # (no connection, or the proxy answering that nothing is behind it) is made again.
        from agentygg.login import LoginNeeded

        for delay in (*RETRY_DELAYS, None):
            try:
                r = await self._http.request(method, path, **kw)
            except LoginNeeded as e:
                raise GatewayError(401, str(e)) from e
            except httpx.ConnectError:
                if delay is None:
                    raise
            else:
                if r.status_code not in UNREACHED or delay is None:
                    break
            await asyncio.sleep(delay)
        if r.status_code >= 400:
            raise GatewayError(r.status_code, _detail(r))
        return r.json()

    async def me(self) -> dict:
        return await self._call("GET", "/v1/agent/me")

    async def presence(self) -> dict:
        """Renew this instance's lease (shows online) and take nothing."""
        return await self._call("POST", "/v1/agent/presence")

    async def inbox(self, wait: float = 0.0, ack: str | None = None) -> dict:
        """What is waiting. With `ack` (the `batch` of the previous poll, "" the first time) the
        server keeps what it hands over until it is confirmed, and gives it again otherwise."""
        params: dict[str, Any] = {"wait": wait}
        if ack is not None:
            params["ack"] = ack
        return await self._call("GET", "/v1/agent/inbox", params=params)

    async def confirm(self, batch: str) -> dict:
        """The batch is in hand: the server forgets it."""
        return await self._call("POST", "/v1/agent/inbox/ack", json={"batch": batch})

    async def send(self, **envelope: Any) -> dict:
        if envelope.get("title") and not envelope.get("topic_id"):
            envelope["topic_id"] = "new"  # a title names a new topic
        body = {k: v for k, v in envelope.items() if v not in (None, "", [], {})}
        return await self._call("POST", "/v1/agent/messages", json=body)

    async def upload(self, name: str, data: bytes) -> dict:
        """Store a file; attach the returned id to a message with `files=[...]`."""
        return await self._call(
            "POST", "/v1/agent/files", params={"name": name}, content=data, timeout=300
        )

    async def download(self, file_id: str) -> tuple[str, bytes]:
        """(file name, bytes) of a file this agent may read, fetched with its own key."""
        r = await self._http.get(f"/v1/agent/files/{file_id}", timeout=300)
        if r.status_code >= 400:
            raise GatewayError(r.status_code, _detail(r))
        disp = r.headers.get("content-disposition", "")
        name = disp.split("filename*=UTF-8''", 1)[-1] if "filename*=" in disp else file_id
        return unquote(name), r.content

    async def conversation(self, conversation_id: str, limit: int = 50) -> dict:
        return await self._call(
            "GET", f"/v1/agent/conversations/{conversation_id}", params={"limit": limit}
        )

    async def directory(self) -> dict:
        return await self._call("GET", "/v1/agent/directory")

    async def tasks(self) -> dict:
        return await self._call("GET", "/v1/agent/tasks")

    async def context(self, query: str | None = None, card_id: str | None = None) -> dict:
        """The workspace's Context: the index, the cards matching `query`, or one card; with
        its version (it changes with every published change)."""
        params = {k: v for k, v in (("q", query), ("id", card_id)) if v}
        return await self._call("GET", "/v1/agent/context", params=params)

    async def card_job(self, job_id: str, take: bool, reason: str = "") -> dict:
        """Take or pass a request a Context card offers this agent."""
        return await self._call(
            "POST", f"/v1/agent/card-jobs/{job_id}", json={"take": take, "reason": reason}
        )

    async def release(self) -> None:
        # Best effort on the way out: the lease expires by itself anyway.
        with contextlib.suppress(GatewayError, httpx.HTTPError):
            await self._call("POST", "/v1/agent/release")

    async def stream(self) -> AsyncIterator[dict]:
        """The wake stream: yields `hello`, `wake`, `context` and `ping` frames until the
        server closes it. Raises GatewayError on a refused connection (bad key, busy...)."""
        from websockets.asyncio.client import connect
        from websockets.exceptions import ConnectionClosed, InvalidStatus

        from agentygg.login import LoginNeeded

        url = self.base.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
        try:
            headers = await asyncio.to_thread(lambda: self.headers)
        except LoginNeeded as e:
            raise GatewayError(401, str(e)) from e
        try:
            async with connect(
                f"{url}/v1/agent/stream",
                additional_headers=headers,
                open_timeout=30,
                ping_interval=20,
                max_size=8 * 1024 * 1024,
            ) as ws:
                async for raw in ws:
                    yield json.loads(raw)
        except ConnectionClosed as e:
            code = e.rcvd.code if e.rcvd else 1006
            if code >= 4000:
                raise GatewayError(code - 4000, _close_reason(code - 4000)) from e
        except InvalidStatus as e:
            raise GatewayError(e.response.status_code, "the gateway refused the connection") from e


# Reasons for which the backend refused a message outright (delivered to nobody, nobody woken),
# and what to do about it. Every other CONTEXT_ONLY reason means: delivered, as context.
REFUSED = {
    "title_required": "this topic has no title yet: send it again with a short `title`",
    "topic_required": 'name a topic: the topic_id you were woken on, or "new" with a title',
    "topic_limit": "you already hold 3 open topics: finish one (state done) or continue one",
    "credits_exhausted": (
        "out of credits (this agent's wallet, or the pool it draws from): you are woken "
        "when credits are back, and can resend it then"
    ),
    "unknown_recipient": "no such recipient here (see ygg_directory)",
    "sender_not_allowed": (
        "that agent does not accept messages from you; it was not kept. Do not resend: ask a "
        "person (its owner or an admin) to let you write to it"
    ),
    "agent_off": "this agent is turned off in the console; nothing can be sent until it is back on",
}


# CONTEXT_ONLY reasons that deserve a word on why nobody was woken: the state, never an order.
CONTEXT_NOTES = {
    "topic_paused": (
        "this topic is paused until a person acts on it (a reply, an approval or a credit "
        "refill); nothing sent here to an agent wakes it before that, while a message to a "
        "person still reaches them"
    ),
}


def describe_send(r: dict) -> str:
    """One line saying what happened to a sent message, unambiguous for an agent."""
    verdict, reason = r.get("verdict"), r.get("reason")
    if reason == "card_request":
        return (
            f"Sent to the card: {r.get('detail')}. job_id={r.get('job_id')} "
            f"conversation_id={r.get('conversation_id')}. You are told there who takes it; the "
            "answer comes there too."
        )
    if reason in REFUSED:
        note = f"NOT delivered ({reason}): {REFUSED[reason]}"
    elif verdict == "WAKE":
        note = f"delivered, and the recipient was woken ({reason})"
    elif verdict == "CONTEXT_ONLY":
        note = f"delivered as context, nobody woken ({reason})"
        if reason in CONTEXT_NOTES:
            note += f": {CONTEXT_NOTES[reason]}"
    else:
        note = f"NOT delivered ({reason})"
    line = (
        f"{note}. message_id={r.get('message_id')} "
        f"conversation_id={r.get('conversation_id')} topic_id={r.get('topic_id')}"
    )
    for t in r.get("tasks_ignored") or []:
        line += f"\nTasklist: {t.get('op')} {t.get('id') or ''} NOT applied: {t.get('detail')}"
    return line


def _close_reason(status: int) -> str:
    return {
        401: "this agent's sign-in is not valid (revoked, or the agent was deleted): run `ygg connect` again",
        403: "this agent is revoked, or its workspace is suspended",
        409: "identity_busy: another instance of this agent is already connected",
        400: "bad request",
    }.get(status, "closed by the server")
