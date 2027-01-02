"use client";

import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import { AgencyShell } from '../../components/agency/AgencyShell';
import { readSession } from '../../lib/auth/session';
import { signInAddress } from '../../lib/auth/returnTo';
import { usesSupabaseAuth } from '../../lib/config';
import { useAgencyStore } from '../../lib/stores/agencyStore';

// Direct link to the Repair Center, with the same session guard as /agency; the API enforces auth regardless.
// ?project= and ?repair= reopen what was being read, so a reload does not lose the place.
export default function RepairsPage() {
  const router = useRouter();
  const openRepair = useAgencyStore((s) => s.openRepair);
  const [ready, setReady] = useState(false);
  useEffect(() => {
    if (usesSupabaseAuth() && !readSession()) { router.replace(signInAddress()); return; }
    const asked = new URLSearchParams(window.location.search);
    const project = asked.get('project');
    if (project) openRepair(project, asked.get('repair'));
    setReady(true);
  }, [router, openRepair]);
  if (!ready) return <main className="grid min-h-[100dvh] place-items-center text-sm text-fg">Checking session…</main>;
  return <AgencyShell initialSection="repairs" />;
}
