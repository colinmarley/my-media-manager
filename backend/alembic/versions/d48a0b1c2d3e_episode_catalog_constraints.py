"""episode catalogue: one season per number, one episode per number, sync time

Revision ID: d48a0b1c2d3e
Revises: c37e9f0a1b2c
Create Date: 2026-11-29

The ``seasons`` and ``episodes`` tables are filled from TMDB by
services/episode_sync.py, which upserts by number. This makes the numbers
unique so a re-sync can never duplicate a row:

- ``seasons (series_id, season_number)``: already in the model; created here
  only when the database lacks it (a schema made before the model had it).
- ``episodes (season_id, episode_number)``: new, as ``uq_episodes_season_episode``,
  plus an index on ``episodes.series_id`` for the per-series reads.
- ``series.episodes_synced_at``: when the episodes of the series were last
  fetched from TMDB (null = never), for the "not fetched yet" state.

Both tables were empty in production when this was written. Any duplicate
rows that exist anyway are removed first (the oldest row of each number is
kept; episodes of a removed season go with it), so the constraints can be
created on a database with rows.

Downgrade drops the episode constraint, the index and the column. The season
constraint is left in place: it is part of the model before this revision.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd48a0b1c2d3e'
down_revision: Union[str, None] = 'c37e9f0a1b2c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_unique(bind, table: str, columns: list[str]) -> bool:
    inspector = sa.inspect(bind)
    for constraint in inspector.get_unique_constraints(table):
        if list(constraint.get('column_names') or []) == columns:
            return True
    for index in inspector.get_indexes(table):
        if index.get('unique') and list(index.get('column_names') or []) == columns:
            return True
    return False


def upgrade() -> None:
    bind = op.get_bind()

    if not _has_unique(bind, 'seasons', ['series_id', 'season_number']):
        # Episodes of a duplicate season move to the season that is kept.
        bind.execute(sa.text(
            "WITH ranked AS ("
            "  SELECT id, first_value(id) OVER (PARTITION BY series_id, season_number"
            "         ORDER BY created_at, id) AS keep_id FROM seasons"
            ") UPDATE episodes e SET season_id = r.keep_id FROM ranked r"
            "  WHERE e.season_id = r.id AND r.id <> r.keep_id"
        ))
        bind.execute(sa.text(
            "DELETE FROM seasons s USING seasons k"
            " WHERE s.series_id = k.series_id AND s.season_number = k.season_number"
            "   AND (k.created_at, k.id) < (s.created_at, s.id)"
        ))
        op.create_unique_constraint(
            'seasons_series_id_season_number_key', 'seasons', ['series_id', 'season_number'],
        )

    bind.execute(sa.text(
        "DELETE FROM episodes e USING episodes k"
        " WHERE e.season_id = k.season_id AND e.episode_number = k.episode_number"
        "   AND (k.created_at, k.id) < (e.created_at, e.id)"
    ))
    op.create_unique_constraint(
        'uq_episodes_season_episode', 'episodes', ['season_id', 'episode_number'],
    )
    op.create_index('ix_episodes_series_id', 'episodes', ['series_id'])
    op.add_column('series', sa.Column('episodes_synced_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column('series', 'episodes_synced_at')
    op.drop_index('ix_episodes_series_id', table_name='episodes')
    op.drop_constraint('uq_episodes_season_episode', 'episodes', type_='unique')
