"""Extract scheduling degree and firing rates from SimASM AST.

Fully formalism-agnostic: uses only generic AST patterns (lib.add counts,
random stream variable references). No field name matching, no formalism
detection.
"""

from typing import Dict, Set, Tuple

from simasm.parser.ast import Program
from simasm.core.rules import (
    Stmt, SeqStmt, IfStmt, WhileStmt, ForallStmt, ChooseStmt, ParStmt,
    LibCallStmt, UpdateStmt,
)
from simasm.core.terms import Term, VariableTerm
from simasm.smc_complexity.profiler.stream_extractor import extract_streams


def extract_scheduling_degree(program: Program) -> Dict[str, int]:
    """Count lib.add calls per rule body. Returns {rule_name: max(1, count)}."""
    result = {}
    for rule in program.rules:
        result[rule.name] = max(1, _count_lib_adds(rule.body))
    if program.main_rule:
        result[program.main_rule.name] = max(1, _count_lib_adds(program.main_rule.body))
    return result


def extract_rule_rates(program: Program) -> Dict[str, float]:
    """Estimate firing rate per rule from delay stream usage.

    Rules referencing a random stream get rate = 1/mean_delay (capped).
    Leaf rules with no stream get the arrival rate (fastest driver).
    Control/dispatcher rules get rate = 1.
    """
    streams = extract_streams(program)
    stream_names = set(streams.keys())
    if not stream_names:
        all_names = set()
        for rule in program.rules:
            all_names.add(rule.name)
        if program.main_rule:
            all_names.add(program.main_rule.name)
        return {n: 1.0 for n in all_names}

    rule_delays: Dict[str, float] = {}
    for rule in program.rules:
        refs = _find_stream_refs(rule.body, stream_names)
        if refs:
            positive_delays = [streams[s].mean_delay for s in refs if streams[s].mean_delay > 0]
            if positive_delays:
                rule_delays[rule.name] = min(positive_delays)

    if not rule_delays:
        all_names = {r.name for r in program.rules}
        if program.main_rule:
            all_names.add(program.main_rule.name)
        return {n: 1.0 for n in all_names}

    lambda_max = 1.0 / max(rule_delays.values())

    from simasm.smc_agnostic.call_graph import build_call_graph
    cg = build_call_graph(program)
    leaves = cg.leaves()

    rates: Dict[str, float] = {}
    for rule in program.rules:
        if rule.name in rule_delays:
            rates[rule.name] = min(1.0 / rule_delays[rule.name], lambda_max)
        elif rule.name in leaves:
            rates[rule.name] = lambda_max
        else:
            rates[rule.name] = 1.0
    if program.main_rule:
        rates[program.main_rule.name] = 1.0
    return rates


def extract_arrival_rate(program: Program) -> float:
    """Extract the total arrival rate from the init block. Finds all iat* parameters.

    Independent Poisson arrival streams superpose into a Poisson process whose
    rate is the sum of the stream rates, so for models with multiple arrival
    streams (e.g., warehouse with iat_c1_mean through iat_c4_mean) the arrival
    rate is sum(1/iat_i). For single-stream models this reduces to 1/iat_mean,
    identical to the previous minimum-IAT convention.
    Returns 1.0 if no IAT parameter found.
    """
    if not program.init:
        return 1.0
    iat_values = _find_all_iat_params(program.init.body)
    rate = sum(1.0 / v for v in iat_values if v > 0)
    if rate > 0:
        return rate
    return 1.0


def _find_all_iat_params(stmt) -> list:
    """Walk init block for all assignments matching iat*_mean := <literal>."""
    from simasm.core.rules import SeqStmt, UpdateStmt
    from simasm.core.terms import LiteralTerm
    values = []
    if isinstance(stmt, UpdateStmt):
        name = getattr(stmt.location, "func_name", None) or str(stmt.location)
        if name.startswith("iat") and "mean" in name and isinstance(stmt.value, LiteralTerm):
            try:
                values.append(float(stmt.value.value))
            except (TypeError, ValueError):
                pass
    elif isinstance(stmt, SeqStmt):
        for s in stmt.statements:
            values.extend(_find_all_iat_params(s))
    return values


def _find_init_param(stmt, param_name: str):
    """Walk init block for an assignment like `param_name := <literal>`."""
    from simasm.core.rules import SeqStmt, UpdateStmt
    from simasm.core.terms import LiteralTerm
    if isinstance(stmt, UpdateStmt):
        name = getattr(stmt.location, "func_name", None) or str(stmt.location)
        if name == param_name and isinstance(stmt.value, LiteralTerm):
            try:
                return float(stmt.value.value)
            except (TypeError, ValueError):
                return None
    elif isinstance(stmt, SeqStmt):
        for s in stmt.statements:
            val = _find_init_param(s, param_name)
            if val is not None:
                return val
    return None


def extract_rate_and_degree(program: Program) -> Tuple[Dict[str, int], Dict[str, float]]:
    return extract_scheduling_degree(program), extract_rule_rates(program)


def _count_lib_adds(stmt: Stmt) -> int:
    if isinstance(stmt, LibCallStmt) and stmt.func_name == "add":
        return 1
    if isinstance(stmt, SeqStmt):
        return sum(_count_lib_adds(s) for s in stmt.statements)
    if isinstance(stmt, IfStmt):
        branches = [_count_lib_adds(stmt.then_body)]
        for _, body in stmt.elseif_branches:
            branches.append(_count_lib_adds(body))
        if stmt.else_body:
            branches.append(_count_lib_adds(stmt.else_body))
        return max(branches)
    if isinstance(stmt, (WhileStmt, ForallStmt, ChooseStmt)):
        return _count_lib_adds(stmt.body)
    if isinstance(stmt, ParStmt):
        return _count_lib_adds(stmt.body)
    return 0


def _find_stream_refs(stmt: Stmt, stream_names: Set[str]) -> Set[str]:
    found: Set[str] = set()
    _scan_stmt(stmt, stream_names, found)
    return found


def _scan_stmt(stmt: Stmt, stream_names: Set[str], found: Set[str]):
    if isinstance(stmt, UpdateStmt):
        _scan_term(stmt.value, stream_names, found)
    elif isinstance(stmt, SeqStmt):
        for s in stmt.statements:
            _scan_stmt(s, stream_names, found)
    elif isinstance(stmt, IfStmt):
        _scan_stmt(stmt.then_body, stream_names, found)
        for _, body in stmt.elseif_branches:
            _scan_stmt(body, stream_names, found)
        if stmt.else_body:
            _scan_stmt(stmt.else_body, stream_names, found)
    elif isinstance(stmt, (WhileStmt, ForallStmt, ChooseStmt, ParStmt)):
        _scan_stmt(stmt.body, stream_names, found)


def _scan_term(term: Term, stream_names: Set[str], found: Set[str]):
    if isinstance(term, VariableTerm) and term.name in stream_names:
        found.add(term.name)
    for attr in ("left", "right", "operand"):
        child = getattr(term, attr, None)
        if child is not None:
            _scan_term(child, stream_names, found)
    if hasattr(term, "arguments"):
        for a in term.arguments:
            _scan_term(a, stream_names, found)
