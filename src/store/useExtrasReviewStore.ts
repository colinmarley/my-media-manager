import { create } from 'zustand';

import { apiErrorStatus } from '@/service/api/apiClient';
import ExtrasReviewService from '@/service/library/ExtrasReviewService';
import { fileActionErrorMessage } from '@/service/library/MediaFilesService';
import { isHeldRip, LOCAL_CATEGORY_INFO } from '@/service/library/heldRipModel';
import { ExtraCategoryInfo, HeldItemUpdate, PendingExtra } from '@/types/library/ExtrasReview.type';

/** What a "Confirm all" of one group came to, shown in the group's header. */
export interface GroupNotice {
  severity: 'success' | 'warning' | 'error';
  text: string;
}

interface ExtrasReviewState {
  items: PendingExtra[];
  /** Each type of extra with its label and Jellyfin folder, in display order. */
  categoryInfo: ExtraCategoryInfo[];
  loading: boolean;
  error: string | null;
  /** Rows with a save or a confirm on the way. */
  savingIds: Set<string>;
  /** A row's last failure, in a sentence; cleared by its next save. */
  rowErrors: Record<string, string>;
  /** Groups with a "Confirm all" on the way. */
  confirmingGroups: Set<string>;
  groupNotices: Record<string, GroupNotice>;
  load: () => Promise<void>;
  /** Saves a change to a held rip title at once and shows the server's answer. */
  update: (id: string, changes: HeldItemUpdate) => Promise<void>;
  /** An older-style row: the type shows at once and is saved on Confirm. */
  setCategory: (id: string, category: string) => void;
  confirm: (id: string) => Promise<void>;
  confirmGroup: (groupKey: string, ids: string[]) => Promise<void>;
  dismissNotice: (groupKey: string) => void;
}

const without = (ids: Set<string>, id: string) => new Set([...ids].filter((x) => x !== id));
const withoutKey = <T,>(record: Record<string, T>, key: string): Record<string, T> => {
  if (!(key in record)) return record;
  const next = { ...record };
  delete next[key];
  return next;
};
/** Bulk confirm's error for an id that is no longer held (filed or dropped elsewhere). */
const NOT_WAITING = 'Not waiting in review';
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

/** The latest save of each row: an older answer arriving late must not undo a newer pick. */
const latestSave = new Map<string, number>();
let saveSeq = 0;

