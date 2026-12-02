"""
Media Library Management API - Main Application

This is the main entry point for the FastAPI backend service that provides
media library management: ingest, the library inventory, the catalog and
file operations.

Architecture:
    - FastAPI for REST API endpoints
    - Async/await for non-blocking I/O operations
    - Service layer pattern for business logic
    - Dependency injection via app state
    
Services:
    - FileSystemManager: Low-level file operations
    - IngressQueueService: the Inbox (matching, filing, undo)
    - LibraryInventoryService: what is on disk in the library

Author: Media Manager Team
Version: 1.0.0
"""

from fastapi import Depends, FastAPI, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from homelab_logging import CorrelationMiddleware
from contextlib import asynccontextmanager
import asyncio
import os
import uvicorn

from config.settings import settings
from api.file_operations import router as file_router
from api.metadata_operations import router as metadata_router
from api.file_browser import router as file_browser_router
from api.ingress_operations import router as ingress_router
from api.auth import router as auth_router
from api.catalog import router as catalog_router, ripper_router as catalog_ripper_router
from api.releases import router as releases_router
from api.posters import router as posters_router
from api.library_compliance import router as library_compliance_router
from api.extras import router as extras_router
from api.tape_ingest import router as tape_ingest_router
from api.tape_settings import apply_saved_tape_settings, router as tape_settings_router
from api.server_settings import router as server_settings_router
from api.server_info import router as server_info_router
from services import server_settings
from api.mobile_auth import require_any_auth, router as mobile_auth_router, warn_if_ripper_routes_open
from api.media_images import router as media_images_router
from api.metadata_search import router as metadata_search_router
from api.cover_scan import router as cover_scan_router
from api.ripper_proxy import router as ripper_proxy_router
from api.rips import router as rips_router
from api.wishlist import router as wishlist_router
from api.storage_locations import router as storage_locations_router
from api.library_inventory import router as library_inventory_router
from api.media_files import router as media_files_router
from api.title_edit import router as title_edit_router
from api.loans import router as loans_router
from api.episodes import router as episodes_router
from api.tmdb_backfill import router as tmdb_backfill_router
from api.attention import router as attention_router
from api.activity import router as activity_router
from api.search import router as search_router
from api.metrics import MetricsMiddleware, router as metrics_router
from api.errors import install_error_handling
from db.database import engine, Base, AsyncSessionLocal
from db.models import AppConfig
from services.metrics import DomainMetricsCollector
from services.filesystem_manager import FileSystemManager
from services.file_watcher_service import FileWatcherService
from services.ingress_queue_service import IngressQueueService, QueueItemBusy
from services.content_verifier import ContentVerifier, run_content_verify_loop
from services.ingest_ai_classifier import IngestAIClassifier
from services.auto_matcher_service import AutoMatcherService
from services.assignment_orchestrator import AssignmentOrchestrator
from services.file_organization_service import FileOrganizationService
from services.library_compliance_service import LibraryComplianceService
from services.retention_service import run_retention_loop
from services.library_inventory_service import LibraryInventoryService, run_inventory_loop
from services import storage_paths
from api.ingress_operations import (
    PROCESSING_OFF,
    PROCESSING_PAUSED_WATCHER_DOWN,
    PROCESSING_PAUSED_WATCHER_STOPPED,
    apply_runtime_config,
    auto_process_interval_seconds,
    normalize_config_overrides,
    processing_state,
    watcher_wanted_at_startup,
)
from api.system_status import router as system_status_router
from api.export import router as export_router
from services.job_status import (
    CONTENT_VERIFY,
    INBOX_AUTO_PROCESSOR,
    MISSING_FILES,
    PROPOSAL_REFRESH,
    RETENTION,
    count_summary,
    define_standard_jobs,
    job_status,
)
from utils.logging import logger

# Global service instances - initialized during application startup
file_manager = None
file_watcher_service = None
ingress_queue_service = None
auto_matcher_service = None
assignment_orchestrator = None
ingress_auto_processor_task = None
library_compliance_service = None


