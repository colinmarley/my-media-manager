'use client';

import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import {
  Box,
  CircularProgress,
  ClickAwayListener,
  Dialog,
  IconButton,
  InputAdornment,
  ListItemButton,
  TextField,
  Tooltip,
  Typography,
  useMediaQuery,
} from '@mui/material';
import { useTheme } from '@mui/material/styles';
import { Close, Search } from '@mui/icons-material';
import { MIN_SEARCH_LENGTH, searchEverything, type SearchGroup } from '@/service/search/SearchService';
import {
  flattenSearchGroups,
  moveSearchIndex,
  searchResultDetail,
  searchResultHref,
  searchResultKey,
  searchResultLabel,
} from '@/service/search/searchModel';
import { isOverlayOpen, isTypingTarget } from '@/utils/keyboard';
import { borders, fontFamilies, radii, shadows, surfaces, text } from '@/theme/tokens';

/** Wait this long after the last key before asking the server. */
export const SEARCH_DEBOUNCE_MS = 250;

const PLACEHOLDER = 'Search titles, discs, files, shelves';

type Status = 'idle' | 'loading' | 'done' | 'error';

interface SearchBoxProps {
  /** `popover`: results float under the field (top bar); `inline`: results fill the space below (phone). */
  variant: 'popover' | 'inline';
  inputRef?: React.Ref<HTMLInputElement>;
  autoFocus?: boolean;
  /** Called after a result was opened, and on Esc with nothing left to close. */
  onDone?: () => void;
}

const Keycap = ({ children }: { children: React.ReactNode }) => (
  <Box
    component="kbd"
    sx={{
      fontFamily: fontFamilies.mono, fontSize: '0.6875rem', lineHeight: '16px', px: 0.625,
      border: `1px solid ${borders.default}`, borderRadius: 0.5, color: text.disabled,
    }}
  >
    {children}
  </Box>
);

