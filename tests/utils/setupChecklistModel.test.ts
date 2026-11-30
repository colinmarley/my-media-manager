import { describe, expect, it } from 'vitest';
import { buildSetupChecklist, type SetupInputs } from '@/service/home/setupChecklistModel';

const ready: SetupInputs = {
  setup: { ingestFolder: true, libraryFolder: true, metadataKey: true, ripperConfigured: true, checklistDismissed: false },
  watcherRunning: true,
  discCount: 3,
  ripper: { checked: true, reachable: true },
};

const states = (inputs: SetupInputs) =>
  Object.fromEntries(buildSetupChecklist(inputs)!.steps.map((step) => [step.id, step.state]));

describe('buildSetupChecklist', () => {
  it('returns nothing until the server has answered, so the card never flashes "nothing done"', () => {
    expect(buildSetupChecklist({ ...ready, setup: null })).toBeNull();
  });

  it('lists the steps in order, all done on a working install', () => {
    const checklist = buildSetupChecklist(ready)!;
    expect(checklist.steps.map((step) => step.id)).toEqual(['ingest', 'library', 'metadata', 'watcher', 'disc', 'ripper']);
    expect(checklist.complete).toBe(true);
    expect(checklist).toMatchObject({ done: 6, total: 6 });
  });

  it('marks each missing piece as not done, with a link to where it is done', () => {
    const checklist = buildSetupChecklist({
      setup: { ingestFolder: false, libraryFolder: true, metadataKey: false, ripperConfigured: true, checklistDismissed: false },
      watcherRunning: false,
      discCount: 0,
      ripper: { checked: true, reachable: false },
    })!;
    expect(Object.fromEntries(checklist.steps.map((s) => [s.id, s.state]))).toEqual({
      ingest: 'todo', library: 'done', metadata: 'todo', watcher: 'todo', disc: 'todo', ripper: 'todo',
    });
    expect(checklist.complete).toBe(false);
    expect(checklist.done).toBe(1);
    const hrefs = Object.fromEntries(checklist.steps.map((s) => [s.id, s.href]));
    expect(hrefs).toEqual({
      ingest: '/settings?tab=ingest',
      library: '/settings?tab=ingest',
      metadata: '/settings?tab=status',
      watcher: '/settings?tab=ingest',
      disc: '/discs',
      ripper: '/settings?tab=status',
    });
  });

  it('leaves the ripper step out when no ripper is set up', () => {
    const checklist = buildSetupChecklist({ ...ready, setup: { ...ready.setup!, ripperConfigured: false } })!;
    expect(checklist.steps.map((s) => s.id)).not.toContain('ripper');
    expect(checklist.complete).toBe(true);
    expect(checklist.total).toBe(5);
  });

  it('shows steps it could not check yet as checking, never as not done', () => {
    expect(states({ ...ready, watcherRunning: null, discCount: null, ripper: { checked: false, reachable: false } })).toMatchObject({
      watcher: 'unknown', disc: 'unknown', ripper: 'unknown',
    });
    expect(buildSetupChecklist({ ...ready, ripper: { checked: false, reachable: false } })!.complete).toBe(false);
  });

  it('uses plain words, without internal names', () => {
    for (const step of buildSetupChecklist(ready)!.steps) {
      expect(`${step.label} ${step.hint} ${step.action}`).not.toMatch(/[A-Z_]{4,}_|https?:|localhost|\bAPI\b|service\b/);
    }
  });
});