_PROCESSING_NOTES = {
    PROCESSING_OFF: "Matching is off (Settings, Ingest: \"Match new files automatically\")",
    PROCESSING_PAUSED_WATCHER_STOPPED: "Paused: the watcher is stopped",
    PROCESSING_PAUSED_WATCHER_DOWN: "Paused: the watcher is not running",
}


async def run_ingress_auto_processor(app: FastAPI):
    """Continuously process pending ingress queue items while watcher is running.

    Always started; whether it matches files is read on every pass from the live runtime
    config (the "Match new files automatically" switch), so a change in Settings applies
    without a restart.
    """
    _watcher_restart_check_counter = 0
    _retry_check_counter = 0
    handled = 0
    job_status.started(INBOX_AUTO_PROCESSOR)

    while True:
        interval_seconds = auto_process_interval_seconds(app.state)
        try:
            watcher_service = app.state.file_watcher_service
            queue_service = app.state.ingress_queue_service

            # Periodically check if the watcher died unexpectedly and restart it.
            _watcher_restart_check_counter += 1
            if _watcher_restart_check_counter >= 30:
                _watcher_restart_check_counter = 0
                if (
                    watcher_service
                    and getattr(app.state, "_watcher_should_run", False)
                    and not watcher_service.is_running
                ):
                    paths = getattr(app.state, "_watcher_paths", None) or storage_paths.ingest_roots()
                    try:
                        watcher_service.start_watching(paths)
                        logger.warning("Ingress watcher restarted after unexpected stop", paths=paths)
                    except Exception as restart_exc:
                        logger.error("Ingress watcher restart failed", error=str(restart_exc))

            # Auto-retry failed ingress items (transient errors, up to 3 attempts).
            _retry_check_counter += 1
            if _retry_check_counter >= 30 and queue_service:
                _retry_check_counter = 0
                now = __import__('time').time()
                # Terminal statuses (completed, ignored) are never auto-retried.
                for item_id in queue_service.get_retry_candidate_ids(now=now):
                    try:
                        await queue_service.retry_item(item_id)
                    except QueueItemBusy:
                        continue  # a person is acting on it right now
                    logger.info("Auto-retrying failed ingress item", item_id=item_id)
                # Rows whose write failed even after its retries (database briefly unreachable).
                await queue_service.flush_unsaved_items()

            # Paused while the watcher is stopped; GET /queue/status reports the same state.
            state = processing_state(app.state, processor_running=True)
            job_status.set_state(INBOX_AUTO_PROCESSOR, note=_PROCESSING_NOTES.get(state["reason"]))
            if queue_service and state["active"]:
                processed = await queue_service.process_next_item()
                if processed is not None:
                    handled += 1
                    job_status.finished(
                        INBOX_AUTO_PROCESSOR,
                        f"{handled} file{'' if handled == 1 else 's'} handled since the server started",
                        still_running=True,
                    )
                    await asyncio.sleep(0.1)
                    continue

            await asyncio.sleep(interval_seconds)
        except asyncio.CancelledError:
            logger.info("Ingress auto processor task cancelled")
            job_status.stopped(INBOX_AUTO_PROCESSOR)
            raise
        except Exception as exc:
            logger.error("Ingress auto processor loop failed", error=str(exc))
            job_status.failed(INBOX_AUTO_PROCESSOR, exc, still_running=True)
            await asyncio.sleep(interval_seconds)

