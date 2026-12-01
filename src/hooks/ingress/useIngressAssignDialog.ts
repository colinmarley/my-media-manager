'use client';

import React, { useMemo, useState } from 'react';
import IngressAutomationService from '@/service/ingress/IngressAutomationService';
import type { IngressQueueItem } from '@/service/ingress/IngressAutomationService';
import type { SearchResult } from '@/service/library/MediaAssignmentSearchService';
import {
  EpisodeAssignmentMapping,
  buildDefaultEpisodeAssignments,
  buildManualAssignPayload,
  filterSelectableQueueItemIds,
  isEpisodeMappingValid,
  isQueueItemAssignable,
} from '@/service/ingress/ingressQueueModel';

type Params = {
  queueItems: IngressQueueItem[];
  refreshAll: () => Promise<void>;
  setError: (message: string | null) => void;
  setSelectedQueueItemIds: React.Dispatch<React.SetStateAction<string[]>>;
};

/**
 * Manual assignment dialog: the picked title (the dialog's TitleSearch finds it) plus per-item episode mapping.
 */
export default function useIngressAssignDialog({
  queueItems,
  refreshAll,
  setError,
  setSelectedQueueItemIds,
}: Params) {
  const [assignDialogOpen, setAssignDialogOpen] = useState(false);
  const [assigning, setAssigning] = useState(false);
  const [assignTargetItemIds, setAssignTargetItemIds] = useState<string[]>([]);
  const [assignMediaType, setAssignMediaType] = useState<'movie' | 'episode'>('movie');
  const [selectedAssignResult, setSelectedAssignResultState] = useState<SearchResult | null>(null);
  const [organizeAfterAssign, setOrganizeAfterAssign] = useState(false);
  const [episodeMapByItemId, setEpisodeMapByItemId] = useState<Record<string, EpisodeAssignmentMapping>>({});

  const assignTargets = useMemo(
    () => queueItems.filter((item) => assignTargetItemIds.includes(item.id)),
    [queueItems, assignTargetItemIds]
  );

  const openAssignDialog = (itemIds: string[]) => {
    const assignableItemIds = itemIds.filter((id) =>
      queueItems.some((item) => item.id === id && isQueueItemAssignable(item))
    );
    const targets = queueItems.filter((item) => assignableItemIds.includes(item.id));
    if (targets.length === 0) {
      setError('Select one or more files to assign.');
      return;
    }

    setSelectedQueueItemIds(filterSelectableQueueItemIds(assignableItemIds, queueItems));

    const { shouldUseEpisode, episodeMap: defaultEpisodeMap } = buildDefaultEpisodeAssignments(targets);

    setAssignTargetItemIds(assignableItemIds);
    setAssignMediaType(shouldUseEpisode ? 'episode' : 'movie');
    setEpisodeMapByItemId(defaultEpisodeMap);
    setSelectedAssignResultState(null);
    setOrganizeAfterAssign(false);
    setAssignDialogOpen(true);
  };

  const closeAssignDialog = () => {
    if (assigning) {
      return;
    }

    setAssignDialogOpen(false);
  };

  /** A pick; an IMDb id that names an episode also fills in its season and episode for every file. */
  const setSelectedAssignResult = (result: SearchResult | null) => {
    setSelectedAssignResultState(result);
    const omdbData = result?.source === 'omdb' ? (result.data as Record<string, unknown>) : null;
    if (omdbData?.Type !== 'episode') return;

    const season = omdbData.Season ? parseInt(String(omdbData.Season), 10) : undefined;
    const episode = omdbData.Episode ? parseInt(String(omdbData.Episode), 10) : undefined;
    const validSeason = Number.isFinite(season) ? season : undefined;
    const validEpisode = Number.isFinite(episode) ? episode : undefined;
    setAssignMediaType('episode');
    setEpisodeMapByItemId((prev) => {
      const next = { ...prev };
      for (const itemId of assignTargetItemIds) {
        next[itemId] = {
          season: validSeason,
          episode: validEpisode,
          unknown: validSeason === undefined || validEpisode === undefined,
        };
      }
      return next;
    });
  };

  const updateEpisodeMapping = (itemId: string, mapping: EpisodeAssignmentMapping) => {
    setEpisodeMapByItemId((prev) => ({ ...prev, [itemId]: mapping }));
  };

  const handleManualAssign = async () => {
    if (!selectedAssignResult) {
      setError('Select a title to assign.');
      return;
    }

    if (assignTargetItemIds.length === 0) {
      setError('No files are selected.');
      return;
    }

    if (assignMediaType === 'episode') {
      const missingMapping = assignTargetItemIds.find((itemId) => {
        const mapping = episodeMapByItemId[itemId];
        return !isEpisodeMappingValid(mapping);
      });
      if (missingMapping) {
        setError('Each selected file needs season/episode values (and a Through episode, if set, at or after the episode) or must be marked as Unknown.');
        return;
      }
    }

    setAssigning(true);
    setError(null);
    try {
      for (const itemId of assignTargetItemIds) {
        const payload = buildManualAssignPayload({
          itemId,
          mediaType: assignMediaType,
          result: selectedAssignResult,
          mapping: episodeMapByItemId[itemId],
          organizeAfterAssign,
        });
        await IngressAutomationService.manualAssign(payload);
      }

      setAssignDialogOpen(false);
      setSelectedQueueItemIds((prev) => prev.filter((id) => !assignTargetItemIds.includes(id)));
      await refreshAll();
    } catch (assignError) {
      setError(assignError instanceof Error ? assignError.message : 'Manual assignment failed');
    } finally {
      setAssigning(false);
    }
  };

  return {
    assignDialogOpen,
    assigning,
    assignTargetItemIds,
    assignMediaType,
    setAssignMediaType,
    selectedAssignResult,
    setSelectedAssignResult,
    organizeAfterAssign,
    setOrganizeAfterAssign,
    episodeMapByItemId,
    setEpisodeMapByItemId,
    assignTargets,
    openAssignDialog,
    closeAssignDialog,
    updateEpisodeMapping,
    handleManualAssign,
  };
}
