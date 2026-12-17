/** Navegação da árvore do Inspetor PDF (nós visíveis + setas). */

export type InspectorTreeNode = {
  id?: string;
  label?: string;
  children?: InspectorTreeNode[];
};

export type VisibleTreeItem<T extends InspectorTreeNode = InspectorTreeNode> = {
  node: T;
  key: string;
  depth: number;
  parentKey: string | null;
  hasChildren: boolean;
  open: boolean;
};

export type TreeArrow = "ArrowUp" | "ArrowDown" | "ArrowLeft" | "ArrowRight";

export type TreeArrowResult = {
  activeKey: string | null;
  openKeys: Set<string>;
  select: boolean;
};

const DEFAULT_OPEN_DEPTH = 2;

export function treeRootKey(index: number): string {
  return `root-${index}`;
}

export function treeChildKey(
  parentKey: string,
  child: InspectorTreeNode,
  index: number,
): string {
  return `${parentKey}/${child.label || index}`;
}

export function defaultOpenKeys<T extends InspectorTreeNode>(
  roots: T[],
  openDepth = DEFAULT_OPEN_DEPTH,
): Set<string> {
  const open = new Set<string>();
  const walk = (node: T, key: string, depth: number) => {
    const kids = (node.children || []) as T[];
    if (kids.length && depth < openDepth) open.add(key);
    kids.forEach((child, i) => walk(child, treeChildKey(key, child, i), depth + 1));
  };
  roots.forEach((node, i) => walk(node, treeRootKey(i), 0));
  return open;
}

export function flattenVisible<T extends InspectorTreeNode>(
  roots: T[],
  openKeys: Set<string>,
): VisibleTreeItem<T>[] {
  const out: VisibleTreeItem<T>[] = [];
  const walk = (node: T, key: string, depth: number, parentKey: string | null) => {
    const kids = (node.children || []) as T[];
    const hasChildren = kids.length > 0;
    const open = hasChildren && openKeys.has(key);
    out.push({ node, key, depth, parentKey, hasChildren, open });
    if (!open) return;
    kids.forEach((child, i) => walk(child, treeChildKey(key, child, i), depth + 1, key));
  };
  roots.forEach((node, i) => walk(node, treeRootKey(i), 0, null));
  return out;
}

export function applyTreeArrow(
  arrow: TreeArrow,
  visible: VisibleTreeItem[],
  activeKey: string | null,
  openKeys: Set<string>,
): TreeArrowResult {
  const nextOpen = new Set(openKeys);
  if (!visible.length) {
    return { activeKey, openKeys: nextOpen, select: false };
  }

  const index = activeKey ? visible.findIndex((item) => item.key === activeKey) : -1;
  const current = index >= 0 ? visible[index] : null;

  if (arrow === "ArrowDown") {
    const next = visible[Math.min(visible.length - 1, Math.max(0, index + 1))];
    return { activeKey: next.key, openKeys: nextOpen, select: next.key !== activeKey };
  }

  if (arrow === "ArrowUp") {
    const nextIndex = index < 0 ? 0 : Math.max(0, index - 1);
    const next = visible[nextIndex];
    return { activeKey: next.key, openKeys: nextOpen, select: next.key !== activeKey };
  }

  const target = current || visible[0];
  if (!current) {
    return { activeKey: target.key, openKeys: nextOpen, select: true };
  }

  if (arrow === "ArrowRight") {
    if (target.hasChildren && !target.open) {
      nextOpen.add(target.key);
      return { activeKey: target.key, openKeys: nextOpen, select: false };
    }
    if (target.hasChildren && target.open) {
      const child = visible[index + 1];
      if (child && child.parentKey === target.key) {
        return { activeKey: child.key, openKeys: nextOpen, select: true };
      }
    }
    return { activeKey: target.key, openKeys: nextOpen, select: false };
  }

  if (target.hasChildren && target.open) {
    nextOpen.delete(target.key);
    return { activeKey: target.key, openKeys: nextOpen, select: false };
  }
  if (target.parentKey) {
    return { activeKey: target.parentKey, openKeys: nextOpen, select: true };
  }
  return { activeKey: target.key, openKeys: nextOpen, select: false };
}

export function isTreeArrow(key: string): key is TreeArrow {
  return key === "ArrowUp" || key === "ArrowDown" || key === "ArrowLeft" || key === "ArrowRight";
}
