import { defineConfig } from '@playwright/test';
import base from './playwright.config.js';

// This scenario changes a fixture's schedule and model configuration.
export default defineConfig({
  ...base,
  testMatch: 'ai-outage.spec.js',
  grep: /@isolated/,
  grepInvert: undefined,
});
