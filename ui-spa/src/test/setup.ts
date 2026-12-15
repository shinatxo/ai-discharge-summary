import { afterEach, beforeEach, vi } from 'vitest';
import { cleanup } from '@testing-library/react';
import { fetchAuthSession } from 'aws-amplify/auth';

import { FakeBroadcastChannel } from './channel';
import { authSession } from './session';

// No Cognito and no network in a test: the session is a fixed token, and every request
// goes to the test's own FakeApi (harness.tsx), which fails the test on an unknown route.
vi.mock('../amplify-config', () => ({
  apiBase: '', awsRegion: 'eu-west-2', authUserStorageKey: 'CognitoIdentityServiceProvider.test.LastAuthUser',
}));
vi.mock('aws-amplify/auth', () => ({ fetchAuthSession: vi.fn() }));

beforeEach(() => {
  vi.mocked(fetchAuthSession).mockReset().mockImplementation(async () => authSession());
  FakeBroadcastChannel.reset();
  vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel);
});

// Testing Library's own cleanup only registers itself when the test globals are on.
afterEach(() => cleanup());
