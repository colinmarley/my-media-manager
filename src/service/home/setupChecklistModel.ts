/**
 * The first-run checklist on Home: the steps to a working install, each worked out from real
 * state. Pure, so every rule is unit-tested (tests/utils/setupChecklistModel.test.ts).
 *
 * Sources:
 *   GET /api/system/setup            -> folders, metadata key, ripper set up, dismissed
 *   GET /api/ingress/watcher/status  -> the watcher is running
 *   GET /api/catalog/stats           -> at least one disc in the catalog
 *   the ripper's job list (polled by the sidebar's status dot) -> the ripper answers
 */
import type { SetupState } from '@/service/system/SystemStatusService';

export type SetupStepId = 'ingest' | 'library' | 'metadata' | 'watcher' | 'disc' | 'ripper';

/** `unknown`: still checking, or the check itself failed. Never shown as "not done". */
export type SetupStepState = 'done' | 'todo' | 'unknown';

export interface SetupStep {
  id: SetupStepId;
  label: string;
  hint: string;
  href: string;
  /** Words for the link that goes where the step is done. */
  action: string;
  state: SetupStepState;
}

export interface SetupInputs {
  /** null while loading. */
  setup: SetupState | null;
  /** null while loading or when the watcher status could not be read. */
  watcherRunning: boolean | null;
  /** null while loading or when the totals could not be read. */
  discCount: number | null;
  /** The ripper's job list: not checked yet, or whether it answered. */
  ripper: { checked: boolean; reachable: boolean };
}

export interface SetupChecklist {
  steps: SetupStep[];
  done: number;
  total: number;
  /** Every step is done (none still being checked). */
  complete: boolean;
}

function state(value: boolean | null | undefined): SetupStepState {
  if (value === null || value === undefined) return 'unknown';
  return value ? 'done' : 'todo';
}

/**
 * The steps, in the order they are best done. Returns null until the server's part is known,
 * so the card never shows a moment of "nothing done" while it loads. The ripper step is
 * listed only when a ripper is set up on the server.
 */
export function buildSetupChecklist(inputs: SetupInputs): SetupChecklist | null {
  const { setup } = inputs;
  if (!setup) return null;

  const steps: SetupStep[] = [
    {
      id: 'ingest',
      label: 'Set the ingest folder',
      hint: 'The folder where new files arrive. The app looks there and lists what it finds in the Inbox.',
      href: '/settings?tab=ingest',
      action: 'Open Ingest settings',
      state: state(setup.ingestFolder),
    },
    {
      id: 'library',
      label: 'Set the library folder',
      hint: 'Where finished movies and shows are filed, each under its standard name.',
      href: '/settings?tab=ingest',
      action: 'Open Ingest settings',
      state: state(setup.libraryFolder),
    },
    {
      id: 'metadata',
      label: 'Add a metadata key',
      hint: 'An OMDb or TMDB key on the server lets the app look up titles, posters and episodes.',
      href: '/settings?tab=status',
      action: 'Check in Settings > Status',
      state: state(setup.metadataKey),
    },
    {
      id: 'watcher',
      label: 'Start the watcher',
      hint: 'The watcher notices new files in the ingest folder and adds them to the Inbox.',
      href: '/settings?tab=ingest',
      action: 'Start it in Ingest settings',
      state: state(inputs.watcherRunning),
    },
    {
      id: 'disc',
      label: 'Add your first disc',
      hint: 'Record a DVD or Blu-ray you own so the app knows what you have and where it is.',
      href: '/discs',
      action: 'Open Discs & Tapes',
      state: inputs.discCount === null ? 'unknown' : inputs.discCount > 0 ? 'done' : 'todo',
    },
  ];

  if (setup.ripperConfigured) {
    steps.push({
      id: 'ripper',
      label: 'Reach the disc ripper',
      hint: 'The ripper copies discs into the library. It has to be switched on and answering.',
      href: '/settings?tab=status',
      action: 'Check in Settings > Status',
      state: inputs.ripper.checked ? (inputs.ripper.reachable ? 'done' : 'todo') : 'unknown',
    });
  }

  const done = steps.filter((step) => step.state === 'done').length;
  return { steps, done, total: steps.length, complete: done === steps.length };
}
