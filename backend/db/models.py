import sqlalchemy as sa
from sqlalchemy import (
    Column,
    Text,
    Integer,
    BigInteger,
    Boolean,
    ARRAY,
    Date,
    Float,
    ForeignKey,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, INET
from sqlalchemy.sql import func
from sqlalchemy.types import DateTime

from db.database import Base


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

class AppConfig(Base):
    __tablename__ = "app_config"

    key   = Column(Text, primary_key=True)
    value = Column(Text, nullable=False)


class Session(Base):
    __tablename__ = "sessions"

    session_id = Column(Text, primary_key=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    ip_address = Column(INET)
    user_agent = Column(Text)


class MobileToken(Base):
    """Long-lived bearer token issued to the mobile app after password login.
    Parallel to Session (cookie auth for the web app) rather than a
    replacement — see api/mobile_auth.py's require_any_auth()."""
    __tablename__ = "mobile_tokens"

    token        = Column(Text, primary_key=True)
    device_name  = Column(Text)
    created_at   = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at   = Column(DateTime(timezone=True), nullable=False)
    last_used_at = Column(DateTime(timezone=True))
    revoked_at   = Column(DateTime(timezone=True))


# ---------------------------------------------------------------------------
# Media Catalog
# ---------------------------------------------------------------------------

class Movie(Base):
    __tablename__ = "movies"

    id                 = Column(Text, primary_key=True)
    title              = Column(Text, nullable=False)
    release_date       = Column(Text)
    runtime            = Column(Text)
    countries          = Column(ARRAY(Text), default=[])
    genres             = Column(ARRAY(Text), default=[])
    languages          = Column(ARRAY(Text), default=[])
    awards             = Column(Text)
    content_rating     = Column(Text)              # OMDB Rated (PG-13, R, etc.)
    imdb_rating        = Column(Text)              # OMDB imdbRating (e.g. "8.1")
    imdb_votes         = Column(Text)              # OMDB imdbVotes (e.g. "1,234,567")
    metascore          = Column(Text)              # OMDB Metascore
    box_office         = Column(Text)              # OMDB BoxOffice
    tagline            = Column(Text)              # TMDB tagline
    tmdb_rating        = Column(Text)              # TMDB vote_average
    tmdb_vote_count    = Column(Integer)           # TMDB vote_count
    notes              = Column(Text)
    omdb_data          = Column(JSONB, default={})
    tmdb_data          = Column(JSONB, default={}) # Full TMDB detail response
    imdb_id            = Column(Text)
    tmdb_id            = Column(Text)
    rotten_tomatoes_id = Column(Text)
    metacritic_id      = Column(Text)
    letterboxd_id      = Column(Text)
    image_files        = Column(JSONB, default=[])
    content_ratings    = Column(JSONB, default=[])
    collection_id      = Column(Text)
    collection_name    = Column(Text)
    collection_order   = Column(Integer)
    assignment_summary = Column(JSONB, default={})
    jellyfin_info      = Column(JSONB, default={})
    raw_data           = Column(JSONB, default={})  # Full catalog document
    created_at         = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at         = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class DiscSet(Base):
    """A boxed set grouping multiple physical discs (main feature + special
    features, theatrical vs. director's cut, a multi-disc season, etc.)."""
    __tablename__ = "disc_sets"

    id         = Column(Text, primary_key=True)
    title      = Column(Text, nullable=False)
    # Release fields (migration ae2f3a4b5c6d). A row is the thing that was
    # bought: one barcode, one case, 1..N discs, 1..M titles. The UI calls it
    # a release; the table keeps its name so discs.set_id / tapes.set_id and
    # the /disc-sets endpoints keep working.
    barcode             = Column(Text, index=True)  # not unique: a second copy is allowed
    edition             = Column(Text)
    packaging           = Column(Text)  # case | box_set | combo_pack | loose (auto-made for a disc with no case)
    publisher           = Column(Text)
    release_year        = Column(Integer)
    region_code         = Column(Text)
    expected_disc_count = Column(Integer)
    storage_type        = Column(Text)  # where the case is; discs keep their own location
    storage_id          = Column(Text)
    image_files         = Column(JSONB, default=[])
    purchase_date       = Column(Text)
    condition           = Column(Text)
    notes               = Column(Text)
    raw_data            = Column(JSONB, default={})
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class ReleaseContent(Base):
    """What a release (disc_sets row) contains: one row per movie, per series,
    or per season of a series. ``season_number`` is null for a movie or a
    complete series; the episode range is set only for a volume."""
    __tablename__ = "release_contents"

    id            = Column(Text, primary_key=True, server_default=sa.text("(gen_random_uuid())::text"))
    release_id    = Column(Text, ForeignKey("disc_sets.id", ondelete="CASCADE"), nullable=False, index=True)
    media_type    = Column(Text, nullable=False)  # "movie" | "series"
    media_id      = Column(Text, nullable=False)
    season_number = Column(Integer)
    episode_start = Column(Integer)
    episode_end   = Column(Integer)
    created_at    = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (sa.Index("ix_release_contents_media", "media_type", "media_id"),)


class Disc(Base):
    __tablename__ = "discs"

    id                        = Column(Text, primary_key=True)
    title                     = Column(Text, nullable=False)
    release_id                = Column(Text)  # legacy; its `releases` table was dropped
    set_id                    = Column(Text, ForeignKey("disc_sets.id", ondelete="SET NULL"))
    edition                   = Column(Text)  # e.g. "Special Edition", "Director's Cut" — free text
    storage_type              = Column(Text)  # "Box" | "Binder" — physical storage location, not content grouping
    storage_id                = Column(Text)  # e.g. "MED0001" — client-side numbering convention
    format                    = Column(Text)
    disc_number               = Column(Integer)
    barcode                   = Column(Text)
    region_code               = Column(Text)
    language                  = Column(Text)
    subtitles                 = Column(ARRAY(Text), default=[])
    is_part_of_set            = Column(Boolean, default=False)
    is_rental_disc            = Column(Boolean, default=False)
    contains_special_features = Column(Boolean, default=False)
    purchase_date             = Column(Text)
    condition                 = Column(Text)
    release_date              = Column(Text)
    content_role              = Column(Text)  # feature | episodes | bonus | duplicate_format | other
    # "skip" = never meant to be ripped (bonus disc, the DVD of a combo pack), so it is not "missing".
    rip_intent                = Column(Text, nullable=False, default="rip", server_default=sa.text("'rip'"))
    rip_skip_reason           = Column(Text)
    video_files               = Column(JSONB, default=[])
    image_files               = Column(JSONB, default=[])
    raw_data                  = Column(JSONB, default={})  # Full Firebase document for backward compatibility
    created_at                = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at                = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class DiscMediaLink(Base):
    """Many-to-many disc <-> movie/series link, for discs that contain more
    than one title (e.g. a double-feature disc). Replaces relying on the
    single scalar disc.raw_data.mediaId/mediaType for this case — that field
    is left untouched for backward compatibility with the existing
    reassign-discs flow, which this table doesn't interact with."""
    __tablename__ = "disc_media_links"

    disc_id    = Column(Text, ForeignKey("discs.id", ondelete="CASCADE"), primary_key=True)
    media_type = Column(Text, primary_key=True)  # "movie" | "series"
    media_id   = Column(Text, primary_key=True)
    # Optional scope for a series disc ("Season 3, episodes 7-12"). Null = the whole title.
    season_number = Column(Integer)
    episode_start = Column(Integer)
    episode_end   = Column(Integer)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Tape(Base):
    """
    Catalog record for a physical VHS/VHS-C/Mini DV tape owned — the same
    first-class-entity treatment as Disc, so a tape can be logged before
    it's ever digitized and later linked to the media_files produced from
    it. `tape_label` is the free-form physical identifier written on the
    tape/case (e.g. "VHSC_0001") — the same convention already used by
    tape_session_files.tape_id, but this row's `id` is the stable catalog
    primary key other tables (media_files.tape_id) reference.
    """
    __tablename__ = "tapes"

    id             = Column(Text, primary_key=True)
    title          = Column(Text, nullable=False)
    tape_type      = Column(Text)  # "vhs" | "vhs_c" | "mini_dv"
    tape_label     = Column(Text)  # e.g. "VHSC_0001" — matches tape_session_files.tape_id convention
    barcode        = Column(Text)
    set_id         = Column(Text, ForeignKey("disc_sets.id", ondelete="SET NULL"))  # disc_sets is media-type-generic despite the name
    edition        = Column(Text)  # e.g. "Special Edition" — free text, mirrors discs.edition
    brand          = Column(Text)
    condition      = Column(Text)
    recording_speed = Column(Text)  # "sp" | "lp" | "ep"
    label_notes    = Column(Text)
    purchase_date  = Column(Text)
    storage_type   = Column(Text)  # "Box" | "Binder" — physical storage location, not content grouping
    storage_id     = Column(Text)  # e.g. "MED0001" — client-side numbering convention
    video_files    = Column(JSONB, default=[])
    image_files    = Column(JSONB, default=[])
    raw_data       = Column(JSONB, default={})
    created_at     = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at     = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class Loan(Base):
    """A disc or tape lent to someone. Open while `returned_on` is empty; one
    open loan per item (the partial unique index). `item_id` is a discs.id or
    tapes.id by `item_type`, so there is no foreign key: the delete routes
    remove an item's loans with it."""
    __tablename__ = "loans"
    __table_args__ = (
        sa.CheckConstraint("item_type IN ('disc', 'tape')", name="ck_loans_item_type"),
        sa.Index("ix_loans_item", "item_type", "item_id"),
        sa.Index(
            "uq_loans_one_open", "item_type", "item_id", unique=True,
            postgresql_where=sa.text("returned_on IS NULL"),
            sqlite_where=sa.text("returned_on IS NULL"),
        ),
    )

    id          = Column(Text, primary_key=True)
    item_type   = Column(Text, nullable=False)  # "disc" | "tape"
    item_id     = Column(Text, nullable=False)
    borrower    = Column(Text, nullable=False)
    loaned_on   = Column(Date)
    returned_on = Column(Date)
    created_at  = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class TapeMediaLink(Base):
    """Many-to-many tape <-> movie/series link, mirroring DiscMediaLink for
    tapes containing more than one title. The pre-existing single scalar
    tape.raw_data.mediaId/mediaType is left untouched for backward
    compatibility; this table doesn't interact with it."""
    __tablename__ = "tape_media_links"

    tape_id    = Column(Text, ForeignKey("tapes.id", ondelete="CASCADE"), primary_key=True)
    media_type = Column(Text, primary_key=True)  # "movie" | "series"
    media_id   = Column(Text, primary_key=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Series(Base):
    __tablename__ = "series"

    id                 = Column(Text, primary_key=True)
    title              = Column(Text, nullable=False)
    countries          = Column(ARRAY(Text), default=[])
    genres             = Column(ARRAY(Text), default=[])
    languages          = Column(ARRAY(Text), default=[])
    running_years      = Column(ARRAY(Text), default=[])
    awards             = Column(Text)
    content_rating     = Column(Text)              # OMDB Rated (TV-14, TV-MA, etc.)
    imdb_rating        = Column(Text)              # OMDB imdbRating
    imdb_votes         = Column(Text)              # OMDB imdbVotes
    metascore          = Column(Text)              # OMDB Metascore
    total_seasons      = Column(Integer)           # OMDB TotalSeasons / TMDB number_of_seasons
    total_episodes     = Column(Integer)           # TMDB number_of_episodes
    tmdb_rating        = Column(Text)              # TMDB vote_average
    tmdb_vote_count    = Column(Integer)           # TMDB vote_count
    tagline            = Column(Text)              # TMDB tagline
    notes              = Column(Text)
    status             = Column(Text)
    network            = Column(Text)
    omdb_data          = Column(JSONB, default={})
    tmdb_data          = Column(JSONB, default={}) # Full TMDB detail response
    imdb_id            = Column(Text)
    tmdb_id            = Column(Text)
    tvdb_id            = Column(Text)
    tv_maze_id         = Column(Text)
    image_files        = Column(JSONB, default=[])
    series_summary     = Column(JSONB, default={})
    assignment_summary = Column(JSONB, default={})
    jellyfin_info      = Column(JSONB, default={})
    raw_data           = Column(JSONB, default={})  # Full catalog document
    # When seasons / episodes were last fetched from TMDB (services/episode_sync.py); null = never.
    episodes_synced_at = Column(DateTime(timezone=True))
    created_at         = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at         = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class Season(Base):
    __tablename__ = "seasons"

    id                   = Column(Text, primary_key=True)
    series_id            = Column(Text, ForeignKey("series.id", ondelete="CASCADE"), nullable=False)
    series_title         = Column(Text, nullable=False)
    season_number        = Column(Integer, nullable=False)
    season_name          = Column(Text)
    alternate_title      = Column(Text)
    total_episodes       = Column(Integer)
    first_aired          = Column(Text)
    last_aired           = Column(Text)
    release_year         = Column(Integer)
    countries            = Column(ARRAY(Text), default=[])
    languages            = Column(ARRAY(Text), default=[])
    overview             = Column(Text)
    image_files          = Column(JSONB, default=[])
    poster_image         = Column(Text)
    plex_link            = Column(Text)
    jellyfin_folder_id   = Column(Text)
    jellyfin_folder_name = Column(Text)
    episodes_with_files  = Column(Integer, default=0)
    total_files          = Column(Integer, default=0)
    total_file_size      = Column(BigInteger, default=0)
    omdb_data            = Column(JSONB, default={})
    created_at           = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at           = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (UniqueConstraint("series_id", "season_number"),)


class Episode(Base):
    __tablename__ = "episodes"

    id                = Column(Text, primary_key=True)
    series_id         = Column(Text, ForeignKey("series.id",  ondelete="CASCADE"), nullable=False)
    season_id         = Column(Text, ForeignKey("seasons.id", ondelete="CASCADE"), nullable=False)
    series_title      = Column(Text, nullable=False)
    season_number     = Column(Integer, nullable=False)
    episode_number    = Column(Integer, nullable=False)
    episode_numbers   = Column(ARRAY(Integer), default=[])
    title             = Column(Text)
    overview          = Column(Text)
    air_date          = Column(Text)
    runtime           = Column(Integer)
    runtime_formatted = Column(Text)
    countries         = Column(ARRAY(Text), default=[])
    languages         = Column(ARRAY(Text), default=[])
    image_files       = Column(JSONB, default=[])
    still_image       = Column(Text)
    plex_link         = Column(Text)
    imdb_id           = Column(Text)
    tmdb_id           = Column(Text)
    tvdb_id           = Column(Text)
    has_file          = Column(Boolean, default=False)
    file_id           = Column(Text)
    file_count        = Column(Integer, default=0)
    jellyfin_filename = Column(Text)
    omdb_data         = Column(JSONB, default={})
    notes             = Column(Text)
    created_at        = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at        = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    # Filled from TMDB by services/episode_sync.py, which upserts by number (migration d48a0b1c2d3e).
    __table_args__ = (
        UniqueConstraint("season_id", "episode_number", name="uq_episodes_season_episode"),
        sa.Index("ix_episodes_series_id", "series_id"),
    )


# ---------------------------------------------------------------------------
# Library files
# ---------------------------------------------------------------------------

class MediaFile(Base):
    __tablename__ = "media_files"

    id                  = Column(Text, primary_key=True, server_default=sa.text("(gen_random_uuid())::text"))
    scan_id             = Column(Text)  # legacy; its `scan_results` table was dropped
    file_path           = Column(Text, nullable=False, unique=True)
    file_name           = Column(Text, nullable=False)
    file_extension      = Column(Text)
    folder_path         = Column(Text)
    relative_path       = Column(Text)
    file_size           = Column(BigInteger)
    file_size_formatted = Column(Text)
    checksum            = Column(Text)
    created_date        = Column(DateTime(timezone=True))
    modified_date       = Column(DateTime(timezone=True))
    last_scanned_date   = Column(DateTime(timezone=True))
    is_available        = Column(Boolean, default=True)
    detected_media_type = Column(Text)
    confidence          = Column(Integer, default=0)
    video_metadata      = Column(JSONB, default={})
    audio_tracks        = Column(JSONB, default=[])
    subtitle_tracks     = Column(JSONB, default=[])
    parsed_info         = Column(JSONB, default={})
    assignment_status   = Column(Text, default="unassigned")
    assigned_to_type    = Column(Text)
    assigned_to_id      = Column(Text)
    disc_id             = Column(Text, ForeignKey("discs.id", ondelete="SET NULL"))
    tape_id             = Column(Text, ForeignKey("tapes.id", ondelete="SET NULL"))
    # The release (disc_sets row) the file came from, for files whose exact
    # disc is not known. When disc_id is set this is that disc's release.
    release_id          = Column(Text, ForeignKey("disc_sets.id", ondelete="SET NULL"), index=True)
    source_kind         = Column(Text)  # disc | tape | digital; null = unknown
    needs_organization  = Column(Boolean, default=False)
    target_path         = Column(Text)
    organization_status = Column(Text)
    tags                = Column(ARRAY(Text), default=[])
    notes               = Column(Text)
    # Inventory (migration 9c0d1e2f3a4b). Written only through
    # services/media_file_index.py and the inventory scan.
    # Title links; documentaries and live performances are rows in `movies`.
    movie_id            = Column(Text, ForeignKey("movies.id", ondelete="SET NULL"), index=True)
    series_id           = Column(Text, ForeignKey("series.id", ondelete="SET NULL"))
    role                = Column(Text)     # main / version / extra / episode / other
    season_number       = Column(Integer)
    episode_number      = Column(Integer)
    episode_end_number  = Column(Integer)
    location            = Column(Text, index=True)  # ingest / library / other
    # Technical metadata from a probe (full track lists stay in the JSONB columns above).
    container           = Column(Text)
    video_codec         = Column(Text)
    resolution_category = Column(Text)
    width               = Column(Integer)
    height              = Column(Integer)
    hdr_format          = Column(Text)
    audio_codec         = Column(Text)
    audio_channels      = Column(Integer)
    duration_ms         = Column(BigInteger)
    bitrate             = Column(BigInteger)
    probed_at           = Column(DateTime(timezone=True))
    probe_error         = Column(Text)
    missing_since       = Column(DateTime(timezone=True))
    # A person's "look at this again" flag (migration ad1e2f3a4b5c).
    needs_review        = Column(Boolean, nullable=False, default=False, server_default=sa.text("false"))
    review_note         = Column(Text)
    reviewed_at         = Column(DateTime(timezone=True))
    created_at          = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at          = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (
        sa.Index("ix_media_files_series_episode", "series_id", "season_number", "episode_number"),
        sa.Index("ix_media_files_is_available", "is_available"),
    )


class MediaAssignment(Base):
    __tablename__ = "media_assignments"

    id                      = Column(Text, primary_key=True, server_default=sa.text("(gen_random_uuid())::text"))
    primary_file_id         = Column(Text, ForeignKey("media_files.id", ondelete="SET NULL"))
    media_type              = Column(Text, nullable=False)
    media_id                = Column(Text, nullable=False)
    series_id               = Column(Text)
    season_id               = Column(Text)
    season_number           = Column(Integer)
    episode_number          = Column(Integer)
    version                 = Column(Text)
    is_preferred_version    = Column(Boolean, default=False)
    target_folder_structure = Column(JSONB, default={})
    organization_status     = Column(Text, default="pending")
    organization_date       = Column(DateTime(timezone=True))
    organization_error      = Column(Text)
    operations              = Column(JSONB, default=[])
    assigned_by             = Column(Text)
    assigned_date           = Column(DateTime(timezone=True))
    confidence              = Column(Integer, default=0)
    is_manual_assignment    = Column(Boolean, default=False)
    match_data              = Column(JSONB, default={})
    notes                   = Column(Text)
    created_at              = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at              = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class AssignmentExtraFile(Base):
    __tablename__ = "assignment_extra_files"

    id            = Column(Text, primary_key=True, server_default=sa.text("(gen_random_uuid())::text"))
    assignment_id = Column(Text, ForeignKey("media_assignments.id", ondelete="CASCADE"), nullable=False)
    media_file_id = Column(Text, ForeignKey("media_files.id",       ondelete="CASCADE"), nullable=False)
    # Category slug from services.extras_taxonomy.CATEGORIES (e.g. "deleted_scene").
    # Null means "not yet classified" — needs manual review.
    category      = Column(Text, nullable=True)
    # How `category` was determined: "inferred" (filename/folder pattern match),
    # "manual" (user picked it in the review UI), or "tmdb" (from TMDB extras
    # metadata, once that's wired up).
    source        = Column(Text, nullable=True)
    # Gates the actual file move in file_organization_service — a suggested
    # category never moves a file until a human confirms it.
    confirmed     = Column(Boolean, nullable=False, default=False)
    created_at    = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at    = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class ComplianceScan(Base):
    __tablename__ = "compliance_scans"

    id            = Column(Text, primary_key=True)
    library_path  = Column(Text, nullable=False)
    status        = Column(Text, nullable=False, default="running")
    triggered_by  = Column(Text)
    summary       = Column(JSONB, default={})
    started_at    = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    completed_at  = Column(DateTime(timezone=True))
    created_at    = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at    = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class ComplianceFinding(Base):
    __tablename__ = "compliance_findings"

    id                  = Column(Text, primary_key=True)
    scan_id             = Column(Text, ForeignKey("compliance_scans.id", ondelete="CASCADE"), nullable=False)
    media_type          = Column(Text, nullable=False, default="movie")
    media_id            = Column(Text)
    folder_path         = Column(Text)
    file_path           = Column(Text)
    issue_type          = Column(Text, nullable=False)
    severity            = Column(Text, nullable=False, default="medium")
    confidence          = Column(Integer, default=0)
    current_state       = Column(JSONB, default={})
    expected_state      = Column(JSONB, default={})
    rationale           = Column(Text)
    status              = Column(Text, nullable=False, default="open")
    created_at          = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at          = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class ComplianceAction(Base):
    __tablename__ = "compliance_actions"

    id            = Column(Text, primary_key=True)
    finding_id    = Column(Text, ForeignKey("compliance_findings.id", ondelete="CASCADE"), nullable=False)
    action_type   = Column(Text, nullable=False)
    source_path   = Column(Text)
    target_path   = Column(Text)
    payload       = Column(JSONB, default={})
    selected      = Column(Boolean, default=True)
    created_at    = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ComplianceReviewEvent(Base):
    __tablename__ = "compliance_review_events"

    id            = Column(Text, primary_key=True)
    finding_id    = Column(Text, ForeignKey("compliance_findings.id", ondelete="CASCADE"), nullable=False)
    event_type    = Column(Text, nullable=False)
    actor         = Column(Text)
    note          = Column(Text)
    event_payload = Column(JSONB, default={})
    created_at    = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


# ---------------------------------------------------------------------------
# Ingress Automation
# ---------------------------------------------------------------------------

class IngressQueueItem(Base):
    __tablename__ = "ingress_queue"

    id                = Column(Text, primary_key=True, server_default=sa.text("(gen_random_uuid())::text"))
    file_path         = Column(Text, nullable=False, unique=True)
    file_name         = Column(Text, nullable=False)
    ingress_path      = Column(Text)
    file_size         = Column(BigInteger)
    detected_at       = Column(DateTime(timezone=True))
    queued_at         = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    status            = Column(Text, nullable=False, default="pending")
    priority          = Column(Integer, default=5)
    attempts          = Column(Integer, default=0)
    last_attempt      = Column(DateTime(timezone=True))
    processed_at      = Column(DateTime(timezone=True))
    last_error        = Column(Text)
    confidence_score  = Column(Integer)
    assignment_id     = Column(Text, ForeignKey("media_assignments.id", ondelete="SET NULL"))
    parsed_info       = Column(JSONB, default={})
    best_match        = Column(JSONB, default={})
    match_candidates  = Column(JSONB, default=[])
    media_duration_ms = Column(BigInteger)
    proposed_path     = Column(Text)
    # Set by the missing-file sweep when an open row's file is no longer in the
    # ingest folder; cleared if the file comes back. NULL = file was there last time.
    file_missing_since = Column(DateTime(timezone=True))
    created_at        = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at        = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    # Listings, the missing-file sweep and retention all filter by status (migration e59b1c2d3f4a).
    __table_args__ = (sa.Index("ix_ingress_queue_status", "status"),)


class IngestOperation(Base):
    """One filesystem step of executing a queue item's plan (redesign 6.3 / 6.7).

    Written before the step runs (status ``running``) and again after it
    (``done`` or ``failed``), so a crash mid-plan leaves the earlier steps on
    record. Undo replays the ``done`` rows of a queue item in reverse.
    """

    __tablename__ = "ingest_operations"

    id            = Column(Text, primary_key=True, server_default=sa.text("(gen_random_uuid())::text"))
    # No FKs: a log that must outlive (and never block on) the rows it names.
    queue_item_id = Column(Text, index=True)
    assignment_id = Column(Text, index=True)
    op            = Column(Text, nullable=False)  # move / mkdir / write_nfo
    src           = Column(Text)
    dst           = Column(Text)
    planned_dst   = Column(Text)
    size_before   = Column(BigInteger)
    status        = Column(Text, nullable=False, default="running")  # running / done / failed
    error         = Column(Text)
    executed_at   = Column(DateTime(timezone=True))
    undone_at     = Column(DateTime(timezone=True))
    # One action outside the Inbox (a rename with its sidecars, a compliance fix) and what made it.
    batch_id      = Column(Text, index=True)
    origin        = Column(Text)  # rename / compliance; NULL for Inbox plans and older rows
    created_at    = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AttentionDismissal(Base):
    """A To-Do (attention) item someone dismissed (migration ad1e2f3a4b5c).

    ``fingerprint`` is the fact that was dismissed (for a rename item, the
    file's relative path then): once the fact changes the dismissal no longer
    applies. ``dismissed_until`` null means until the fact changes.
    """

    __tablename__ = "attention_dismissals"

    id              = Column(Text, primary_key=True, server_default=sa.text("(gen_random_uuid())::text"))
    kind            = Column(Text, nullable=False)
    subject_type    = Column(Text, nullable=False)
    subject_id      = Column(Text, nullable=False)
    fingerprint     = Column(Text)
    dismissed_until = Column(DateTime(timezone=True))
    note            = Column(Text)
    created_at      = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint("kind", "subject_type", "subject_id", name="uq_attention_dismissals_subject"),
    )


class DeletedRecord(Base):
    """A snapshot of a catalog record taken just before it was deleted (migration f1a2b3c4d5e6).

    Written in the same transaction as the delete (services/deleted_records.py),
    so a delete that rolls back leaves no snapshot and a committed one always
    has its record. ``data`` is every column of the row as stored; ``links`` is
    what pointed at it (files, title links, loans, release contents). No
    foreign keys: the row it describes is gone. The Activity page lists these
    and can restore one; retention purges them after
    ``retention_deleted_records_days``.
    """

    __tablename__ = "deleted_records"

    id          = Column(Text, primary_key=True, server_default=sa.text("(gen_random_uuid())::text"))
    kind        = Column(Text, nullable=False)  # movie | series | disc | tape | release | wishlist | location
    record_id   = Column(Text, nullable=False)
    name        = Column(Text)
    data        = Column(JSONB, nullable=False, default={})
    links       = Column(JSONB, nullable=False, default={})
    note        = Column(Text)
    deleted_at  = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    restored_at = Column(DateTime(timezone=True))

    __table_args__ = (
        sa.Index("ix_deleted_records_deleted_at", "deleted_at"),
        sa.Index("ix_deleted_records_kind_record", "kind", "record_id"),
    )


class IngressProcessingHistory(Base):
    __tablename__ = "ingress_processing_history"

    id            = Column(Text, primary_key=True, server_default=sa.text("(gen_random_uuid())::text"))
    queue_item_id = Column(Text)
    snapshot      = Column(JSONB, nullable=False)
    created_at    = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


# ---------------------------------------------------------------------------
# Generic Data Store — misc collections
# (actors, directors, writers, AllMedia, MyMedia, releases, etc.)
# ---------------------------------------------------------------------------

class GenericDataStore(Base):
    __tablename__ = "generic_data"

    id         = Column(Text, primary_key=True)
    collection = Column(Text, nullable=False, index=True)
    data       = Column(JSONB, nullable=False, default={})
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

# ---------------------------------------------------------------------------
# Tape Digitization
# ---------------------------------------------------------------------------

class TapeSession(Base):
    __tablename__ = "tape_sessions"

    id               = Column(Text, primary_key=True, server_default=sa.text("(gen_random_uuid())::text"))
    created_at       = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at       = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    tape_type        = Column(Text, nullable=False)
    brand            = Column(Text)
    condition        = Column(Text)
    recording_speed  = Column(Text)
    label_notes      = Column(Text)
    source_path      = Column(Text, nullable=False)
    destination_base = Column(Text, nullable=False)
    apply_ffmpeg     = Column(Boolean, nullable=False, default=False)


class TapeSessionFile(Base):
    __tablename__ = "tape_session_files"

    id                = Column(Text, primary_key=True, server_default=sa.text("(gen_random_uuid())::text"))
    session_id        = Column(Text, ForeignKey("tape_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at        = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    file_path         = Column(Text, nullable=False)
    file_name         = Column(Text, nullable=False)
    content_type      = Column(Text, nullable=False)
    duration_seconds  = Column(Float)
    resolution        = Column(Text)
    codec             = Column(Text)
    file_size_bytes   = Column(BigInteger)
    destination_path  = Column(Text)
    processing_status = Column(Text, nullable=False, default="pending")
    tape_id           = Column(Text, nullable=True, index=True)
    metadata_json     = Column(JSONB, default={})


# ---------------------------------------------------------------------------
# Disc rips (pushed by disc-ripper-service; see api/rips.py)
# ---------------------------------------------------------------------------

class DiscRip(Base):
    """One rip job of one physical disc, as reported by disc-ripper-service.

    What the disc said about itself (volume label, fingerprint) lives here and
    not on ``discs``: a disc PUT rewrites every disc column from its body, so
    anything only the ripper knows would be lost on the next edit of the disc.
    """
    __tablename__ = "disc_rips"

    id                 = Column(Text, primary_key=True)  # the ripper's job id
    schema_version     = Column(Integer)
    status             = Column(Text, nullable=False)  # delivering | delivered | partial | failed | cancelled
    disc_id            = Column(Text, ForeignKey("discs.id", ondelete="SET NULL"), index=True)
    release_id         = Column(Text, ForeignKey("disc_sets.id", ondelete="SET NULL"), index=True)
    # What was declared when the rip was set up.
    media_type         = Column(Text)  # movie | show
    title              = Column(Text)
    year               = Column(Integer)
    imdb_id            = Column(Text)
    tmdb_id            = Column(Integer)
    season             = Column(Integer)
    # What the disc and drive reported.
    disc_type          = Column(Text)
    reported_disc_type = Column(Text)
    disc_name          = Column(Text)
    volume_label       = Column(Text)
    fingerprint        = Column(Text, index=True)
    fingerprint_algo   = Column(Text)
    drive_model        = Column(Text)
    makemkv_version    = Column(Text)
    ripper_host        = Column(Text)
    rip_started_at     = Column(DateTime(timezone=True))
    rip_finished_at    = Column(DateTime(timezone=True))
    delivered_at       = Column(DateTime(timezone=True))
    scan_titles        = Column(JSONB, default=[])  # every title on the disc, ripped or not
    manifest           = Column(JSONB, default={})  # the payload as last received
    created_at         = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at         = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class DiscRipTitle(Base):
    """One output file of a rip: the disc title it came from and what it was
    declared to be. Declarations stay here rather than on ``media_files``,
    whose season/episode/role columns are recomputed from the file's path."""
    __tablename__ = "disc_rip_titles"

    id                   = Column(Text, primary_key=True, server_default=sa.text("(gen_random_uuid())::text"))
    rip_id               = Column(Text, ForeignKey("disc_rips.id", ondelete="CASCADE"), nullable=False, index=True)
    title_index          = Column(Integer, nullable=False)
    file_seq             = Column(Integer, nullable=False, default=0, server_default=sa.text("0"))
    status               = Column(Text)  # ripped | delivered | failed
    error                = Column(Text)
    content_type         = Column(Text)  # main_feature | episode | an extras category
    is_main_feature      = Column(Boolean)
    season               = Column(Integer)
    episode              = Column(Integer)
    episode_end          = Column(Integer)
    tmdb_episode_id      = Column(Integer)
    episode_name         = Column(Text)
    custom_name          = Column(Text)
    makemkv_filename     = Column(Text)
    delivered_path       = Column(Text, index=True)
    ingest_relative_path = Column(Text)
    size_bytes           = Column(BigInteger)
    sha256               = Column(Text)
    duration_seconds     = Column(Float)
    read_errors          = Column(Integer)
    messages             = Column(JSONB, default=[])
    probe                = Column(JSONB, default={})
    rip_started_at       = Column(DateTime(timezone=True))
    rip_finished_at      = Column(DateTime(timezone=True))
    media_file_id        = Column(Text, ForeignKey("media_files.id", ondelete="SET NULL"), index=True)
    created_at           = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at           = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint("rip_id", "title_index", "file_seq", name="uq_disc_rip_titles_rip_title_seq"),
    )
