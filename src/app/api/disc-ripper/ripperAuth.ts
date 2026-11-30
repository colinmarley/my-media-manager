/**
 * The secret shared with disc-ripper-service (RIPPER_SERVICE_TOKEN), sent as
 * "Authorization: Bearer <token>" on every call the /api/disc-ripper proxy
 * makes to it. Read per request and on the server only: it is never
 * NEXT_PUBLIC_, never taken from the browser and never sent back to it.
 * Unset or empty: no Authorization header at all.
 */
export function ripperAuthHeaders(): Record<string, string> {
  const token = (process.env.RIPPER_SERVICE_TOKEN ?? '').trim();
  return token ? { authorization: `Bearer ${token}` } : {};
}
