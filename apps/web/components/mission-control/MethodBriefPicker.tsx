"use client";

import { useEffect, useState } from 'react';
import type { MarketingBriefSummary, MethodGuidanceRecord } from '@amc/shared';
import { getMethodCatalog, listMethodBriefs } from '../../lib/api/marketing';
import { getLogger } from '../../lib/logger';
import { guidanceLabel } from '../../lib/marketing/status';

// The API accepts at most this many briefs per run (pipeline.MAX_BRIEFS).
const MAX_BRIEFS = 4;

interface PickerProps {
  projectId: string;
  selected: readonly string[];
  disabled: boolean;
  onChange: (ids: string[]) => void;
}

function useGuidableBriefs(projectId: string) {
  const [briefs, setBriefs] = useState<MarketingBriefSummary[]>([]);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let current = true;
    Promise.all([getMethodCatalog(projectId), listMethodBriefs(projectId)])
      .then(([catalog, list]) => {
        if (current) setBriefs(list.briefs.filter((b) => catalog.guidable_roles.includes(b.role_id)));
      })
      .catch((err: unknown) => {
        getLogger().error('Failed to load method briefs', { err });
        if (current) setFailed(true);
      });
    return () => {
      current = false;
    };
  }, [projectId]);
  return { briefs, failed };
}

/** Saved marketing method briefs a run may follow. Renders nothing when there are none. */
export function MethodBriefPicker({ projectId, selected, disabled, onChange }: PickerProps) {
  const { briefs, failed } = useGuidableBriefs(projectId);
  if (failed) return <p className="text-xs text-fg-muted">Method briefs could not be loaded; the run will use none.</p>;
  if (briefs.length === 0) return null;

  const toggle = (id: string, on: boolean) =>
    onChange(on ? [...selected, id] : selected.filter((other) => other !== id));

  return (
    <fieldset disabled={disabled} className="flex flex-col gap-2 border border-line rounded-sm px-3 py-2">
      <legend className="text-xs text-fg-muted">Marketing method briefs (optional)</legend>
      {briefs.map((brief) => (
        <label key={brief.artifact_id} className="flex items-start gap-2 text-xs text-fg">
          <input
            type="checkbox"
            checked={selected.includes(brief.artifact_id)}
            disabled={!selected.includes(brief.artifact_id) && selected.length >= MAX_BRIEFS}
            onChange={(event) => toggle(brief.artifact_id, event.target.checked)}
          />
          <span className="min-w-0">
            {brief.method_ids.join(', ')} · {brief.role_id.replaceAll('_', ' ')}
            <span className="block text-fg-muted truncate">{brief.objective}</span>
          </span>
        </label>
      ))}
    </fieldset>
  );
}

export function MethodGuidanceResult({ records }: { records: readonly MethodGuidanceRecord[] }) {
  if (records.length === 0) return null;
  return (
    <ul role="status" aria-label="Method guidance" className="text-xs text-fg border border-line rounded-sm px-3 py-2">
      {records.map((r) => (
        <li key={`${r.stage}-${r.brief_artifact_id}-${r.method_id}`}>
          {r.stage.replaceAll('_', ' ')}: {r.method_id} — {guidanceLabel(r.status)}
        </li>
      ))}
    </ul>
  );
}
