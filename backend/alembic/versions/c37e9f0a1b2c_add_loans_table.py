"""add the loans table and move loans out of raw_data

Revision ID: c37e9f0a1b2c
Revises: b26d7e8f9a0b
Create Date: 2026-11-29

Loans were three free-form keys (``loanedTo`` / ``loanedAt`` / ``returnedAt``)
inside the ``raw_data`` of a disc or tape, which is what the web edit dialog
and the mobile app wrote. They become rows of ``loans``. A record that names a
borrower becomes one row, open unless it also carried a return date, and the
three keys are then removed from ``raw_data`` so there is one place to read.

Production had no loan when this was written (five discs carried the keys, all
null). Other spellings the old Stats code guessed at (``loans`` lists,
``onLoan`` flags, ...) were never written by either app and are left alone.
"""
import uuid
from datetime import date
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c37e9f0a1b2c'
down_revision: Union[str, None] = 'b26d7e8f9a0b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLES = (('disc', 'discs'), ('tape', 'tapes'))


def _day(value) -> date | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def upgrade() -> None:
    op.create_table(
        'loans',
        sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('item_type', sa.Text(), nullable=False),
        sa.Column('item_id', sa.Text(), nullable=False),
        sa.Column('borrower', sa.Text(), nullable=False),
        sa.Column('loaned_on', sa.Date()),
        sa.Column('returned_on', sa.Date()),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("item_type IN ('disc', 'tape')", name='ck_loans_item_type'),
    )
    op.create_index('ix_loans_item', 'loans', ['item_type', 'item_id'])
    op.create_index(
        'uq_loans_one_open', 'loans', ['item_type', 'item_id'], unique=True,
        postgresql_where=sa.text('returned_on IS NULL'),
    )

    bind = op.get_bind()
    insert = sa.text(
        'INSERT INTO loans (id, item_type, item_id, borrower, loaned_on, returned_on) '
        'VALUES (:id, :item_type, :item_id, :borrower, :loaned_on, :returned_on)'
    )
    for item_type, table in _TABLES:
        rows = bind.execute(sa.text(
            f"SELECT id, raw_data->>'loanedTo', raw_data->>'loanedAt', raw_data->>'returnedAt' "
            f"FROM {table} WHERE raw_data ?| array['loanedTo', 'loanedAt', 'returnedAt']"
        )).fetchall()
        for item_id, borrower, loaned_at, returned_at in rows:
            name = ' '.join((borrower or '').split())[:100]
            if not name:
                continue
            loaned_on, returned_on = _day(loaned_at), _day(returned_at)
            if loaned_on and returned_on and returned_on < loaned_on:
                returned_on = loaned_on
            bind.execute(insert, {
                'id': str(uuid.uuid4()), 'item_type': item_type, 'item_id': item_id,
                'borrower': name, 'loaned_on': loaned_on, 'returned_on': returned_on,
            })
        bind.execute(sa.text(
            f"UPDATE {table} SET raw_data = raw_data - 'loanedTo' - 'loanedAt' - 'returnedAt' "
            f"WHERE raw_data ?| array['loanedTo', 'loanedAt', 'returnedAt']"
        ))


def downgrade() -> None:
    # Put each open loan back on its record; finished loans have no place in
    # the old shape and are lost with the table.
    bind = op.get_bind()
    for item_type, table in _TABLES:
        bind.execute(sa.text(
            f"UPDATE {table} AS t SET raw_data = coalesce(t.raw_data, '{{}}'::jsonb) || jsonb_build_object("
            f"'loanedTo', l.borrower, 'loanedAt', to_char(l.loaned_on, 'YYYY-MM-DD'), 'returnedAt', NULL) "
            f"FROM loans AS l WHERE l.item_type = :item_type AND l.item_id = t.id AND l.returned_on IS NULL"
        ), {'item_type': item_type})
    op.drop_index('uq_loans_one_open', table_name='loans')
    op.drop_index('ix_loans_item', table_name='loans')
    op.drop_table('loans')
