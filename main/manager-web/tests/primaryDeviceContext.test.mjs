import { describe, it, expect } from 'vitest';
import { preferredBoundDevice } from '../src/utils/associationContext.mjs';

describe('child primary device selection after replacement', () => {
  const old = { id: 'old', macAddress: '02:00:00:00:f1:01', bindingState: 'HISTORICAL' };
  const primary = { id: 'new', macAddress: '02:00:00:00:f1:02', bindingState: 'PRIMARY' };
  it('moves a stale historical selection to the current primary', () => {
    expect(preferredBoundDevice([old, primary], { deviceId: old.id, deviceMac: old.macAddress })).toBe(primary);
  });
  it('preserves an explicit selection on a general multi-device agent', () => {
    const general = { ...old, bindingState: 'GENERAL' };
    expect(preferredBoundDevice([general, { ...primary, bindingState: 'GENERAL' }], { deviceId: old.id })).toBe(general);
  });
  it('keeps the old primary selected until the replacement authenticates', () => {
    const active = { ...old, bindingState: 'PRIMARY' };
    expect(preferredBoundDevice([active, { ...primary, bindingState: 'PENDING' }], { deviceId: primary.id })).toBe(active);
  });
});
