"""ingest_operations: batch_id and origin for moves made outside the Inbox

Revision ID: b15c6d7e8f9a
Revises: b04b5c6d7e8f
Create Date: 2026-11-28

A rename or a compliance fix moves a file and its sidecars (``.nfo``,
subtitles) as separate ``ingest_operations`` rows with no queue item to tie
them together. ``batch_id`` groups the rows of one action so the Activity page
shows it as one entry and undoes it as one. ``origin`` says what made the move
(``rename``, ``compliance``); rows written by the Inbox leave both NULL, as do
rows from before this migration.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b15c6d7e8f9a'
down_revision: Union[str, None] = 'b04b5c6d7e8f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TABLE = 'ingest_operations'
INDEX = 'ix_ingest_operations_batch_id'


def upgrade() -> None:
    op.add_column(TABLE, sa.Column('batch_id', sa.Text(), nullable=True))
    op.add_column(TABLE, sa.Column('origin', sa.Text(), nullable=True))
    op.create_index(INDEX, TABLE, ['batch_id'])


def downgrade() -> None:
    op.drop_index(INDEX, table_name=TABLE)
    op.drop_column(TABLE, 'origin')
    op.drop_column(TABLE, 'batch_id')
