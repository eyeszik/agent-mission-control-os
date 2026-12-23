"use client";

import { useState } from 'react';
import { BrandWebsiteMappingSchema, type BrandSiteRequest } from '@amc/shared';
import { compileFromBrand } from '../../lib/api/ucpo';
import { listBrands } from '../../lib/api/vnexus';
import { Button, Card, Empty, ErrorNote, Field, RunnerOutput, Skeleton, inputClass, useLoad, useRunner } from '../agency/ui';

type Brand = Awaited<ReturnType<typeof listBrands>>[number];
type Mapping = BrandSiteRequest['mapping'];

/** The server only lets a site use a brand its own project owns. */
export const ownBrands = (brands: Brand[], projectId: string): Brand[] => brands.filter((b) => b.owner_project_id === projectId);

/** The mapping, or the first reason it can't be sent. The server checks it again. */
export function checkMapping(text: string): { mapping: Mapping | null; problem: string | null } {
  if (!text.trim()) return { mapping: null, problem: 'Paste a brand mapping (see sample_ucpo_brand_mapping.json).' };
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch (err) {
    return { mapping: null, problem: `The mapping is not valid JSON: ${err instanceof Error ? err.message : 'unreadable'}` };
  }
  const parsed = BrandWebsiteMappingSchema.safeParse(data);
  if (parsed.success) return { mapping: parsed.data, problem: null };
  const { path, message } = parsed.error.issues[0];
  return { mapping: null, problem: `The mapping can't be used: ${path.join('.') || 'top level'}: ${message}` };
}

export function BrandChoice({ brands, value, onChange }: { brands: Brand[]; value: string; onChange: (id: string) => void }) {
  if (!brands.length) return <Empty title="This project owns no brand">Create one in Studio (VNEXUS Studio) and have it approved first. A site can only use a brand its own project owns.</Empty>;
  return (
    <Field label="Brand" htmlFor="ucpo-brand">
      <select id="ucpo-brand" className={inputClass} value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">Choose a brand</option>
        {brands.map((b) => <option key={b.brand_id} value={b.brand_id}>{b.display_name}</option>)}
      </select>
    </Field>
  );
}

/** Makes a site, or makes it again, from the brand version that is approved now. */
export function BrandSiteIntake({ projectId, onCompiled }: { projectId: string; onCompiled: (siteId: string) => void }) {
  const runner = useRunner();
  const brands = useLoad(() => listBrands(), []);
  const [siteId, setSiteId] = useState('');
  const [brandId, setBrandId] = useState('');
  const [text, setText] = useState('');
  const own = brands.data ? ownBrands(brands.data, projectId) : [];
  const { mapping, problem } = checkMapping(text);
  const reason = !brandId ? 'Choose a brand.'
    : !/^[a-z0-9][a-z0-9-]{0,39}$/.test(siteId) ? 'Enter a lowercase site id (letters, digits, hyphens).' : problem;
  const submit = () => runner.run('Compile from brand', async () => {
    if (!mapping) return problem ?? undefined;
    const made = await compileFromBrand(projectId, { site_id: siteId, brand_id: brandId, mapping });
    onCompiled(made.site.site_id);
    return `Compiled from ${made.brand.layers.length} approved brand layer(s); ${made.brand.unmapped_keys.length} approved values are not used on this site. Build queued.`;
  });
  return (
    <Card title="Site from an approved brand" id="ucpo-brand-intake"
      description="Words, colours, typefaces and logo come from the approved brand. The mapping only says which approved text goes where. Use the same site id to make a site again after the brand changes.">
      {brands.error && <ErrorNote error={brands.error} onRetry={brands.reload} />}
      {!brands.data && !brands.error && <Skeleton lines={3} />}
      {brands.data && <BrandChoice brands={own} value={brandId} onChange={setBrandId} />}
      {own.length > 0 && (
        <>
          <Field label="Site id for this brand" htmlFor="ucpo-brand-site-id">
            <input id="ucpo-brand-site-id" className={inputClass} value={siteId} onChange={(e) => setSiteId(e.target.value.trim())} maxLength={40} />
          </Field>
          <Field label="Brand mapping (JSON)" htmlFor="ucpo-brand-mapping">
            <textarea id="ucpo-brand-mapping" className={`${inputClass} min-h-48 font-mono text-xs`} value={text}
              onChange={(e) => setText(e.target.value)} spellCheck={false} />
          </Field>
          <div className="flex flex-wrap items-center gap-3">
            <Button variant="primary" disabled={runner.busy || reason !== null} onClick={() => void submit()}>Compile from brand</Button>
            {reason && <span className="text-sm text-fg" role="note">{reason}</span>}
          </div>
        </>
      )}
      <RunnerOutput message={runner.message} error={runner.error} />
    </Card>
  );
}
