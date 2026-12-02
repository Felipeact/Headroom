import uuid
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth import Member, require_member
from app.db import get_session
from app.modules.accounts.service import Role
from app.modules.bank_import import service
from app.modules.bank_import.intake import StatementRefused
from app.modules.bank_import.models import ImportStatus, StatementType
from app.modules.bank_import.parsers.common import StatementParseError
from app.modules.bank_import.parsers.words import MAX_PDF_BYTES
from app.problems import ProblemDetails, ValidationProblemDetails

IMPORT_NOT_FOUND = "Statement import not found."
ALREADY_IMPORTED = "This statement overlaps one you already imported. Delete the earlier import to replace it."

router = APIRouter(tags=["bank_import"])

SessionDep = Annotated[Session, Depends(get_session)]
# Owners and bookkeepers may import statements; a bookkeeper works with the owner's data.
MemberDep = Annotated[Member, Depends(require_member(Role.OWNER, Role.BOOKKEEPER))]

ERRORS: dict[int | str, dict[str, object]] = {
    status.HTTP_403_FORBIDDEN: {"model": ProblemDetails},
    status.HTTP_404_NOT_FOUND: {"model": ProblemDetails},
    status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": ValidationProblemDetails},
}


class StatementTransactionOut(BaseModel):
    position: int
    occurred_on: date
    posted_on: date | None
    description: str
    # Our sign: money in positive, money out negative.
    amount_cents: int
    currency: str
    balance_cents: int | None


class StatementImportOut(BaseModel):
    id: uuid.UUID
    statement_type: StatementType
    account_mask: str
    period_start: date
    period_end: date
    currency: str
    status: ImportStatus
    totals: dict[str, int]
    transaction_count: int
    created_at: datetime
    confirmed_at: datetime | None


class StatementImportDetail(StatementImportOut):
    transactions: list[StatementTransactionOut]


class StatementImportList(BaseModel):
    items: list[StatementImportOut]


def _summary(view: service.ImportView) -> StatementImportOut:
    return StatementImportOut.model_validate(view, from_attributes=True)


def _detail(detail: service.ImportDetail) -> StatementImportDetail:
    return StatementImportDetail(
        **_summary(detail.statement).model_dump(),
        transactions=[
            StatementTransactionOut.model_validate(t, from_attributes=True)
            for t in detail.transactions
        ],
    )


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=IMPORT_NOT_FOUND)


def _duplicate() -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=ALREADY_IMPORTED)


@router.post(
    "/businesses/{business_id}/statement-imports",
    status_code=status.HTTP_201_CREATED,
    response_model=StatementImportDetail,
    responses={
        **ERRORS,
        status.HTTP_409_CONFLICT: {"model": ProblemDetails},
        status.HTTP_413_CONTENT_TOO_LARGE: {"model": ProblemDetails},
        status.HTTP_415_UNSUPPORTED_MEDIA_TYPE: {"model": ProblemDetails},
    },
)
def upload_statement(
    member: MemberDep,
    session: SessionDep,
    file: Annotated[UploadFile, File()],
) -> StatementImportDetail:
    # Read one byte past the limit so an oversized file is refused without reading it all.
    data = file.file.read(MAX_PDF_BYTES + 1)
    try:
        detail = service.upload(
            session,
            business_id=member.business_id,
            user_id=member.user_id,
            pdf_bytes=data,
        )
    except StatementRefused as refusal:
        raise HTTPException(refusal.status, detail=refusal.detail) from None
    except StatementParseError as error:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)
        ) from None
    except service.DuplicateStatementError:
        raise _duplicate() from None
    return _detail(detail)


@router.get(
    "/businesses/{business_id}/statement-imports",
    response_model=StatementImportList,
    responses=ERRORS,
)
def list_statement_imports(
    member: MemberDep, session: SessionDep
) -> StatementImportList:
    items = service.list_imports(session, business_id=member.business_id)
    return StatementImportList(items=[_summary(i) for i in items])


@router.get(
    "/businesses/{business_id}/statement-imports/{import_id}",
    response_model=StatementImportDetail,
    responses=ERRORS,
)
def get_statement_import(
    import_id: uuid.UUID, member: MemberDep, session: SessionDep
) -> StatementImportDetail:
    try:
        detail = service.get_import(
            session, business_id=member.business_id, import_id=import_id
        )
    except service.ImportNotFoundError:
        raise _not_found() from None
    return _detail(detail)


@router.post(
    "/businesses/{business_id}/statement-imports/{import_id}/confirm",
    response_model=StatementImportDetail,
    responses={**ERRORS, status.HTTP_409_CONFLICT: {"model": ProblemDetails}},
)
def confirm_statement_import(
    import_id: uuid.UUID, member: MemberDep, session: SessionDep
) -> StatementImportDetail:
    try:
        detail = service.confirm(
            session,
            business_id=member.business_id,
            user_id=member.user_id,
            import_id=import_id,
        )
    except service.ImportNotFoundError:
        raise _not_found() from None
    except service.DuplicateStatementError:
        raise _duplicate() from None
    return _detail(detail)


@router.delete(
    "/businesses/{business_id}/statement-imports/{import_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=ERRORS,
)
def delete_statement_import(
    import_id: uuid.UUID, member: MemberDep, session: SessionDep
) -> None:
    try:
        service.delete(
            session,
            business_id=member.business_id,
            user_id=member.user_id,
            import_id=import_id,
        )
    except service.ImportNotFoundError:
        raise _not_found() from None
