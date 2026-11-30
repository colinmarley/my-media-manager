'use client';

import React, { useEffect, useMemo, useRef, useState } from 'react';
import IngressAutomationService, {
  IngressConfig,
  IngressQueueItem,
  IngressQueueStatus,
  IngressWatcherStatus,
} from '@/service/ingress/IngressAutomationService';
import {
  appendIngressPath,
  filterSelectableQueueItemIds,
  isQueueItemSelectable,
  resolveIngressPaths,
  sortActiveQueueItems,
} from '@/service/ingress/ingressQueueModel';

/** Watcher and queue counts: small answers, checked often. */
export const FAST_REFRESH_MS = 5000;
/** The file list, history and health: reloaded when the counts change, else this often. */
export const LIST_REFRESH_MS = 60000;

/**
 * What changes in GET /queue/status when the list does: the total, the count per status and
 * the newest processing entry. The status endpoint has no last-changed time of its own.
 */
export function queueChangeSignature(status: IngressQueueStatus | null | undefined): string {
  if (!status) return '';
  const recent = Array.isArray(status.recent) ? status.recent : [];
  return JSON.stringify([status.total, status.counts, recent.length, recent[recent.length - 1] ?? null]);
}

const isHidden = () => typeof document !== 'undefined' && document.visibilityState === 'hidden';

export type IngressConfigFieldSetters = {
  setEditThreshold: React.Dispatch<React.SetStateAction<number>>;
  setEditAutoOrganize: React.Dispatch<React.SetStateAction<boolean>>;
  setEditAutoProcess: React.Dispatch<React.SetStateAction<boolean>>;
};

/**
 * Loads the ingress automation state (config, watcher, queue, history, health) and keeps it
 * fresh without downloading the whole list every few seconds:
 *
 * - every 5 s: the watcher status and the queue counts;
 * - the file list, history and health: when the counts change, else once a minute;
 * - the config: on load and on an explicit `refreshAll` (it only changes when saved);
 * - nothing while the tab is hidden, and a full refresh when it is shown again;
 * - a tick is skipped while the previous one is still in flight, and `refreshAll` waits for it.
 *
 * The editable config copy is filled from the first load only.
 */
