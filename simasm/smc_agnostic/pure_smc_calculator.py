"""Pure formalism-agnostic SMC: pw(r) * HET(r) over all rules on paths."""

from typing import Dict, List, Optional

from .models import PureAgnosticSMCResult, RuleContribution


def compute_pure_smc(
    paths: List[List[str]],
    het_per_rule: Dict[str, int],
    model_name: str = "",
) -> PureAgnosticSMCResult:
    path_weights: Dict[str, int] = {}
    for path in paths:
        for rule in path:
            path_weights[rule] = path_weights.get(rule, 0) + 1

    breakdown = []
    smc = 0.0
    for rule, pw in sorted(path_weights.items(), key=lambda x: -x[1]):
        het = het_per_rule.get(rule, 0)
        contrib = pw * het
        smc += contrib
        breakdown.append(RuleContribution(rule, pw, het, contrib))

    return PureAgnosticSMCResult(
        model_name=model_name,
        smc=smc,
        num_paths=len(paths),
        num_rules_on_paths=len(path_weights),
        het_per_rule=het_per_rule,
        path_weights=path_weights,
        breakdown=breakdown,
        paths=paths,
    )


def compute_pure_smc_v2(
    paths: List[List[str]],
    het_per_rule: Dict[str, int],
    sched_degree: Dict[str, int],
    model_name: str = "",
    sd_cap: int = 3,
    arrival_rate: float = 1.0,
) -> PureAgnosticSMCResult:
    """Enhanced: SMC = arrival_rate * sum pw(r) * min(sd(r), cap) * HET(r)."""
    path_weights: Dict[str, int] = {}
    for path in paths:
        for rule in path:
            path_weights[rule] = path_weights.get(rule, 0) + 1

    breakdown = []
    raw_smc = 0.0
    for rule, pw in sorted(path_weights.items(), key=lambda x: -x[1]):
        het = het_per_rule.get(rule, 0)
        sd = min(sched_degree.get(rule, 1), sd_cap)
        contrib = pw * sd * het
        raw_smc += contrib
        breakdown.append(RuleContribution(rule, pw, het, contrib))

    smc = arrival_rate * raw_smc

    return PureAgnosticSMCResult(
        model_name=model_name,
        smc=smc,
        num_paths=len(paths),
        num_rules_on_paths=len(path_weights),
        arrival_rate=arrival_rate,
        sd_cap=sd_cap,
        het_per_rule=het_per_rule,
        path_weights=path_weights,
        sched_degree=sched_degree,
        breakdown=breakdown,
        paths=paths,
    )
