/**
 * A small invented corpus with the ranks both sides would give it for "retry with exponential backoff".
 * Tests only. `[[...]]` marks a matched term and is taken out of the text.
 */
interface Entry {
  key: string;
  path: string;
  lang: string;
  symbol: string;
  kind: string;
  startLine: number;
  source: 'courier' | 'http-field-guide.pdf';
  header: string;
  keyword: [rank: number, score: number] | null;
  vector: [rank: number, similarity: number] | null;
  terms: string[];
  marked: string;
}

export const QUERY = 'retry with exponential backoff';

export const CORPUS: readonly Entry[] = [
  {
    key: 'src/courier/retry.py#RetryPolicy.next_delay',
    path: 'src/courier/retry.py',
    lang: 'python',
    symbol: 'RetryPolicy.next_delay',
    kind: 'method',
    startLine: 58,
    source: 'courier',
    header: 'src/courier/retry.py\nclass RetryPolicy\ndef next_delay(self, attempt: int) -> float:',
    keyword: [2, 0.486],
    vector: [1, 0.842],
    terms: ['exponential', 'backoff', 'retry'],
    marked: `def next_delay(self, attempt: int) -> float:
    """[[Exponential]] [[backoff]] with a ceiling.

    attempt counts from 0, so the first [[retry]] waits base seconds.
    """
    raw = self.base * self.factor ** attempt
    if self.jitter:
        # A random share keeps many clients from coming back together.
        raw = self.random.uniform(0, raw)
    if raw > self.max_delay:
        self.log.debug("delay capped", extra={"raw": raw})
        raw = self.max_delay

    return raw`,
  },
  {
    key: 'docs/retries.md#exponential-backoff#1',
    path: 'docs/retries.md',
    lang: 'markdown',
    symbol: 'Exponential backoff',
    kind: 'section',
    startLine: 24,
    source: 'courier',
    header: 'docs/retries.md > Retries > Exponential backoff',
    keyword: [1, 0.512],
    vector: [4, 0.801],
    terms: ['retry', 'exponential', 'backoff'],
    marked: `When a request fails with a status you listed in \`[[retry]]_on\`, Courier waits
before it tries again. The wait grows [[exponentially]]: 0.2 s, 0.4 s, 0.8 s, up
to \`max_delay\`. This [[backoff]] gives an overloaded server room to recover.`,
  },
  {
    key: 'src/courier/retry.py#retry_with_backoff',
    path: 'src/courier/retry.py',
    lang: 'python',
    symbol: 'retry_with_backoff',
    kind: 'function',
    startLine: 92,
    source: 'courier',
    header: 'src/courier/retry.py\nasync def retry_with_backoff(send, request, policy):',
    keyword: [3, 0.451],
    vector: [3, 0.813],
    terms: ['retry', 'backoff'],
    marked: `async def [[retry]]_with_[[backoff]](send, request, policy):
    for attempt in range(policy.max_attempts):
        response = await send(request)
        if response.status not in policy.retry_on:
            return response
        await sleep(policy.next_delay(attempt))
    raise RetriesExhausted(request)`,
  },
  {
    key: 'http-field-guide.pdf#backoff-and-jitter#2',
    path: 'http-field-guide.pdf',
    lang: 'text',
    symbol: 'Backoff and jitter',
    kind: 'paragraph',
    startLine: 412,
    source: 'http-field-guide.pdf',
    header: 'http-field-guide.pdf > Backoff and jitter',
    keyword: [5, 0.342],
    vector: [6, 0.772],
    terms: ['backoff', 'retry'],
    marked: `Plain [[backoff]] still lets clients [[retry]] in step. Each one waits the same time,
so they all return together. Adding a random offset spreads the load.`,
  },
  {
    key: 'clients/go/transport.go#Transport.roundTripWithRetry',
    path: 'clients/go/transport.go',
    lang: 'go',
    symbol: 'Transport.roundTripWithRetry',
    kind: 'method',
    startLine: 77,
    source: 'courier',
    header:
      'clients/go/transport.go\nfunc (t *Transport) roundTripWithRetry(req *http.Request) (*http.Response, error) {',
    keyword: [7, 0.288],
    vector: [5, 0.79],
    terms: ['retry', 'backoff'],
    marked: `// roundTripWithRetry sends req and [[retries]] with [[backoff]].
func (t *Transport) roundTripWithRetry(req *http.Request) (*http.Response, error) {
\tdelay := t.Base
\tfor attempt := 0; ; attempt++ {
\t\tresp, err := t.next.RoundTrip(req)
\t\tif err == nil && resp.StatusCode < 500 {
\t\t\treturn resp, nil
\t\t}
\t\tif attempt == t.MaxAttempts {
\t\t\treturn resp, err
\t\t}
\t\ttime.Sleep(delay)
\t\tdelay *= 2
\t}
}`,
  },
  {
    key: 'clients/node/src/retry.ts#isRetryable',
    path: 'clients/node/src/retry.ts',
    lang: 'typescript',
    symbol: 'isRetryable',
    kind: 'function',
    startLine: 12,
    source: 'courier',
    header: 'clients/node/src/retry.ts\nexport function isRetryable(status: number): boolean {',
    keyword: [6, 0.301],
    vector: [14, 0.701],
    terms: ['retry'],
    marked: `/** True when the status is worth a [[retry]]. */
export function isRetryable(status: number): boolean {
  return status === 429 || status >= 500;
}`,
  },
  {
    key: 'tests/test_retry.py#test_backoff_is_capped',
    path: 'tests/test_retry.py',
    lang: 'python',
    symbol: 'test_backoff_is_capped',
    kind: 'function',
    startLine: 33,
    source: 'courier',
    header: 'tests/test_retry.py\ndef test_backoff_is_capped():',
    keyword: [9, 0.214],
    vector: [21, 0.662],
    terms: ['backoff'],
    marked: `def test_[[backoff]]_is_capped():
    policy = RetryPolicy(base=1, factor=2, max_delay=5)
    assert policy.next_delay(attempt=10) == 5`,
  },
  {
    key: 'clients/node/src/jitter.ts#withJitter',
    path: 'clients/node/src/jitter.ts',
    lang: 'typescript',
    symbol: 'withJitter',
    kind: 'function',
    startLine: 4,
    source: 'courier',
    header:
      'clients/node/src/jitter.ts\nexport function withJitter(baseMs: number, attempt: number): number {',
    keyword: null,
    vector: [2, 0.829],
    terms: [],
    marked: `/** Doubles the wait each time and adds a random share of it. */
export function withJitter(baseMs: number, attempt: number): number {
  const wait = baseMs * 2 ** attempt;
  return wait / 2 + Math.random() * (wait / 2);
}`,
  },
  {
    key: 'CHANGELOG.md#2-3-0#1',
    path: 'CHANGELOG.md',
    lang: 'markdown',
    symbol: '2.3.0',
    kind: 'section',
    startLine: 18,
    source: 'courier',
    header: 'CHANGELOG.md > 2.3.0',
    keyword: [4, 0.377],
    vector: null,
    terms: ['retry', 'backoff', 'exponential'],
    marked: `## 2.3.0

- Renamed \`[[retry]].[[backoff]]_factor\` to \`factor\`.
- The [[exponential]] curve itself is unchanged.`,
  },
  {
    key: 'clients/java/src/CircuitBreaker.java#CircuitBreaker.cooldown',
    path: 'clients/java/src/CircuitBreaker.java',
    lang: 'java',
    symbol: 'CircuitBreaker.cooldown',
    kind: 'method',
    startLine: 64,
    source: 'courier',
    header:
      'clients/java/src/CircuitBreaker.java\nfinal class CircuitBreaker\nDuration cooldown(int trips) {',
    keyword: null,
    vector: [7, 0.765],
    terms: [],
    marked: `  /** Time to stay open. Doubles after every failed probe. */
  Duration cooldown(int trips) {
    long millis = window.toMillis() << Math.min(trips, 16);
    return Duration.ofMillis(Math.min(millis, ceiling.toMillis()));
  }`,
  },
  {
    key: 'src/courier/pool.py#ConnectionPool.reacquire',
    path: 'src/courier/pool.py',
    lang: 'python',
    symbol: 'ConnectionPool.reacquire',
    kind: 'method',
    startLine: 141,
    source: 'courier',
    header:
      'src/courier/pool.py\nclass ConnectionPool\ndef reacquire(self, conn: Connection) -> Connection:',
    keyword: null,
    vector: [8, 0.751],
    terms: [],
    marked: `    def reacquire(self, conn: Connection) -> Connection:
        """Close a broken connection, wait a little longer, open a new one."""
        conn.close()
        return self.connect(wait=conn.age)`,
  },
  {
    key: 'docs/timeouts.md#waiting-between-attempts#1',
    path: 'docs/timeouts.md',
    lang: 'markdown',
    symbol: 'Waiting between attempts',
    kind: 'section',
    startLine: 52,
    source: 'courier',
    header: 'docs/timeouts.md > Timeouts > Waiting between attempts',
    keyword: null,
    vector: [9, 0.744],
    terms: [],
    marked: `The total timeout includes every pause between attempts, so a long pause can end the
call early.`,
  },
];

/** Take the marks out and return where they were, in UTF-16 code units of the clean text. */
export function unmark(marked: string): { text: string; spans: [number, number][] } {
  const spans: [number, number][] = [];
  let text = '';
  for (const [index, part] of marked.split(/\[\[|\]\]/).entries()) {
    if (index % 2 === 1) spans.push([text.length, text.length + part.length]);
    text += part;
  }
  return { text, spans };
}
