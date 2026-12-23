import { getExpanded, getNodePages, getNodes, type HexNode, type PathItem } from "./hexApi";

export const PAGE = 500;

export interface TreeRow {
  /** Nó carregado, ou null enquanto a página dele não chegou. */
  node: HexNode | null;
  depth: number;
  parent: number | null;
  index: number;
  open: boolean;
}

interface Kids {
  total: number;
  ids: (number | undefined)[];
}

/** Árvore carregada aos poucos: filhos em páginas de 500, linhas vazias até chegarem. */
export class TreeModel {
  readonly nodes = new Map<number, HexNode>();
  private kids = new Map<number | null, Kids>();
  private open = new Set<number>();
  private loading = new Map<string, Promise<void>>();
  private listeners = new Set<() => void>();
  /** Nós do template aplicado: ids negativos, raiz acima da estrutura do leitor, sem pedidos. */
  private extra: { roots: number[]; kids: Map<number, number[]> } | null = null;
  version = 0;

  constructor(private evidenceId: string) {}

  subscribe(fn: () => void): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  private changed() {
    this.version++;
    this.listeners.forEach((fn) => fn());
  }

  remember(node: HexNode) {
    this.nodes.set(node.id, node);
  }

  isOpen(id: number) {
    return this.open.has(id);
  }

  setExtra(nodes: HexNode[] | null) {
    if (this.extra) {
      for (const [id, list] of this.extra.kids) {
        this.nodes.delete(id);
        list.forEach((k) => this.nodes.delete(k));
      }
      this.extra.roots.forEach((id) => this.nodes.delete(id));
    }
    this.extra = null;
    if (nodes?.length) {
      const extra = { roots: [] as number[], kids: new Map<number, number[]>() };
      for (const node of nodes) {
        this.nodes.set(node.id, node);
        if (node.parent_id == null) extra.roots.push(node.id);
        else {
          const list = extra.kids.get(node.parent_id);
          if (list) list.push(node.id);
          else extra.kids.set(node.parent_id, [node.id]);
        }
      }
      extra.roots.forEach((id) => {
        this.open.add(id);
        const first = extra.kids.get(id)?.[0];
        if (first != null && extra.kids.has(first)) this.open.add(first);
      });
      this.extra = extra;
    }
    this.changed();
  }

  extraLeaves(): HexNode[] {
    if (!this.extra) return [];
    const out: HexNode[] = [];
    const walk = (id: number) => {
      const kids = this.extra!.kids.get(id);
      if (!kids?.length) {
        const node = this.nodes.get(id);
        if (node && this.extra!.roots.indexOf(id) < 0) out.push(node);
        return;
      }
      kids.forEach(walk);
    };
    this.extra.roots.forEach(walk);
    return out;
  }

  roots(): HexNode[] {
    const kids = this.kids.get(null);
    if (!kids) return [];
    return kids.ids.map((id) => (id == null ? undefined : this.nodes.get(id))).filter((n): n is HexNode => !!n);
  }

  loadPage(parent: number | null, cursor: number): Promise<void> {
    const start = Math.floor(cursor / PAGE) * PAGE;
    return this.fetch(parent, { cursor: start });
  }

  private fetch(parent: number | null, params: { cursor?: number; around?: number }): Promise<void> {
    const key = `${parent}:${params.cursor ?? "a" + params.around}`;
    const running = this.loading.get(key);
    if (running) return running;
    const job = getNodes(this.evidenceId, { parent, limit: PAGE, ...params })
      .then((page) => {
        this.store(parent, page);
        this.changed();
      })
      .finally(() => this.loading.delete(key));
    this.loading.set(key, job);
    return job;
  }

  private store(parent: number | null, page: { nodes: HexNode[]; total: number; cursor: number }) {
    let kids = this.kids.get(parent);
    if (!kids) {
      kids = { total: page.total, ids: new Array(page.total) };
      this.kids.set(parent, kids);
    }
    kids.total = page.total;
    if (kids.ids.length !== page.total) kids.ids.length = page.total;
    page.nodes.forEach((node, i) => {
      this.nodes.set(node.id, node);
      kids!.ids[page.cursor + i] = node.id;
    });
  }

  async toggle(id: number, force?: boolean) {
    const next = force ?? !this.open.has(id);
    if (next) {
      this.open.add(id);
      if (id > 0 && !this.kids.has(id)) await this.loadPage(id, 0);
    } else this.open.delete(id);
    this.changed();
  }

  /** Abre o nó e os níveis abaixo dele. Devolve quantos itens vieram. */
  async expand(id: number, limit: number): Promise<number> {
    const pages = await getExpanded(this.evidenceId, id, limit);
    let count = 0;
    for (const page of pages) {
      this.store(page.parent, page);
      if (page.parent != null) this.open.add(page.parent);
      count += page.nodes.length;
    }
    this.changed();
    return count;
  }

  /** Fecha tudo abaixo da raiz do arquivo. */
  collapse() {
    const root = this.kids.get(null)?.ids[0];
    for (const id of [...this.open]) if (id > 0 && id !== root) this.open.delete(id);
    this.changed();
  }

  /** Abre os ancestrais e traz, num pedido só, as páginas que faltam em todos os níveis do caminho. */
  async reveal(path: PathItem[]) {
    if (path.length && path[0].id < 0) {
      path.slice(0, -1).forEach((p) => this.open.add(p.id));
      this.changed();
      return;
    }
    if (!this.kids.has(null)) await this.loadPage(null, 0);
    const missing: number[] = [];
    for (let i = 0; i < path.length - 1; i++) {
      this.open.add(path[i].id);
      const kids = this.kids.get(path[i].id);
      if (!kids || !kids.ids.includes(path[i + 1].id)) missing.push(path[i + 1].id);
    }
    if (missing.length) {
      const pages = await getNodePages(this.evidenceId, missing);
      pages.forEach((page) => this.store(page.parent, page));
    }
    this.changed();
  }

  flatten(): TreeRow[] {
    const rows: TreeRow[] = [];
    const extra = this.extra;
    const walkExtra = (ids: number[], parent: number | null, depth: number) => {
      ids.forEach((id, index) => {
        const node = this.nodes.get(id) ?? null;
        const isOpen = this.open.has(id);
        rows.push({ node, depth, parent, index, open: isOpen });
        const kids = extra?.kids.get(id);
        if (isOpen && kids) walkExtra(kids, id, depth + 1);
      });
    };
    if (extra) walkExtra(extra.roots, null, 0);
    const walk = (parent: number | null, depth: number) => {
      const kids = this.kids.get(parent);
      if (!kids) return;
      for (let i = 0; i < kids.total; i++) {
        const id = kids.ids[i];
        const node = id == null ? null : this.nodes.get(id) ?? null;
        const isOpen = node != null && this.open.has(node.id);
        rows.push({ node, depth, parent, index: i, open: isOpen });
        if (isOpen && node) walk(node.id, depth + 1);
      }
    };
    walk(null, 0);
    return rows;
  }
}
