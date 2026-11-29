"""ingress_queue: file_missing_since column and a real 'dismissed' status

Revision ID: b04b5c6d7e8f
Revises: af3a4b5c6d7e
Create Date: 2026-11-28

Two changes to ``ingress_queue``:

* ``file_missing_since`` records when an open row's file was found gone from
  the ingest folder (set and cleared by the missing-file sweep). Indexed
  partially: almost every row has it NULL.
* Rows a person dismissed were stored as ``failed`` with the error text
  "Manually dismissed". They become ``dismissed``, so ``failed`` means failed.

The downgrade puts the dismissed rows back as they were and drops the column.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b04b5c6d7e8f'
down_revision: Union[str, None] = 'af3a4b5c6d7e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TABLE = 'ingress_queue'
INDEX = 'ix_ingress_queue_file_missing_since'
DISMISSED_NOTE = 'Manually dismissed'


def upgrade() -> None:
    op.add_column(TABLE, sa.Column('file_missing_since', sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        INDEX, TABLE, ['file_missing_since'],
        postgresql_where=sa.text('file_missing_since IS NOT NULL'),
    )
    op.execute(
        sa.text(
            f"UPDATE {TABLE} SET status = 'dismissed', last_error = NULL "
            "WHERE status = 'failed' AND last_error = :note"
        ).bindparams(note=DISMISSED_NOTE)
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            f"UPDATE {TABLE} SET status = 'failed', last_error = :note WHERE status = 'dismissed'"
        ).bindparams(note=DISMISSED_NOTE)
    )
    op.drop_index(INDEX, table_name=TABLE)
    op.drop_column(TABLE, 'file_missing_since')
