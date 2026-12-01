"""
services/file_watcher_service.py: which files are tracked, the debounce and
stability checks, queueing, the watchdog event bridge (create / modify /
move), what happens when a file or the whole folder vanishes, and one run of
the real polling observer. Temporary folders only.
"""

import os
import shutil
import time
from unittest.mock import MagicMock

import pytest
from watchdog.events import FileCreatedEvent, FileModifiedEvent, FileMovedEvent, DirCreatedEvent, DirMovedEvent

from config.settings import settings
from services.file_watcher_service import FileWatcherService, _IngressEventHandler
from utils.exceptions import ScanOperationError


class _Ticks:
    """Stands in for stop_event: lets the worker loop run ``n`` times."""

    def __init__(self, n=1):
        self.n = n

    def wait(self, _timeout):
        self.n -= 1
        return self.n < 0


def _watcher(ingest, locked=False, callback=None, wait=0, debounce=0):
    manager = MagicMock()
    manager.is_file_locked.return_value = locked
    watcher = FileWatcherService(file_manager=manager, queue_callback=callback)
    watcher.watched_paths = [os.path.abspath(str(ingest))]
    watcher.file_stability_wait_seconds = wait
    watcher.event_debounce_seconds = debounce
    return watcher


def _write(path, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return str(path)


@pytest.fixture()
def ingest(tmp_path):
    folder = tmp_path / "ingest"
    folder.mkdir()
    return folder


# ---------------------------------------------------------------------------
# What is tracked
# ---------------------------------------------------------------------------

class TestTracking:
    @pytest.mark.parametrize("name", ["Heat.mkv", "HEAT.MKV", "clip.mp4", "Season 1/S01E01.m4v"])
    def test_video_files_are_tracked(self, ingest, name):
        watcher = _watcher(ingest)
        assert watcher.on_file_created(str(ingest / name)) is True
        assert os.path.abspath(str(ingest / name)) in watcher.pending_files

    @pytest.mark.parametrize("name", [
        ".hidden.mkv", "Heat.mkv.part", "Heat.nfo", "poster.jpg", "notes.txt", "Heat.srt", "noext",
    ])
    def test_other_files_are_ignored(self, ingest, name):
        watcher = _watcher(ingest)
        assert watcher.on_file_created(str(ingest / name)) is False
        assert watcher.pending_files == {}

    def test_files_outside_the_watched_folders_are_ignored(self, ingest, tmp_path):
        watcher = _watcher(ingest)
        assert watcher.on_file_created(str(tmp_path / "elsewhere" / "Heat.mkv")) is False

    def test_a_sibling_folder_with_the_same_prefix_is_not_watched(self, ingest, tmp_path):
        """ingest2 next to ingest used to pass the plain startswith check."""
        watcher = _watcher(ingest)
        assert watcher.on_file_created(str(tmp_path / "ingest2" / "Heat.mkv")) is False

    def test_ingress_root_is_the_watched_folder_not_a_prefix_sibling(self, ingest, tmp_path):
        watcher = _watcher(ingest)
        inside = str(ingest / "sub" / "a.mkv")
        sibling = str(tmp_path / "ingest2" / "a.mkv")
        assert watcher._get_ingress_root(inside) == os.path.abspath(str(ingest))
        assert watcher._get_ingress_root(sibling) == os.path.dirname(os.path.abspath(sibling))

    def test_a_repeat_event_resets_stability_and_counts(self, ingest):
        watcher = _watcher(ingest)
        path = _write(ingest / "a.mkv")
        watcher.on_file_created(path)
        watcher.is_file_stable(path)  # sets stable_since
        pending = watcher.pending_files[os.path.abspath(path)]
        assert pending.stable_since is not None
        watcher.on_file_modified(path)
        assert pending.stable_since is None
        assert pending.event_count == 2
        assert pending.last_event_type == "modified"


# ---------------------------------------------------------------------------
# Stability
# ---------------------------------------------------------------------------

class TestStability:
    def test_stable_after_two_unchanged_checks(self, ingest):
        watcher = _watcher(ingest)
        path = _write(ingest / "a.mkv")
        watcher.on_file_created(path)
        assert watcher.is_file_stable(path) is False  # first unchanged look starts the clock
        assert watcher.is_file_stable(path) is True

    def test_not_stable_until_the_wait_has_passed(self, ingest):
        watcher = _watcher(ingest, wait=3600)
        path = _write(ingest / "a.mkv")
        watcher.on_file_created(path)
        watcher.is_file_stable(path)
        assert watcher.is_file_stable(path) is False

    def test_a_growing_file_is_not_stable(self, ingest):
        watcher = _watcher(ingest)
        path = _write(ingest / "a.mkv", b"x")
        watcher.on_file_created(path)
        watcher.is_file_stable(path)
        _write(ingest / "a.mkv", b"xxxx")
        assert watcher.is_file_stable(path) is False
        assert watcher.is_file_stable(path) is False  # the clock restarted
        assert watcher.is_file_stable(path) is True

    def test_a_locked_file_is_not_stable(self, ingest):
        watcher = _watcher(ingest, locked=True)
        path = _write(ingest / "a.mkv")
        watcher.on_file_created(path)
        watcher.is_file_stable(path)
        assert watcher.is_file_stable(path) is False

    def test_an_untracked_file_is_not_stable(self, ingest):
        watcher = _watcher(ingest)
        assert watcher.is_file_stable(_write(ingest / "a.mkv")) is False

    def test_a_file_that_vanished_is_dropped(self, ingest):
        watcher = _watcher(ingest)
        path = _write(ingest / "a.mkv")
        watcher.on_file_created(path)
        os.remove(path)
        assert watcher.is_file_stable(path) is False
        assert watcher.pending_files == {}
        assert watcher.queue_for_processing(path) is None

    def test_the_whole_folder_vanishing_drops_its_files(self, ingest):
        watcher = _watcher(ingest)
        paths = [_write(ingest / "show" / f"e{i}.mkv") for i in range(3)]
        for path in paths:
            watcher.on_file_created(path)
        shutil.rmtree(ingest)
        watcher.stop_event = _Ticks(1)
        watcher._process_pending_files()
        assert watcher.pending_files == {}
        assert watcher.get_status()["queue_count"] == 0


# ---------------------------------------------------------------------------
# Queueing and the worker loop
# ---------------------------------------------------------------------------

class TestQueue:
    def test_a_stable_file_is_queued_once_with_its_details(self, ingest):
        seen = []
        watcher = _watcher(ingest, callback=seen.append)
        path = _write(ingest / "sub" / "a.mkv", b"12345")
        watcher.on_file_created(path)
        item = watcher.queue_for_processing(path)
        assert item.file_name == "a.mkv"
        assert item.file_size == 5
        assert item.ingress_path == os.path.abspath(str(ingest))
        assert item.last_event_type == "created"
        assert seen == [item]
        # Seen again while still queued: not queued twice.
        watcher.on_file_modified(path)
        assert watcher.queue_for_processing(path) is None
        assert watcher.get_status()["queue_count"] == 1

    def test_dequeue_then_the_same_path_can_queue_again(self, ingest):
        watcher = _watcher(ingest)
        path = _write(ingest / "a.mkv")
        watcher.on_file_created(path)
        watcher.queue_for_processing(path)
        assert watcher.dequeue_file().file_path == os.path.abspath(path)
        assert watcher.dequeue_file() is None
        watcher.on_file_created(path)
        assert watcher.queue_for_processing(path) is not None

    def test_a_failing_callback_does_not_lose_the_item(self, ingest):
        def boom(_item):
            raise RuntimeError("downstream down")

        watcher = _watcher(ingest, callback=boom)
        path = _write(ingest / "a.mkv")
        watcher.on_file_created(path)
        assert watcher.queue_for_processing(path) is not None
        assert watcher.get_status()["queue_count"] == 1

    def test_clear_queue(self, ingest):
        watcher = _watcher(ingest)
        for name in ("a.mkv", "b.mkv"):
            path = _write(ingest / name)
            watcher.on_file_created(path)
            watcher.queue_for_processing(path)
        assert watcher.clear_queue() == 2
        assert watcher.get_status()["queue_count"] == 0

    def test_the_loop_waits_out_the_debounce(self, ingest):
        watcher = _watcher(ingest, debounce=3600)
        path = _write(ingest / "a.mkv")
        watcher.on_file_created(path)
        watcher.stop_event = _Ticks(5)
        watcher._process_pending_files()
        assert watcher.get_status()["queue_count"] == 0
        assert watcher.pending_files[os.path.abspath(path)].stable_since is None  # never even checked

    def test_the_loop_queues_after_debounce_and_stability(self, ingest):
        watcher = _watcher(ingest)
        path = _write(ingest / "a.mkv")
        watcher.on_file_created(path)
        watcher.stop_event = _Ticks(2)  # one tick starts the clock, the next queues
        watcher._process_pending_files()
        assert watcher.get_status()["queue_count"] == 1
        assert watcher.pending_files == {}


# ---------------------------------------------------------------------------
# watchdog event bridge
# ---------------------------------------------------------------------------

class TestEventHandler:
    def _handler(self):
        service = MagicMock()
        return _IngressEventHandler(service), service

    def test_file_events_are_forwarded(self):
        handler, service = self._handler()
        handler.on_created(FileCreatedEvent("/in/a.mkv"))
        handler.on_modified(FileModifiedEvent("/in/a.mkv"))
        handler.on_moved(FileMovedEvent("/in/a.mkv.part", "/in/a.mkv"))
        service.on_file_created.assert_called_once_with("/in/a.mkv")
        service.on_file_modified.assert_called_once_with("/in/a.mkv")
        service.on_file_moved.assert_called_once_with("/in/a.mkv.part", "/in/a.mkv")

    def test_folder_events_are_ignored(self):
        handler, service = self._handler()
        handler.on_created(DirCreatedEvent("/in/new"))
        handler.on_moved(DirMovedEvent("/in/a", "/in/b"))
        service.on_file_created.assert_not_called()
        service.on_file_moved.assert_not_called()

    def test_a_finished_download_rename_is_tracked(self, ingest):
        """x.mkv.part -> x.mkv arrives as a move event; it used to be dropped."""
        watcher = _watcher(ingest)
        part = _write(ingest / "a.mkv.part")
        watcher.on_file_created(part)  # ignored: not a video extension
        final = str(ingest / "a.mkv")
        os.rename(part, final)
        assert watcher.on_file_moved(part, final) is True
        pending = watcher.pending_files[os.path.abspath(final)]
        assert pending.last_event_type == "moved"

    def test_a_move_forgets_the_old_path(self, ingest):
        watcher = _watcher(ingest)
        old = _write(ingest / "a.mkv")
        watcher.on_file_created(old)
        new = str(ingest / "b.mkv")
        os.rename(old, new)
        watcher.on_file_moved(old, new)
        assert list(watcher.pending_files) == [os.path.abspath(new)]

    def test_a_move_out_of_the_watched_folder_is_dropped(self, ingest, tmp_path):
        watcher = _watcher(ingest)
        old = _write(ingest / "a.mkv")
        watcher.on_file_created(old)
        assert watcher.on_file_moved(old, str(tmp_path / "elsewhere" / "a.mkv")) is False
        assert watcher.pending_files == {}


# ---------------------------------------------------------------------------
# start / stop
# ---------------------------------------------------------------------------

class TestStartStop:
    def test_no_paths_is_an_error(self):
        with pytest.raises(ScanOperationError):
            FileWatcherService(file_manager=MagicMock()).start_watching([])

    def test_a_file_as_a_watch_path_is_an_error(self, tmp_path):
        not_a_folder = _write(tmp_path / "a.mkv")
        with pytest.raises(ScanOperationError):
            FileWatcherService(file_manager=MagicMock()).start_watching([not_a_folder])

    def test_network_paths_are_recognised(self):
        assert FileWatcherService._is_network_path("//nas/share")
        assert FileWatcherService._is_network_path("\\\\nas\\share")
        assert not FileWatcherService._is_network_path("/srv/ingest")

    def test_polling_watcher_picks_up_a_new_file(self, tmp_path, monkeypatch):
        """The real PollingObserver and worker thread, with short timings."""
        monkeypatch.setattr(settings, "ingress_polling_observer_timeout_seconds", 1)
        ingest = tmp_path / "new-ingest"  # missing: start_watching creates it
        queued = []
        manager = MagicMock()
        manager.is_file_locked.return_value = False
        watcher = FileWatcherService(file_manager=manager, queue_callback=queued.append)
        watcher.file_stability_wait_seconds = 0
        watcher.event_debounce_seconds = 0
        watcher.stability_poll_interval_seconds = 0.1
        try:
            status = watcher.start_watching([str(ingest), str(ingest)], use_polling=True, recursive=True)
            assert status["is_running"] is True
            assert status["watched_paths"] == [os.path.abspath(str(ingest))]
            assert watcher.start_watching([str(ingest)])["is_running"] is True  # idempotent
            _write(ingest / "Show" / "S01E01.mkv")
            _write(ingest / "Show" / "S01E01.nfo")
            deadline = time.time() + 15
            while not queued and time.time() < deadline:
                time.sleep(0.1)
        finally:
            stopped = watcher.stop_watching()
        assert [item.file_name for item in queued] == ["S01E01.mkv"]
        assert stopped["is_running"] is False
        assert stopped["watched_paths"] == []

    def test_stop_without_start_is_harmless(self):
        assert FileWatcherService(file_manager=MagicMock()).stop_watching()["is_running"] is False

    def test_initial_scan_status(self):
        watcher = FileWatcherService(file_manager=MagicMock())
        watcher.begin_initial_queue_scan()
        watcher.update_initial_queue_scan(scanned_increment=3, queued_increment=2, last_file="a.mkv")
        watcher.update_initial_queue_scan(scanned_increment=-5)  # never goes down
        watcher.finish_initial_queue_scan(error="share gone")
        status = watcher.get_status()["initial_queue"]
        assert (status["scanned_files"], status["queued_files"]) == (3, 2)
        assert status["in_progress"] is False
        assert status["last_error"] == "share gone"
        assert status["last_file"] == "a.mkv"
