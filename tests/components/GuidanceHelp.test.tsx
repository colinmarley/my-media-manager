import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import PageHelp from '@/components/help/PageHelp';
import { PAGE_HELP, type HelpPage } from '@/components/help/helpContent';
import { GLOSSARY } from '@/components/help/glossary';
import GlossaryPage from '@/app/glossary/page';
import WorkflowHelpSection from '@/app/tape/_components/WorkflowHelpSection';

const PAGES = Object.keys(PAGE_HELP) as HelpPage[];

// Developer words that must not reach these texts.
const JARGON = /\b(?:API|URL|endpoint|backend|service|queue_|ingress|DISC_RIPPER|Jev|OMDB_|localhost|port \d+)\b/i;

describe('"How this works" panels', () => {
  it('covers every workflow page with three to six plain steps', () => {
    expect(PAGES.sort()).toEqual(['activity', 'discs', 'inbox', 'rip', 'shelves', 'titles', 'todo']);
    for (const page of PAGES) {
      const items = PAGE_HELP[page];
      expect(items.length).toBeGreaterThanOrEqual(3);
      expect(items.length).toBeLessThanOrEqual(6);
      for (const item of items) expect(`${item.primary} ${item.secondary ?? ''}`).not.toMatch(JARGON);
    }
  });

  it('is collapsed until opened', () => {
    render(<PageHelp page="inbox" />);
    const toggle = screen.getByRole('button', { name: 'How this works' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText('New files land here')).toBeInTheDocument();
  });

  it('shares its look with the Tape Capture help', () => {
    render(<WorkflowHelpSection step="classify" />);
    const toggle = screen.getByRole('button', { name: 'Classification Guide' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(toggle.closest('.MuiAccordion-root')).not.toBeNull();
  });
});

describe('Glossary', () => {
  const REQUIRED = [
    'Ingest folder', 'Library', 'Inbox', 'To-Do', 'Title', 'Disc', 'Box set / release', 'Shelf / location',
    'Main feature', 'Extra', 'Standard name', 'Watcher', 'Rip next', 'Loan', 'Possible duplicate',
    'Missing episodes', 'Upgrade candidate',
  ];

  it('defines every term the app uses, in one or two plain sentences', () => {
    expect(GLOSSARY.map((entry) => entry.term)).toEqual(REQUIRED);
    for (const entry of GLOSSARY) {
      const sentences = entry.definition.split(/(?<=[.!?])\s+(?=[A-Z])/).filter(Boolean);
      expect(sentences.length).toBeGreaterThanOrEqual(1);
      expect(sentences.length).toBeLessThanOrEqual(2);
      expect(entry.definition).not.toMatch(JARGON);
    }
    expect(new Set(GLOSSARY.map((entry) => entry.id)).size).toBe(GLOSSARY.length);
  });

  it('lists each term with its definition on the Glossary page', () => {
    render(<GlossaryPage />);
    expect(screen.getByRole('heading', { name: 'Glossary', level: 1 })).toBeInTheDocument();
    const list = document.querySelector('dl') as HTMLElement;
    expect(within(list).getAllByRole('term')).toHaveLength(REQUIRED.length);
    expect(within(list).getByText('Rip next').closest('[id]')).toHaveAttribute('id', 'rip-next');
  });
});
