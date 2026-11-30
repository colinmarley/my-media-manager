'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import {
  Box, Button, Chip, CircularProgress, FormControl, FormControlLabel, IconButton, InputLabel, MenuItem,
  Paper, Select, Stack, Switch, Tab, Tabs,
  Table, TableBody, TableCell, TableContainer, TableHead, TablePagination, TableRow, TableSortLabel, Tooltip, Typography,
} from '@mui/material';
import AddIcon from '@mui/icons-material/Add';
import EditIcon from '@mui/icons-material/Edit';
import DeleteIcon from '@mui/icons-material/Delete';
import useDiscs from '@/hooks/catalog/useDiscs';
import useTapes from '@/hooks/catalog/useTapes';
import { deleteDisc, setRipQueued } from '@/service/catalog/DiscCatalogService';
import { useNotify } from '@/context/NotificationContext';
import usePhoneLayout from '@/hooks/shell/usePhoneLayout';
import { PHONE_PAGINATION_SX } from '@/app/inbox/_components/ingress/IngressQueueCard';
import { DiscCards, PhoneSortBar, RipNextButton, TapeCards } from './_components/PhysicalMediaCards';
import { deleteTape } from '@/service/catalog/TapeCatalogService';
import { CatalogDisc } from '@/types/catalog/Disc.type';
import { CatalogTape } from '@/types/catalog/Tape.type';
import DiscEditDialog from './_components/DiscEditDialog';
import QuickAddDiscs from './_components/QuickAddDiscs';
import TapeEditDialog from './_components/TapeEditDialog';
import ConfirmDeleteDialog from './_components/ConfirmDeleteDialog';
import ReleaseCoverageList from './_components/ReleaseCoverageList';
import { filterCurrentlyLent } from '@/utils/loanUtils';
import LoanChip from './_components/LoanChip';
import {
  filterByStorageLocation, formatStorageLocation, listStorageLocations, NO_LOCATION,
} from '@/utils/storageLocation';
import { PageContainer, PageHeader } from '@/components/ui/PageHeader';
import PageHelp from '@/components/help/PageHelp';
import EmptyState from '@/components/ui/EmptyState';
import { PAGE_PURPOSE } from '@/components/shell/navConfig';
import useSortedPage, { TABLE_PAGE_SIZE_OPTIONS } from '@/hooks/catalog/useSortedPage';
import { titleSortKey, type SortValue } from '@/utils/listSort';

type DiscColumn = 'title' | 'format' | 'condition' | 'region' | 'location';
type TapeColumn = 'title' | 'type' | 'label' | 'brand' | 'condition' | 'location';

/** Boxes before binders, then by ID (the order of the Location filter). */
const locationSortValue = (item: CatalogDisc | CatalogTape): SortValue =>
  item.storageType && item.storageId ? `${item.storageType === 'Box' ? 0 : 1} ${item.storageId}` : null;

const DISC_COLUMNS: Record<DiscColumn, (disc: CatalogDisc) => SortValue> = {
  title: (disc) => titleSortKey(disc.title),
  format: (disc) => disc.format,
  condition: (disc) => disc.condition,
  region: (disc) => disc.regionCode,
  location: locationSortValue,
};

const TAPE_COLUMNS: Record<TapeColumn, (tape: CatalogTape) => SortValue> = {
  title: (tape) => titleSortKey(tape.title),
  type: (tape) => tape.tapeType,
  label: (tape) => tape.tapeLabel,
  brand: (tape) => tape.brand,
  condition: (tape) => tape.condition,
  location: locationSortValue,
};

const DISC_SORT_OPTIONS: Array<{ key: DiscColumn; label: string }> = [
  { key: 'title', label: 'Title' }, { key: 'format', label: 'Format' }, { key: 'condition', label: 'Condition' },
  { key: 'region', label: 'Region' }, { key: 'location', label: 'Location' },
];
const TAPE_SORT_OPTIONS: Array<{ key: TapeColumn; label: string }> = [
  { key: 'title', label: 'Title' }, { key: 'type', label: 'Type' }, { key: 'label', label: 'Label' },
  { key: 'brand', label: 'Brand' }, { key: 'condition', label: 'Condition' }, { key: 'location', label: 'Location' },
];

type SortState<K extends string> = { sortKey: K; direction: 'asc' | 'desc'; toggleSort: (key: K) => void };

