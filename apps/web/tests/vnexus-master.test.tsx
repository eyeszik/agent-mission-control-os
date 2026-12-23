import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { IDENTITY, MasterLine } from '../components/mission-control/vnexus/ProductionAreas';

const line = (b: Parameters<typeof MasterLine>[0]['binding']) => renderToStaticMarkup(<MasterLine binding={b} />);

describe('where the logo came from', () => {
  it('names the approved logo and the direction it was selected from', () => {
    const html = line({ status: 'BOUND', detail: 'd', sha256: 'abcdef0123456789', direction: { intent_id: 'vdi-1', candidate_id: 'vdc-2' } });
    expect(html).toContain('approved logo');
    expect(html).toContain('vdc-2');
  });
  it('does not claim a direction when the logo was pinned by hand', () => {
    const html = line({ status: 'BOUND', detail: 'd', sha256: 'abcdef0123456789', direction: null });
    expect(html).toContain('no recorded direction');
  });
  it('says the built-in mark was used when no logo is approved', () => {
    expect(line({ status: 'NONE', detail: 'd' })).toContain('built-in mark');
  });
  it('shows why an approved logo could not be used', () => {
    expect(line({ status: 'MISMATCH', detail: 'bytes differ' })).toContain('bytes differ');
  });
  it('offers the logo variants', () => expect(IDENTITY).toContain('logo_variants'));
});
