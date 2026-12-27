import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { WorkspaceArtifact } from '@amc/shared';
import { WorkspaceFileList } from '../components/mission-control/WorkspaceFiles';

const fixture = JSON.parse(readFileSync(join(__dirname, '../../../packages/shared/tests/fixtures/project-os.json'), 'utf-8'));
const noop = () => undefined;
const render = (import_notes: string[]): string => {
  const file: WorkspaceArtifact = { ...fixture.WorkspaceArtifact, import_notes };
  return renderToStaticMarkup(<WorkspaceFileList files={[file]} onPreview={noop} onDownload={noop} onApproval={noop} onRights={noop} onStartBrand={noop} />);
};

describe('warnings on a file that came from a package', () => {
  it('stay beside the button that asks for approval', () => {
    const html = render(['SENDER_REJECTED', 'SENDER_RIGHTS_EXPIRED']);
    expect(html).toContain('Package check: a reviewer rejected it in the sender’s project; its usage rights had expired in the sender’s project');
    expect(html).toContain('Ask for approval');
    expect(html).not.toContain('SENDER_');
  });
});

describe('a file made here', () => {
  it('shows no such warning', () => {
    expect(render([])).not.toContain('Package check');
  });
});
