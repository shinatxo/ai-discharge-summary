import { afterEach, beforeEach, vi } from 'vitest';
import { cleanup } from '@testing-library/react';

import { FakeBroadcastChannel } from './channel';

// No Cognito and no network in a test: the session is a fixed token, and every request
// goes to the test's own FakeApi (harness.tsx), which fails the test on an unknown route.
vi.mock('../amplify-config', () => ({ apiBase: '', awsRegion: 'eu-west-2' }));
vi.mock('aws-amplify/auth', () => ({
  fetchAuthSession: async () => ({ tokens: { idToken: { toString: () => 'test-id-token' } } }),
}));

beforeEach(() => {
  FakeBroadcastChannel.reset();
  vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel);
});

// Testing Library's own cleanup only registers itself when the test globals are on.
afterEach(() => cleanup());
