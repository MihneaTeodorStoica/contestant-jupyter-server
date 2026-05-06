/**
 * Loaded by jest before any test runs (see `jest.config.js setupFiles`).
 * Reads `.env` at the project root into `process.env` so `loadConfig()`
 * can pick it up. Existing process.env vars take precedence (so CI can
 * override per-job without touching the file).
 */

import { config } from 'dotenv';
import * as path from 'path';

// `quiet: true` suppresses dotenv v17's "injected env … // tip: ◈ …"
// marketing line. Without it every test run logs an ad for dotenvx.
config({ path: path.resolve(__dirname, '.env'), quiet: true });
