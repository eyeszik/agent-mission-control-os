import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { resultFor, useLoad } from '../components/agency/ui';

const loaded = { deps: ['project-a', null], data: ['a-1'], error: null };

describe('useLoad results', () => {
  it('keeps the same object while the dependencies are unchanged, so a reload does not flicker', () => {
    expect(resultFor(loaded, ['project-a', null])).toBe(loaded);
  });

  it.each([[['project-b', null]], [['project-a', 'asset-1']], [['project-a']], [[]]])('drops data and error loaded for other dependencies: %j', (deps) => {
    expect(resultFor(loaded, deps)).toEqual({ deps, data: null, error: null });
    expect(resultFor({ ...loaded, error: 'old failure' }, deps).error).toBeNull();
  });

  it('starts empty and loading', () => {
    const Probe = () => <p>{JSON.stringify(useLoad(async () => 1, ['x']))}</p>;
    expect(renderToStaticMarkup(<Probe />).replaceAll('&quot;', '"')).toContain('{"data":null,"error":null,"loading":true}');
  });
});
