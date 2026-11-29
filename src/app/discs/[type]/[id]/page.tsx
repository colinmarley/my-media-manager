'use client';

import React, { useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { useParams, useRouter } from 'next/navigation';
import {
  Alert, Box, Button, Chip, CircularProgress, Divider, IconButton, Paper, Stack,
  Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Tooltip, Typography,
} from '@mui/material';
import EditIcon from '@mui/icons-material/Edit';
import DeleteIcon from '@mui/icons-material/Delete';
import LinkOffIcon from '@mui/icons-material/LinkOff';
import AddLinkIcon from '@mui/icons-material/AddLink';
import { api } from '@/service/api/apiClient';
import { CatalogDisc, CatalogRelease } from '@/types/catalog/Disc.type';
import { CatalogTape } from '@/types/catalog/Tape.type';
import { deleteDisc, getRelease } from '@/service/catalog/DiscCatalogService';
import { deleteTape } from '@/service/catalog/TapeCatalogService';
import { disconnectFile } from '@/service/catalog/MediaFileLinkService';
import PageHeader, { PageContainer } from '@/components/ui/PageHeader';
import FileTechChips from '@/components/ui/FileTechChips';
import { fileKindLabel, qualityLabel } from '@/service/library/mediaFileModel';
import { MediaFile } from '@/types/library/MediaFile.type';
import { useNotify } from '@/context/NotificationContext';
import { markReturned } from '@/service/catalog/LoanService';
import { currentLoan } from '@/utils/loanUtils';
import { formatStorageLocation } from '@/utils/storageLocation';
import DiscEditDialog from '../../_components/DiscEditDialog';
import TapeEditDialog from '../../_components/TapeEditDialog';
import ConfirmDeleteDialog from '../../_components/ConfirmDeleteDialog';
import ConnectFileDialog from '../../_components/ConnectFileDialog';
import DiscRipStatusPanel from '../../_components/DiscRipStatusPanel';
import LinkedTitlesSection from '../../_components/LinkedTitlesSection';
import LoanHistory from '../../_components/LoanHistory';
import { formatBytes } from '@/utils/format';

function boxDiscLabel(d: CatalogDisc): string {
  return d.discNumber != null ? `Disc ${d.discNumber}` : d.title;
}

function formatSize(bytes: number | null): string {
  return formatBytes(bytes, { precision: 'video' });
}

export default function PhysicalMediaDetailPage() {
  const params = useParams<{ type: string; id: string }>();
  const router = useRouter();
  const mediaKind = params.type === 'tapes' ? 'tapes' : 'discs';
  const isTape = mediaKind === 'tapes';
  const id = params.id;

  const [item, setItem] = useState<CatalogDisc | CatalogTape | null>(null);
  const [files, setFiles] = useState<MediaFile[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const [editOpen, setEditOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [connectOpen, setConnectOpen] = useState(false);
  const [disconnectingId, setDisconnectingId] = useState<string | null>(null);
  const [disconnectError, setDisconnectError] = useState('');
  const notify = useNotify();
  const [returning, setReturning] = useState(false);
  // Bumped after each load so the loan list is read again with the record.
  const [loanVersion, setLoanVersion] = useState(0);

  const load = useCallback(() => {
    setLoading(true);
    setError('');
    setLoanVersion((n) => n + 1);
    return Promise.all([
      api.get<CatalogDisc | CatalogTape>(`/api/catalog/${mediaKind}/${id}`),
      api.get<MediaFile[]>(`/api/catalog/${mediaKind}/${id}/files`),
    ])
      .then(([itemData, filesData]) => {
        setItem(itemData);
        setFiles(filesData);
      })
      .catch((e: unknown) => {
        setError(e instanceof Error ? e.message : 'Failed to load');
      })
      .finally(() => {
        setLoading(false);
      });
  }, [mediaKind, id]);

  useEffect(() => {
    let cancelled = false;
    load().then(() => {
      if (cancelled) return;
    });
    return () => { cancelled = true; };
  }, [load]);

  // The box set this disc is in, with its other discs. A loose disc has no
  // setId; its automatic one-disc wrapper is not shown as a box.
  const [box, setBox] = useState<CatalogRelease | null>(null);
  const boxId = !isTape ? (item as CatalogDisc | null)?.setId ?? null : null;
  useEffect(() => {
    setBox(null);
    if (!boxId) return;
    let cancelled = false;
    getRelease(boxId).then((release) => {
      if (!cancelled && release && release.packaging !== 'loose') setBox(release);
    });
    return () => { cancelled = true; };
  }, [boxId, item]);
  const boxDiscs = [...(box?.discs ?? [])].sort((a, b) => (a.discNumber ?? 999) - (b.discNumber ?? 999));
  const boxSize = box ? Math.max(box.expectedDiscCount ?? 0, boxDiscs.length) : 0;

  const handleDisconnect = async (fileId: string) => {
    setDisconnectingId(fileId);
    setDisconnectError('');
    try {
      await disconnectFile(fileId, isTape ? 'tape' : 'disc');
      await load();
    } catch (e: unknown) {
      setDisconnectError(e instanceof Error ? e.message : 'Failed to disconnect file');
    } finally {
      setDisconnectingId(null);
    }
  };

  if (loading) return <Box sx={{ p: 3 }}><CircularProgress size={24} /></Box>;
  if (error) return <Box sx={{ p: 3 }}><Alert severity="error">{error}</Alert></Box>;
  if (!item) return <Box sx={{ p: 3 }}><Alert severity="warning">Not found</Alert></Box>;

  const tape = isTape ? (item as CatalogTape) : null;
  const disc = !isTape ? (item as CatalogDisc) : null;
  const loan = currentLoan(item);

  const giveBack = async () => {
    if (!loan) return;
    setReturning(true);
    try {
      await markReturned(mediaKind, id);
      notify(`"${item.title}" is back from ${loan.lentTo}.`, 'success');
      await load();
    } catch (e: unknown) {
      notify(e instanceof Error ? e.message : 'Could not mark it returned.', 'error');
    } finally {
      setReturning(false);
    }
  };

  return (
    <PageContainer maxWidth={1100}>
      <PageHeader
        title={item.title}
        subtitle={isTape ? 'Physical tape' : 'Physical disc'}
        actions={
          <>
            <Button startIcon={<EditIcon />} onClick={() => setEditOpen(true)}>Edit</Button>
            <Button startIcon={<DeleteIcon />} color="error" onClick={() => setDeleteOpen(true)}>Delete</Button>
          </>
        }
      />

      {loan && (
        <Alert
          severity="info" sx={{ mb: 3 }}
          action={<Button color="inherit" size="small" onClick={giveBack} disabled={returning}>Mark returned</Button>}
        >
          Lent to {loan.lentTo}{loan.since ? ` since ${loan.since}` : ''}
        </Alert>
      )}

      <Paper variant="outlined" sx={{ p: 2, mb: 3 }}>
        <Typography variant="subtitle2" sx={{ mb: 1.5 }}>Details</Typography>
        <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
          {disc && disc.format && <Chip label={`Format: ${disc.format}`} size="small" variant="outlined" />}
          {disc && disc.regionCode && <Chip label={`Region: ${disc.regionCode}`} size="small" variant="outlined" />}
          {disc && disc.condition && <Chip label={`Condition: ${disc.condition}`} size="small" variant="outlined" />}
          {disc && disc.barcode && <Chip label={`Barcode: ${disc.barcode}`} size="small" variant="outlined" />}
          {disc && disc.discNumber != null && <Chip label={`Disc #${disc.discNumber}`} size="small" variant="outlined" />}
          {disc && disc.language && <Chip label={`Language: ${disc.language}`} size="small" variant="outlined" />}
          {disc && (disc.isPartOfSet || boxSize > 1) && <Chip label="Part of a set" size="small" color="info" variant="outlined" />}
          {disc && disc.isRentalDisc && <Chip label="Rental disc" size="small" color="warning" variant="outlined" />}

          {tape && tape.tapeType && <Chip label={`Type: ${tape.tapeType.toUpperCase()}`} size="small" variant="outlined" />}
          {tape && tape.tapeLabel && <Chip label={`Label: ${tape.tapeLabel}`} size="small" variant="outlined" />}
          {tape && tape.brand && <Chip label={`Brand: ${tape.brand}`} size="small" variant="outlined" />}
          {tape && tape.condition && <Chip label={`Condition: ${tape.condition}`} size="small" variant="outlined" />}
          {tape && tape.recordingSpeed && <Chip label={`Speed: ${tape.recordingSpeed.toUpperCase()}`} size="small" variant="outlined" />}

          {formatStorageLocation(item) && (
            <Chip label={`Location: ${formatStorageLocation(item)}`} size="small" color="primary" variant="outlined" />
          )}
        </Stack>
        {disc && box && (
          <>
            <Divider sx={{ my: 1.5 }} />
            <Typography variant="body2" sx={{ mb: 1 }}>
              Box set: <strong>{box.title}</strong>
              {disc.discNumber != null && ` · Disc ${disc.discNumber}${boxSize ? ` of ${boxSize}` : ''}`}
            </Typography>
            <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
              {boxDiscs.map((d) => (
                d.id === disc.id
                  ? <Chip key={d.id} label={boxDiscLabel(d)} size="small" color="info" />
                  : (
                    <Chip
                      key={d.id} label={boxDiscLabel(d)} size="small" variant="outlined" clickable
                      onClick={() => router.push(`/discs/discs/${d.id}`)}
                    />
                  )
              ))}
            </Stack>
          </>
        )}
        {disc && (disc.releaseId || disc.setId) && (
          <Box sx={{ mt: 1.5 }}>
            <Button size="small" component={Link} href={`/discs/sets/${encodeURIComponent((disc.releaseId || disc.setId) as string)}`}>
              {box ? 'What this box set should give you' : 'Find files from this disc'}
            </Button>
          </Box>
        )}
        {tape?.labelNotes && (
          <>
            <Divider sx={{ my: 1.5 }} />
            <Typography variant="body2" color="text.secondary">{tape.labelNotes}</Typography>
          </>
        )}
      </Paper>

      <LoanHistory kind={mediaKind} id={id} version={loanVersion} />

      <LinkedTitlesSection kind={isTape ? 'tape' : 'disc'} id={id} />

      {disc && <DiscRipStatusPanel discId={id} />}

      <Stack direction="row" justifyContent="space-between" alignItems="center" sx={{ mb: 1.5 }}>
        <Typography variant="subtitle2">
          Connected Files ({files.length})
        </Typography>
        <Button size="small" startIcon={<AddLinkIcon />} onClick={() => setConnectOpen(true)}>
          Connect a file
        </Button>
      </Stack>

      {disconnectError && <Alert severity="error" sx={{ mb: 1.5 }}>{disconnectError}</Alert>}

      {files.length === 0 ? (
        <Typography variant="body2" color="text.secondary">
          No files connected yet. Files get connected automatically when ripped/digitized with this
          {isTape ? ' tape' : ' disc'} selected, or click &ldquo;Connect a file&rdquo; above to link one manually.
        </Typography>
      ) : (
        <TableContainer component={Paper} variant="outlined">
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell>File</TableCell>
                <TableCell>Type</TableCell>
                <TableCell>Quality</TableCell>
                <TableCell>Size</TableCell>
                <TableCell>Status</TableCell>
                <TableCell align="right">Actions</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {files.map((f) => (
                <TableRow key={f.id} hover>
                  <TableCell>
                    <Typography variant="body2">{f.fileName}</Typography>
                    <Typography variant="caption" color="text.secondary" sx={{ wordBreak: 'break-all' }}>
                      {f.targetPath ?? f.filePath}
                    </Typography>
                  </TableCell>
                  <TableCell>{fileKindLabel(f)}</TableCell>
                  <TableCell>
                    <Typography variant="body2" sx={{ whiteSpace: 'nowrap' }}>{qualityLabel(f) ?? '—'}</Typography>
                    <FileTechChips {...f} />
                  </TableCell>
                  <TableCell>{formatSize(f.fileSize)}</TableCell>
                  <TableCell>
                    <Chip
                      label={f.organizationStatus ?? f.assignmentStatus ?? 'unknown'}
                      size="small"
                      variant="outlined"
                    />
                  </TableCell>
                  <TableCell align="right">
                    <Tooltip title="Disconnect from this item">
                      <span>
                        <IconButton
                          size="small"
                          onClick={() => handleDisconnect(f.id)}
                          disabled={disconnectingId === f.id}
                        >
                          {disconnectingId === f.id
                            ? <CircularProgress size={16} />
                            : <LinkOffIcon fontSize="small" />}
                        </IconButton>
                      </span>
                    </Tooltip>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      )}

      {disc && (
        <DiscEditDialog
          open={editOpen}
          disc={disc}
          onClose={() => setEditOpen(false)}
          onSaved={() => load()}
        />
      )}
      {tape && (
        <TapeEditDialog
          open={editOpen}
          tape={tape}
          onClose={() => setEditOpen(false)}
          onSaved={() => load()}
        />
      )}
      <ConfirmDeleteDialog
        open={deleteOpen}
        title={`Delete ${isTape ? 'tape' : 'disc'}?`}
        description={`"${item.title}" will be permanently removed from your catalog. Connected files are not deleted, just disconnected.`}
        onClose={() => setDeleteOpen(false)}
        onConfirm={async () => {
          if (isTape) {
            await deleteTape(id);
          } else {
            await deleteDisc(id);
          }
          router.push('/discs');
        }}
      />
      <ConnectFileDialog
        open={connectOpen}
        kind={isTape ? 'tape' : 'disc'}
        targetId={id}
        onClose={() => setConnectOpen(false)}
        onConnected={() => load()}
      />
    </PageContainer>
  );
}
