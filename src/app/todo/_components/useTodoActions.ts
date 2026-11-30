'use client';

import { useCallback, useState } from 'react';

import { useNotify } from '@/context/NotificationContext';
import useInventoryScan from '@/hooks/library/useInventoryScan';
import useNameCheck from '@/hooks/library/useNameCheck';
import { apiErrorStatus } from '@/service/api/apiClient';
import AttentionService from '@/service/attention/AttentionService';
import { itemFile, type AttentionAction } from '@/service/attention/attentionModel';
import LibraryComplianceService from '@/service/library/LibraryComplianceService';
import { isEndpointUnavailable, removeMissingFileRecord } from '@/service/library/MediaFilesService';
import type { AttentionDismissal, AttentionItem } from '@/types/attention/Attention.type';
import type { MediaFile } from '@/types/library/MediaFile.type';
import type { DismissChoice } from './TodoRowActions';

export type TodoDialog =
  | { type: 'rename'; files: MediaFile[] }
  | { type: 'reassign'; filePath: string; fileName: string }
  | { type: 'assign-queue'; queueItemId: string; queueStatus: string | null }
  | { type: 'link-disc'; mediaType: string; mediaId: string; discId: string; discTitle: string }
  | { type: 'dismiss-note'; item: AttentionItem }
  | { type: 'remove-record'; file: MediaFile }
  | { type: 'fix-finding'; findingId: string; title: string }
  | { type: 'fix-many'; findingIds: string[] }
  | null;

const errorText = (error: unknown) => (error instanceof Error && error.message ? error.message : 'Request failed');

/**
 * What the To-Do rows do: open the dialog that fixes an item, clear a review flag, start a
 * library scan, dismiss / undo / restore. Every finished action calls `refetch` (the items and
 * the shared summary).
 */
