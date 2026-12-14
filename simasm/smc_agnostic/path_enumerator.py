"""Enumerate all main-to-leaf paths through the rule call graph."""

from typing import Dict, List, Set

from .models import CallGraph


def enumerate_paths(cg: CallGraph, source: str = "main") -> List[List[str]]:
    """DFS from source to every reachable leaf (out-degree 0) rule.

    Returns a list of paths, each path a list of rule names from source to leaf.
    Back-edges are allowed at most once to handle potential cycles.
    """
    leaves = cg.leaves()
    if source not in cg.nodes:
        return []

    paths: List[List[str]] = []
    _dfs(cg, source, leaves, [source], {source}, paths, {})
    return paths


def _dfs(
    cg: CallGraph,
    node: str,
    leaves: Set[str],
    current_path: List[str],
    visited: Set[str],
    all_paths: List[List[str]],
    back_edge_count: Dict[str, int],
):
    callees = cg.callees(node)

    if node in leaves or not callees:
        all_paths.append(list(current_path))
        return

    for callee in sorted(callees):
        if callee in visited:
            count = back_edge_count.get(callee, 0)
            if count >= 1:
                continue
            back_edge_count[callee] = count + 1
            current_path.append(callee)
            _dfs(cg, callee, leaves, current_path, visited, all_paths, back_edge_count)
            current_path.pop()
            back_edge_count[callee] = count
        else:
            visited.add(callee)
            current_path.append(callee)
            _dfs(cg, callee, leaves, current_path, visited, all_paths, back_edge_count)
            current_path.pop()
            visited.discard(callee)


def compute_path_weights(paths: List[List[str]]) -> Dict[str, int]:
    """For each rule, count how many paths include it."""
    weights: Dict[str, int] = {}
    for path in paths:
        for rule in path:
            weights[rule] = weights.get(rule, 0) + 1
    return weights
