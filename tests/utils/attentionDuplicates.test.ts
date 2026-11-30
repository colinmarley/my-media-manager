import { describe, expect, it } from 'vitest';

import {
  ATTENTION_KINDS, duplicateDiscIds, isAttentionKind, itemActions, kindMeta, summarizeItems,
} from '@/service/attention/attentionModel';
import { attentionItem } from './attentionFixtures';

const discPair = attentionItem({
  id: 'possible_duplicate:disc:a+b',
  kind: 'possible_duplicate',
  subjectType: 'disc',
  subjectId: 'a+b',
  title: 'Heat is in the catalog twice',
  discId: 'b',
  discIds: ['b', 'a'],
  reasons: ['same_barcode'],
  current: null,
  expected: null,
});

describe('possible duplicates in To-Do', () => {
  it('is a To-Do kind counted in the badge, shown after "Needs a second look"', () => {
    expect(isAttentionKind('possible_duplicate')).toBe(true);
    const meta = kindMeta('possible_duplicate');
    expect(meta.label).toBe('Possible duplicates');
    expect(meta.inBadge).toBe(true);
    const order = ATTENTION_KINDS.map((k) => k.kind);
    expect(order.indexOf('possible_duplicate')).toBe(order.indexOf('needs_review') + 1);
    expect(new Set(ATTENTION_KINDS.map((k) => k.order)).size).toBe(ATTENTION_KINDS.length);
  });

  it('links a disc pair to both discs and the title', () => {
    const actions = itemActions(discPair);
    expect(actions.primary).toEqual({ type: 'link', label: 'Open disc 1', href: '/discs/discs/b' });
    expect(actions.secondary).toEqual([
      { type: 'link', label: 'Open disc 2', href: '/discs/discs/a' },
      { type: 'link', label: 'Open title', href: '/titles/movie/m1?tab=discs' },
    ]);
  });

  it('reads the discs from the subject when the server sends no discIds', () => {
    expect(duplicateDiscIds({ ...discPair, discIds: undefined })).toEqual(['a', 'b']);
    expect(duplicateDiscIds({ ...discPair, subjectType: 'finding' })).toEqual([]);
  });

  it('offers the fix for two main features, else the title files', () => {
    const finding = attentionItem({
      kind: 'possible_duplicate', subjectType: 'finding', subjectId: 'x1', reasons: ['duplicate_main_feature', 'has_fix'],
    });
    expect(itemActions(finding).primary).toEqual({ type: 'fix-finding', label: 'Fix…', findingId: 'x1' });
    expect(itemActions({ ...finding, reasons: ['duplicate_main_feature'] }).primary)
      .toEqual({ type: 'link', label: 'Open title files', href: '/titles/movie/m1?tab=files' });
  });

  it('has a summary phrase', () => {
    expect(summarizeItems([discPair, discPair])).toBe('2 possible duplicates');
  });
});
