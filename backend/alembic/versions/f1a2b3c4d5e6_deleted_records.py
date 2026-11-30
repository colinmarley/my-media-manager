"""deleted_records: a snapshot of each deleted catalog record

Revision ID: f1a2b3c4d5e6
Revises: e59b1c2d3f4a
Create Date: 2026-11-30

Deleting a title, disc, tape, release, wishlist entry or location used to
leave no trace. Each delete now writes a row here first, in the same
transaction (services/deleted_records.py): the kind, the record's id and
name, every stored column (``data``), what was linked to it (``links``) and
when. The Activity page lists them and can restore one; the retention job
purges rows older than ``retention_deleted_records_days``.

No foreign keys: the record a row describes no longer exists.

No backfill: deletes made before this revision were not recorded.

Downgrade drops the table (and with it every snapshot).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'f1a2b3c4d5e6'
down_revision: Union[str, None] = 'e59b1c2d3f4a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "deleted_records"
INDEXES = {
    "ix_deleted_records_deleted_at": (TABLE, ["deleted_at"]),
    "ix_deleted_records_kind_record": (TABLE, ["kind", "record_id"]),
}


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Text(), server_default=sa.text("(gen_random_uuid())::text"), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("record_id", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("links", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("restored_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    for name, (table, columns) in INDEXES.items():
        op.create_index(name, table, columns)


def downgrade() -> None:
    for name, (table, _columns) in INDEXES.items():
        op.drop_index(name, table_name=table)
    op.drop_table(TABLE)
