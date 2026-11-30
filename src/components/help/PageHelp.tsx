'use client';

import React from 'react';
import HelpPanel from './HelpPanel';
import { HOW_THIS_WORKS_TITLE, PAGE_HELP, type HelpPage } from './helpContent';

/** The collapsed "How this works" panel under a workflow page's title. */
export default function PageHelp({ page }: { page: HelpPage }) {
  return <HelpPanel title={HOW_THIS_WORKS_TITLE} items={PAGE_HELP[page]} mb={2} />;
}
