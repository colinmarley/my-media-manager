import { useRouter } from 'next/navigation';
import { useState } from 'react';

import { api } from '@/service/api/apiClient';

/**
 * "Remove from library" (send the organized folder to _NeedsReview) plus its confirm dialog.
 */
const useMediaRemoval = ({ mediaTypeFromRoute, mediaIdFromRoute }: { mediaTypeFromRoute?: string; mediaIdFromRoute: string }) => {
  const router = useRouter();
  const [deleteConfirmOpen, setDeleteConfirmOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  // Same guard as `closeEpisodeAssignDialog`: Escape or a backdrop click must not dismiss the
  // confirmation while the removal is in flight, which would strand `deleting` as true.
  const closeDeleteConfirm = () => {
    if (!deleting) {
      setDeleteConfirmOpen(false);
    }
  };

  const handleDelete = async () => {
    setDeleting(true);
    setDeleteError(null);
    const collection = mediaTypeFromRoute === 'series' ? 'series' : 'movies';
    try {
      await api.post(
        `/api/catalog/${collection}/${encodeURIComponent(mediaIdFromRoute)}/remove-to-review`,
        undefined,
        // No time limit, as before: the folder is moved on disk.
        { timeoutMs: 0, errorMessage: (status) => `Server error ${status}` },
      );
      router.push('/titles');
    } catch (err) {
      setDeleteError(err instanceof Error ? err.message : 'Remove failed.');
      setDeleting(false);
    }
  };

  return {
    deleteConfirmOpen,
    setDeleteConfirmOpen,
    closeDeleteConfirm,
    deleting,
    deleteError,
    handleDelete,
  };
};

export default useMediaRemoval;
