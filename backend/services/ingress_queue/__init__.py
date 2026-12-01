"""The ingress queue: files found in the ingest folders, from detection until they are filed.

``IngressQueueService`` (``service.py``) holds the queue state; its methods are grouped in
mixins, one module per part of the queue:

- ``models.py``          statuses, the queue item dataclass, row conversion, QueueItemBusy
- ``base.py``            per-row claims, processing history, shared path helpers
- ``intake.py``          adding files (watcher, manual add, rips, files held for review)
- ``matching.py``        processing pending items: parse, match, disc track sets, auto-retry picks
- ``classification.py``  AI classification and content verification (advisory)
- ``manual_actions.py``  accept, manual assign, ignore, dismiss, fail, retry, put back, overrides
- ``proposals.py``       stored proposals, their refresh, resolving a destination before organizing
- ``proposal_paths.py``  building the proposed library paths for a group of items
- ``restore.py``         rebuilding the queue from Postgres, repairing rows of filed files
- ``cleanup.py``         rows whose file is gone, source folders after organizing
- ``persistence.py``     writing queue rows, with retries

``services.ingress_queue_service`` re-exports the public names, so existing imports keep
working. Patch ``services.ingress_queue.models._get_file_duration`` to stub MediaInfo: every
part looks it up there.
"""
