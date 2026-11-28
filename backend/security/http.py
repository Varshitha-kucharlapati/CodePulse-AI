from fastapi import Request
from starlette.types import ASGIApp, Receive, Scope, Send

from backend.api.errors import problem

MAX_BODY = 2 * 1024 * 1024


class BodyLimit:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if (
            scope["type"] != "http"
            or scope["method"] not in {"POST", "PUT", "PATCH", "DELETE"}
            or scope["path"] == "/api/v1/github/webhook"
        ):
            return await self.app(scope, receive, send)
        request = Request(scope, receive)
        lengths = request.headers.getlist("content-length")
        if len(lengths) > 1 or (lengths and "transfer-encoding" in request.headers):
            return await problem(request, 400, code="invalid_content_length")(scope, receive, send)
        length = lengths[0] if lengths else None
        if length is not None and (
            not length.isascii() or len(length) > 18 or not length.isdecimal()
        ):
            return await problem(request, 400, code="invalid_content_length")(scope, receive, send)
        if length is not None and int(length) > MAX_BODY:
            return await problem(request, 413, code="request_body_limit")(scope, receive, send)
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > MAX_BODY:
                return await problem(request, 413, code="request_body_limit")(scope, receive, send)
            body.extend(chunk)
            if not message.get("more_body"):
                break
        consumed = False

        async def replay():
            nonlocal consumed
            if consumed:
                return await receive()
            consumed = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, replay, send)
