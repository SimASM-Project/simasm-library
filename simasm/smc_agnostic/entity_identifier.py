"""Identify entities from call graph leaves using prefix stripping."""

from collections import defaultdict
from typing import List

from .models import CallGraph, Entity

ENTITY_PREFIXES = [
    "at_begin_action_",
    "at_end_action_",
    "at_begin_condition_",
    "internal_transition_",
    "external_transition_",
    "output_function_",
    "event_",
]

NON_ENTITY_LEAVES = {
    "initialisation_routine",
    "initialization_routine",
    "init_routine",
    "skip",
}


def identify_entities(call_graph: CallGraph) -> List[Entity]:
    leaves = call_graph.leaves()
    derived = call_graph.derived_function_nodes

    candidate_leaves = {
        n for n in leaves
        if n not in derived
        and n.lower() not in NON_ENTITY_LEAVES
        and call_graph.callers(n)
    }

    suffix_groups: dict[str, list[str]] = defaultdict(list)

    for rule_name in sorted(candidate_leaves):
        suffix = _strip_entity_prefix(rule_name)
        if suffix and suffix != rule_name:
            suffix_groups[suffix].append(rule_name)

    entities = []
    for suffix, rules in sorted(suffix_groups.items()):
        entities.append(Entity(name=suffix, rule_names=sorted(rules)))

    return entities


def _strip_entity_prefix(rule_name: str) -> str | None:
    for prefix in ENTITY_PREFIXES:
        if rule_name.startswith(prefix):
            remainder = rule_name[len(prefix):]
            if remainder:
                return remainder
    return None


def get_entity_rule_set(entities: List[Entity]) -> set:
    return {r for e in entities for r in e.rule_names}
