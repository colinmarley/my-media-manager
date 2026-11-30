"""ingress_queue: index on status

Revision ID: e59b1c2d3f4a
Revises: d48a0b1c2d3e
Create Date: 2026-11-29

Every Inbox listing, the missing-file sweep and the retention job filter
``ingress_queue`` by ``status``; the table had no index on it. The table holds
about ten thousand rows, so a plain ``CREATE INDEX`` (a short write lock) is
used instead of ``CONCURRENTLY``, which cannot run inside the transaction
alembic wraps each migration in. ``IF NOT EXISTS``: a schema built by
``scripts/init_schema.py`` from the model already has it.

Downgrade drops the index.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e59b1c2d3f4a'
down_revision: Union[str, None] = 'd48a0b1c2d3e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_ingress_queue_status ON ingress_queue (status)"))


def downgrade() -> None:
    op.execute(sa.text("DROP INDEX IF EXISTS ix_ingress_queue_status"))