function SortableHead<K extends string>({ label, column, state }: { label: string; column: K; state: SortState<K> }) {
  const active = state.sortKey === column;
  return (
    <TableCell sortDirection={active ? state.direction : false}>
      <TableSortLabel active={active} direction={active ? state.direction : 'asc'} onClick={() => state.toggleSort(column)}>
        {label}
      </TableSortLabel>
    </TableCell>
  );
}

function ListPagination({ total, page, perPage, onPage, onPerPage }: {
  total: number; page: number; perPage: number; onPage: (page: number) => void; onPerPage: (perPage: number) => void;
}) {
  if (total <= TABLE_PAGE_SIZE_OPTIONS[0]) return null;
  return (
    <TablePagination
      component="div"
      count={total}
      page={page}
      onPageChange={(_, next) => onPage(next)}
      rowsPerPage={perPage}
      onRowsPerPageChange={(event) => onPerPage(parseInt(event.target.value, 10))}
      rowsPerPageOptions={TABLE_PAGE_SIZE_OPTIONS}
      labelRowsPerPage="Per page"
      sx={PHONE_PAGINATION_SX}
    />
  );
}

export default function PhysicalMediaPage() {
  const phone = usePhoneLayout();
  const notify = useNotify();
  const [tab, setTab] = useState<'discs' | 'tapes' | 'sets'>('discs');
  const [needsRippingOnly, setNeedsRippingOnly] = useState(false);
  const { discs: allDiscs, loading: discsLoading, error: discsError, refetch: refetchDiscs } = useDiscs();
  const { tapes: allTapes, loading: tapesLoading, error: tapesError, refetch: refetchTapes } = useTapes();

  const [lentOnly, setLentOnly] = useState(false);
  const [locationFilter, setLocationFilter] = useState('');
  // `?location=none` (from Shelves) or `?location=Box:MED0001` starts with that filter on.
  useEffect(() => {
    const query = new URLSearchParams(window.location.search);
    const wanted = query.get('location');
    if (wanted) setLocationFilter(wanted);
    // `?tab=sets` (from a box set page) opens the box sets list.
    const wantedTab = query.get('tab');
    if (wantedTab === 'sets' || wantedTab === 'tapes') setTab(wantedTab);
  }, []);
  const locations = listStorageLocations([...allDiscs, ...allTapes]);

  const rippingDiscs = needsRippingOnly ? allDiscs.filter((d) => !d.linkedFileCount) : allDiscs;
  const rippingTapes = needsRippingOnly ? allTapes.filter((t) => !t.linkedFileCount) : allTapes;
  const locatedDiscs = filterByStorageLocation(rippingDiscs, locationFilter);
  const locatedTapes = filterByStorageLocation(rippingTapes, locationFilter);
  const discs = lentOnly ? filterCurrentlyLent(locatedDiscs) : locatedDiscs;
  const tapes = lentOnly ? filterCurrentlyLent(locatedTapes) : locatedTapes;
  const filters = [needsRippingOnly, lentOnly, locationFilter];
  const discList = useSortedPage<CatalogDisc, DiscColumn>(discs, DISC_COLUMNS, { initialKey: 'title', resetOn: filters });
  const tapeList = useSortedPage<CatalogTape, TapeColumn>(tapes, TAPE_COLUMNS, { initialKey: 'title', resetOn: filters });
  const emptyNote = (kind: string, total: number, otherwise: string) => {
    if (lentOnly) return `No ${kind} are lent out right now${needsRippingOnly ? ' that need ripping' : ''}.`;
    if (locationFilter && total > 0) return `No ${kind} match these filters.`;
    return needsRippingOnly
      ? `Every catalogued ${kind.slice(0, -1)} has at least one linked file — nothing needs ripping.`
      : otherwise;
  };

  const [discDialogOpen, setDiscDialogOpen] = useState(false);
  const [quickAddOpen, setQuickAddOpen] = useState(false);
  const [editingDisc, setEditingDisc] = useState<CatalogDisc | null>(null);
  const [deletingDisc, setDeletingDisc] = useState<CatalogDisc | null>(null);

  // "Rip next" (ripQueuedAt): a partial update, so nothing else on the record is overwritten.
  const [ripBusyId, setRipBusyId] = useState<string | null>(null);
  const toggleRipNext = async (disc: CatalogDisc) => {
    const queue = !disc.ripQueuedAt;
    setRipBusyId(disc.id);
    try {
      await setRipQueued(disc.id, queue);
      notify(queue ? `Added "${disc.title}" to Rip next` : `Took "${disc.title}" off Rip next`, 'success');
      await refetchDiscs();
    } catch (e: unknown) {
      notify(e instanceof Error ? e.message : 'Could not change Rip next', 'error');
    } finally {
      setRipBusyId(null);
    }
  };

  const [tapeDialogOpen, setTapeDialogOpen] = useState(false);
  const [editingTape, setEditingTape] = useState<CatalogTape | null>(null);
  const [deletingTape, setDeletingTape] = useState<CatalogTape | null>(null);

  return (
    <PageContainer>
      <PageHeader
        title="Discs & Tapes"
        subtitle={PAGE_PURPOSE.discs}
      />
      <PageHelp page="discs" />

      <Stack
        direction="row" justifyContent="space-between" alignItems="center" useFlexGap flexWrap="wrap" rowGap={1}
        sx={{ mb: 2, borderBottom: 1, borderColor: 'divider' }}
      >
        <Tabs value={tab} onChange={(_, v) => setTab(v)} variant="scrollable" scrollButtons="auto" allowScrollButtonsMobile sx={{ maxWidth: '100%' }}>
          <Tab label={`Discs (${allDiscs.length})`} value="discs" />
          <Tab label={`Tapes (${allTapes.length})`} value="tapes" />
          <Tab label="Box sets & files" value="sets" />
        </Tabs>
        {tab !== 'sets' && (
        <Stack direction="row" spacing={2} useFlexGap flexWrap="wrap" alignItems="center" sx={{ pb: { xs: 1, sm: 0 } }}>
          <FormControl size="small" sx={{ minWidth: 180 }}>
            <InputLabel id="location-filter-label">Location</InputLabel>
            <Select
              labelId="location-filter-label" label="Location" value={locationFilter}
              onChange={(e) => setLocationFilter(e.target.value)}
            >
              <MenuItem value="">All locations</MenuItem>
              <MenuItem value={NO_LOCATION}>No location</MenuItem>
              {locations.map((l) => <MenuItem key={l.key} value={l.key}>{l.label}</MenuItem>)}
              {locationFilter && locationFilter !== NO_LOCATION && !locations.some((l) => l.key === locationFilter) && (
                <MenuItem value={locationFilter}>{locationFilter.replace(':', ' ')}</MenuItem>
              )}
            </Select>
          </FormControl>
          <FormControlLabel
            control={<Switch size="small" checked={needsRippingOnly} onChange={(e) => setNeedsRippingOnly(e.target.checked)} />}
            label="Needs ripping only"
          />
          <FormControlLabel
            control={<Switch size="small" checked={lentOnly} onChange={(e) => setLentOnly(e.target.checked)} />}
            label="Currently lent"
          />
          {tab === 'discs' ? (
            <>
              <Button startIcon={<AddIcon />} onClick={() => { setEditingDisc(null); setDiscDialogOpen(true); }}>
                New Disc
              </Button>
              <Button onClick={() => setQuickAddOpen(true)}>Add several</Button>
            </>
          ) : (
            <Button startIcon={<AddIcon />} onClick={() => { setEditingTape(null); setTapeDialogOpen(true); }}>
              New Tape
            </Button>
          )}
        </Stack>
        )}
      </Stack>

      {tab === 'sets' && (
        <ReleaseCoverageList onAddDisc={() => { setEditingDisc(null); setDiscDialogOpen(true); }} />
      )}

      {tab === 'discs' && (
        <Box>
          {discsLoading && <CircularProgress size={20} />}
          {discsError && <Typography color="error">{discsError}</Typography>}
          {!discsLoading && !discsError && discs.length === 0 && (allDiscs.length === 0 ? (
            <EmptyState
              title="No discs yet"
              description="Add the discs you own so you can see what is ripped and where each one is stored. A disc is also added when you rip it."
              action={<Button variant="contained" onClick={() => { setEditingDisc(null); setDiscDialogOpen(true); }}>Add a disc</Button>}
            />
          ) : (
            <Typography color="text.secondary">
              {emptyNote('discs', allDiscs.length, 'No discs match these filters.')}
            </Typography>
          ))}
          {discs.length > 0 && phone && (
            <>
              <PhoneSortBar options={DISC_SORT_OPTIONS} sortKey={discList.sortKey} direction={discList.direction} onSort={discList.toggleSort} />
              <DiscCards
                discs={discList.pageItems}
                ripBusyId={ripBusyId}
                onEdit={(disc) => { setEditingDisc(disc); setDiscDialogOpen(true); }}
                onDelete={setDeletingDisc}
                onToggleRipNext={(disc) => void toggleRipNext(disc)}
                onReturned={() => refetchDiscs()}
              />
              <ListPagination
                total={discList.total} page={discList.page} perPage={discList.perPage}
                onPage={discList.setPage} onPerPage={discList.setPerPage}
              />
            </>
          )}
          {discs.length > 0 && !phone && (
            <TableContainer component={Paper} variant="outlined">
              <Table size="small">
                <TableHead>
                  <TableRow>
                    <SortableHead label="Title" column="title" state={discList} />
                    <SortableHead label="Format" column="format" state={discList} />
                    <SortableHead label="Condition" column="condition" state={discList} />
                    <SortableHead label="Region" column="region" state={discList} />
                    <SortableHead label="Location" column="location" state={discList} />
                    <TableCell />
                    <TableCell align="right">Actions</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {discList.pageItems.map((disc) => (
                    <TableRow key={disc.id} hover>
                      <TableCell>
                        <Link href={`/discs/discs/${disc.id}`}>{disc.title}</Link>
                      </TableCell>
                      <TableCell>{disc.format ?? '—'}</TableCell>
                      <TableCell>
                        {disc.condition
                          ? <Chip label={disc.condition} size="small" variant="outlined" />
                          : '—'}
                      </TableCell>
                      <TableCell>{disc.regionCode ?? '—'}</TableCell>
                      <TableCell>{formatStorageLocation(disc) || '—'}</TableCell>
                      <TableCell>
                        <Stack direction="row" spacing={0.5}>
                          {!disc.linkedFileCount && (
                            <Chip label="Unripped" size="small" color="warning" variant="outlined" />
                          )}
                          {disc.ripQueuedAt && (
                            <Chip label="Rip next" size="small" color="primary" variant="outlined" />
                          )}
                          {disc.containsSpecialFeatures && (
                            <Chip label="has extras" size="small" color="info" variant="outlined" />
                          )}
                          <LoanChip item={disc} kind="discs" onReturned={() => refetchDiscs()} />
                        </Stack>
                      </TableCell>
                      <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                        <RipNextButton disc={disc} busy={ripBusyId === disc.id} onToggle={(d) => void toggleRipNext(d)} />
                        <Tooltip title="Edit">
                          <IconButton size="small" onClick={() => { setEditingDisc(disc); setDiscDialogOpen(true); }}>
                            <EditIcon fontSize="small" />
                          </IconButton>
                        </Tooltip>
                        <Tooltip title="Delete">
                          <IconButton size="small" color="error" onClick={() => setDeletingDisc(disc)}>
                            <DeleteIcon fontSize="small" />
                          </IconButton>
                        </Tooltip>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              <ListPagination
                total={discList.total} page={discList.page} perPage={discList.perPage}
                onPage={discList.setPage} onPerPage={discList.setPerPage}
              />
            </TableContainer>
          )}
        </Box>
      )}

      {tab === 'tapes' && (
        <Box>
          {tapesLoading && <CircularProgress size={20} />}
          {tapesError && <Typography color="error">{tapesError}</Typography>}
          {!tapesLoading && !tapesError && tapes.length === 0 && (allTapes.length === 0 ? (
            <EmptyState
              title="No tapes yet"
              description="Add the VHS and Mini DV tapes you own so you can see which ones are digitized."
              action={<Button variant="contained" onClick={() => { setEditingTape(null); setTapeDialogOpen(true); }}>Add a tape</Button>}
            />
          ) : (
            <Typography color="text.secondary">
              {emptyNote('tapes', allTapes.length, 'No tapes match these filters.')}
            </Typography>
          ))}
          {tapes.length > 0 && phone && (
            <>
              <PhoneSortBar options={TAPE_SORT_OPTIONS} sortKey={tapeList.sortKey} direction={tapeList.direction} onSort={tapeList.toggleSort} />
              <TapeCards
                tapes={tapeList.pageItems}
                onEdit={(tape) => { setEditingTape(tape); setTapeDialogOpen(true); }}
                onDelete={setDeletingTape}
                onReturned={() => refetchTapes()}
              />
              <ListPagination
                total={tapeList.total} page={tapeList.page} perPage={tapeList.perPage}
                onPage={tapeList.setPage} onPerPage={tapeList.setPerPage}
              />
            </>
          )}
          {tapes.length > 0 && !phone && (
            <TableContainer component={Paper} variant="outlined">
              <Table size="small">
                <TableHead>
                  <TableRow>
                    <SortableHead label="Title" column="title" state={tapeList} />
                    <SortableHead label="Type" column="type" state={tapeList} />
                    <SortableHead label="Label" column="label" state={tapeList} />
                    <SortableHead label="Brand" column="brand" state={tapeList} />
                    <SortableHead label="Condition" column="condition" state={tapeList} />
                    <SortableHead label="Location" column="location" state={tapeList} />
                    <TableCell />
                    <TableCell align="right">Actions</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {tapeList.pageItems.map((tape) => (
                    <TableRow key={tape.id} hover>
                      <TableCell>
                        <Link href={`/discs/tapes/${tape.id}`}>{tape.title}</Link>
                      </TableCell>
                      <TableCell>
                        <Stack direction="row" spacing={0.5}>
                          {tape.tapeType && <Chip label={tape.tapeType.toUpperCase()} size="small" />}
                        </Stack>
                      </TableCell>
                      <TableCell sx={{ fontFamily: 'monospace' }}>{tape.tapeLabel ?? '—'}</TableCell>
                      <TableCell>{tape.brand ?? '—'}</TableCell>
                      <TableCell>
                        {tape.condition
                          ? <Chip label={tape.condition} size="small" variant="outlined" />
                          : '—'}
                      </TableCell>
                      <TableCell>{formatStorageLocation(tape) || '—'}</TableCell>
                      <TableCell>
                        <Stack direction="row" spacing={0.5}>
                          {!tape.linkedFileCount && (
                            <Chip label="Unripped" size="small" color="warning" variant="outlined" />
                          )}
                          <LoanChip item={tape} kind="tapes" onReturned={() => refetchTapes()} />
                        </Stack>
                      </TableCell>
                      <TableCell align="right">
                        <Tooltip title="Edit">
                          <IconButton size="small" onClick={() => { setEditingTape(tape); setTapeDialogOpen(true); }}>
                            <EditIcon fontSize="small" />
                          </IconButton>
                        </Tooltip>
                        <Tooltip title="Delete">
                          <IconButton size="small" color="error" onClick={() => setDeletingTape(tape)}>
                            <DeleteIcon fontSize="small" />
                          </IconButton>
                        </Tooltip>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              <ListPagination
                total={tapeList.total} page={tapeList.page} perPage={tapeList.perPage}
                onPage={tapeList.setPage} onPerPage={tapeList.setPerPage}
              />
            </TableContainer>
          )}
        </Box>
      )}

      <DiscEditDialog
        open={discDialogOpen}
        disc={editingDisc}
        onClose={() => setDiscDialogOpen(false)}
        onSaved={() => refetchDiscs()}
      />
      <QuickAddDiscs
        open={quickAddOpen}
        onClose={() => { setQuickAddOpen(false); refetchDiscs(); }}
        onAdded={() => undefined}
      />
      <TapeEditDialog
        open={tapeDialogOpen}
        tape={editingTape}
        onClose={() => setTapeDialogOpen(false)}
        onSaved={() => refetchTapes()}
      />
      <ConfirmDeleteDialog
        open={!!deletingDisc}
        title="Delete disc?"
        description={`"${deletingDisc?.title}" will be permanently removed from your catalog. Files linked to it are not deleted, just unlinked.`}
        onClose={() => setDeletingDisc(null)}
        onConfirm={async () => {
          if (deletingDisc) {
            await deleteDisc(deletingDisc.id);
            await refetchDiscs();
          }
        }}
      />
      <ConfirmDeleteDialog
        open={!!deletingTape}
        title="Delete tape?"
        description={`"${deletingTape?.title}" will be permanently removed from your catalog. Files linked to it are not deleted, just unlinked.`}
        onClose={() => setDeletingTape(null)}
        onConfirm={async () => {
          if (deletingTape) {
            await deleteTape(deletingTape.id);
            await refetchTapes();
          }
        }}
      />
    </PageContainer>
  );
}
