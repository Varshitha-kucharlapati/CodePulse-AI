from http import HTTPStatus

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field


class FieldIssue(BaseModel):
    location: list[str | int]
    code: str


class ProblemDetail(BaseModel):
    code: str
    message: str
    request_id: str
    fields: list[FieldIssue] = Field(default_factory=list)


class Problem(BaseModel):
    error: ProblemDetail


ERRORS = {
    code: {"model": Problem, "description": HTTPStatus(code).phrase}
    for code in (401, 403, 404, 409, 422, 429, 500, 502, 503)
}


def problem(
    request: Request, status: int, *, detail=None, code=None, fields=(), headers=None, extra=None
):
    http = HTTPStatus._value2member_map_.get(status, HTTPStatus.INTERNAL_SERVER_ERROR)
    fallback = http.name.lower()
    message = detail if isinstance(detail, str) else http.phrase
    identifier = code or (detail.get("code") if isinstance(detail, dict) else None) or fallback
    if not request.url.path.startswith("/api/v1/"):
        return JSONResponse(
            extra or {"detail": detail or message}, status_code=status, headers=headers
        )
    body = {
        "error": {
            "code": identifier,
            "message": message,
            "request_id": request.state.request_id,
            "fields": list(fields),
        }
    }
    body.update(extra or {})
    if detail is not None:
        body["detail"] = detail
    return JSONResponse(body, status_code=status, headers=headers)
