"""4-step rate algorithm: cycle detection, cycle rates, rate propagation, source-rate cap."""

from collections import defaultdict
from typing import Dict, List, Set, Tuple

from .models import InteractionGraph


def solve_rates(graph: InteractionGraph) -> Dict[str, float]:
    adj: Dict[str, List[Tuple[str, float]]] = defaultdict(list)
    for e in graph.edges:
        adj[e.source].append((e.target, e.weight))

    nodes = graph.entity_names

    # Step 1: find all simple cycles
    cycles = _find_all_simple_cycles(nodes, adj)

    # Step 2: cycle-based rate = 1 / T_c per cycle member
    vertex_rate: Dict[str, float] = defaultdict(float)
    for cycle_vertices, cycle_period in cycles:
        if cycle_period > 0:
            rate = 1.0 / cycle_period
            for v in cycle_vertices:
                vertex_rate[v] += rate

    # Step 3: rate propagation through all edges
    # Vertices not yet rated inherit their predecessor's rate
    changed = True
    while changed:
        changed = False
        for e in graph.edges:
            if vertex_rate[e.source] > 0 and vertex_rate[e.target] == 0:
                vertex_rate[e.target] = vertex_rate[e.source]
                changed = True

    # Step 4: source-rate cap
    # A source entity has no incoming edges except its own self-loop
    incoming = defaultdict(set)
    for e in graph.edges:
        incoming[e.target].add(e.source)

    source_rate = 0.0
    for n in nodes:
        has_self_loop = any(
            cv == [n] for cv, _ in cycles if len(cv) == 1
        )
        if not has_self_loop:
            continue
        external_sources = incoming.get(n, set()) - {n}
        if not external_sources:
            rate = vertex_rate.get(n, 0.0)
            if rate > 0:
                if source_rate == 0:
                    source_rate = rate
                else:
                    source_rate = min(source_rate, rate)

    if source_rate > 0:
        for v in vertex_rate:
            if vertex_rate[v] > source_rate:
                vertex_rate[v] = source_rate

    return dict(vertex_rate)


def _find_all_simple_cycles(
    nodes: List[str],
    adj: Dict[str, List[Tuple[str, float]]],
) -> List[Tuple[List[str], float]]:
    """Find all simple cycles using DFS from every node."""
    cycles = []
    node_set = set(nodes)

    for start in nodes:
        visited: Set[str] = set()
        path: List[str] = []
        _dfs_find_cycles(start, start, adj, visited, path, cycles, node_set)

    unique = {}
    for verts, period in cycles:
        sig = tuple(sorted(verts))
        if sig not in unique:
            unique[sig] = (verts, period)
    return list(unique.values())


def _dfs_find_cycles(
    node: str,
    start: str,
    adj: Dict[str, List[Tuple[str, float]]],
    visited: Set[str],
    path: List[str],
    cycles: List[Tuple[List[str], float]],
    node_set: Set[str],
):
    visited.add(node)
    path.append(node)

    for neighbor, weight in adj.get(node, []):
        if neighbor == start and len(path) >= 1:
            cycle_path = list(path)
            period = _compute_cycle_period(cycle_path, adj)
            cycles.append((cycle_path, period))
        elif neighbor not in visited and neighbor in node_set:
            _dfs_find_cycles(neighbor, start, adj, visited, path, cycles, node_set)

    path.pop()
    visited.discard(node)


def _compute_cycle_period(
    cycle_path: List[str],
    adj: Dict[str, List[Tuple[str, float]]],
) -> float:
    total = 0.0
    n = len(cycle_path)
    for i in range(n):
        src = cycle_path[i]
        tgt = cycle_path[(i + 1) % n]
        for neighbor, weight in adj.get(src, []):
            if neighbor == tgt:
                total += weight
                break
    return total
