import { describe, expect, it } from 'vitest';
import { clearedAsNull } from '@/utils/partialEdit';

describe('clearedAsNull', () => {
  it('sends a field the form left empty as null, so a partial edit clears it', () => {
    const body = clearedAsNull({ title: 'Heat', barcode: undefined, discNumber: 0, isRentalDisc: false, setId: null });
    expect(body).toEqual({ title: 'Heat', barcode: null, discNumber: 0, isRentalDisc: false, setId: null });
    expect(JSON.parse(JSON.stringify(body))).toHaveProperty('barcode', null);
  });

  it('adds no field the form did not have', () => {
    expect(Object.keys(clearedAsNull({ title: 'Heat' }))).toEqual(['title']);
  });
});
