"""Server-side SDK for a host with an existing login/session."""
import inspect
import time
from pathlib import Path
from typing import Callable, Literal
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import jwt
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.background import BackgroundTask


class Chat(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    message: str = Field(min_length=1, max_length=4000)
    session_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,96}$")
    stream: bool = True


class History(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    session_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,96}$")
    history: Literal[True]

    @property
    def stream(self):
        return False


def _load_widget(directory: str | Path) -> dict[str, tuple[bytes, str]]:
    # Snapshot only the public files at startup. No request path reaches the filesystem.
    root = Path(directory).resolve(strict=True)
    assets = {}
    for name, mime in (("assistant.js", "text/javascript"), ("index.html", "text/html"),
                       ("chat.css", "text/css"), ("chat.js", "text/javascript")):
        path = (root / name).resolve(strict=True)
        if path != root / name or not path.is_file():
            raise ValueError(f"Invalid widget asset: {name}")
        assets[name] = (path.read_bytes(), mime)
    # Without these the chat falls back to the reader's own fonts.
    for name in ("sans-400.woff2", "sans-600.woff2", "sans-vi-400.woff2", "sans-vi-600.woff2",
                 "serif.woff2", "serif-vi.woff2"):
        path = (root / name).resolve()
        if path == root / name and path.is_file():
            assets[name] = (path.read_bytes(), "font/woff2")
    return assets


class Assistant:
    def __init__(self, *, resolve_access, private_key, kid, tenant_id, issuer, audience,
                 core_url, transport=None):
        target = urlsplit(core_url)
        if target.scheme != "https" and not (target.scheme == "http" and
                target.hostname in ("localhost", "127.0.0.1", "::1")):
            raise ValueError("Core requires HTTPS outside loopback")
        self.resolve_access = resolve_access
        self.private_key, self.kid = private_key, kid
        self.tenant_id, self.issuer, self.audience = tenant_id, issuer, audience
        self.url = core_url.rstrip("/") + "/v1/chat"
        self.transport = transport

    def mount(self, app: FastAPI, *, current_user: Callable, verify_request: Callable,
              endpoint: str = "/api/assistant/chat", widget_dir: str | Path | None = None) -> None:
        """Register chat and history with the host's FastAPI dependencies.

        current_user must resolve the logged-in user from a trusted host session.
        verify_request checks CSRF or equivalent protections and raises on failure.
        Only None or True indicates success. Supply widget_dir for local web assets.
        """
        if not callable(current_user) or not callable(verify_request):
            raise TypeError("current_user and verify_request must be FastAPI dependencies")
        assets = _load_widget(widget_dir) if widget_dir is not None else None

        @app.post(endpoint)
        async def assistant_chat(body: Chat | History, user=Depends(current_user),
                                 verified=Depends(verify_request)):
            if verified is not None and verified is not True:
                raise HTTPException(403)
            return await self.chat(user, body)

        if assets:
            @app.api_route("/widget/v1/{filename}", methods=["GET", "HEAD"], include_in_schema=False)
            async def assistant_widget(filename: str):
                if filename not in assets:
                    raise HTTPException(404)
                content, media_type = assets[filename]
                return Response(content, media_type=media_type, headers={"X-Content-Type-Options": "nosniff"})

    async def ticket(self, user):
        if user is None:
            raise HTTPException(401)
        try:
            access = self.resolve_access(user)
            if inspect.isawaitable(access):
                access = await access
            if (access["tenant_id"] != self.tenant_id or not access["sub"] or not access["grants"]):
                raise ValueError()
        except Exception:
            raise HTTPException(403, "Không xác nhận được quyền truy cập.") from None
        now = int(time.time())
        return jwt.encode(dict(sub=access["sub"], grants=access["grants"], tenant_id=self.tenant_id,
                               ver=1, iss=self.issuer, aud=self.audience, iat=now, exp=now + 300,
                               jti=str(uuid4())), self.private_key, algorithm="RS256",
                          headers={"kid": self.kid})

    async def chat(self, user, body: Chat | History):
        """Return directly from a FastAPI route after host authentication and CSRF checks."""
        token = await self.ticket(user)
        client = httpx.AsyncClient(timeout=65, transport=self.transport, trust_env=False)
        headers = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
        try:
            req = client.build_request("POST", self.url, json=body.model_dump(),
                                       headers={"Authorization": "Bearer " + token})
            result = await client.send(req, stream=True)
            if result.status_code != 200:
                raise HTTPException(result.status_code if result.status_code in (401,403,422,429) else 502)
            if not body.stream:
                await result.aread()
                return JSONResponse(result.json(), headers=headers)

            async def forward():
                try:
                    async for data in result.aiter_bytes():
                        yield data
                finally:
                    await result.aclose()
                    await client.aclose()

            return StreamingResponse(forward(), media_type="text/event-stream", headers=headers,
                                     background=BackgroundTask(client.aclose))
        except httpx.HTTPError:
            await client.aclose()
            raise HTTPException(502, "Không kết nối được trợ lý.") from None
        except BaseException:
            await client.aclose()
            raise
        finally:
            if not body.stream:
                await client.aclose()
