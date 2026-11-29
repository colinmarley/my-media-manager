'use client';

import React from 'react';

import DiskReassignDialog from '@/app/titles/_components/DiskReassignDialog';
import RemoveRecordDialog from '@/app/titles/_components/detail/RemoveRecordDialog';
import RenameCanonicalDialog from '@/app/titles/_components/detail/RenameCanonicalDialog';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import { useNotify } from '@/context/NotificationContext';
import DismissNoteDialog from './DismissNoteDialog';
import FindingFixDialog from './FindingFixDialog';
import LinkDiscLauncher from './LinkDiscLauncher';
import QueueAssignLauncher from './QueueAssignLauncher';
import type { TodoActions } from './useTodoActions';

interface Props {
  actions: TodoActions;
  refetch: () => Promise<unknown>;
}

/** The one dialog a To-Do row has open, reusing the title page's and the ingest queue's dialogs. */
const TodoDialogs = ({ actions, refetch }: Props) => {
  const notify = useNotify();
  const { dialog, closeDialog } = actions;

  return (
    <>
      <RenameCanonicalDialog
        open={dialog?.type === 'rename'}
        files={dialog?.type === 'rename' ? dialog.files : []}
        onClose={closeDialog}
        onApplied={refetch}
        onUnavailable={() => {}}
      />

      {dialog?.type === 'reassign' && (
        <DiskReassignDialog
          open
          mode="file"
          sourcePath={dialog.filePath}
          sourceLabel={dialog.fileName}
          onClose={closeDialog}
          onReassigned={(newPath) => {
            closeDialog();
            notify(`File moved to: ${newPath}`, 'success');
            void refetch();
          }}
        />
      )}

      {dialog?.type === 'assign-queue' && (
        <QueueAssignLauncher
          queueItemId={dialog.queueItemId}
          queueStatus={dialog.queueStatus}
          onClose={closeDialog}
          onAssigned={refetch}
        />
      )}

      {dialog?.type === 'link-disc' && (
        <LinkDiscLauncher
          mediaType={dialog.mediaType}
          mediaId={dialog.mediaId}
          discId={dialog.discId}
          discTitle={dialog.discTitle}
          onClose={closeDialog}
          onLinked={refetch}
        />
      )}

      <RemoveRecordDialog
        file={dialog?.type === 'remove-record' ? dialog.file : null}
        onClose={closeDialog}
        onConfirm={actions.removeRecord}
      />

      <FindingFixDialog
        findingId={dialog?.type === 'fix-finding' ? dialog.findingId : null}
        title={dialog?.type === 'fix-finding' ? dialog.title : ''}
        onClose={closeDialog}
        onApplied={actions.findingApplied}
      />

      {dialog?.type === 'fix-many' && (
        <ConfirmDialog
          open
          title={`Fix ${dialog.findingIds.length} item${dialog.findingIds.length === 1 ? '' : 's'}?`}
          description="Each file or folder is renamed or moved inside the library, as its row shows. A change is skipped when something with the new name is already there. You can undo the changes on the Activity page."
          confirmLabel={`Fix ${dialog.findingIds.length}`}
          busy={actions.busy}
          onClose={closeDialog}
          onConfirm={() => void actions.confirmFixMany(dialog.findingIds)}
        />
      )}

      <DismissNoteDialog
        item={dialog?.type === 'dismiss-note' ? dialog.item : null}
        onClose={closeDialog}
        onDismiss={(item, days, note) => {
          closeDialog();
          void actions.dismiss(item, days, note);
        }}
      />
    </>
  );
};

export default TodoDialogs;
