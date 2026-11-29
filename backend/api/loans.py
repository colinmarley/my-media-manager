"""
Loans
=====
Who has which disc or tape, and the history of each one.

  GET  /api/catalog/loans                         loans with the item's title; ?status=open (default) or all
  GET  /api/catalog/{discs|tapes}/{id}/loans      one item's loans, the open one first
  POST /api/catalog/{discs|tapes}/{id}/loans      lend it: {borrower, loanedOn?} (auth)
  POST /api/catalog/{discs|tapes}/{id}/loans/return   it is back: {returnedOn?} (auth)

The disc and tape PUT routes also accept loanedTo/loanedAt/returnedAt (see
services/loans.py); these routes are the direct way.
"""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.mobile_auth import require_any_auth
from db.database import get_db
from db.models import Disc, Loan, Tape
from services import loans as loan_service

router = APIRouter(prefix="/api/catalog", tags=["Loans"])

Kind = Literal["discs", "tapes"]
_MODELS = {"discs": ("disc", Disc), "tapes": ("tape", Tape)}


class LendRequest(BaseModel):
    borrower: str = Field(..., min_length=1, max_length=loan_service.MAX_BORROWER_LENGTH)
    loanedOn: str | None = None


class ReturnRequest(BaseModel):
    returnedOn: str | None = None


async def _item(db: AsyncSession, kind: str, item_id: str) -> tuple[str, object]:
    item_type, model = _MODELS[kind]
    row = (await db.execute(select(model).where(model.id == item_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail=f"{item_type.capitalize()} not found")
    return item_type, row


def _not_future(day, label: str) -> None:
    if day and day > loan_service.today():
        raise HTTPException(status_code=422, detail=f"The {label} is in the future.")


@router.get("/loans")
async def list_loans(
    status: Literal["open", "all"] = Query(default="open"),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    query = select(Loan)
    if status == "open":
        query = query.where(Loan.returned_on.is_(None))
    rows = (await db.execute(query.order_by(Loan.created_at.desc()))).scalars().all()
    titles: dict[tuple[str, str], str] = {}
    for item_type, model in _MODELS.values():
        ids = [loan.item_id for loan in rows if loan.item_type == item_type]
        if ids:
            found = await db.execute(select(model.id, model.title).where(model.id.in_(ids)))
            titles.update({(item_type, item_id): title for item_id, title in found.all()})
    return [
        {**loan_service.loan_to_dict(loan), "title": titles[(loan.item_type, loan.item_id)]}
        for loan in rows
        if (loan.item_type, loan.item_id) in titles
    ]


@router.get("/{kind}/{item_id}/loans")
async def list_item_loans(kind: Kind, item_id: str, db: AsyncSession = Depends(get_db)) -> list[dict]:
    item_type, _row = await _item(db, kind, item_id)
    return [loan_service.loan_to_dict(loan) for loan in await loan_service.history(db, item_type, item_id)]


@router.post("/{kind}/{item_id}/loans", dependencies=[Depends(require_any_auth)])
async def lend_item(kind: Kind, item_id: str, body: LendRequest, db: AsyncSession = Depends(get_db)) -> dict:
    item_type, _row = await _item(db, kind, item_id)
    try:
        borrower = loan_service.clean_borrower(body.borrower)
        loaned_on = loan_service.parse_day(body.loanedOn, "lent date")
    except loan_service.LoanError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if not borrower:
        raise HTTPException(status_code=422, detail="Enter who it is lent to.")
    _not_future(loaned_on, "lent date")
    current = await loan_service.open_loan(db, item_type, item_id)
    if current:
        raise HTTPException(status_code=409, detail=f"It is already lent to {current.borrower}. Mark it returned first.")
    loan = await loan_service.lend(db, item_type, item_id, borrower, loaned_on or loan_service.today())
    await db.commit()
    return loan_service.loan_to_dict(loan)


@router.post("/{kind}/{item_id}/loans/return", dependencies=[Depends(require_any_auth)])
async def return_item(
    kind: Kind, item_id: str, body: ReturnRequest | None = None, db: AsyncSession = Depends(get_db),
) -> dict:
    item_type, _row = await _item(db, kind, item_id)
    current = await loan_service.open_loan(db, item_type, item_id)
    if current is None:
        raise HTTPException(status_code=409, detail="It is not lent out.")
    try:
        returned_on = loan_service.parse_day(body.returnedOn if body else None, "return date")
        _not_future(returned_on, "return date")
        loan_service.close(current, returned_on)
    except loan_service.LoanError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    await db.commit()
    return loan_service.loan_to_dict(current)
