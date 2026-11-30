/**
 * Partial edits (`PUT ...?merge=true`): the backend lays the body over the
 * stored record, so only the fields a form edits are sent and everything else
 * on the record (photos and other fields only the phone app sets) is kept.
 *
 * A field the form left empty has to go as `null` to clear it: `undefined` is
 * dropped by JSON.stringify, and a field that is not sent keeps its old value.
 */
export type ClearedAsNull<T> = { [K in keyof T]: Exclude<T[K], undefined> | null };

export function clearedAsNull<T extends object>(payload: T): ClearedAsNull<T> {
  const out: Record<string, unknown> = {};
  Object.entries(payload).forEach(([key, value]) => {
    out[key] = value === undefined ? null : value;
  });
  return out as ClearedAsNull<T>;
}
