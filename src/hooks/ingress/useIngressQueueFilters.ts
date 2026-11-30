'use client';

import { useEffect, useMemo, useState } from 'react';
import type { IngressQueueItem } from '@/service/ingress/IngressAutomationService';
import {
  countQueueStatuses,
  filterQueueItems,
  type QueueListStatusFilter,
} from '@/service/ingress/ingressQueueModel';

const SEARCH_DEBOUNCE_MS = 200;

/**
 * The flat list's status filter and search. The list is loaded whole (GET /queue/items), so both
 * run over the loaded open files; the search waits for a pause in typing.
 */
export default function useIngressQueueFilters(openItems: IngressQueueItem[]) {
  const [statusFilter, setStatusFilter] = useState<QueueListStatusFilter>('all');
  const [searchInput, setSearchInput] = useState('');
  const [searchQuery, setSearchQuery] = useState('');

  useEffect(() => {
    const timer = window.setTimeout(() => setSearchQuery(searchInput.trim()), SEARCH_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  const listedItems = useMemo(
    () => filterQueueItems(openItems, statusFilter, searchQuery),
    [openItems, statusFilter, searchQuery],
  );
  const statusCounts = useMemo(() => countQueueStatuses(openItems), [openItems]);

  return {
    statusFilter,
    setStatusFilter,
    searchInput,
    setSearchInput,
    searchQuery,
    listedItems,
    statusCounts,
    openCount: openItems.length,
    filtersActive: statusFilter !== 'all' || Boolean(searchQuery),
  };
}

export type IngressQueueFilters = ReturnType<typeof useIngressQueueFilters>;