export default function useTodoActions({ refetch }: { refetch: () => Promise<unknown> }) {
  const notify = useNotify();
  const [dialog, setDialog] = useState<TodoDialog>(null);
  const [busy, setBusy] = useState(false);
  const scan = useInventoryScan({ onFinished: refetch });
  const nameCheck = useNameCheck({ onFinished: refetch });
  const closeDialog = useCallback(() => setDialog(null), []);

  const clearFlag = useCallback(
    async (item: AttentionItem, fileId: string) => {
      setBusy(true);
      try {
        await AttentionService.clearReviewFlag(fileId);
        notify(`Cleared the flag on ${item.file?.fileName ?? item.title}.`, 'success');
        await refetch();
      } catch (error) {
        notify(
          isEndpointUnavailable(error) ? 'Clearing the flag is not available on this server yet.' : `Could not clear the flag: ${errorText(error)}`,
          'error',
        );
      } finally {
        setBusy(false);
      }
    },
    [notify, refetch],
  );

  const removeRecord = useCallback(
    async (file: MediaFile) => {
      setBusy(true);
      try {
        await removeMissingFileRecord(file.id);
        notify(`Removed the record of ${file.fileName}.`, 'success');
        await refetch();
      } catch (error) {
        notify(`Could not remove the record: ${errorText(error)}`, 'error');
      } finally {
        setBusy(false);
      }
    },
    [notify, refetch],
  );

  const perform = useCallback(
    (item: AttentionItem, action: AttentionAction) => {
      switch (action.type) {
        case 'rename': {
          const file = itemFile(item);
          if (file) setDialog({ type: 'rename', files: [file] });
          return;
        }
        case 'reassign-file':
          setDialog({ type: 'reassign', filePath: action.filePath, fileName: action.fileName });
          return;
        case 'assign-queue':
          setDialog({ type: 'assign-queue', queueItemId: action.queueItemId, queueStatus: action.queueStatus });
          return;
        case 'link-disc':
          setDialog({ type: 'link-disc', mediaType: action.mediaType, mediaId: action.mediaId, discId: action.discId, discTitle: action.discTitle });
          return;
        case 'clear-flag':
          void clearFlag(item, action.fileId);
          return;
        case 'rescan':
          void scan.startScan();
          return;
        case 'fix-finding':
          setDialog({ type: 'fix-finding', findingId: action.findingId, title: item.title });
          return;
        case 'remove-record': {
          const file = itemFile(item);
          if (file) setDialog({ type: 'remove-record', file });
          return;
        }
        default:
          // Links are rendered as anchors by the row.
          return;
      }
    },
    [clearFlag, scan],
  );

  const renameMany = useCallback((items: AttentionItem[]) => {
    const files = items.map(itemFile).filter((file): file is MediaFile => file !== null);
    if (files.length > 0) setDialog({ type: 'rename', files });
  }, []);

  /** Asks before fixing several name-check items at once. */
  const fixMany = useCallback((items: AttentionItem[]) => {
    const findingIds = items.filter((item) => item.subjectType === 'finding').map((item) => item.subjectId);
    if (findingIds.length > 0) setDialog({ type: 'fix-many', findingIds });
  }, []);

  const confirmFixMany = useCallback(
    async (findingIds: string[]) => {
      setBusy(true);
      try {
        const result = await LibraryComplianceService.bulkApply(findingIds);
        const done = `Fixed ${result.successful} of ${result.total}.`;
        notify(
          result.failed ? `${done} ${result.failed} could not be fixed and stay on the list.` : `${done} You can undo the changes on the Activity page.`,
          result.failed ? 'error' : 'success',
        );
        await refetch();
      } catch (error) {
        notify(`Could not fix the selected items: ${errorText(error)}`, 'error');
      } finally {
        setBusy(false);
        setDialog(null);
      }
    },
    [notify, refetch],
  );

  const findingApplied = useCallback(
    (message: string, ok: boolean) => {
      notify(message, ok ? 'success' : 'error');
      void refetch();
    },
    [notify, refetch],
  );

  const undo = useCallback(
    async (dismissal: Pick<AttentionDismissal, 'id'>): Promise<boolean> => {
      setBusy(true);
      try {
        await AttentionService.undoDismissal(dismissal.id);
        await refetch();
        return true;
      } catch (error) {
        notify(`Could not restore the item: ${errorText(error)}`, 'error');
        return false;
      } finally {
        setBusy(false);
      }
    },
    [notify, refetch],
  );

  const dismiss = useCallback(
    async (item: AttentionItem, days: number | null, note?: string, seasons?: number[]) => {
      setBusy(true);
      try {
        const dismissal = await AttentionService.dismiss({ kind: item.kind, subjectType: item.subjectType, subjectId: item.subjectId, days, note, seasons });
        const done = seasons?.length
          ? `Season ${seasons.join(', ')} no longer counts.`
          : days ? `Dismissed for ${days} days.` : 'Dismissed until it changes.';
        notify(done, 'success', {
          action: {
            label: 'Undo',
            onClick: () => {
              void undo(dismissal).then((ok) => ok && notify('Restored.', 'success'));
            },
          },
        });
        await refetch();
      } catch (error) {
        const status = apiErrorStatus(error);
        if (status === 404) {
          notify('This item is already resolved.', 'info');
          await refetch();
        } else if (status === 422) {
          notify('This item cannot be dismissed. Resolve it instead.', 'error');
        } else {
          notify(`Could not dismiss: ${errorText(error)}`, 'error');
        }
      } finally {
        setBusy(false);
      }
    },
    [notify, refetch, undo],
  );

  const onDismiss = useCallback(
    (item: AttentionItem, choice: DismissChoice) => {
      if (choice.withNote) setDialog({ type: 'dismiss-note', item });
      else void dismiss(item, choice.days, undefined, choice.seasons);
    },
    [dismiss],
  );

  const restore = useCallback(
    async (dismissal: AttentionDismissal) => {
      const ok = await undo(dismissal);
      if (ok) notify('Restored to the To-Do list.', 'success');
      return ok;
    },
    [notify, undo],
  );

  return {
    dialog, closeDialog, busy: busy || scan.scanning, scanning: scan.scanning, perform, renameMany, removeRecord, dismiss, onDismiss, restore,
    fixMany, confirmFixMany, findingApplied, nameCheck,
  };
}

export type TodoActions = ReturnType<typeof useTodoActions>;
