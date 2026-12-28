"""Bank statement upload, analysis and removal."""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from munshi.api.common import rebuild
from munshi.api.deps import AppSettings, CurrentSession, DbSession, RequestCurrency
from munshi.ingest import statements as statement_parsers
from munshi.intake import statements as intake_statements
from munshi.ledger import pipeline
from munshi.ledger import statements as stm
from munshi.platform.models import Person, Statement
from munshi.platform.models.audit import record_audit

UPLOAD_PATH = "/api/statements"
PASSWORD_HEADER = "X-Statement-Password"  # noqa: S105 (a header name, not a secret)
RAW_TYPES = ("application/pdf", "text/csv")

router = APIRouter(prefix=UPLOAD_PATH, tags=["statements"])


class StatementUpload(BaseModel):
    """JSON form of an upload (the UI sends the raw PDF instead; see ``upload_statement``)."""

    person_id: int
    file_name: str = Field(min_length=1, max_length=255)
    # The PDF or CSV, base64-encoded.
    data: str = Field(min_length=8, max_length=(intake_statements.MAX_BYTES * 4) // 3 + 8)
    # Used once to open a protected PDF; never stored or logged.
    password: str | None = Field(default=None, max_length=128)


@router.get("")
def list_statements(db: DbSession, _s: CurrentSession) -> dict[str, Any]:
    if db.scalar(select(Person.id).where(Person.relationship == "self")) is None:
        pipeline.self_person(db)  # "You" must be choosable before any alert has arrived
        db.commit()
    people = [
        {"id": p.id, "name": p.name, "relationship": p.relationship}
        for p in db.scalars(select(Person).order_by(Person.id))
        if p.relationship != "friend"
    ]
    return {
        "items": stm.list_statements(db),
        "people": people,
        "supported": statement_parsers.SUPPORTED_BANKS,
    }


@dataclass(frozen=True)
class _Upload:
    person_id: int
    file_name: str
    data: bytes
    password: str | None


async def _read_upload(
    request: Request,
    person_id: int | None = Query(default=None),
    file_name: str | None = Query(default=None, min_length=1, max_length=255),
) -> _Upload:
    """The PDF or CSV as the raw body (``Content-Type: application/pdf`` or ``text/csv``, ~25%
    smaller than base64 JSON and decoded once), with person and file name in the query and the
    PDF password in a header; or the older base64 JSON body."""
    too_big = HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "The file is larger than 25 MB.")
    if request.headers.get("content-type", "") in RAW_TYPES:
        if person_id is None or not file_name:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "person_id and file_name are required"
            )
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > intake_statements.MAX_BYTES:
            raise too_big
        chunks, size = [], 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > intake_statements.MAX_BYTES:
                raise too_big
            chunks.append(chunk)
        password = request.headers.get(PASSWORD_HEADER) or None
        if password is not None and len(password) > 128:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "password too long")
        return _Upload(
            person_id=person_id, file_name=file_name, data=b"".join(chunks), password=password
        )
    try:
        body = StatementUpload.model_validate_json(await request.body())
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid upload") from exc
    try:
        data = base64.b64decode(body.data, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "file data is not base64"
        ) from exc
    return _Upload(
        person_id=body.person_id,
        file_name=body.file_name,
        data=data,
        password=body.password or None,
    )


@router.post("", status_code=status.HTTP_201_CREATED)
def upload_statement(
    session: CurrentSession,  # before the body is read: no 25 MB reads for strangers
    upload: Annotated[_Upload, Depends(_read_upload)],
    db: DbSession,
    settings: AppSettings,
    currency: RequestCurrency,
) -> dict[str, Any]:
    try:
        statement, created = intake_statements.upload(
            db,
            data=upload.data,
            file_name=upload.file_name,
            person_id=upload.person_id,
            password=upload.password,
            currency=currency,
        )
    except intake_statements.StatementError as exc:
        db.rollback()
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, {"code": exc.code, "message": str(exc)}
        ) from exc
    if created:
        record_audit(
            db,
            actor=f"user:{session.user_id}",
            action="statement.upload",
            object_type="statement",
            object_id=statement.id,
        )
        rebuild(db, settings)
    db.commit()
    result = stm.detail(db, statement)
    result["created"] = created
    return result


def _get(db: DbSession, statement_id: int) -> Statement:
    statement = db.get(Statement, statement_id)
    if statement is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "statement not found")
    return statement


@router.get("/{statement_id}")
def statement_detail(statement_id: int, db: DbSession, _s: CurrentSession) -> dict[str, Any]:
    return stm.detail(db, _get(db, statement_id))


@router.delete("/{statement_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_statement(
    statement_id: int, db: DbSession, session: CurrentSession, settings: AppSettings
) -> None:
    intake_statements.delete_statement(db, _get(db, statement_id))
    record_audit(
        db,
        actor=f"user:{session.user_id}",
        action="statement.delete",
        object_type="statement",
        object_id=statement_id,
    )
    rebuild(db, settings)
    db.commit()
