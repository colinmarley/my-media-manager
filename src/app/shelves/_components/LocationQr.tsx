'use client';

import React, { useEffect, useState } from 'react';
import { Box } from '@mui/material';
import QRCode from 'qrcode';

import { locationQrText } from '@/service/catalog/StorageLocationService';
import { StorageType } from '@/types/catalog/Common.type';

/**
 * The QR code of a box or binder, black on white so it prints and scans whatever the theme.
 * It holds the same text the mobile app's label scanner reads.
 */
export default function LocationQr({ storageType, storageId, size = 132 }: { storageType: StorageType; storageId: string; size?: number }) {
  const [svg, setSvg] = useState('');

  useEffect(() => {
    let cancelled = false;
    QRCode.toString(locationQrText(storageType, storageId), { type: 'svg', margin: 1, errorCorrectionLevel: 'M' })
      .then((markup) => {
        if (!cancelled) setSvg(markup);
      })
      .catch(() => {
        if (!cancelled) setSvg('');
      });
    return () => {
      cancelled = true;
    };
  }, [storageType, storageId]);

  return (
    <Box
      role="img"
      aria-label={`QR code for ${storageType} ${storageId}`}
      sx={{ width: size, height: size, bgcolor: '#fff', lineHeight: 0, '& svg': { width: '100%', height: '100%', display: 'block' } }}
      // The markup comes from the QR library for our own text, never from user HTML.
      dangerouslySetInnerHTML={{ __html: svg }}
    />
  );
}