def bootstrap_library_folders(library_root: str) -> list:
    """Create the four category folders under the library root; returns their paths.

    Only Movies, TV Shows, Documentaries and Live Performances (by their
    configured names). Holding folders (_NeedsReview), "Series", "Home Videos"
    and "ingest" are not created inside the library any more.
    """
    created = []
    for folder in storage_paths.category_folders():
        folder_path = os.path.join(library_root, folder)
        try:
            os.makedirs(folder_path, exist_ok=True)
            created.append(folder_path)
            logger.debug("Ensured media folder exists", path=folder_path)
        except OSError as exc:
            logger.warning("Could not create media folder", path=folder_path, error=str(exc))
    return created


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifecycle manager - handles startup and shutdown events.
    
    This context manager ensures proper initialization and cleanup of all
    services throughout the application lifecycle.
    
    Startup Phase:
        - Initializes all core services
        - Injects services into application state for route access
        - Logs successful initialization
        
    Shutdown Phase:
        - Ensures graceful shutdown
        
    Args:
        app: FastAPI application instance
        
    Yields:
        Control to the running application
    """
    # Startup
    global file_manager, file_watcher_service, ingress_queue_service, auto_matcher_service, assignment_orchestrator, ingress_auto_processor_task, library_compliance_service
    
    logger.info("Starting Media Library Backend")
    warn_if_ripper_routes_open()

    # Initialize core services in dependency order
    file_manager = FileSystemManager()
    library_compliance_service = LibraryComplianceService(
        db_session_factory=AsyncSessionLocal,
        file_manager=file_manager,
    )


    # Auto-seed password from env var if no hash is stored yet.
    # By default we preserve user-set passwords across restarts.
    if settings.app_default_password:
        import bcrypt
        from sqlalchemy import select
        async with AsyncSessionLocal() as seed_db:
            result = await seed_db.execute(
                select(AppConfig).where(AppConfig.key == "password_hash")
            )
            existing = result.scalar_one_or_none()
            if not existing:
                hashed = bcrypt.hashpw(
                    settings.app_default_password.encode(), bcrypt.gensalt()
                ).decode()
                seed_db.add(AppConfig(key="password_hash", value=hashed))
                await seed_db.commit()
                logger.info("Default app password seeded from APP_DEFAULT_PASSWORD env var")
            elif settings.app_default_password_force_reset:
                hashed = bcrypt.hashpw(
                    settings.app_default_password.encode(), bcrypt.gensalt()
                ).decode()
                existing.value = hashed
                await seed_db.commit()
                logger.warning("Existing app password hash overwritten from APP_DEFAULT_PASSWORD due to force-reset")
            else:
                logger.debug("App password already set; skipping auto-seed")

    # Runtime ingress config saved by PUT /api/ingress/config (library and
    # ingest roots among it). Loaded before anything resolves a path, so the
    # saved roots apply from the first request; unsaved keys follow settings.
    persisted_ingress_config: dict = {}
    try:
        async with AsyncSessionLocal() as config_db:
            persisted_ingress_config = normalize_config_overrides(
                await storage_paths.load_persisted_config(config_db)
            )
    except Exception as exc:
        logger.warning("Could not load the persisted ingress config; using settings", error=str(exc))
    storage_paths.set_overrides(persisted_ingress_config)

    # Tape ingest settings saved in Settings; without this the service fell back to the env
    # defaults after a restart while the screen kept showing the saved values.
    try:
        async with AsyncSessionLocal() as tape_db:
            await apply_saved_tape_settings(tape_db)
    except Exception as exc:
        logger.warning("Could not load the saved tape ingest settings; using settings", error=str(exc))

    # Settings > Server (retention windows, check intervals, ...): before the jobs below start.
    try:
        async with AsyncSessionLocal() as server_settings_db:
            await server_settings.apply_saved(server_settings_db)
    except Exception as exc:
        logger.warning("Could not load the saved server settings; using settings", error=str(exc))

    auto_matcher_service = AutoMatcherService(
        omdb_api_key=settings.omdb_api_key,
        tmdb_api_key=settings.tmdb_api_key,
        metadata_source="library_then_omdb",
    )
    # No pinned root: the organizer asks storage_paths on every use.
    file_organization_service = FileOrganizationService(
        filesystem_manager=file_manager,
        db_session_factory=AsyncSessionLocal,
    )
    assignment_orchestrator = AssignmentOrchestrator(
        file_organization_service=file_organization_service,
        auto_organize_enabled=settings.ingress_auto_organize_enabled,
        db_session_factory=AsyncSessionLocal,
    )
    ingress_queue_service = IngressQueueService(
        auto_matcher_service=auto_matcher_service,
        assignment_orchestrator=assignment_orchestrator,
        auto_assign_threshold=settings.ingress_auto_assign_threshold,
        db_session_factory=AsyncSessionLocal,
        ai_classifier=IngestAIClassifier.from_settings(),
        content_verifier=ContentVerifier.from_settings(),
    )
    # The database is the source of truth for the queue; reload unfinished items so a
    # restart neither empties the review queue nor re-creates rows on the next scan.
    try:
        restored_items = await ingress_queue_service.restore_from_db()
        logger.info("Ingress queue items restored", count=restored_items)
    except Exception as exc:
        logger.warning("Ingress queue restore failed", error=str(exc))

    try:
        # Before the watcher starts: re-detected files must find their rows (and stay ignored if ignored).
        await ingress_queue_service.load_persisted_paths()
    except Exception as exc:
        logger.warning("Could not load the ingress queue path index", error=str(exc))

    try:
        # Rows a failed write left open after their file was filed: the operations log says where it went.
        await ingress_queue_service.reconcile_filed_rows()
    except Exception as exc:
        logger.warning("Could not reconcile ingress rows with the operations log", error=str(exc))

    try:
        # Rips that announced their files but had not confirmed delivery when the service stopped.
        from services import rip_records
        async with AsyncSessionLocal() as rip_session:
            ingress_queue_service.expect_rip_paths(await rip_records.pending_paths(rip_session))
    except Exception as exc:
        logger.warning("Could not load pending rip paths", error=str(exc))

    # Stored proposals are refreshed when a queue item changes. Recompute them once
    # at startup too: the role hints and inherited matches are not persisted, rows
    # written by an older version carry stale paths, and the library may have
    # changed while the service was down. It probes the NAS, so it runs in the
    # background instead of delaying startup.
    define_standard_jobs()

    async def _refresh_proposals_once() -> None:
        try:
            with job_status.track(PROPOSAL_REFRESH) as run:
                changed = await ingress_queue_service.refresh_proposals()
                run.summary = f"{changed} suggested match{'' if changed == 1 else 'es'} changed"
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Refreshing Inbox proposals at startup failed", error=str(exc))

    ingress_proposal_refresh_task = asyncio.create_task(_refresh_proposals_once())
    app.state.ingress_proposal_refresh_task = ingress_proposal_refresh_task

    # Rows whose file left the ingest folder outside the queue (moved or deleted by hand)
    # would stay in the Inbox forever: the watcher only sees files arrive. This marks them
    # as gone and closes the ones that are already in the library, at startup and then on a
    # timer. It probes the NAS and walks the library, so it runs in the background.
    def _sweep_interval() -> int:
        return max(0, int(settings.ingress_missing_sweep_interval_seconds or 0))

    async def _close_moved_ingress_rows() -> None:
        interval = _sweep_interval()
        server_settings.note_sweep_started(interval)
        if interval <= 0:
            job_status.set_state(MISSING_FILES, note="Runs once at startup (the timer is off)")
        while True:
            try:
                with job_status.track(MISSING_FILES) as run:
                    swept = await ingress_queue_service.sweep_missing_files() or {}
                    closed = await ingress_queue_service.close_moved_items() or {}
                    run.summary = (
                        f"{int(swept.get('checked') or 0)} checked: "
                        + count_summary(
                            {
                                "marked": swept.get("marked"),
                                "restored": swept.get("restored"),
                                "closed": closed.get("closed"),
                            },
                            {"marked": "newly gone", "restored": "back again", "closed": "closed (already in the library)"},
                            empty="no changes",
                        )
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Checking ingress rows for missing files failed", error=str(exc))
            if interval <= 0:
                return
            # Read again after each run: a change in Settings > Server applies to the next wait.
            interval = _sweep_interval()
            if interval <= 0:
                server_settings.note_sweep_started(0)  # turning it on again needs a restart
                job_status.set_state(MISSING_FILES, note="The timer was turned off; it runs once at the next startup")
                return
            await asyncio.sleep(interval)

    ingress_close_moved_task = asyncio.create_task(_close_moved_ingress_rows())
    app.state.ingress_close_moved_task = ingress_close_moved_task

    ingress_runtime_config: dict = {
        "defaultIngressPaths": storage_paths.ingest_roots(),
        "autoProcessEnabled": settings.ingress_auto_process_enabled,
        "autoProcessIntervalSeconds": settings.ingress_auto_process_interval_seconds,
        "autoAssignThreshold": settings.ingress_auto_assign_threshold,
        "autoOrganizeEnabled": settings.ingress_auto_organize_enabled,
        "fileStabilityWaitSeconds": settings.ingress_file_stability_wait_seconds,
        "debounceSeconds": settings.ingress_debounce_seconds,
        "jellyfinDestBase": storage_paths.library_root(),
        "defaultMetadataSource": "library_then_omdb",
    }

    # Startup health checks
    for ingress_path in ingress_runtime_config.get("defaultIngressPaths", []):
        if os.path.exists(ingress_path):
            logger.info("Ingress path accessible", path=ingress_path)
        else:
            logger.warning("Ingress path does not exist - watcher will fail to start", path=ingress_path)

    dest_base = storage_paths.library_root()
    if os.path.exists(dest_base):
        logger.info("Destination mount accessible", path=dest_base)
        # Only the four category folders; no holding or ingest folders inside the library.
        bootstrap_library_folders(dest_base)
    else:
        logger.warning("Destination mount not found - file organization will fail", path=dest_base)

    file_watcher_service = FileWatcherService(
        file_manager=file_manager,
        queue_callback=ingress_queue_service.add_from_watcher,
    )

    # Ensure ingress paths exist before the watcher tries to start them.
    # Runs independently of dest_base existence to handle first-run and mount timing.
    ingest_roots = storage_paths.ingest_roots()
    for ingress_path in ingest_roots:
        try:
            os.makedirs(ingress_path, exist_ok=True)
            logger.debug("Ensured ingress path exists", path=ingress_path)
        except OSError as exc:
            logger.warning("Could not create ingress path", path=ingress_path, error=str(exc))

    # Started or stopped from Settings last time: that wins over the env default.
    watcher_wanted = watcher_wanted_at_startup(persisted_ingress_config)
    if not watcher_wanted:
        logger.info("Ingress watcher left stopped (as it was before the restart, or by default)")
    if watcher_wanted and ingest_roots:
        try:
            file_watcher_service.start_watching(ingest_roots)
            logger.info(
                "Ingress watcher auto-started",
                paths=ingest_roots,
            )
            app.state._watcher_should_run = True
            app.state._watcher_paths = ingest_roots
        except Exception as exc:
            logger.warning(
                "Ingress watcher auto-start failed",
                paths=ingest_roots,
                error=str(exc),
            )
            app.state._watcher_should_run = False
            app.state._watcher_paths = ingest_roots
    else:
        app.state._watcher_should_run = False
        app.state._watcher_paths = ingest_roots

    # Store services in app state for dependency injection in routes
    app.state.file_manager = file_manager
    app.state.library_compliance_service = library_compliance_service
    app.state.file_watcher_service = file_watcher_service
    app.state.ingress_queue_service = ingress_queue_service
    app.state.auto_matcher_service = auto_matcher_service
    app.state.file_organization_service = file_organization_service
    app.state.assignment_orchestrator = assignment_orchestrator
    app.state.ingress_runtime_config = ingress_runtime_config
    # Saved threshold / metadata source / paths onto the live services.
    apply_runtime_config(app.state, persisted_ingress_config)

    # Always running: the loop reads the "Match new files automatically" switch on every pass
    # (MEDIA_LIBRARY_INGRESS_AUTO_PROCESS_ENABLED is only the default until Settings saves one).
    # Starting it only when the env flag was on is why a change in Settings did nothing.
    ingress_auto_processor_task = asyncio.create_task(
        run_ingress_auto_processor(app)
    )
    app.state.ingress_auto_processor_task = ingress_auto_processor_task

    retention_task = None
    job_status.set_state(RETENTION, enabled=bool(settings.retention_enabled),
                         note=None if settings.retention_enabled else "Off on the server")
    if settings.retention_enabled:
        retention_task = asyncio.create_task(run_retention_loop(AsyncSessionLocal))

    # Library inventory: always available for a manual scan; scheduled when enabled.
    def _ingest_queue_busy() -> bool:
        with ingress_queue_service.lock:
            return any(item.status == "processing" for item in ingress_queue_service.items_by_id.values())

    library_inventory_service = LibraryInventoryService(
        AsyncSessionLocal,
        queue_busy=_ingest_queue_busy,
    )
    app.state.library_inventory_service = library_inventory_service
    inventory_task = None
    if settings.inventory_enabled:
        inventory_task = asyncio.create_task(run_inventory_loop(library_inventory_service))

    # Content verification: on demand in any mode; works through the review queue in shadow mode.
    content_verify_task = None
    verify_auto = bool(getattr(ingress_queue_service.content_verifier, "runs_automatically", False))
    job_status.set_state(CONTENT_VERIFY, enabled=verify_auto,
                         note=None if verify_auto else "Off on the server (runs only when asked from the Inbox)")
    if ingress_queue_service.content_verifier.runs_automatically:
        content_verify_task = asyncio.create_task(
            run_content_verify_loop(ingress_queue_service, _ingest_queue_busy)
        )

    logger.info("Services initialized successfully")
    
    yield
    
    # Shutdown
    logger.info("Shutting down Media Library Backend")
    
    if file_watcher_service and file_watcher_service.is_running:
        file_watcher_service.stop_watching()

    if ingress_auto_processor_task:
        ingress_auto_processor_task.cancel()
        try:
            await ingress_auto_processor_task
        except asyncio.CancelledError:
            pass

    if not ingress_proposal_refresh_task.done():
        ingress_proposal_refresh_task.cancel()
        try:
            await ingress_proposal_refresh_task
        except asyncio.CancelledError:
            pass

    if not ingress_close_moved_task.done():
        ingress_close_moved_task.cancel()
        try:
            await ingress_close_moved_task
        except asyncio.CancelledError:
            pass

    if retention_task:
        retention_task.cancel()
        try:
            await retention_task
        except asyncio.CancelledError:
            pass

    if content_verify_task:
        content_verify_task.cancel()
        try:
            await content_verify_task
        except asyncio.CancelledError:
            pass

    if inventory_task:
        inventory_task.cancel()
        try:
            await inventory_task
        except asyncio.CancelledError:
            pass
    library_inventory_service.cancel()
    await library_inventory_service.wait()

# Create FastAPI application instance with OpenAPI documentation
app = FastAPI(
    title="Media Library Management API",
    description="Backend API for managing media library files and metadata",
    version="1.0.0",
    lifespan=lifespan
)

# JSON error bodies (with correlation_id) for DB errors and anything
# unhandled. Added first so its catch-all middleware sits innermost —
# inside CORS (browser can read the 500) and CorrelationMiddleware.
install_error_handling(app)

# Configure CORS middleware to allow frontend communication
app.add_middleware(
    CORSMiddleware,
    # Local development origins: localhost and LAN-hosted frontend URLs.
    allow_origins=[
        "http://localhost:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:3001",
    ],
    allow_origin_regex=r"^https?://192\.168\.\d+\.\d+(?::\d+)?$",
    allow_credentials=True,  # Allow cookies and authentication headers
    allow_methods=["*"],  # Allow all HTTP methods (GET, POST, PUT, DELETE, etc.)
    allow_headers=["*"],  # Allow all headers
    # The paged catalog lists (?limit=) report the match count in this header.
    expose_headers=["X-Total-Count"],
)

# Binds correlation_id/session_id to contextvars for the request lifetime so every
# log line emitted while handling this request carries the same searchable ID.
app.add_middleware(CorrelationMiddleware)

# Request count + latency for the Prometheus RED dashboards, added last so it is
# the outermost middleware and sees the final response status. /metrics is skipped.
app.add_middleware(MetricsMiddleware)

# Include API routers with prefixes and tags for OpenAPI documentation
# Routers given SIGNED_IN require a signed-in caller (web session cookie or
# mobile bearer token) on every route, reads included.
SIGNED_IN = [Depends(require_any_auth)]
app.include_router(file_router, prefix="/api/files", tags=["File Operations"], dependencies=SIGNED_IN)
app.include_router(file_browser_router, tags=["File Browser"], dependencies=SIGNED_IN)
app.include_router(metadata_router, prefix="/api/metadata", tags=["Metadata Operations"], dependencies=SIGNED_IN)
app.include_router(auth_router, prefix="/api")
app.include_router(catalog_router, dependencies=SIGNED_IN)
# The catalog routes disc-ripper-service calls; each checks require_ripper_access
# (the service token, or a sign-in) itself, since the ripper has no session.
app.include_router(catalog_ripper_router)
app.include_router(releases_router, dependencies=SIGNED_IN)
app.include_router(posters_router)
app.include_router(library_compliance_router, dependencies=SIGNED_IN)
app.include_router(extras_router, dependencies=SIGNED_IN)
app.include_router(tape_ingest_router, dependencies=SIGNED_IN)
app.include_router(tape_settings_router, dependencies=SIGNED_IN)
app.include_router(server_settings_router)
app.include_router(server_info_router)
app.include_router(mobile_auth_router)
app.include_router(media_images_router)
app.include_router(metadata_search_router)
app.include_router(cover_scan_router)
app.include_router(ripper_proxy_router)
app.include_router(rips_router)
app.include_router(wishlist_router, dependencies=SIGNED_IN)
app.include_router(storage_locations_router, dependencies=SIGNED_IN)
app.include_router(library_inventory_router)
app.include_router(media_files_router)
app.include_router(title_edit_router)
app.include_router(loans_router, dependencies=SIGNED_IN)
app.include_router(episodes_router, dependencies=SIGNED_IN)
app.include_router(tmdb_backfill_router)
app.include_router(attention_router)
app.include_router(activity_router)
app.include_router(search_router)
app.include_router(system_status_router)
app.include_router(export_router)
app.include_router(ingress_router, prefix="/api/ingress", tags=["Ingress Operations"], dependencies=SIGNED_IN)
# Unauthenticated like /health — Prometheus pulls metrics and has no session cookie.
app.include_router(metrics_router)

# Gauges (catalog counts, ingest queue, compliance, assignments, poster cache,
# sessions). Built at import so tests can override app.state.domain_metrics.
app.state.domain_metrics = DomainMetricsCollector(AsyncSessionLocal)

@app.get("/")
async def root():
    """
    Root endpoint - provides basic API information.
    
    Returns:
        dict: API metadata including version and status
    """
    return {
        "message": "Media Library Management API",
        "version": "1.0.0",
        "status": "running"
    }

@app.get("/health")
async def health_check():
    """
    Health check endpoint - verifies all services are initialized and running.
    
    This endpoint is used by monitoring tools and load balancers to verify
    the application is healthy and ready to accept requests.
    
    Returns:
        dict: Health status including individual service availability
            - status: Overall health status ("healthy" or "unhealthy")
            - services: Dict of service availability flags
    """
    return {
        "status": "healthy",
        "services": {
            "file_manager": app.state.file_manager is not None,
            "file_watcher_service": app.state.file_watcher_service is not None,
            "ingress_queue_service": app.state.ingress_queue_service is not None,
            "auto_matcher_service": app.state.auto_matcher_service is not None,
            "assignment_orchestrator": app.state.assignment_orchestrator is not None,
        }
    }

if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.reload,
        log_level="info"
    )