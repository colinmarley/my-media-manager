'use client';

import React from 'react';
import Link from 'next/link';
import { Box, Button, IconButton, Link as MuiLink, Typography } from '@mui/material';
import { alpha } from '@mui/material/styles';
import { Menu as MenuIcon } from '@mui/icons-material';
import ProfileAccess from '@/app/_components/ProfileAccess';
import GlobalSearch from './GlobalSearch';
import useAuthenticationStore from '@/store/useAuthenticationStore';
import { borders, layout, surfaces, text } from '@/theme/tokens';

export interface TopBarProps {
  /** Group the current page sits in ("Library"); omitted for Home. */
  section?: string | null;
  /** When set, the section is a link back (e.g. "Titles" on a title's page). */
  sectionHref?: string | null;
  title: string;
  showMenuButton: boolean;
  onOpenMenu: () => void;
}

const TopBar: React.FC<TopBarProps> = ({ section, sectionHref, title, showMenuButton, onOpenMenu }) => {
  const { authenticated, sessionChecked } = useAuthenticationStore();

  return (
    <Box
      component="header"
      sx={{
        position: 'sticky',
        top: 0,
        zIndex: (theme) => theme.zIndex.appBar,
        height: layout.topBarHeight,
        display: 'flex',
        alignItems: 'center',
        gap: 1,
        px: layout.pageGutter,
        bgcolor: alpha(surfaces.canvas, 0.82),
        backdropFilter: 'saturate(140%) blur(10px)',
        borderBottom: `1px solid ${borders.subtle}`,
      }}
    >
      {showMenuButton && (
        <IconButton edge="start" onClick={onOpenMenu} aria-label="Open navigation" sx={{ color: text.secondary }}>
          <MenuIcon />
        </IconButton>
      )}
      <Box sx={{ minWidth: 0, flex: 1, display: 'flex', alignItems: 'baseline', gap: 1 }}>
        {section && (
          <>
            {sectionHref ? (
              <MuiLink component={Link} href={sectionHref} variant="body2" color="text.secondary" underline="hover" noWrap>
                {section}
              </MuiLink>
            ) : (
              <Typography variant="body2" color="text.secondary" noWrap>{section}</Typography>
            )}
            <Typography variant="body2" color="text.disabled" aria-hidden>/</Typography>
          </>
        )}
        <Typography variant="body2" component="p" noWrap sx={{ fontWeight: 500 }} data-testid="shell-page-title">
          {title}
        </Typography>
      </Box>
      {authenticated && <GlobalSearch />}
      {authenticated ? (
        <ProfileAccess />
      ) : sessionChecked === false ? null : (
        <Button component={Link} href="/login" variant="outlined" size="small">
          Sign In
        </Button>
      )}
    </Box>
  );
};

export default TopBar;
