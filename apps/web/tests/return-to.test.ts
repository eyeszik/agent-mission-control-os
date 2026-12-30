import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { addressAfterSignIn, HOME, signInAddress } from '../lib/auth/returnTo';

const at = (address: string) => new URL(address, 'https://amc.example') as unknown as Location;
const roundTrip = (address: string) => addressAfterSignIn(at(signInAddress(at(address))));
const next = (value: string) => addressAfterSignIn(at(`/login?next=${encodeURIComponent(value)}`));

describe('signing in returns a person to the page they asked for', () => {
  it.each([
    '/mission-control?project=proj_42',
    '/mission-control?mode=innovation&innovation_project=p%201%26x&innovation_run=run-7',
    '/agency', '/framework', '/missions', '/creative', '/agency#clients',
  ])('%s', (address) => expect(roundTrip(address)).toBe(address));

  it('opens Mission Control when no page was asked for', () => {
    expect(signInAddress(at('/mission-control'))).toBe('/login');
    expect(addressAfterSignIn(at('/login'))).toBe(HOME);
    expect(signInAddress(at('/login?next=%2Fagency'))).toBe('/login');
  });
});

describe('a forged sign-in link cannot send a person elsewhere', () => {
  it.each([
    'https://evil.example/mission-control', '//evil.example/agency', '/\\evil.example/agency', '\\\\evil.example/agency',
    '/\t/evil.example/agency', 'https://amc.example@evil.example/agency', 'http://amc.example/agency', 'javascript:alert(1)',
    'data:text/html,x', '/agency/..//evil.example', '/login', '/unknown', 'https://', '',
  ])('%j', (value) => expect(next(value)).toBe(HOME));
});

describe('every page that needs a session', () => {
  const root = join(__dirname, '..');
  const files = ['app', 'components'].flatMap((dir) =>
    readdirSync(join(root, dir), { recursive: true, encoding: 'utf-8' }).filter((f) => f.endsWith('.tsx')).map((f) => join(root, dir, f)));
  const guarded = files.filter((file) => /!readSession\(\)/.test(readFileSync(file, 'utf-8')));

  it('remembers its address', () => {
    expect(guarded.length).toBeGreaterThanOrEqual(5);
    expect(guarded.filter((file) => !/!readSession\(\)\) (\{ )?router\.replace\(signInAddress\(\)\)/.test(readFileSync(file, 'utf-8')))).toEqual([]);
  });

  it('can be returned to', () => {
    const pages = readdirSync(join(root, 'app'), { withFileTypes: true })
      .filter((entry) => entry.isDirectory() && entry.name !== 'login' && existsSync(join(root, 'app', entry.name, 'page.tsx')))
      .map((entry) => `/${entry.name}`);
    expect(pages.filter((page) => next(page) !== page)).toEqual([]);
  });
});
