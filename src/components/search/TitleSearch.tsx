'use client';

/**
 * The one title search: a movie or show from the library catalog, OMDb or TMDB.
 *
 * The caller says where to look (sources, and optionally a Source choice), for which type
 * (fixed, or a Movie/Show toggle), and gets the picked SearchResult back through onChange.
 * The search input is a combobox over a listbox of results: Arrow keys move through them,
 * Enter picks the highlighted one (or searches when none is), Escape closes a pick-and-close list.
 */
import React, { useEffect, useId, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  FormControl,
  InputAdornment,
  InputLabel,
  MenuItem,
  Select,
  Stack,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Typography,
} from '@mui/material';
import CheckIcon from '@mui/icons-material/Check';
import MovieIcon from '@mui/icons-material/Movie';
import SearchIcon from '@mui/icons-material/Search';
import TvIcon from '@mui/icons-material/Tv';
import useTitleSearch, {
  describeFailure,
  type TitleSearchMode,
  type TitleSearchStatus,
} from '@/hooks/search/useTitleSearch';
import type {
  SearchResult,
  SourceFailure,
  TitleMediaType,
  TitleSource,
} from '@/service/library/MediaAssignmentSearchService';

export type ExternalTitleSource = Exclude<TitleSource, 'catalog'>;

export const SOURCE_LABELS: Record<TitleSource, string> = {
  catalog: 'In catalog',
  omdb: 'OMDb',
  tmdb: 'TMDB',
};

/** Two results are the same pick when they come from the same source with the same id. */
export const sameResult = (a: SearchResult | null | undefined, b: SearchResult | null | undefined) =>
  !!a && !!b && a.id === b.id && a.source === b.source;

export interface TitleSearchRenderContext {
  status: TitleSearchStatus;
  mode: TitleSearchMode;
  /** Why the search failed (every source did); the component also shows it. */
  error: string | null;
  /** Sources that failed while others answered; the component also shows them. */
  warnings: SourceFailure[];
  pick: (result: SearchResult) => void;
}

export interface TitleSearchProps {
  /** Movie or show. Controlled by the caller. */
  mediaType: TitleMediaType;
  /** Given, a Movie/Show toggle is shown and reports here. */
  onMediaTypeChange?: (mediaType: TitleMediaType) => void;
  /** Always searched (e.g. ['catalog']), plus the chosen one of sourceChoices when that is given. */
  sources: TitleSource[];
  /** A Source select (OMDb / TMDB); the first is chosen to start with. */
  sourceChoices?: ExternalTitleSource[];
  /** Adds "Search by: Title / IMDb ID". */
  allowImdbId?: boolean;
  /** Search as the user types, this many ms after they stop (no Search button). */
  searchAsYouType?: number;
  /** Keep at most this many results. */
  limit?: number;
  /** Show this many results at a time; more on scrolling to the end or "Show more". */
  pageSize?: number;
  /** The search input's label; "Search movie" / "Search show" by default. */
  label?: string;
  placeholder?: string;
  autoFocus?: boolean;
  /** The picked result (controlled). */
  value?: SearchResult | null;
  /** A result was picked, or (null) the pick no longer applies: new search, type, source or mode. */
  onChange?: (result: SearchResult | null) => void;
  /** Hide the list after a pick and show the pick in the input, like an autocomplete. */
  closeOnPick?: boolean;
  /** Called as each search starts. */
  onSearchStart?: () => void;
  /** Extra controls placed in the row with the source / type controls. */
  controls?: React.ReactNode;
  /** Render the results yourself (e.g. a poster grid with a button each); the list is not shown. */
  renderResults?: (results: SearchResult[], ctx: TitleSearchRenderContext) => React.ReactNode;
  /** Max height of the results list, in px. */
  listMaxHeight?: number;
}

const pickLabel = (result: SearchResult) => `${result.title}${result.year ? ` (${result.year})` : ''}`;

