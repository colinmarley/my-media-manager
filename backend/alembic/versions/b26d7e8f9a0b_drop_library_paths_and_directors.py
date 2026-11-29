"""drop library_paths, media_files.library_path_id and directors

Revision ID: b26d7e8f9a0b
Revises: b15c6d7e8f9a
Create Date: 2026-11-28

The Library Paths page and its in-memory scanner are gone (the library
inventory replaced them), so nothing reads or writes ``library_paths`` or the
``media_files.library_path_id`` link to it. ``directors`` lost its link tables
in 6f7a8b9c0d1e and nothing has used it since. All three were empty in
production when this was written; the upgrade refuses to run if they are not.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'b26d7e8f9a0b'
down_revision: Union[str, None] = 'b15c6d7e8f9a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _count(bind, sql: str) -> int:
    return bind.execute(sa.text(sql)).scalar() or 0


def upgrade() -> None:
    bind = op.get_bind()
    in_use = {
        'library_paths rows': _count(bind, 'SELECT count(*) FROM library_paths'),
        'media_files.library_path_id values': _count(
            bind, 'SELECT count(*) FROM media_files WHERE library_path_id IS NOT NULL'),
        'directors rows': _count(bind, 'SELECT count(*) FROM directors'),
    }
    found = {name: count for name, count in in_use.items() if count}
    if found:
        raise RuntimeError(f'Refusing to drop data that is still there: {found}')

    op.drop_constraint('media_files_library_path_id_fkey', 'media_files', type_='foreignkey')
    op.drop_column('media_files', 'library_path_id')
    op.drop_table('library_paths')
    op.drop_table('directors')


def downgrade() -> None:
    op.create_table(
        'directors',
        sa.Column('id', sa.Text(), nullable=False),
        sa.Column('full_name', sa.Text(), nullable=False),
        sa.Column('birthplace', sa.Text()),
        sa.Column('birthday', sa.Text()),
        sa.Column('notes', sa.Text()),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_table(
        'library_paths',
        sa.Column('id', sa.Text(), server_default=sa.text('(gen_random_uuid())::text'), nullable=False),
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('root_path', sa.Text(), nullable=False),
        sa.Column('media_type', sa.Text(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('last_scanned', sa.DateTime(timezone=True)),
        sa.Column('last_scan_id', sa.Text()),
        sa.Column('last_scan_status', sa.Text()),
        sa.Column('scan_progress', postgresql.JSONB(astext_type=sa.Text())),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.add_column('media_files', sa.Column('library_path_id', sa.Text(), nullable=True))
    op.create_foreign_key(
        'media_files_library_path_id_fkey', 'media_files', 'library_paths',
        ['library_path_id'], ['id'], ondelete='SET NULL',
    )
