import os
from typing import List
from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings

class LibrarySettings(BaseSettings):
    # Server settings
    host: str = "localhost"
    port: int = 8082
    reload: bool = False

    # Library paths — includes NAS paths for Linux and Windows
    allowed_base_paths: List[str] = [
        "/ark",
        "/ark/media",
        "/media",
        "/movies",
        "/tv",
        "C:\\Media",
        "D:\\Movies",
        "D:\\TV Shows",
        "D:\\MakeMKV_Incoming",
    ]

    # File settings
    max_scan_depth: int = 10
    supported_video_extensions: List[str] = [
        ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".m4v", ".flv", ".webm"
    ]
    supported_audio_extensions: List[str] = [
        ".mp3", ".flac", ".wav", ".aac", ".ogg"
    ]
    supported_subtitle_extensions: List[str] = [
        ".srt", ".vtt", ".ass", ".ssa", ".sub", ".idx"
    ]

    # Operation limits
    max_file_size_gb: int = 50
    scan_timeout_minutes: int = 60
    metadata_extraction_timeout: int = 30
    max_concurrent_scans: int = 2

    # Ingress watcher settings
    ingress_file_stability_wait_seconds: int = 10
    ingress_debounce_seconds: int = 5
    # A ripped extra's type is picked on the rip page without seeing the video. With this on, such
    # a file waits in Extras Review (frames + type picker) instead of going straight to the library.
    ingress_hold_rip_extras: bool = True
    # The same for a TV disc's episodes: each waits in the review until a person confirms the
    # episode it was assigned (the rip page assigns them by running time, without the video).
    ingress_hold_rip_episodes: bool = True
    ingress_stability_poll_interval_seconds: int = 2
    # Polling is required for SMB/NFS shares (inotify doesn't work over the network).
    # Network paths are auto-detected at runtime; this flag forces polling unconditionally.
    ingress_use_polling_watcher: bool = True
    # Timeout in seconds for the PollingObserver scan interval.
    ingress_polling_observer_timeout_seconds: int = 5
    ingress_watch_recursive: bool = True
    ingress_default_paths: List[str] = Field(
        default=["/ark/media/ingest"],
        validation_alias=AliasChoices("MEDIA_LIBRARY_INGRESS_DEFAULT_PATHS"),
    )
    ingress_auto_process_enabled: bool = True
    ingress_auto_process_interval_seconds: int = 2
    ingress_auto_assign_threshold: int = 80
    ingress_auto_organize_enabled: bool = True
    # Auto-start the watcher on service startup.
    ingress_auto_start_watcher: bool = False

    # AI decision model for main-feature / alternate-version / special-feature
    # classification of ingest files (TypeSafe Jev, or any server speaking the
    # same /systemone API such as the self-hosted OneJev decider in deploy/decider;
    # a non-TypeSafe base URL needs no API key).
    #   off    - never called
    #   shadow - called and stored on the queue item for comparison only
    #   assist - confident answers are used like a classification override
    #            (a manual override from the review UI still wins)
    ingest_ai_mode: str = "off"  # MEDIA_LIBRARY_INGEST_AI_MODE
    ingest_ai_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("MEDIA_LIBRARY_INGEST_AI_API_KEY", "TYPESAFE_API_KEY"),
    )
    ingest_ai_base_url: str = "https://api.typesafe.ai/v1"  # MEDIA_LIBRARY_INGEST_AI_BASE_URL
    ingest_ai_model: str = "jev-latest"  # MEDIA_LIBRARY_INGEST_AI_MODEL
    # Minimum confidence (0-1) for assist mode to act on an answer.
    ingest_ai_min_confidence: float = 0.7  # MEDIA_LIBRARY_INGEST_AI_MIN_CONFIDENCE
    # The CPU decider (deploy/decider) answers a disc folder in ~12 s at p50 and up to ~2 min for a
    # 40-file box set; hosted Jev in well under a second. Kept under the UI's 180 s re-classify wait.
    ingest_ai_timeout_seconds: float = 150.0  # MEDIA_LIBRARY_INGEST_AI_TIMEOUT_SECONDS

    # Content verification (services/content_verifier.py): checks the proposed match of
    # needs_review items against the file itself: on-screen title and credits read by the
    # LocalAI vision model above, and for episodes the dialogue matched against TMDB synopses
    # by the decision model (MEDIA_LIBRARY_INGEST_AI_BASE_URL). Advisory only.
    #   off    - only when asked from the review page
    #   shadow - also works through the review queue in the background
    content_verify_mode: str = "off"  # MEDIA_LIBRARY_CONTENT_VERIFY_MODE
    # Files per tick, and seconds between ticks. A file takes one to three minutes.
    content_verify_batch_size: int = 5  # MEDIA_LIBRARY_CONTENT_VERIFY_BATCH_SIZE
    content_verify_interval_seconds: int = 300  # MEDIA_LIBRARY_CONTENT_VERIFY_INTERVAL_SECONDS
    # Window in which the loop stays idle (the GPU host's night shift), read in the timezone
    # below because the container clock is UTC. Empty = never idle.
    content_verify_quiet_hours: str = "01:55-06:45"  # MEDIA_LIBRARY_CONTENT_VERIFY_QUIET_HOURS
    content_verify_timezone: str = "America/Los_Angeles"  # MEDIA_LIBRARY_CONTENT_VERIFY_TIMEZONE
    # Minimum probability (0-1) for a dialogue-based episode pick to count.
    content_verify_min_confidence: float = 0.7  # MEDIA_LIBRARY_CONTENT_VERIFY_MIN_CONFIDENCE
    content_verify_decider_timeout_seconds: float = 600.0  # MEDIA_LIBRARY_CONTENT_VERIFY_DECIDER_TIMEOUT_SECONDS
    # OpenAI-compatible speech-to-text server for episodes without a text subtitle track
    # (POST {url}/v1/audio/transcriptions). Empty: those episodes are checked without dialogue.
    content_verify_whisper_url: str = ""  # MEDIA_LIBRARY_CONTENT_VERIFY_WHISPER_URL
    content_verify_whisper_model: str = "whisper-1"  # MEDIA_LIBRARY_CONTENT_VERIFY_WHISPER_MODEL

    # Security settings
    enable_file_integrity_checks: bool = False  # Disabled for performance during scanning
    use_trash_for_deletes: bool = True

    # External tools
    ffprobe_path: str = "ffprobe"
    ffmpeg_path: str = "ffmpeg"

    # Temporary directory
    temp_directory: str = "/tmp/media_manager"

    # Poster image cache (downloaded from external URLs on first request)
    poster_cache_dir: str = Field(
        default="/data/media_manager/posters",
        validation_alias=AliasChoices("MEDIA_LIBRARY_POSTER_CACHE_DIR", "POSTER_CACHE_DIR"),
    )

    # Media destination — a NAS mount or any local/network path.
    # Accepts MEDIA_DEST_BASE or any legacy Jellyfin alias for backward compatibility.
    jellyfin_dest_base: str = Field(
        default="/ark/media/jellyfin",
        validation_alias=AliasChoices(
            "MEDIA_DEST_BASE",
            "JELLYFIN_DEST_BASE",
            "MEDIA_LIBRARY_JELLYFIN_DEST_BASE",
            "MEDIA_LIBRARY_MEDIA_DEST_BASE",
        ),
    )

    # NAS health / connectivity. nas_host is optional: when set, the ingress
    # health check probes SMB (TCP 445) on it; empty skips the probe.
    nas_host: str = Field(
        default="",
        validation_alias=AliasChoices("MEDIA_LIBRARY_NAS_HOST"),
    )
    nas_mount_check_path: str = Field(
        default="/ark/media",
        validation_alias=AliasChoices("MEDIA_LIBRARY_NAS_MOUNT_CHECK_PATH"),
    )

    # Destination subfolder names (configurable so both Jellyfin and Plex naming are supported)
    folder_movies: str = "Movies"
    folder_tv_shows: str = "TV Shows"
    folder_documentaries: str = "Documentaries"
    folder_live_performances: str = "Live Performances"
    # Legacy staging folder inside the library. Nothing creates or moves files
    # into it any more (unmatched files stay in ingest, held for review); kept
    # so existing env files that set it still load.
    folder_needs_review: str = "_NeedsReview"
    # Folder for residual source trees that still contain unprocessed files
    folder_unprocessed: str = "Unprocessed"

    # Home videos live outside the Jellyfin library root (tape ingest).
    home_videos_path: str = Field(
        default="/ark/media/home-videos",
        validation_alias=AliasChoices("HOME_VIDEOS_PATH", "MEDIA_LIBRARY_HOME_VIDEOS_PATH"),
    )

    # When a second copy of a movie is processed, it is considered an alternate version
    # (Version 2, Version 3, …) rather than a Special Feature if its duration is at least
    # this fraction of the existing main-feature file's duration (default 85%).
    movie_version_duration_threshold: float = Field(
        default=0.85,
        validation_alias=AliasChoices("MEDIA_LIBRARY_MOVIE_VERSION_DURATION_THRESHOLD"),
    )

    # PostgreSQL
    database_url: str = Field(
        default="postgresql+asyncpg://media_user:changeme_strong_password@localhost:5432/media_manager",
        validation_alias=AliasChoices("DATABASE_URL", "MEDIA_LIBRARY_DATABASE_URL"),
    )

    # Session auth. Sessions are random ids stored in the sessions table; nothing
    # is signed, so there is no secret key to set.
    session_expiry_hours: int = 24 * 7  # 7 days by default
    # Mark the session cookie Secure (sent over HTTPS only). Leave off while the
    # app is served over plain HTTP: browsers drop a Secure cookie there and
    # sign-in stops working. MEDIA_LIBRARY_SESSION_COOKIE_SECURE
    session_cookie_secure: bool = False

    # Sign-in attempt limits for the web and phone sign-in (services/login_throttle.py).
    # After auth_login_max_failures wrong passphrases from one address within
    # auth_login_window_seconds, that address waits auth_login_lockout_seconds.
    # Once auth_login_global_max_failures wrong passphrases from any addresses fall
    # within the window, addresses that have not signed in recently wait too.
    auth_login_max_failures: int = 5  # MEDIA_LIBRARY_AUTH_LOGIN_MAX_FAILURES
    auth_login_window_seconds: int = 900  # MEDIA_LIBRARY_AUTH_LOGIN_WINDOW_SECONDS
    auth_login_lockout_seconds: int = 300  # MEDIA_LIBRARY_AUTH_LOGIN_LOCKOUT_SECONDS
    auth_login_global_max_failures: int = 30  # MEDIA_LIBRARY_AUTH_LOGIN_GLOBAL_MAX_FAILURES
    # Proxies (IPs or CIDRs, JSON list) whose X-Forwarded-For is believed when
    # counting attempts per address. Empty: every attempt counts against the
    # connecting address, so all web sign-ins (which arrive through the web
    # server's proxy route) share one count. MEDIA_LIBRARY_AUTH_TRUSTED_PROXIES
    auth_trusted_proxies: List[str] = []

    # Mobile app bearer-token auth (parallel to cookie sessions above)
    mobile_token_expiry_days: int = Field(
        default=180,
        validation_alias=AliasChoices("MOBILE_TOKEN_EXPIRY_DAYS", "MEDIA_LIBRARY_MOBILE_TOKEN_EXPIRY_DAYS"),
    )

    # Data retention job (services/retention_service.py): runs on startup, then
    # every retention_interval_hours. Deletes expired sessions/mobile tokens,
    # old ingress history and old *completed* queue items (never needs_review
    # or failed), and, once enabled, old closed rows whose file is gone.
    # Dry run only logs what would be deleted.
    # Env: MEDIA_LIBRARY_RETENTION_* (e.g. MEDIA_LIBRARY_RETENTION_DRY_RUN=true).
    # How often open ingest rows are checked against the disk (services/
    # ingress_queue_service.sweep_missing_files). 0 turns the timer off; the
    # check still runs once at startup.
    ingress_missing_sweep_interval_seconds: int = 600

    retention_enabled: bool = True
    retention_dry_run: bool = False
    retention_interval_hours: int = 24
    retention_ingress_history_days: int = 180
    retention_completed_queue_days: int = 90
    # Closed Inbox rows whose file has left the ingest folder (see retention_service): a
    # person's ignore, a dismiss, and rows closed because the file was gone. Off by default:
    # until retention_closed_queue_enabled is true they are only counted (logged, and shown by
    # GET /api/ingress/retention/preview), never deleted. A window of 0 never deletes that state.
    # needs_review and failed rows are never deleted, nor any row whose filing can still be undone.
    retention_closed_queue_enabled: bool = False
    retention_ignored_queue_days: int = 365
    retention_dismissed_queue_days: int = 365
    retention_gone_queue_days: int = 180
    # Snapshots of deleted catalog records (services/deleted_records.py, the Activity page's
    # Deleted list): purged this many days after the delete. 0 keeps them for good.
    retention_deleted_records_days: int = 180

    # Library inventory scan (services/library_inventory_service.py): walks the
    # four category folders, reconciles media_files (new / changed / moved /
    # missing), links files to their catalog title and probes technical
    # metadata. Runs shortly after startup, then every inventory_interval_minutes.
    # Env: MEDIA_LIBRARY_INVENTORY_* (e.g. MEDIA_LIBRARY_INVENTORY_ENABLED=false).
    inventory_enabled: bool = True
    inventory_interval_minutes: int = 360
    # Files probed (mediainfo) per scan, one at a time; the rest wait for the next scan.
    inventory_probe_batch: int = 25
    inventory_probe_timeout_seconds: int = 120
    # More than this fraction of the known library files vanishing in one scan
    # looks like an unmounted share, so nothing is marked missing.
    inventory_missing_abort_ratio: float = 0.2

    # Default app password — seeded automatically on first startup if no password hash
    # is found in the database. Set via APP_DEFAULT_PASSWORD env var.
    # Leave empty to require manual seeding via scripts/seed_password.py.
    app_default_password: str = Field(
        default="",
        validation_alias=AliasChoices("APP_DEFAULT_PASSWORD", "MEDIA_LIBRARY_APP_DEFAULT_PASSWORD"),
    )
    # If true, APP_DEFAULT_PASSWORD overwrites an existing password hash at startup.
    # Leave false to preserve user-set passwords across restarts.
    app_default_password_force_reset: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "APP_DEFAULT_PASSWORD_FORCE_RESET",
            "MEDIA_LIBRARY_APP_DEFAULT_PASSWORD_FORCE_RESET",
        ),
    )

    # External API settings
    omdb_api_key: str = ""  # Set via environment variable MEDIA_LIBRARY_OMDB_API_KEY
    tmdb_api_key: str = ""  # Set via environment variable MEDIA_LIBRARY_TMDB_API_KEY

    # Local vision model for the mobile "Scan cover" add-flow step, on LocalAI's
    # OpenAI-compatible API. docker-compose.yml sets it from LOCALAI_URL.
    localai_url: str = "http://localhost:8080"  # MEDIA_LIBRARY_LOCALAI_URL (compose: LOCALAI_URL)
    localai_api_key: str = ""  # MEDIA_LIBRARY_LOCALAI_API_KEY (LocalAI requires it)
    localai_vision_model: str = "qwen2.5vl-7b"  # MEDIA_LIBRARY_LOCALAI_VISION_MODEL

    # disc-ripper-service, for the mobile app's read-only rip status view.
    # Default reaches the host's port 8083 from inside the backend container.
    disc_ripper_url: str = "http://localhost:8083"  # MEDIA_LIBRARY_DISC_RIPPER_URL (compose: DISC_RIPPER_URL)
    # Shared secret between this app and disc-ripper-service, sent both ways as
    # "Authorization: Bearer <token>". Set: the ripper-facing routes
    # (api/mobile_auth.require_ripper_access) take it or a sign-in, and calls to
    # the ripper carry it. Empty: those routes stay open (a startup warning says so).
    ripper_service_token: str = Field(
        default="",
        validation_alias=AliasChoices("RIPPER_SERVICE_TOKEN", "MEDIA_LIBRARY_RIPPER_SERVICE_TOKEN"),
        repr=False,
    )

    # Jellyfin (optional), for the phone app's "Watch in Jellyfin" button
    # (GET /api/server-info, GET /api/catalog/{movies|series}/{id}/jellyfin).
    # jellyfin_url: where this backend reaches Jellyfin's API (may be a docker-internal name).
    # jellyfin_public_url: what a browser on the LAN opens; empty means jellyfin_url.
    # jellyfin_api_key: lets the backend look up a title's Jellyfin item id. Never returned.
    jellyfin_url: str = Field(
        default="",
        validation_alias=AliasChoices("JELLYFIN_URL", "MEDIA_LIBRARY_JELLYFIN_URL"),
    )
    jellyfin_public_url: str = Field(
        default="",
        validation_alias=AliasChoices("JELLYFIN_PUBLIC_URL", "MEDIA_LIBRARY_JELLYFIN_PUBLIC_URL"),
    )
    jellyfin_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("JELLYFIN_API_KEY", "MEDIA_LIBRARY_JELLYFIN_API_KEY"),
        repr=False,
    )


    # Tape ingest
    tape_ingest_ingress_folder: str = Field(
        default="",
        validation_alias=AliasChoices("TAPE_INGEST_INGRESS_FOLDER", "MEDIA_LIBRARY_TAPE_INGEST_INGRESS_FOLDER"),
    )
    tape_ingest_default_destination: str = Field(
        default="/ark/media/jellyfin",
        validation_alias=AliasChoices("TAPE_INGEST_DESTINATION", "MEDIA_LIBRARY_TAPE_INGEST_DEFAULT_DESTINATION"),
    )
    tape_ingest_ffmpeg_crf: int = Field(
        default=20,
        validation_alias=AliasChoices("TAPE_INGEST_FFMPEG_CRF", "MEDIA_LIBRARY_TAPE_INGEST_FFMPEG_CRF"),
    )
    tape_ingest_ffmpeg_preset: str = Field(
        default="medium",
        validation_alias=AliasChoices("TAPE_INGEST_FFMPEG_PRESET", "MEDIA_LIBRARY_TAPE_INGEST_FFMPEG_PRESET"),
    )

    tape_archive_path: str = Field(
        default="/ark/media/tape-archive",
        validation_alias=AliasChoices("TAPE_ARCHIVE_PATH", "MEDIA_LIBRARY_TAPE_ARCHIVE_PATH"),
    )

    # Cover-photo archive for movies/series/discs/tapes (generalized upload,
    # separate from tape_archive_path so the existing tape-digitization
    # workflow's storage tree is never touched by this feature).
    media_archive_path: str = Field(
        default="/ark/media/catalog-images",
        validation_alias=AliasChoices("MEDIA_ARCHIVE_PATH", "MEDIA_LIBRARY_MEDIA_ARCHIVE_PATH"),
    )

    class Config:
        env_file = ".env"
        env_prefix = "MEDIA_LIBRARY_"

# Global settings instance
settings = LibrarySettings()