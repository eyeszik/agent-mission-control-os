import { defineConfig } from '@playwright/test';
import base from './playwright.config';

// Browser specs for AMC_EXECUTION_MODE=background (required in production). The stack must be
// started in that mode with a worker and AMC_LLM_PROVIDER=ollama; see the CI job of the same name.
// A directory of its own, so the inline suite never picks these up and none of them is skipped.
export default defineConfig({
  ...base,
  testDir: './e2e-background',
  webServer: {
    command: 'node e2e-background/stand-in-model.mjs',
    url: 'http://127.0.0.1:11434',
    reuseExistingServer: false,
  },
});
