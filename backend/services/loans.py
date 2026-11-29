"""
Loans of discs and tapes.

A loan is a row in ``loans``: who has the item, since when, and when it came
back. An item is out while it has a row with no ``returned_on``; the table
allows one such row per item.

The disc and tape records still answer with ``loanedTo`` / ``loanedAt`` /
``returnedAt``, and still accept them in a PUT, because the web edit dialog and
the mobile app speak that shape. Those three keys are never stored in
``raw_data`` any more: ``take_loan_fields`` lifts them out of a request body,
``apply_fields`` turns them into table rows, and ``overlay`` puts the open loan
back on the way out.
"""

import uuid
from datetime import date, datetime, timezone
from typing import Any, Iterable

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import Loan

ITEM_TYPES = ("disc", "tape")
LOAN_KEYS = ("loanedTo", "loanedAt", "returnedAt")
MAX_BORROWER_LENGTH = 100


class LoanError(ValueError):
    """A loan request that cannot be carried out; the text is shown to the user."""


def today() -> date:
    return datetime.now(timezone.utc).date()


def parse_day(value: Any, label: str = "date") -> date | None:
    """A date from ``YYYY-MM-DD`` or a full ISO timestamp (the mobile app sends
    the latter). Empty values are None; anything else unreadable is an error."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        raise LoanError(f"The {label} is not a date: {text[:40]}") from None


def clean_borrower(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    name = " ".join(value.split())
    if not name:
        return None
    if len(name) > MAX_BORROWER_LENGTH:
        raise LoanError(f"The name is longer than {MAX_BORROWER_LENGTH} characters.")
    return name


def loan_to_dict(loan: Loan) -> dict[str, Any]:
    return {
        "id": loan.id,
        "itemType": loan.item_type,
        "itemId": loan.item_id,
        "borrower": loan.borrower,
        "loanedOn": loan.loaned_on.isoformat() if loan.loaned_on else None,
        "returnedOn": loan.returned_on.isoformat() if loan.returned_on else None,
    }


def take_loan_fields(body: dict[str, Any]) -> dict[str, Any] | None:
    """Remove the loan keys from a disc or tape body. Returns them when the
    body says something about the loan, None when it does not mention one (the
    loan is then left as it is)."""
    taken = {key: body.pop(key) for key in LOAN_KEYS if key in body}
    if "loanedTo" not in taken and "returnedAt" not in taken:
        return None
    return taken


def overlay(data: dict[str, Any], loan: Loan | None) -> dict[str, Any]:
    """The record as clients read it: the open loan as loanedTo/loanedAt."""
    data["loanedTo"] = loan.borrower if loan else None
    data["loanedAt"] = loan.loaned_on.isoformat() if loan and loan.loaned_on else None
    data["returnedAt"] = None
    return data


async def open_loan(db: AsyncSession, item_type: str, item_id: str) -> Loan | None:
    result = await db.execute(
        select(Loan).where(Loan.item_type == item_type, Loan.item_id == item_id, Loan.returned_on.is_(None))
    )
    return result.scalars().first()


async def open_loans(db: AsyncSession, item_type: str | None = None) -> list[Loan]:
    query = select(Loan).where(Loan.returned_on.is_(None))
    if item_type:
        query = query.where(Loan.item_type == item_type)
    return list((await db.execute(query)).scalars().all())


async def open_by_item(db: AsyncSession, item_type: str) -> dict[str, Loan]:
    return {loan.item_id: loan for loan in await open_loans(db, item_type)}


async def history(db: AsyncSession, item_type: str, item_id: str) -> list[Loan]:
    result = await db.execute(
        select(Loan)
        .where(Loan.item_type == item_type, Loan.item_id == item_id)
        .order_by(Loan.returned_on.is_(None).desc(), Loan.returned_on.desc(), Loan.created_at.desc())
    )
    return list(result.scalars().all())


def _check_order(loaned_on: date | None, returned_on: date | None) -> None:
    if loaned_on and returned_on and returned_on < loaned_on:
        raise LoanError("The return date is before the day it was lent.")


async def lend(
    db: AsyncSession, item_type: str, item_id: str, borrower: str, loaned_on: date | None,
) -> Loan:
    """Start a loan. The caller makes sure the item is not already out."""
    loan = Loan(id=str(uuid.uuid4()), item_type=item_type, item_id=item_id, borrower=borrower, loaned_on=loaned_on)
    db.add(loan)
    await db.flush()
    return loan


def close(loan: Loan, returned_on: date | None = None) -> None:
    day = returned_on or today()
    # A loan dated later than its return (a typo, or a phone on another day)
    # must still be closable: the return never precedes the start.
    if loan.loaned_on and day < loan.loaned_on:
        if returned_on:
            raise LoanError("The return date is before the day it was lent.")
        day = loan.loaned_on
    loan.returned_on = day


async def apply_fields(db: AsyncSession, item_type: str, item_id: str, fields: dict[str, Any]) -> None:
    """Bring the table in line with the loan keys of a disc or tape PUT.

    ``loanedTo`` with no ``returnedAt`` means it is out with that person: an
    open loan to the same person is kept (and re-dated when ``loanedAt`` was
    sent), a loan to someone else is closed today and a new one started.
    ``returnedAt``, or an empty ``loanedTo``, closes the open loan.
    """
    name = clean_borrower(fields.get("loanedTo"))
    since = parse_day(fields.get("loanedAt"), "lent date")
    returned = parse_day(fields.get("returnedAt"), "return date")
    current = await open_loan(db, item_type, item_id)

    if name and not returned:
        if current and current.borrower == name:
            if "loanedAt" in fields:
                current.loaned_on = since
            return
        if current:
            close(current)
            await db.flush()
        # No date given means it left today.
        await lend(db, item_type, item_id, name, since or today())
        return

    if name and returned:
        _check_order(since, returned)
        if current:
            current.borrower = name
            if "loanedAt" in fields:
                current.loaned_on = since
            _check_order(current.loaned_on, returned)
            current.returned_on = returned
        else:
            # A loan typed in after the fact, already over.
            loan = await lend(db, item_type, item_id, name, since)
            loan.returned_on = returned
        return

    if current:
        close(current, returned)


async def delete_for_item(db: AsyncSession, item_type: str, item_id: str) -> None:
    await db.execute(delete(Loan).where(Loan.item_type == item_type, Loan.item_id == item_id))


def lent_out_items(loans: Iterable[Loan], titles: dict[tuple[str, str], str]) -> list[dict[str, Any]]:
    """Open loans as the Stats page lists them. A loan whose item is gone is skipped."""
    items = [
        {"id": loan.item_id, "title": titles[(loan.item_type, loan.item_id)], "type": loan.item_type,
         "borrower": loan.borrower}
        for loan in loans
        if loan.returned_on is None and (loan.item_type, loan.item_id) in titles
    ]
    items.sort(key=lambda item: item["title"].lower())
    return items
