import React, { useState } from 'react';
import Link from 'next/link';
import { Divider, IconButton, ListItemIcon, ListItemText, Menu, MenuItem, Tooltip } from '@mui/material';
import { KeyOutlined, LockOutlined, Logout } from '@mui/icons-material';
import { useRouter } from 'next/navigation';
import useAuthenticationStore from '../../store/useAuthenticationStore';
import { text } from '@/theme/tokens';

export const CHANGE_PASSPHRASE_HREF = '/settings?tab=security';

/**
 * The top bar's sign-in menu. The app has one shared passphrase, not user accounts, so this is
 * a lock, not an avatar: Change passphrase, Sign out, and the app version.
 */
const ProfileAccess = () => {
  const { logout } = useAuthenticationStore();
  const router = useRouter();
  const [anchorEl, setAnchorEl] = useState<null | HTMLElement>(null);
  const open = Boolean(anchorEl);
  // Set at build time (next.config.mjs); empty when the build did not say.
  const version = process.env.NEXT_PUBLIC_APP_VERSION ?? '';

  const handleLogoutClick = async () => {
    setAnchorEl(null);
    await logout();
    router.push('/login');
  };

  return (
    <>
      <Tooltip title="Passphrase and sign out">
        <IconButton
          onClick={(event) => setAnchorEl(event.currentTarget)}
          aria-label="Passphrase and sign out"
          aria-haspopup="menu"
          aria-expanded={open}
          size="small"
          sx={{ color: text.secondary }}
        >
          <LockOutlined fontSize="small" />
        </IconButton>
      </Tooltip>
      <Menu
        anchorEl={anchorEl}
        open={open}
        onClose={() => setAnchorEl(null)}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}
        transformOrigin={{ vertical: 'top', horizontal: 'right' }}
      >
        <MenuItem component={Link} href={CHANGE_PASSPHRASE_HREF} onClick={() => setAnchorEl(null)}>
          <ListItemIcon><KeyOutlined fontSize="small" /></ListItemIcon>
          Change passphrase
        </MenuItem>
        <MenuItem onClick={handleLogoutClick}>
          <ListItemIcon><Logout fontSize="small" /></ListItemIcon>
          Sign out
        </MenuItem>
        {version && <Divider />}
        {version && (
          <MenuItem disabled dense>
            <ListItemText
              primary={`Version ${version}`}
              slotProps={{ primary: { variant: 'caption', color: 'text.secondary' } }}
            />
          </MenuItem>
        )}
      </Menu>
    </>
  );
};

export default ProfileAccess;
