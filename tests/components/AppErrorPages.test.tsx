/** W8: a render error, an unknown address and a slow page load each get a page of their own. */
import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';

import AppError from '@/app/error';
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