const useExtrasReviewStore = create<ExtrasReviewState>((set, get) => {
  /** The row was filed or dropped elsewhere meanwhile: take it off and read the list again. */
  const goneElsewhere = (id: string) => {
    set((state) => ({
      items: state.items.filter((i) => i.id !== id),
      savingIds: without(state.savingIds, id),
      rowErrors: withoutKey(state.rowErrors, id),
    }));
    void get().load();
  };

  return {
    items: [],
    categoryInfo: LOCAL_CATEGORY_INFO,
    loading: false,
    error: null,
    savingIds: new Set(),
    rowErrors: {},
    confirmingGroups: new Set(),
    groupNotices: {},

    load: async () => {
      set({ loading: true, error: null });
      const categories = ExtrasReviewService.listCategoryInfo()
        .then((info) => (Array.isArray(info) && info.length ? info : LOCAL_CATEGORY_INFO))
        .catch(() => LOCAL_CATEGORY_INFO);
      try {
        const [items, categoryInfo] = await Promise.all([ExtrasReviewService.listPending(), categories]);
        set({ items, categoryInfo, loading: false });
      } catch (err: unknown) {
        set({ error: fileActionErrorMessage(err) || 'Could not load the titles to confirm.', loading: false });
      }
    },

    update: async (id, changes) => {
      const before = get().items.find((i) => i.id === id);
      if (!before) return;
      const seq = ++saveSeq;
      latestSave.set(id, seq);
      // The pick shows at once; the server's answer replaces it.
      set((state) => ({
        items: state.items.map((i) => (i.id === id ? { ...i, ...changes } : i)),
        savingIds: new Set(state.savingIds).add(id),
        rowErrors: withoutKey(state.rowErrors, id),
      }));
      try {
        const saved = await ExtrasReviewService.update(id, changes);
        if (latestSave.get(id) !== seq) return;
        set((state) => ({
          items: state.items.map((i) => (i.id === id ? { ...i, ...saved } : i)),
          savingIds: without(state.savingIds, id),
        }));
      } catch (err: unknown) {
        if (latestSave.get(id) !== seq) return;
        if (apiErrorStatus(err) === 404) {
          goneElsewhere(id);
          return;
        }
        set((state) => ({
          items: state.items.map((i) => (i.id === id ? before : i)),
          savingIds: without(state.savingIds, id),
          rowErrors: { ...state.rowErrors, [id]: `Not saved: ${fileActionErrorMessage(err)}` },
        }));
      }
    },

    setCategory: (id, category) => {
      set((state) => ({
        items: state.items.map((i) => (i.id === id ? { ...i, category } : i)),
      }));
    },

    confirm: async (id) => {
      const item = get().items.find((i) => i.id === id);
      if (!item) return;
      if (!isHeldRip(item) && !item.category) return;

      const seq = ++saveSeq;
      latestSave.set(id, seq);
      set((state) => ({
        savingIds: new Set(state.savingIds).add(id),
        rowErrors: withoutKey(state.rowErrors, id),
      }));
      try {
        // A held title's choices are already saved; an older row sends its type with the confirm.
        const body: HeldItemUpdate = isHeldRip(item)
          ? { confirmed: true }
          : { category: item.category!, confirmed: true };
        const saved = await ExtrasReviewService.update(id, body);
        if (saved.queueStatus === 'failed') {
          set((state) => ({
            items: state.items.map((i) => (i.id === id ? { ...i, ...saved } : i)),
            savingIds: without(state.savingIds, id),
            rowErrors: { ...state.rowErrors, [id]: `Could not be filed: ${saved.error || 'no reason was given.'}` },
          }));
          return;
        }
        set((state) => ({
          items: state.items.filter((i) => i.id !== id),
          savingIds: without(state.savingIds, id),
        }));
      } catch (err: unknown) {
        if (apiErrorStatus(err) === 404) {
          goneElsewhere(id);
          return;
        }
        set((state) => ({
          savingIds: without(state.savingIds, id),
          rowErrors: { ...state.rowErrors, [id]: `Could not be filed: ${fileActionErrorMessage(err)}` },
        }));
      }
    },

    confirmGroup: async (groupKey, ids) => {
      if (ids.length === 0) return;
      set((state) => ({
        confirmingGroups: new Set(state.confirmingGroups).add(groupKey),
        groupNotices: withoutKey(state.groupNotices, groupKey),
        savingIds: new Set([...state.savingIds, ...ids]),
        rowErrors: Object.fromEntries(Object.entries(state.rowErrors).filter(([id]) => !ids.includes(id))),
      }));
      const done = (patch: Partial<ExtrasReviewState>) =>
        set((state) => ({
          ...patch,
          confirmingGroups: without(state.confirmingGroups, groupKey),
          savingIds: new Set([...state.savingIds].filter((id) => !ids.includes(id))),
        }));
      try {
        const { results } = await ExtrasReviewService.confirmMany(ids);
        const byId = new Map(results.map((r) => [r.id, r]));
        // Filed elsewhere meanwhile: not a failure, the row just goes (and the list is read again).
        const gone = results.filter((r) => !r.ok && r.error === NOT_WAITING).map((r) => r.id);
        const filed = results.filter((r) => r.ok).map((r) => r.id);
        const failed = results.filter((r) => !r.ok && r.error !== NOT_WAITING);
        const { items, rowErrors, groupNotices } = get();
        const nextErrors = { ...rowErrors };
        for (const r of failed) nextErrors[r.id] = `Could not be filed: ${r.error || 'no reason was given.'}`;
        let notice: GroupNotice;
        if (failed.length === 0 && filed.length === 0) notice = { severity: 'success', text: 'These were already filed.' };
        else if (failed.length === 0) notice = { severity: 'success', text: `Filed ${plural(filed.length, 'title')}.` };
        else if (filed.length === 0) notice = { severity: 'error', text: `None could be filed. The reason is on each title below.` };
        else notice = {
          severity: 'warning',
          text: `Filed ${plural(filed.length, 'title')}. ${plural(failed.length, 'title')} could not be filed; the reason is on each one below.`,
        };
        done({
          items: items
            .filter((i) => !filed.includes(i.id) && !gone.includes(i.id))
            .map((i) => {
              const r = byId.get(i.id);
              return r && !r.ok && r.proposedPath ? { ...i, proposedPath: r.proposedPath } : i;
            }),
          rowErrors: nextErrors,
          groupNotices: { ...groupNotices, [groupKey]: notice },
        });
        if (gone.length) void get().load();
      } catch (err: unknown) {
        done({
          groupNotices: {
            ...get().groupNotices,
            [groupKey]: { severity: 'error', text: `Nothing was filed: ${fileActionErrorMessage(err)}` },
          },
        });
      }
    },

    dismissNotice: (groupKey) => set((state) => ({ groupNotices: withoutKey(state.groupNotices, groupKey) })),
  };
});

export default useExtrasReviewStore;