/** The field and its grouped results. Arrow keys move, Enter opens, Esc closes. */
export const SearchBox: React.FC<SearchBoxProps> = ({ variant, inputRef, autoFocus, onDone }) => {
  const router = useRouter();
  const listId = useId();
  const [query, setQuery] = useState('');
  const [groups, setGroups] = useState<SearchGroup[]>([]);
  const [status, setStatus] = useState<Status>('idle');
  const [open, setOpen] = useState(variant === 'inline');
  const [active, setActive] = useState(-1);
  const requestRef = useRef(0);

  const trimmed = query.trim();
  const results = useMemo(() => flattenSearchGroups(groups), [groups]);

  useEffect(() => {
    if (trimmed.length < MIN_SEARCH_LENGTH) {
      requestRef.current += 1; // an answer still on its way is no longer wanted
      setGroups([]);
      setStatus('idle');
      setActive(-1);
      return undefined;
    }
    const request = ++requestRef.current;
    setStatus('loading');
    const timer = window.setTimeout(() => {
      searchEverything(trimmed).then(
        (response) => {
          if (request !== requestRef.current) return;
          setGroups(response.groups ?? []);
          setStatus('done');
          setActive(-1);
        },
        () => {
          if (request !== requestRef.current) return;
          setGroups([]);
          setStatus('error');
        },
      );
    }, SEARCH_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [trimmed]);

  const finish = useCallback(() => {
    setQuery('');
    setGroups([]);
    setStatus('idle');
    setActive(-1);
    if (variant === 'popover') {
      setOpen(false);
      (document.activeElement as HTMLElement | null)?.blur?.();
    }
    onDone?.();
  }, [onDone, variant]);

  const openResult = (index: number) => {
    const result = results[index];
    if (!result) return;
    router.push(searchResultHref(result));
    finish();
  };

  const onKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      setOpen(true);
      setActive((current) => moveSearchIndex(current, event.key === 'ArrowDown' ? 1 : -1, results.length));
    } else if (event.key === 'Enter') {
      if (results.length === 0) return;
      event.preventDefault();
      openResult(active >= 0 ? active : 0);
    } else if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      if (variant === 'popover' && open && trimmed) {
        setOpen(false);
        return;
      }
      if (query) {
        setQuery('');
        return;
      }
      setOpen(variant === 'inline');
      (event.target as HTMLInputElement).blur();
      onDone?.();
    }
  };

  const showPanel = open && trimmed.length > 0;
  const activeId = active >= 0 && results[active] ? `${listId}-${searchResultKey(results[active])}` : undefined;

  let body: React.ReactNode;
  if (trimmed.length < MIN_SEARCH_LENGTH) {
    body = <PanelNote>Type at least {MIN_SEARCH_LENGTH} characters.</PanelNote>;
  } else if (status === 'error') {
    body = <PanelNote>Search is not available right now. Try again in a moment.</PanelNote>;
  } else if (status === 'loading' && results.length === 0) {
    body = (
      <PanelNote>
        <CircularProgress size={12} sx={{ mr: 1, verticalAlign: 'middle' }} />
        Searching…
      </PanelNote>
    );
  } else if (status === 'done' && results.length === 0) {
    body = <PanelNote>Nothing matches “{trimmed}”.</PanelNote>;
  } else {
    let index = -1;
    body = groups.filter((group) => group.items.length > 0).map((group) => {
      const headingId = `${listId}-${group.kind}`;
      return (
        <Box key={group.kind} role="group" aria-labelledby={headingId} sx={{ py: 0.5 }}>
          <Typography
            id={headingId}
            variant="overline"
            component="div"
            sx={{ px: 1.5, pt: 0.5, color: text.secondary, lineHeight: '20px' }}
          >
            {group.label}
          </Typography>
          {group.items.map((result) => {
            index += 1;
            const itemIndex = index;
            const selected = itemIndex === active;
            return (
              <ListItemButton
                key={searchResultKey(result)}
                id={`${listId}-${searchResultKey(result)}`}
                role="option"
                aria-selected={selected}
                selected={selected}
                component={Link}
                href={searchResultHref(result)}
                // Keep focus in the field so the click lands before the panel closes.
                onMouseDown={(event: React.MouseEvent) => event.preventDefault()}
                onMouseEnter={() => setActive(itemIndex)}
                onClick={() => finish()}
                sx={{ px: 1.5, py: 0.5, display: 'block', minHeight: 44 }}
              >
                <Typography variant="body2" noWrap sx={{ fontWeight: 500 }}>{searchResultLabel(result)}</Typography>
                <Typography variant="caption" color="text.secondary" noWrap component="div">
                  {searchResultDetail(result)}
                </Typography>
              </ListItemButton>
            );
          })}
          {group.more && (
            <Typography variant="caption" color="text.disabled" component="div" sx={{ px: 1.5, py: 0.25 }}>
              More {group.label.toLowerCase()} match. Keep typing to narrow it down.
            </Typography>
          )}
        </Box>
      );
    });
  }

  const panel = (
    <Box
      id={listId}
      role="listbox"
      aria-label="Search results"
      sx={variant === 'popover'
        ? {
          position: 'absolute', top: 'calc(100% + 6px)', right: 0, width: 'max(100%, 380px)', maxWidth: 'calc(100vw - 32px)',
          maxHeight: 'min(70vh, 520px)', overflowY: 'auto', bgcolor: surfaces.raised, borderRadius: `${radii.md}px`,
          border: `1px solid ${borders.default}`, boxShadow: shadows.menu, py: 0.5, zIndex: 1,
        }
        : { mt: 1.5, overflowY: 'auto', flex: 1 }}
    >
      {body}
    </Box>
  );

  const field = (
    <TextField
      size="small"
      fullWidth
      value={query}
      placeholder={PLACEHOLDER}
      autoFocus={autoFocus}
      inputRef={inputRef}
      onChange={(event) => { setQuery(event.target.value); setOpen(true); }}
      onFocus={() => setOpen(true)}
      onKeyDown={onKeyDown}
      slotProps={{
        input: {
          startAdornment: (
            <InputAdornment position="start">
              {status === 'loading'
                ? <CircularProgress size={14} aria-label="Searching" />
                : <Search fontSize="small" sx={{ color: 'text.disabled' }} />}
            </InputAdornment>
          ),
          endAdornment: variant === 'popover' && !query ? (
            <InputAdornment position="end" aria-hidden><Keycap>/</Keycap></InputAdornment>
          ) : undefined,
        },
        htmlInput: {
          role: 'combobox',
          'aria-label': 'Search',
          'aria-autocomplete': 'list',
          'aria-expanded': showPanel,
          'aria-controls': showPanel ? listId : undefined,
          'aria-activedescendant': activeId,
          autoComplete: 'off',
          spellCheck: false,
          enterKeyHint: 'search',
        },
      }}
    />
  );

  if (variant === 'inline') {
    return (
      <Box sx={{ display: 'flex', flexDirection: 'column', minHeight: 0, flex: 1 }}>
        {field}
        {showPanel && panel}
      </Box>
    );
  }

  return (
    <ClickAwayListener onClickAway={() => setOpen(false)}>
      <Box sx={{ position: 'relative', width: '100%' }}>
        {field}
        {showPanel && panel}
      </Box>
    </ClickAwayListener>
  );
};

