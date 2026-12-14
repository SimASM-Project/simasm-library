"""Formalism-agnostic SMC analysis via rule call graph and scheduling writes."""

from pathlib import Path
from typing import Dict, Union

from simasm.parser.parser import parse_file
from simasm.parser.ast import Program
from simasm.smc_complexity.het_calculator import _cost_stmt
from simasm.smc_complexity.profiler.stream_extractor import extract_streams

from .models import AgnosticSMCResult, PureAgnosticSMCResult
from .call_graph import build_call_graph
from .entity_identifier import identify_entities, get_entity_rule_set
from .scheduling_writes import extract_writes
from .interaction_graph import build_interaction_graph
from .rate_solver import solve_rates
from .smc_calculator import compute_smc
from .path_enumerator import enumerate_paths
from .pure_smc_calculator import compute_pure_smc, compute_pure_smc_v2
from .rate_degree_extractor import extract_rate_and_degree, extract_arrival_rate


def compute_smc_agnostic(
    simasm_path: Union[str, Path],
    model_name: str | None = None,
) -> AgnosticSMCResult:
    if model_name is None:
        model_name = Path(simasm_path).stem

    program = parse_file(str(simasm_path))
    return compute_smc_agnostic_from_program(program, model_name)


def compute_smc_agnostic_from_program(
    program: Program,
    model_name: str = "",
) -> AgnosticSMCResult:
    # Step 1: Build call graph and identify entities
    cg = build_call_graph(program)
    entities = identify_entities(cg)
    entity_rule_set = get_entity_rule_set(entities)

    # Step 2: Extract random streams for delay resolution
    streams = extract_streams(program)
    stream_means = {name: info.mean_delay for name, info in streams.items()}

    # Step 3: Detect scheduling writes
    writes = extract_writes(program, entities, stream_means)

    # Step 4: Build interaction graph
    graph = build_interaction_graph(entities, writes)

    # Step 5: Solve rates
    rates = solve_rates(graph)

    # Step 6: Compute HET for all rules
    het_per_rule = _compute_all_het(program)

    # Step 7: Classify control rules (everything not entity, not derived function)
    control_rules = _classify_control_rules(program, entity_rule_set, cg)

    # Step 8: Compute SMC
    return compute_smc(
        entities, graph, rates, het_per_rule,
        control_rules, writes, model_name,
    )


def _compute_all_het(program: Program) -> Dict[str, int]:
    het = {}
    for rule in program.rules:
        het[rule.name] = _cost_stmt(rule.body)
    if program.main_rule:
        het[program.main_rule.name] = _cost_stmt(program.main_rule.body)
    return het


def _classify_control_rules(program, entity_rule_set, cg):
    derived_names = cg.derived_function_nodes
    control = []

    if program.main_rule:
        control.append(program.main_rule.name)

    for rule in program.rules:
        if rule.name not in entity_rule_set and rule.name not in derived_names:
            control.append(rule.name)

    return control


def compute_pure_agnostic_smc(
    simasm_path: Union[str, Path],
    model_name: str | None = None,
) -> PureAgnosticSMCResult:
    """Compute pure formalism-agnostic SMC from SimASM source only.

    No JSON spec, no formalism detection. Uses call-graph paths and HET.
    """
    if model_name is None:
        model_name = Path(simasm_path).stem

    program = parse_file(str(simasm_path))
    return compute_pure_agnostic_smc_from_program(program, model_name)


def compute_pure_agnostic_smc_from_program(
    program: Program,
    model_name: str = "",
) -> PureAgnosticSMCResult:
    cg = build_call_graph(program)
    het_per_rule = _compute_all_het(program)

    source = program.main_rule.name if program.main_rule else "main"
    paths = enumerate_paths(cg, source=source)

    return compute_pure_smc(paths, het_per_rule, model_name)


def compute_pure_agnostic_smc_v2(
    simasm_path: Union[str, Path],
    model_name: str | None = None,
) -> PureAgnosticSMCResult:
    """Enhanced SMC: lambda * Σ pw * min(sd,3) * HET, where lambda = Σ 1/iat_i
    is the superposition of all declared arrival streams. Fully agnostic."""
    if model_name is None:
        model_name = Path(simasm_path).stem

    program = parse_file(str(simasm_path))
    cg = build_call_graph(program)
    het_per_rule = _compute_all_het(program)
    sched_degree, _ = extract_rate_and_degree(program)
    arr_rate = extract_arrival_rate(program)

    source = program.main_rule.name if program.main_rule else "main"
    paths = enumerate_paths(cg, source=source)

    return compute_pure_smc_v2(paths, het_per_rule, sched_degree, model_name,
                               arrival_rate=arr_rate)