function ResultPoster({ result }: { result: SearchResult }) {
  if (result.poster && result.poster !== 'N/A') {
    return (
      <Box
        component="img"
        src={result.poster}
        alt=""
        sx={{ width: 32, height: 48, objectFit: 'cover', borderRadius: 0.5, flexShrink: 0 }}
      />
    );
  }
  const Icon = result.type === 'series' ? TvIcon : MovieIcon;
  return (
    <Box
      sx={{
        width: 32, height: 48, borderRadius: 0.5, bgcolor: 'action.hover', flexShrink: 0,
        display: 'flex', alignItems: 'center', justifyContent: 'center',
      }}
    >
      <Icon fontSize="small" sx={{ opacity: 0.4 }} />
    </Box>
  );
}

export default function TitleSearch({
  mediaType,
  onMediaTypeChange,
  sources,
  sourceChoices,
  allowImdbId = false,
  searchAsYouType,
  limit,
  pageSize,
  label,
  placeholder,
  autoFocus,
  value = null,
  onChange,
  closeOnPick = false,
  onSearchStart,
  controls,
  renderResults,
  listMaxHeight = 280,
}: TitleSearchProps) {
  const baseId = useId();
  const listId = `${baseId}-results`;
  const optionId = (index: number) => `${baseId}-option-${index}`;

  const [chosenSource, setChosenSource] = useState<ExternalTitleSource | null>(sourceChoices?.[0] ?? null);
  const effectiveSources = chosenSource && !sources.includes(chosenSource) ? [...sources, chosenSource] : sources;

  const ts = useTitleSearch({ mediaType, sources: effectiveSources, limit, debounceMs: searchAsYouType });
  const [listOpen, setListOpen] = useState(true);
  // The highlight and the page count belong to one set of results: a new set starts at the top
  // with no highlight (worked out while rendering, so a click right after new results is not undone).
  const firstPage = pageSize ?? Number.POSITIVE_INFINITY;
  const [active, setActive] = useState({ results: ts.results, index: -1 });
  const [paging, setPaging] = useState({ results: ts.results, count: firstPage });
  const activeIndex = active.results === ts.results ? active.index : -1;
  const visibleCount = paging.results === ts.results ? paging.count : firstPage;
  const setActiveIndex = (index: number) => setActive({ results: ts.results, index });

  const isImdb = ts.mode === 'imdb_id';
  const typing = !!searchAsYouType && !isImdb;
  const visible = ts.results.slice(0, visibleCount);
  const showList = !renderResults && listOpen && visible.length > 0;

  // A pick made for another type or source no longer applies (an IMDb lookup's pick stays).
  const firstRender = React.useRef(true);
  useEffect(() => {
    if (firstRender.current) {
      firstRender.current = false;
      return;
    }
    if (ts.mode === 'title' && value) onChange?.(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mediaType, chosenSource]);

  const pick = (result: SearchResult) => {
    onChange?.(result);
    if (closeOnPick) {
      setListOpen(false);
      ts.setQuery(pickLabel(result));
      ts.reset();
    }
  };

  const runSearch = async () => {
    if (!ts.query.trim()) return;
    onSearchStart?.();
    if (value && !typing) onChange?.(null);
    setListOpen(true);
    const found = await ts.search();
    // An IMDb id names one title: pick it straight away (a custom rendering picks for itself).
    if (isImdb && found.length === 1 && !renderResults) onChange?.(found[0]);
  };

  const handleQueryChange = (text: string) => {
    if (typing) onSearchStart?.();
    setListOpen(true);
    ts.setQuery(text);
  };

  const showMore = () => {
    if (pageSize) setPaging({ results: ts.results, count: visibleCount + pageSize });
  };

  const handleKeyDown = (event: React.KeyboardEvent) => {
    if (event.key === 'ArrowDown' && showList) {
      event.preventDefault();
      const next = Math.min(activeIndex + 1, ts.results.length - 1);
      if (next >= visible.length) showMore();
      setActiveIndex(next);
    } else if (event.key === 'ArrowUp' && showList) {
      event.preventDefault();
      setActiveIndex(Math.max(activeIndex - 1, 0));
    } else if (event.key === 'Enter') {
      event.preventDefault();
      if (showList && activeIndex >= 0 && ts.results[activeIndex]) pick(ts.results[activeIndex]);
      else if (!typing) void runSearch();
    } else if (event.key === 'Escape' && closeOnPick && showList) {
      event.preventDefault();
      event.stopPropagation();
      setListOpen(false);
    }
  };

  useEffect(() => {
    if (activeIndex < 0) return;
    document.getElementById(optionId(activeIndex))?.scrollIntoView?.({ block: 'nearest' });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeIndex]);

  const handleListScroll = (event: React.UIEvent<HTMLElement>) => {
    const list = event.currentTarget;
    if (list.scrollTop + list.clientHeight >= list.scrollHeight - 8 && visibleCount < ts.results.length) showMore();
  };

  const inputLabel = isImdb ? 'IMDb ID' : label ?? (mediaType === 'movie' ? 'Search movie' : 'Search show');
  const loading = ts.status === 'loading';
  const hasControls = allowImdbId || (sourceChoices && sourceChoices.length > 1 && !isImdb) || onMediaTypeChange || controls;

  return (
    <Stack spacing={1.5}>
      {hasControls && (
        <Stack direction="row" spacing={1.5} useFlexGap sx={{ flexWrap: 'wrap', alignItems: 'center' }}>
          {allowImdbId && (
            <FormControl size="small" sx={{ minWidth: 130 }}>
              <InputLabel id={`${baseId}-mode-label`}>Search by</InputLabel>
              <Select
                labelId={`${baseId}-mode-label`}
                label="Search by"
                value={ts.mode}
                onChange={(event) => {
                  if (value) onChange?.(null);
                  ts.setMode(event.target.value as TitleSearchMode);
                }}
              >
                <MenuItem value="title">Title</MenuItem>
                <MenuItem value="imdb_id">IMDb ID</MenuItem>
              </Select>
            </FormControl>
          )}
          {sourceChoices && sourceChoices.length > 1 && !isImdb && (
            <FormControl size="small" sx={{ minWidth: 110 }}>
              <InputLabel id={`${baseId}-source-label`}>Source</InputLabel>
              <Select
                labelId={`${baseId}-source-label`}
                label="Source"
                value={chosenSource ?? ''}
                onChange={(event) => setChosenSource(event.target.value as ExternalTitleSource)}
              >
                {sourceChoices.map((source) => (
                  <MenuItem key={source} value={source}>{SOURCE_LABELS[source]}</MenuItem>
                ))}
              </Select>
            </FormControl>
          )}
          {onMediaTypeChange && (
            <ToggleButtonGroup
              exclusive
              size="small"
              color="primary"
              value={mediaType}
              aria-label="Search for"
              onChange={(_, next) => { if (next) onMediaTypeChange(next as TitleMediaType); }}
            >
              <ToggleButton value="movie"><MovieIcon fontSize="small" sx={{ mr: 0.5 }} />Movie</ToggleButton>
              <ToggleButton value="series"><TvIcon fontSize="small" sx={{ mr: 0.5 }} />TV Show</ToggleButton>
            </ToggleButtonGroup>
          )}
          {controls}
        </Stack>
      )}

      <Stack direction="row" spacing={1} alignItems="flex-start">
        <TextField
          fullWidth
          size="small"
          label={inputLabel}
          placeholder={isImdb ? 'tt1234567' : placeholder}
          value={ts.query}
          autoFocus={autoFocus}
          autoComplete="off"
          onChange={(event) => handleQueryChange(event.target.value)}
          onKeyDown={handleKeyDown}
          slotProps={{
            htmlInput: {
              role: 'combobox',
              'aria-autocomplete': 'list',
              'aria-expanded': showList,
              'aria-controls': showList ? listId : undefined,
              'aria-activedescendant': showList && activeIndex >= 0 ? optionId(activeIndex) : undefined,
            },
            input: {
              startAdornment: (
                <InputAdornment position="start">
                  <SearchIcon fontSize="small" />
                </InputAdornment>
              ),
              endAdornment: typing && loading
                ? <InputAdornment position="end"><CircularProgress size={16} aria-label="Searching" /></InputAdornment>
                : undefined,
            },
          }}
        />
        {!typing && (
          <Button
            variant="contained"
            onClick={() => void runSearch()}
            disabled={loading || !ts.query.trim()}
            startIcon={loading ? <CircularProgress size={16} color="inherit" aria-hidden /> : undefined}
            sx={{ minWidth: 96, minHeight: 40, whiteSpace: 'nowrap' }}
          >
            {loading ? 'Searching…' : isImdb ? 'Lookup' : 'Search'}
          </Button>
        )}
      </Stack>

      <Box aria-live="polite">
        {ts.status === 'error' && <Alert severity="error">{ts.error}</Alert>}
        {ts.status === 'done' && ts.warnings.map((failure) => (
          <Alert key={failure.source} severity="warning" sx={{ mb: 1 }}>{describeFailure(failure)}</Alert>
        ))}
        {ts.status === 'done' && ts.results.length === 0 && <Alert severity="info">No results found.</Alert>}
      </Box>

      {renderResults && ts.results.length > 0 && renderResults(ts.results, { status: ts.status, mode: ts.mode, error: ts.error, warnings: ts.warnings, pick })}

      {showList && (
        <Box
          component="ul"
          role="listbox"
          id={listId}
          aria-label={`${inputLabel} results`}
          onScroll={handleListScroll}
          sx={{ listStyle: 'none', m: 0, p: 0, maxHeight: listMaxHeight, overflowY: 'auto', display: 'grid', gap: 0.75 }}
        >
          {visible.map((result, index) => {
            const selected = sameResult(result, value);
            const active = index === activeIndex;
            return (
              <Box
                component="li"
                key={`${result.source}-${result.id}`}
                id={optionId(index)}
                role="option"
                aria-selected={selected}
                onMouseDown={(event: React.MouseEvent) => event.preventDefault()}
                onClick={() => pick(result)}
                sx={{
                  display: 'flex', alignItems: 'center', gap: 1.25, px: 1.25, py: 0.75,
                  borderRadius: 1, border: 1, cursor: 'pointer',
                  borderColor: selected || active ? 'primary.main' : 'divider',
                  bgcolor: selected ? 'action.selected' : active ? 'action.hover' : 'transparent',
                  '&:hover': { bgcolor: selected ? 'action.selected' : 'action.hover' },
                }}
              >
                <ResultPoster result={result} />
                <Box sx={{ minWidth: 0, flex: 1 }}>
                  <Typography variant="body2" fontWeight={600} noWrap>{result.title}</Typography>
                  <Typography variant="caption" color="text.secondary">
                    {[result.year && result.year !== 'N/A' ? result.year : '—', result.imdbId, SOURCE_LABELS[result.source]]
                      .filter(Boolean)
                      .join(' · ')}
                  </Typography>
                </Box>
                {selected && <CheckIcon fontSize="small" color="primary" aria-hidden />}
              </Box>
            );
          })}
        </Box>
      )}

      {showList && visible.length < ts.results.length && (
        <Stack direction="row" spacing={1} alignItems="center">
          <Typography variant="caption" color="text.secondary">
            Showing {visible.length} of {ts.results.length} results. Scroll to the bottom to load more.
          </Typography>
          <Button size="small" onClick={showMore}>Show more</Button>
        </Stack>
      )}
    </Stack>
  );
}
