import { getBytes, getOverlay, type OverlayField } from "./hexApi";

export const BLOCK = 64 * 1024;
const MAX_BLOCKS = 256;

type Listener = () => void;

/** Blocos de 64 KB com cache LRU, pedidos deduplicados e leitura antecipada. */
abstract class BlockCache<T> {
  protected blocks = new Map<number, T>();
  private pending = new Map<number, Promise<void>>();
  private listeners = new Set<Listener>();
  private failed = new Set<number>();

  constructor(
    protected evidenceId: string,
    protected size: number,
  ) {}

  protected abstract fetchBlock(index: number): Promise<T>;

  subscribe(fn: Listener): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  has(index: number): boolean {
    return this.blocks.has(index);
  }

  protected getBlock(index: number): T | undefined {
    const block = this.blocks.get(index);
    if (block !== undefined) {
      this.blocks.delete(index);
      this.blocks.set(index, block);
    }
    return block;
  }

  /** Garante os blocos do trecho e antecipa um bloco de cada lado. */
  ensure(start: number, end: number): Promise<void> {
    if (this.size <= 0) return Promise.resolve();
    const first = Math.max(0, Math.floor(start / BLOCK));
    const last = Math.min(Math.floor((this.size - 1) / BLOCK), Math.floor(Math.max(start, end - 1) / BLOCK));
    const waits: Promise<void>[] = [];
    for (let i = first; i <= last; i++) waits.push(this.load(i));
    for (const extra of [first - 1, last + 1]) {
      if (extra >= 0 && extra * BLOCK < this.size) void this.load(extra);
    }
    return Promise.all(waits).then(() => undefined);
  }

  retry(): void {
    this.failed.clear();
  }

  private load(index: number): Promise<void> {
    if (this.blocks.has(index) || this.failed.has(index)) return Promise.resolve();
    const running = this.pending.get(index);
    if (running) return running;
    const job = this.fetchBlock(index)
      .then((block) => {
        this.blocks.set(index, block);
        while (this.blocks.size > MAX_BLOCKS) {
          const oldest = this.blocks.keys().next().value as number;
          this.blocks.delete(oldest);
        }
        this.listeners.forEach((fn) => fn());
      })
      .catch((err) => {
        this.failed.add(index);
        throw err;
      })
      .finally(() => this.pending.delete(index));
    this.pending.set(index, job);
    return job;
  }
}

export class ByteCache extends BlockCache<Uint8Array> {
  protected fetchBlock(index: number) {
    const start = index * BLOCK;
    return getBytes(this.evidenceId, start, Math.min(BLOCK, this.size - start));
  }

  byte(offset: number): number | undefined {
    if (offset < 0 || offset >= this.size) return undefined;
    const block = this.getBlock(Math.floor(offset / BLOCK));
    return block ? block[offset % BLOCK] : undefined;
  }

  /** Bytes já em memória, ou null se algum bloco ainda não chegou. */
  slice(offset: number, length: number): Uint8Array | null {
    const end = Math.min(this.size, offset + length);
    if (offset >= end) return new Uint8Array(0);
    const out = new Uint8Array(end - offset);
    for (let pos = offset; pos < end; ) {
      const block = this.getBlock(Math.floor(pos / BLOCK));
      if (!block) return null;
      const inBlock = pos % BLOCK;
      const take = Math.min(block.length - inBlock, end - pos);
      out.set(block.subarray(inBlock, inBlock + take), pos - offset);
      pos += take;
    }
    return out;
  }
}

interface OverlayBlock {
  starts: number[];
  ends: number[];
  fields: OverlayField[];
}

/** Campos folha por bloco, para cor, dica e seleção sem pedido extra. */
export class OverlayCache extends BlockCache<OverlayBlock> {
  protected async fetchBlock(index: number): Promise<OverlayBlock> {
    const start = index * BLOCK;
    const end = Math.min(this.size, start + BLOCK);
    const { fields } = await getOverlay(this.evidenceId, start, end - start);
    const segments: [number, number, OverlayField][] = [];
    for (const field of fields) {
      for (const [offset, length] of field.ranges) {
        const lo = Math.max(start, offset);
        const hi = Math.min(end, offset + length);
        if (hi > lo) segments.push([lo, hi, field]);
      }
    }
    segments.sort((a, b) => a[0] - b[0] || b[1] - a[1]);
    return {
      starts: segments.map((s) => s[0]),
      ends: segments.map((s) => s[1]),
      fields: segments.map((s) => s[2]),
    };
  }

  loaded(offset: number): boolean {
    return this.has(Math.floor(offset / BLOCK));
  }

  fieldAt(offset: number): OverlayField | null {
    const block = this.getBlock(Math.floor(offset / BLOCK));
    if (!block) return null;
    let lo = 0;
    let hi = block.starts.length - 1;
    let found = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (block.starts[mid] <= offset) {
        found = mid;
        lo = mid + 1;
      } else hi = mid - 1;
    }
    for (let i = found; i >= 0 && i > found - 8; i--) {
      if (block.starts[i] <= offset && offset < block.ends[i]) return block.fields[i];
    }
    return null;
  }

  /** Próximo campo que começa depois de `offset` e atende ao filtro. Lê no máximo 64 blocos. */
  async findNext(offset: number, accept: (field: OverlayField) => boolean): Promise<OverlayField | null> {
    const current = this.fieldAt(offset);
    for (let index = Math.floor(offset / BLOCK), n = 0; index * BLOCK < this.size && n < 64; index++, n++) {
      await this.ensure(index * BLOCK, index * BLOCK + 1);
      const block = this.getBlock(index);
      if (!block) return null;
      for (let i = 0; i < block.starts.length; i++) {
        const field = block.fields[i];
        if (block.starts[i] > offset && field !== current && field.ranges[0][0] === block.starts[i] && accept(field)) {
          return field;
        }
      }
    }
    return null;
  }
}
