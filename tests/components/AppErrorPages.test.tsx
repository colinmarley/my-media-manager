/** W8: a render error, an unknown address and a slow page load each get a page of their own. */
import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';

import { renderToStaticMarkup } from 'react-dom/server';

vi.mock('@/theme/fonts', () => ({ fontVariables: '' }));

import AppError from '@/app/error';
import GlobalError from '@/app/global-error';
import NotFound from '@/app/not-found';
import Loading from '@/app/loading';

describe('app error page', () => {
  it('says what happened, offers Try again and Home, and keeps the technical message folded away', () => {
    const reset = vi.fn();
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const error = Object.assign(new Error('Cannot read properties of undefined (reading "title")'), { digest: 'abc123' });

    render(<AppError error={error} reset={reset} />);

    expect(screen.getByText('Something went wrong on this page')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(reset).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('link', { name: 'Home' })).toHaveAttribute('href', '/dashboard');

    const summary = screen.getByText('Technical details');
    expect(summary.tagName).toBe('SUMMARY');
    expect(summary.closest('details')).not.toHaveAttribute('open');
    expect(screen.getByText(/reading "title"/)).toBeInTheDocument();
    expect(screen.getByText(/Reference: abc123/)).toBeInTheDocument();
    spy.mockRestore();
  });
});

describe('global error page', () => {
  it('replaces the whole document with the same message, Try again, Home and the folded details', () => {
    const reset = vi.fn();
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const error = Object.assign(new Error('Layout failed'), { digest: 'xyz789' });

    const html = renderToStaticMarkup(<GlobalError error={error} reset={reset} />);
    expect(html.startsWith('<html')).toBe(true);
    expect(html).toContain('<body>');
    expect(html).toContain('<title>Something went wrong · Media Manager</title>');
    expect(html).toContain('Something went wrong');
    expect(html).toMatch(/<a[^>]*href="\/dashboard"[^>]*>Home<\/a>/);
    expect(html).toContain('<details');
    expect(html).toContain('Reference: xyz789');
    spy.mockRestore();
  });

  it('calls reset from Try again', () => {
    const reset = vi.fn();
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {});
    // React renders <html>/<head>/<body> into the document's own elements.
    render(<GlobalError error={new Error('x')} reset={reset} />);
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(reset).toHaveBeenCalledTimes(1);
    spy.mockRestore();
  });
});

describe('not-found page', () => {
  it('says the page does not exist and links Home', () => {
    render(<NotFound />);
    expect(screen.getByText('Page not found')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Home' })).toHaveAttribute('href', '/dashboard');
    expect(document.title).toMatch(/^Page not found/);
  });
});

describe('loading page', () => {
  it('shows a loading status', () => {
    render(<Loading />);
    expect(screen.getByRole('status')).toHaveTextContent('Loading…');
  });
});
