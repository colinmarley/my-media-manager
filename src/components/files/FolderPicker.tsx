'use client';

/**
 * The one folder picker, for a folder on the backend's machine.
 *
 * FolderPickerDialog browses from the drive roots (or a starting folder) with a breadcrumb, an Up
 * button and a path that can be typed; FolderPathField is a path input with a Browse button that
 * opens it. Both share the browsing core in useFolderBrowser.
 */
import React, { useEffect, useId, useRef, useState } from 'react';
import {
  Alert,
  Box,
  Breadcrumbs,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Link,
  List,
  ListItem,
  ListItemButton,
  ListItemIcon,
  ListItemText,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import ArrowUpwardIcon from '@mui/icons-material/ArrowUpward';
import CheckIcon from '@mui/icons-material/Check';
import ComputerIcon from '@mui/icons-material/Computer';
import FolderIcon from '@mui/icons-material/Folder';
import NavigateNextIcon from '@mui/icons-material/NavigateNext';
import useFolderBrowser from '@/hooks/files/useFolderBrowser';
import { pathCrumbs } from '@/utils/folderPath';

export interface FolderPickerDialogProps {
  open: boolean;
  onClose: () => void;
  /** The folder chosen; the dialog closes itself after. */
  onSelect: (path: string) => void;
  /** Where browsing starts; the drive roots when empty. */
  initialPath?: string;
  title?: string;
  description?: string;
  selectLabel?: string;
}

export function FolderPickerDialog({
  open,
  onClose,
  onSelect,
  initialPath = '',
  title = 'Select Folder',
  description = 'Browse to a folder, or type its path.',
  selectLabel = 'Use This Folder',
}: FolderPickerDialogProps) {
  const browser = useFolderBrowser({ active: open, initialPath });
  const [typedPath, setTypedPath] = useState(initialPath);
  const listRef = useRef<HTMLUListElement | null>(null);
  const focusListAfterLoad = useRef(false);
  const titleId = useId();

  // The path field follows browsing; typing in it and pressing Enter (or Go) goes there.
  useEffect(() => setTypedPath(browser.path), [browser.path]);

  // Browsing from the list keeps the keyboard in the list: the first row of the new folder.
  useEffect(() => {
    if (browser.loading || !focusListAfterLoad.current) return;
    focusListAfterLoad.current = false;
    listRef.current?.querySelector<HTMLElement>('[role="button"], button')?.focus();
  }, [browser.loading, browser.entries]);

  const go = (path: string, fromList = false) => {
    focusListAfterLoad.current = fromList;
    browser.navigate(path);
  };

  const typedDiffers = typedPath.trim() !== browser.path;
  const choose = () => {
    onSelect(browser.path);
    onClose();
  };

  const crumbs = pathCrumbs(browser.path);

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth aria-labelledby={titleId}>
      <DialogTitle id={titleId}>
        {title}
        <Typography variant="body2" color="text.secondary">{description}</Typography>
      </DialogTitle>
      <DialogContent>
        <Stack spacing={1.5} sx={{ pt: 0.5 }}>
          <Stack direction="row" spacing={1} alignItems="flex-start">
            <TextField
              fullWidth
              size="small"
              label="Folder path"
              value={typedPath}
              placeholder="Type a path, or browse below"
              onChange={(event) => setTypedPath(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter') {
                  event.preventDefault();
                  if (typedDiffers) go(typedPath);
                }
              }}
            />
            <Button variant="outlined" onClick={() => go(typedPath)} disabled={!typedDiffers} sx={{ minHeight: 40 }}>
              Go
            </Button>
          </Stack>

          <Stack direction="row" spacing={1} alignItems="center" sx={{ minHeight: 32 }}>
            <Button
              size="small"
              variant="outlined"
              startIcon={<ArrowUpwardIcon />}
              onClick={() => { focusListAfterLoad.current = true; browser.goUp(); }}
              disabled={browser.atRoots}
            >
              Up
            </Button>
            <Breadcrumbs aria-label="Current folder" separator={<NavigateNextIcon fontSize="small" />} maxItems={6}>
              <Link
                component="button"
                type="button"
                variant="body2"
                onClick={() => go('')}
                sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}
                aria-current={browser.atRoots ? 'location' : undefined}
              >
                <ComputerIcon fontSize="small" />
                Drives
              </Link>
              {crumbs.map((crumb, index) => {
                const last = index === crumbs.length - 1;
                return (
                  <Link
                    key={crumb.path}
                    component="button"
                    type="button"
                    variant="body2"
                    onClick={() => go(crumb.path)}
                    color={last ? 'text.primary' : 'inherit'}
                    sx={{ fontWeight: last ? 600 : 400 }}
                    aria-current={last ? 'location' : undefined}
                  >
                    {crumb.name}
                  </Link>
                );
              })}
            </Breadcrumbs>
          </Stack>

          {browser.error && (
            <Alert severity="error" action={<Button color="inherit" size="small" onClick={browser.reload}>Retry</Button>}>
              {browser.error}
            </Alert>
          )}

          <Box
            aria-busy={browser.loading}
            sx={{ border: 1, borderColor: 'divider', borderRadius: 1, height: 360, overflow: 'auto' }}
          >
            {browser.loading ? (
              <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '100%' }}>
                <CircularProgress aria-label="Loading folders" />
              </Box>
            ) : browser.entries.length === 0 ? (
              !browser.error && (
                <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '100%', px: 2 }}>
                  <Typography color="text.secondary" textAlign="center">
                    {browser.atRoots ? 'No drives found. Type a path above.' : 'No subfolders here. You can still use this folder.'}
                  </Typography>
                </Box>
              )
            ) : (
              <List dense disablePadding ref={listRef} aria-label={browser.atRoots ? 'Drives' : 'Subfolders'}>
                {browser.entries.map((entry) => (
                  <ListItem key={entry.path} disablePadding>
                    <ListItemButton onClick={() => go(entry.path, true)}>
                      <ListItemIcon sx={{ minWidth: 36 }}>
                        <FolderIcon color="primary" fontSize="small" />
                      </ListItemIcon>
                      <ListItemText
                        primary={entry.name}
                        secondary={entry.path}
                        secondaryTypographyProps={{ sx: { fontSize: '0.75rem', fontFamily: 'monospace' } }}
                      />
                    </ListItemButton>
                  </ListItem>
                ))}
              </List>
            )}
          </Box>

          {browser.path && (
            <Box sx={{ p: 1.5, bgcolor: 'background.default', borderRadius: 1 }}>
              <Typography variant="caption" color="text.secondary">Selected folder</Typography>
              <Typography variant="body2" sx={{ fontFamily: 'monospace', wordBreak: 'break-all' }}>
                {browser.path}
              </Typography>
            </Box>
          )}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" onClick={choose} disabled={!browser.path} startIcon={<CheckIcon />}>
          {selectLabel}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

