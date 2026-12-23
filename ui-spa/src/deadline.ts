/** One absolute deadline can cover several awaits. Check elapsed time too:
 * a suspended tab may receive an answer before its overdue timer runs.
 * A race bounds callers even if the underlying operation ignores abort. */
export async function before<T>(deadline: number, start: () => Promise<T>): Promise<T> {
  const remaining = deadline - Date.now();
  if (remaining <= 0) throw new Error('Deadline elapsed');
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const timeout = new Promise<never>((_, reject) => {
      timer = setTimeout(() => reject(new Error('Deadline elapsed')), remaining);
    });
    const result = await Promise.race([start(), timeout]);
    if (Date.now() >= deadline) throw new Error('Deadline elapsed');
    return result;
  } finally {
    clearTimeout(timer);
  }
}
