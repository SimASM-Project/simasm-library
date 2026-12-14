"""Final SMC computation: C_ctrl + sum(rate * deg* * C(P_e))."""

from typing import Dict, List

from .models import Entity, InteractionGraph, AgnosticSMCResult


def compute_smc(
    entities: List[Entity],
    graph: InteractionGraph,
    rates: Dict[str, float],
    het_per_rule: Dict[str, int],
    control_rules: List[str],
    all_writes: list,
    model_name: str = "",
) -> AgnosticSMCResult:
    c_ctrl = sum(het_per_rule.get(r, 0) for r in control_rules)

    entity_costs: Dict[str, float] = {}
    for ent in entities:
        cost = sum(het_per_rule.get(r, 0) for r in ent.rule_names)
        entity_costs[ent.name] = cost

    degrees = {ent.name: graph.degree_star(ent.name) for ent in entities}

    c_entity = 0.0
    for ent in entities:
        rate = rates.get(ent.name, 0.0)
        deg = degrees[ent.name]
        cost = entity_costs[ent.name]
        c_entity += rate * deg * cost

    smc = c_ctrl + c_entity

    from collections import Counter
    form_counts = Counter(w.form for w in all_writes)

    return AgnosticSMCResult(
        model_name=model_name,
        entities=entities,
        edges=graph.edges,
        rates=rates,
        degrees=degrees,
        het_per_rule=het_per_rule,
        c_ctrl=c_ctrl,
        c_entity=c_entity,
        smc=smc,
        control_rules=control_rules,
        write_form_counts=dict(form_counts),
        scheduling_writes=all_writes,
    )
