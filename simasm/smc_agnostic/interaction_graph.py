"""Assemble interaction graph from scheduling writes, with deduplication."""

from typing import Dict, List, Tuple

from .models import Entity, SchedulingWrite, InteractionEdge, InteractionGraph


def build_interaction_graph(
    entities: List[Entity],
    writes: List[SchedulingWrite],
) -> InteractionGraph:
    edge_map: Dict[Tuple[str, str], List[SchedulingWrite]] = {}

    for w in writes:
        key = (w.source_entity, w.target_entity)
        edge_map.setdefault(key, []).append(w)

    edges = []
    for (src, tgt), ws in sorted(edge_map.items()):
        weight = min(w.delay for w in ws)
        forms = sorted({w.form for w in ws})
        edges.append(InteractionEdge(
            source=src,
            target=tgt,
            weight=weight,
            write_forms=forms,
        ))

    return InteractionGraph(entities=entities, edges=edges)
