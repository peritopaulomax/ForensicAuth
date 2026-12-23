/** Trechos sem sobreposição: onde dois campos cobrem o mesmo byte, vale o menor deles. */
export interface Segments<T> {
  starts: number[];
  owners: (T | null)[];
}

export function buildSegments<T>(items: { ranges: [number, number][]; value: T }[]): Segments<T> {
  const spans = items.flatMap(({ ranges, value }) =>
    ranges.filter((r) => r[1] > 0).map(([start, length]) => ({ start, end: start + length, value })),
  );
  const starts = [...new Set(spans.flatMap((s) => [s.start, s.end]))].sort((a, b) => a - b);
  const at = new Map(starts.map((p, i) => [p, i]));
  const owners: (T | null)[] = new Array(starts.length).fill(null);
  // next[i]: primeiro trecho ainda sem dono a partir de i.
  const next = starts.map((_, i) => i);
  const free = (i: number) => {
    let root = i;
    while (next[root] !== root) root = next[root];
    while (next[i] !== root) [next[i], i] = [root, next[i]];
    return root;
  };
  next.push(starts.length);
  spans.sort((a, b) => a.end - a.start - (b.end - b.start));
  for (const span of spans) {
    const stop = at.get(span.end)!;
    for (let i = free(at.get(span.start)!); i < stop; i = free(i)) {
      owners[i] = span.value;
      next[i] = i + 1;
    }
  }
  return { starts, owners };
}

export function segmentAt<T>({ starts, owners }: Segments<T>, offset: number): T | null {
  let lo = 0;
  let hi = starts.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (starts[mid] <= offset) lo = mid + 1;
    else hi = mid - 1;
  }
  return hi >= 0 ? owners[hi] : null;
}
