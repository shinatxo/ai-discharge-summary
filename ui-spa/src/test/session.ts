/** Invented identities. No Cognito client runs in these tests. */
export const clinician = { userId: 'test-clinician-a', username: 'test-a' };
export const otherClinician = { userId: 'test-clinician-b', username: 'test-b' };

export function authSession(user = clinician, value = 'test-id-token', exp = Math.floor(Date.now() / 1000) + 3600) {
  return {
    tokens: {
      idToken: { payload: { sub: user.userId, exp }, toString: () => value },
      accessToken: { payload: { sub: user.userId, exp }, toString: () => 'unused-access-token' },
    },
  };
}

export function pendingSession() {
  let resolve!: (session: ReturnType<typeof authSession>) => void;
  const promise = new Promise<ReturnType<typeof authSession>>((done) => { resolve = done; });
  return { promise, resolve };
}
