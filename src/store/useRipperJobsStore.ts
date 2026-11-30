import { create } from 'zustand';
import type { RipJob } from '@/types/disc-ripper/DiscRipper.type';

/**
 * The disc ripper's job list as last polled by the sidebar's status dot (useRipperStatus in the
 * app shell). Other shell-wide readers (the browser notifications, the Home checklist) use this
 * instead of polling the ripper again.
 */
interface RipperJobsState {
  /** null when the ripper did not answer. */
  jobs: RipJob[] | null;
  /** False until the first answer (or failure). */
  checked: boolean;
  /** When the list was last read (ms since epoch). */
  updatedAt: number | null;
}

const useRipperJobsStore = create<RipperJobsState>(() => ({ jobs: null, checked: false, updatedAt: null }));

export function publishRipperJobs(jobs: RipJob[] | null): void {
  useRipperJobsStore.setState({ jobs, checked: true, updatedAt: Date.now() });
}

/** Test helper. */
export function resetRipperJobsStore(): void {
  useRipperJobsStore.setState({ jobs: null, checked: false, updatedAt: null });
}

export default useRipperJobsStore;
