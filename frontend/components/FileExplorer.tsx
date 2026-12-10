"use client";

import { useEffect, useMemo, useState } from "react";
import type { FilesState } from "../hooks/useRepoFiles";
import { ancestors, buildTree, type TreeDir, type TreeNode } from "../lib/tree";
import { Icon } from "./Icon";
import { Skeleton } from "./ui";

interface Props {
  files: FilesState;
  activePath: string | null;
  onOpen: (path: string) => void;
}

function Node({
  node,
  depth,
  expanded,
  toggle,
  activePath,
  onOpen,
}: {
  node: TreeNode;
  depth: number;
  expanded: Set<string>;
  toggle: (path: string) => void;
  activePath: string | null;
  onOpen: (path: string) => void;
}) {
  // A folder row is chevron + icon + name; a file row has no chevron, so it is shifted by the
  // chevron's width (12px) and gap (6px) to line its icon up with sibling folders' icons.
  const indent = { paddingLeft: 8 + depth * 14 };
  if (node.kind === "file") {
    return (
      <li role="treeitem" aria-selected={node.path === activePath}>
        <button
          type="button"
          className={`tree-row ${node.path === activePath ? "active" : ""}`}
          style={{ paddingLeft: indent.paddingLeft + 18 }}
          onClick={() => onOpen(node.path)}
          title={`${node.path} · ${node.file.line_count.toLocaleString()} lines`}
        >
          <Icon name="file" size={14} className="tree-icon" />
          <span className="tree-name">{node.name}</span>
        </button>
      </li>
    );
  }
  const open = expanded.has(node.path);
  return (
    <li role="treeitem" aria-expanded={open} aria-selected={false}>
      <button
        type="button"
        className="tree-row dir"
        style={indent}
        onClick={() => toggle(node.path)}
        title={`${node.path} · ${node.fileCount} file${node.fileCount === 1 ? "" : "s"}`}
      >
        <Icon name={open ? "chevronDown" : "chevronRight"} size={12} className="tree-chevron" />
        <Icon name="folder" size={14} className="tree-icon" />
        <span className="tree-name">{node.name}</span>
        <span className="tree-count">{node.fileCount}</span>
      </button>
      {open && (
        <ul role="group">
          {node.children.map((child) => (
            <Node key={child.path} node={child} depth={depth + 1} {...{ expanded, toggle, activePath, onOpen }} />
          ))}
        </ul>
      )}
    </li>
  );
}

/** Indexed files as an expandable tree, with a path filter. */
export function FileExplorer({ files, activePath, onOpen }: Props) {
  const [filter, setFilter] = useState("");
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const all = files.status === "loaded" ? files.files : null;

  const tree = useMemo(() => {
    if (!all) return null;
    const q = filter.trim().toLowerCase();
    return buildTree(q ? all.filter((f) => f.path.toLowerCase().includes(q)) : all);
  }, [all, filter]);

  // Reveal the open file in the tree.
  useEffect(() => {
    if (!activePath) return;
    setExpanded((current) => {
      const needed = ancestors(activePath).filter((p) => !current.has(p));
      return needed.length ? new Set([...current, ...needed]) : current;
    });
  }, [activePath]);

  const toggle = (path: string) =>
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });

  // While filtering, show every matching directory open.
  const filtering = filter.trim().length > 0;
  const visibleExpanded = useMemo(() => {
    if (!filtering || !tree) return expanded;
    const open = new Set<string>();
    const walk = (dir: TreeDir) => dir.children.forEach((c) => c.kind === "dir" && (open.add(c.path), walk(c)));
    walk(tree);
    return open;
  }, [filtering, tree, expanded]);

  if (files.status === "idle") return <p className="side-empty">Files appear once the repository is indexed.</p>;
  if (files.status === "error") return <p className="side-empty error">{files.message}</p>;
  if (!tree)
    return (
      <div className="tree-skeleton" aria-label="Loading files">
        {[70, 55, 82, 48, 64].map((w, i) => (
          <Skeleton key={i} width={`${w}%`} height={10} />
        ))}
      </div>
    );

  return (
    <div className="explorer">
      <label className="filter">
        <Icon name="search" size={13} />
        <span className="sr-only">Filter files</span>
        <input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter files" spellCheck={false} />
      </label>
      {tree.children.length === 0 ? (
        <p className="side-empty">No files match “{filter}”.</p>
      ) : (
        <ul className="tree" role="tree" aria-label="Indexed files">
          {tree.children.map((node) => (
            <Node key={node.path} node={node} depth={0} expanded={visibleExpanded} toggle={toggle} activePath={activePath} onOpen={onOpen} />
          ))}
        </ul>
      )}
    </div>
  );
}
