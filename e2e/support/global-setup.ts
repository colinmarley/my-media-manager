import { requireE2ePassword } from './auth';

/**
 * Runs once before any spec: a missing E2E_PASSWORD stops the run with one
 * message instead of failing every test that signs in. `playwright test --list`
 * does not run global setup, so listing works without the variable.
 */
export default function globalSetup() {
  requireE2ePassword();
}