export default function useIngressStatus() {
  const [config, setConfig] = useState<IngressConfig | null>(null);
  const [watcher, setWatcher] = useState<IngressWatcherStatus | null>(null);
  const [queueStatus, setQueueStatus] = useState<IngressQueueStatus | null>(null);
  const [queueItems, setQueueItems] = useState<IngressQueueItem[]>([]);
  const [history, setHistory] = useState<Array<Record<string, any>>>([]);
  const [health, setHealth] = useState<Record<string, any> | null>(null);
  const [pathsInput, setPathsInput] = useState('');
  const [loading, setLoading] = useState(true);
  const [working, setWorking] = useState(false);
  const [savingConfig, setSavingConfig] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const inFlightRef = useRef<Promise<void> | null>(null);
  // The queue counts the list was last loaded for, and when.
  const listSignatureRef = useRef<string | null>(null);
  const listLoadedAtRef = useRef(0);
  const firstLoadRef = useRef(true);
  // Editable config state
  const [editThreshold, setEditThreshold] = useState<number>(80);
  const [editAutoOrganize, setEditAutoOrganize] = useState<boolean>(true);
  const [editAutoProcess, setEditAutoProcess] = useState<boolean>(true);
  const [selectedQueueItemIds, setSelectedQueueItemIds] = useState<string[]>([]);
  const [lastSelectedQueueItemId, setLastSelectedQueueItemId] = useState<string | null>(null);

  const defaultPaths = useMemo(() => config?.defaultIngressPaths || [], [config]);
  const filteredQueueItems = useMemo(() => sortActiveQueueItems(queueItems), [queueItems]);

  const parsePathsInput = () => resolveIngressPaths(pathsInput, defaultPaths);

  const applyWatcher = (watcherStatus: IngressWatcherStatus) => {
    setWatcher(watcherStatus);
    if (watcherStatus?.initial_queue?.in_progress) {
      setStatusMessage(
        `Queueing existing files: scanned ${watcherStatus.initial_queue.scanned_files}, queued ${watcherStatus.initial_queue.queued_files}.`
      );
    } else if (watcherStatus?.initial_queue?.completed_at) {
      if (watcherStatus.initial_queue.last_error) {
        setStatusMessage(`Existing file queueing completed with issues: ${watcherStatus.initial_queue.last_error}`);
      } else if (watcherStatus.initial_queue.queued_files > 0) {
        setStatusMessage(`Existing file queueing completed. ${watcherStatus.initial_queue.queued_files} files were queued.`);
      }
    }
  };

  const applyList = (
    items: IngressQueueItem[],
    historyItems: Array<Record<string, any>>,
    healthData: Record<string, any> | null,
  ) => {
    setQueueItems(items);
    setSelectedQueueItemIds((prev) => filterSelectableQueueItemIds(prev, items));
    setLastSelectedQueueItemId((prev) => {
      if (!prev) {
        return null;
      }
      return items.some((item) => item.id === prev && isQueueItemSelectable(item)) ? prev : null;
    });
    setHistory(historyItems);
    if (healthData) setHealth(healthData);
    listLoadedAtRef.current = Date.now();
  };

  const applyConfig = (configData: IngressConfig) => {
    setConfig(configData);
    setPathsInput((prev) => {
      const hasUserInput = prev.trim().length > 0;
      if (hasUserInput || configData.defaultIngressPaths.length === 0) {
        return prev;
      }
      return configData.defaultIngressPaths.join('\n');
    });
    // Sync editable config fields only on first load
    if (firstLoadRef.current) {
      firstLoadRef.current = false;
      setEditThreshold(configData.autoAssignThreshold);
      setEditAutoOrganize(configData.autoOrganizeEnabled);
      setEditAutoProcess(configData.autoProcessEnabled);
    }
  };

  const loadList = () => Promise.all([
    IngressAutomationService.getQueueItems(),
    IngressAutomationService.getHistory(25),
    IngressAutomationService.getHealth().catch(() => null),
  ]);

  /** Runs one load as "the" request in flight; failures land in `error`. */
  const run = (task: () => Promise<void>): Promise<void> => {
    const promise = (async () => {
      try {
        await task();
      } catch (err: any) {
        setError(err?.message || 'Could not load the Inbox status');
      } finally {
        setLoading(false);
      }
    })();
    inFlightRef.current = promise;
    void promise.finally(() => {
      if (inFlightRef.current === promise) inFlightRef.current = null;
    });
    return promise;
  };

  /** Everything, now: on load, after an action, and when the tab is shown again. */
  const refreshAll = async () => {
    while (inFlightRef.current) {
      await inFlightRef.current;
    }
    await run(async () => {
      const [configData, watcherStatus, queueStatusData, [items, historyItems, healthData]] = await Promise.all([
        IngressAutomationService.getConfig(),
        IngressAutomationService.getWatcherStatus(),
        IngressAutomationService.getQueueStatus(),
        loadList(),
      ]);
      applyConfig(configData);
      applyWatcher(watcherStatus);
      setQueueStatus(queueStatusData);
      applyList(items, historyItems, healthData);
      listSignatureRef.current = queueChangeSignature(queueStatusData);
    });
  };

  /** The 5 s tick: counts always, the list only when they changed or it is a minute old. */
  const tick = () => {
    if (inFlightRef.current || isHidden()) return;
    void run(async () => {
      const [watcherStatus, queueStatusData] = await Promise.all([
        IngressAutomationService.getWatcherStatus(),
        IngressAutomationService.getQueueStatus(),
      ]);
      applyWatcher(watcherStatus);
      setQueueStatus(queueStatusData);
      const signature = queueChangeSignature(queueStatusData);
      if (signature !== listSignatureRef.current || Date.now() - listLoadedAtRef.current >= LIST_REFRESH_MS) {
        const [items, historyItems, healthData] = await loadList();
        applyList(items, historyItems, healthData);
        listSignatureRef.current = signature;
      }
    });
  };

  useEffect(() => {
    void refreshAll();
    const interval = window.setInterval(tick, FAST_REFRESH_MS);
    const onVisibilityChange = () => {
      if (!isHidden()) void refreshAll();
    };
    document.addEventListener('visibilitychange', onVisibilityChange);
    return () => {
      window.clearInterval(interval);
      document.removeEventListener('visibilitychange', onVisibilityChange);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleAddIngressPath = (path: string) => {
    setPathsInput((prev) => appendIngressPath(prev, path));
  };

  const handleSaveConfig = async () => {
    setSavingConfig(true);
    setError(null);
    try {
      const updated = await IngressAutomationService.updateConfig({
        autoAssignThreshold: editThreshold,
        autoOrganizeEnabled: editAutoOrganize,
        autoProcessEnabled: editAutoProcess,
        defaultIngressPaths: parsePathsInput(),
      });
      setConfig(updated);
    } catch (err: any) {
      setError(err?.message || 'Failed to save config');
    } finally {
      setSavingConfig(false);
    }
  };

  return {
    config,
    watcher,
    queueStatus,
    queueItems,
    filteredQueueItems,
    history,
    health,
    pathsInput,
    setPathsInput,
    defaultPaths,
    parsePathsInput,
    handleAddIngressPath,
    loading,
    working,
    setWorking,
    savingConfig,
    error,
    setError,
    statusMessage,
    setStatusMessage,
    editThreshold,
    setEditThreshold,
    editAutoOrganize,
    setEditAutoOrganize,
    editAutoProcess,
    setEditAutoProcess,
    handleSaveConfig,
    refreshAll,
    selectedQueueItemIds,
    setSelectedQueueItemIds,
    lastSelectedQueueItemId,
    setLastSelectedQueueItemId,
  };
}
