"use client";

import { useEffect, useState } from 'react';
import { fetchPreview } from '../../lib/api/avic';
import { ErrorNote, Skeleton } from '../agency/ui';

/** A stored preview. A PNG rendered by the server's isolated Chromium; the SVG source itself is never injected into the page. */
export function AssetImage({ projectId, assetId, version, alt, width, height }:
  { projectId: string; assetId: string; version: string; alt: string; width: number; height: number }) {
  const [url, setUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let disposed = false;
    let made: string | null = null;
    setUrl(null); setError(null);
    fetchPreview(projectId, assetId)
      .then(({ blob }) => { if (disposed) return; made = URL.createObjectURL(blob); setUrl(made); })
      .catch(() => { if (!disposed) setError('Preview unavailable.'); });
    return () => { disposed = true; if (made) URL.revokeObjectURL(made); };
  }, [projectId, assetId, version]);
  if (error) return <ErrorNote error={error} />;
  if (!url) return <Skeleton lines={6} />;
  return <img src={url} alt={alt} width={width} height={height} className="h-auto w-full max-w-md rounded-md border border-line" />;
}