const PanelNote = ({ children }: { children: React.ReactNode }) => (
  <Typography variant="body2" color="text.secondary" sx={{ px: 1.5, py: 1.25 }} role="status">
    {children}
  </Typography>
);

/**
 * The search in the top bar. A field on wider screens; on a phone, a button that opens the
 * search full screen. `/` or Ctrl+K (Cmd+K) jumps to it from anywhere.
 */
const GlobalSearch: React.FC = () => {
  const theme = useTheme();
  const compact = useMediaQuery(theme.breakpoints.down('sm'));
  const [dialogOpen, setDialogOpen] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const commandK = (event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === 'k';
      const slash = event.key === '/' && !event.ctrlKey && !event.metaKey && !event.altKey && !isTypingTarget(event.target);
      if (!commandK && !slash) return;
      // A dialog or menu keeps the keyboard; the search behind it would only lose focus again.
      if (isOverlayOpen()) return;
      event.preventDefault();
      if (compact) setDialogOpen(true);
      else inputRef.current?.focus();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [compact]);

  if (!compact) {
    return (
      <Box sx={{ width: { sm: 220, md: 300, lg: 360 }, flexShrink: 1, minWidth: 0 }} data-testid="global-search">
        <SearchBox variant="popover" inputRef={inputRef} />
      </Box>
    );
  }

  return (
    <>
      <Tooltip title="Search">
        <IconButton onClick={() => setDialogOpen(true)} aria-label="Search" sx={{ color: text.secondary }}>
          <Search />
        </IconButton>
      </Tooltip>
      <Dialog
        fullScreen
        open={dialogOpen}
        onClose={() => setDialogOpen(false)}
        slotProps={{
          paper: { 'aria-label': 'Search' } as React.HTMLAttributes<HTMLDivElement>,
          // The dialog takes focus for itself as it opens; hand it to the field once it is in.
          transition: { onEntered: () => inputRef.current?.focus() },
        }}
      >
        <Box sx={{ display: 'flex', flexDirection: 'column', height: '100%', p: 2, bgcolor: surfaces.canvas }}>
          <Box sx={{ display: 'flex', alignItems: 'stretch', gap: 1, flex: 1, minHeight: 0 }}>
            <SearchBox variant="inline" autoFocus inputRef={inputRef} onDone={() => setDialogOpen(false)} />
            <IconButton
              onClick={() => setDialogOpen(false)}
              aria-label="Close search"
              sx={{ alignSelf: 'flex-start', color: text.secondary }}
            >
              <Close />
            </IconButton>
          </Box>
        </Box>
      </Dialog>
    </>
  );
};

export default GlobalSearch;