export interface FolderPathFieldProps {
  label: string;
  value: string;
  onChange: (path: string) => void;
  helperText?: React.ReactNode;
  placeholder?: string;
  size?: 'small' | 'medium';
  fullWidth?: boolean;
  /** Where Browse starts when the field is empty; the drive roots otherwise. */
  browseFrom?: string;
  pickerTitle?: string;
  disabled?: boolean;
}

/** A folder path that can be typed or picked with Browse. */
export function FolderPathField({
  label,
  value,
  onChange,
  helperText,
  placeholder,
  size = 'small',
  fullWidth = true,
  browseFrom = '',
  pickerTitle,
  disabled,
}: FolderPathFieldProps) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Stack direction="row" spacing={1} alignItems="flex-start" sx={{ width: fullWidth ? '100%' : undefined }}>
        <TextField
          label={label}
          size={size}
          fullWidth={fullWidth}
          value={value}
          placeholder={placeholder}
          helperText={helperText}
          disabled={disabled}
          onChange={(event) => onChange(event.target.value)}
        />
        <Button
          variant="outlined"
          onClick={() => setOpen(true)}
          disabled={disabled}
          aria-label={`Browse for ${label}`}
          sx={{ minHeight: size === 'small' ? 40 : 56, flexShrink: 0 }}
        >
          Browse
        </Button>
      </Stack>
      <FolderPickerDialog
        open={open}
        onClose={() => setOpen(false)}
        onSelect={onChange}
        initialPath={value.trim() || browseFrom}
        title={pickerTitle ?? `Choose the ${label.toLowerCase()}`}
      />
    </>
  );
}

export default FolderPickerDialog;
