"""
analysis.py — AST analysis for model simplification.

Extracts from a parsed Program:
  - Per-rule read/write/guard variable sets
  - Scheduling edges (rule → rule, with delay type and guard)
  - Variable classification (W-relevant, bridge, dead)
  - Dead rule computation (greatest fixed-point)
"""

from dataclasses import dataclass, field
from typing import Dict, FrozenSet, List, Optional, Set, Tuple

from simasm.parser.ast import (
    Program, RuleDecl, MainRuleDecl, InitBlock,
    VarDecl, ConstDecl, DerivedFuncDecl, DynamicFuncDecl,
)
from simasm.core.rules import (
    Stmt, SkipStmt, UpdateStmt, SeqStmt, IfStmt, WhileStmt,
    ForallStmt, LetStmt, RuleCallStmt, LibCallStmt, PrintStmt,
    ChooseStmt, ParStmt, RndCallStmt,
)
from simasm.core.terms import (
    Term, LiteralTerm, VariableTerm, LocationTerm,
    BinaryOpTerm, UnaryOpTerm, ListTerm, TupleTerm,
    NewTerm, LibCallTerm, RndCallTerm, ConditionalTerm,
)


# ============================================================================
# Data structures
# ============================================================================

@dataclass(frozen=True)
class SchedulingEdge:
    """An edge in the rule scheduling graph."""
    source_rule: str
    target_rule: str
    delay_type: str  # "zero" or "positive"
    guard_vars: FrozenSet[str]  # variables referenced in the enclosing if-guard


@dataclass
class RuleAnalysis:
    """Per-rule analysis results."""
    name: str
    writes: Set[str] = field(default_factory=set)
    reads: Set[str] = field(default_factory=set)
    guard_vars: Set[str] = field(default_factory=set)
    schedules: List[SchedulingEdge] = field(default_factory=list)
    direct_calls: Set[str] = field(default_factory=set)


@dataclass
class ModelAnalysis:
    """Complete analysis of a parsed model."""
    state_vars: Set[str]
    constants: Set[str]
    rules: Dict[str, RuleAnalysis]
    scheduling_edges: List[SchedulingEdge]
    infrastructure_vars: Set[str]  # sim_clocktime, future_event_list, current_event, etc.


@dataclass
class DependencyResult:
    """Result of dependency analysis given W."""
    w_vars: Set[str]
    w_observable_rules: Set[str]
    dead_rules: Set[str]
    live_rules: Set[str]
    eliminable_vars: Set[str]
    bridge_vars: Set[str]


# ============================================================================
# AST walkers
# ============================================================================

INFRA_VARS = frozenset({
    "sim_clocktime", "future_event_list", "current_event",
    "sim_end_time",
})

EVENT_DYNAMIC_FUNCS = frozenset({
    "event_rule", "event_scheduled_time", "event_parameters",
})


def _collect_term_locations(term: Term) -> Set[str]:
    """Collect all location/variable names referenced in a term."""
    result = set()
    _walk_term(term, result)
    return result


def _walk_term(term: Term, acc: Set[str]) -> None:
    if isinstance(term, LocationTerm):
        acc.add(term.func_name)
        for arg in term.arguments:
            _walk_term(arg, acc)
    elif isinstance(term, VariableTerm):
        acc.add(term.name)
    elif isinstance(term, BinaryOpTerm):
        _walk_term(term.left, acc)
        _walk_term(term.right, acc)
    elif isinstance(term, UnaryOpTerm):
        _walk_term(term.operand, acc)
    elif isinstance(term, ListTerm):
        for e in term.elements:
            _walk_term(e, acc)
    elif isinstance(term, TupleTerm):
        for e in term.elements:
            _walk_term(e, acc)
    elif isinstance(term, LibCallTerm):
        for a in term.arguments:
            _walk_term(a, acc)
    elif isinstance(term, RndCallTerm):
        for a in term.arguments:
            _walk_term(a, acc)
    elif isinstance(term, ConditionalTerm):
        _walk_term(term.condition, acc)
        _walk_term(term.then_expr, acc)
        _walk_term(term.else_expr, acc)
    elif isinstance(term, (LiteralTerm, NewTerm)):
        pass


def _detect_scheduling(stmts: Tuple[Stmt, ...], enclosing_guard_vars: FrozenSet[str]) -> List[SchedulingEdge]:
    """
    Detect scheduling patterns in a sequence of statements.

    Pattern (EG/ACD):
        let X = new Event
        event_rule(X) := "target_rule_name"
        event_scheduled_time(X) := sim_clocktime [+ delay]
        event_parameters(X) := [...]
        lib.add(future_event_list, X)
    """
    edges = []
    let_vars: Dict[str, bool] = {}  # var_name -> is new Event

    for stmt in stmts:
        if isinstance(stmt, LetStmt) and isinstance(stmt.value, NewTerm):
            let_vars[stmt.var_name] = True

        elif isinstance(stmt, UpdateStmt):
            loc = stmt.location
            if loc.func_name == "event_rule" and len(loc.arguments) == 1:
                arg = loc.arguments[0]
                if isinstance(arg, VariableTerm) and arg.name in let_vars:
                    if isinstance(stmt.value, LiteralTerm) and isinstance(stmt.value.value, str):
                        event_var = arg.name
                        target_rule = stmt.value.value
                        let_vars[event_var] = target_rule  # type: ignore

            elif loc.func_name == "event_scheduled_time" and len(loc.arguments) == 1:
                arg = loc.arguments[0]
                if isinstance(arg, VariableTerm) and arg.name in let_vars:
                    event_var = arg.name
                    delay_type = _detect_delay_type(stmt.value)
                    target = let_vars.get(event_var)
                    if isinstance(target, str):
                        edges.append(SchedulingEdge(
                            source_rule="",  # filled by caller
                            target_rule=target,
                            delay_type=delay_type,
                            guard_vars=enclosing_guard_vars,
                        ))

    return edges


def _detect_delay_type(value: Term) -> str:
    """Determine if scheduling delay is zero or positive."""
    if isinstance(value, LocationTerm) and value.func_name == "sim_clocktime":
        return "zero"
    if isinstance(value, BinaryOpTerm) and value.operator == "+":
        if isinstance(value.left, LocationTerm) and value.left.func_name == "sim_clocktime":
            if isinstance(value.right, LiteralTerm) and value.right.value == 0:
                return "zero"
            return "positive"
        if isinstance(value.left, VariableTerm) and value.left.name == "sim_clocktime":
            return "positive"
    if isinstance(value, VariableTerm) and value.name == "sim_clocktime":
        return "zero"
    return "positive"


# ============================================================================
# Rule body analysis
# ============================================================================

def _analyze_rule_body(
    body: Stmt,
    rule_name: str,
    state_vars: Set[str],
    enclosing_guard_vars: FrozenSet[str] = frozenset(),
) -> RuleAnalysis:
    """Walk a rule body and extract reads, writes, guards, scheduling edges."""
    ra = RuleAnalysis(name=rule_name)
    _walk_stmt(body, ra, state_vars, enclosing_guard_vars)
    for edge in ra.schedules:
        # Fix source_rule (was empty placeholder)
        object.__setattr__(edge, "source_rule", rule_name)
    return ra


def _walk_stmt(
    stmt: Stmt,
    ra: RuleAnalysis,
    sv: Set[str],
    guard_ctx: FrozenSet[str],
) -> None:
    if isinstance(stmt, SkipStmt):
        return

    elif isinstance(stmt, UpdateStmt):
        loc_name = stmt.location.func_name
        if loc_name in sv and loc_name not in EVENT_DYNAMIC_FUNCS:
            ra.writes.add(loc_name)
        for arg in stmt.location.arguments:
            refs = _collect_term_locations(arg)
            ra.reads.update(refs & sv)
        refs = _collect_term_locations(stmt.value)
        ra.reads.update(refs & sv)

    elif isinstance(stmt, SeqStmt):
        edges = _detect_scheduling(stmt.statements, guard_ctx)
        for e in edges:
            ra.schedules.append(e)
        for s in stmt.statements:
            _walk_stmt(s, ra, sv, guard_ctx)

    elif isinstance(stmt, IfStmt):
        cond_refs = _collect_term_locations(stmt.condition)
        cond_vars = cond_refs & sv
        ra.guard_vars.update(cond_vars)
        ra.reads.update(cond_vars)
        new_ctx = guard_ctx | frozenset(cond_vars)
        _walk_stmt(stmt.then_body, ra, sv, new_ctx)
        for cond, body in stmt.elseif_branches:
            ec = _collect_term_locations(cond) & sv
            ra.guard_vars.update(ec)
            ra.reads.update(ec)
            _walk_stmt(body, ra, sv, guard_ctx | frozenset(ec))
        if stmt.else_body:
            _walk_stmt(stmt.else_body, ra, sv, guard_ctx)

    elif isinstance(stmt, WhileStmt):
        cond_refs = _collect_term_locations(stmt.condition) & sv
        ra.guard_vars.update(cond_refs)
        ra.reads.update(cond_refs)
        _walk_stmt(stmt.body, ra, sv, guard_ctx | frozenset(cond_refs))

    elif isinstance(stmt, ForallStmt):
        if stmt.guard:
            g = _collect_term_locations(stmt.guard) & sv
            ra.guard_vars.update(g)
            ra.reads.update(g)
        col_refs = _collect_term_locations(stmt.collection) & sv
        ra.reads.update(col_refs)
        _walk_stmt(stmt.body, ra, sv, guard_ctx)

    elif isinstance(stmt, LetStmt):
        refs = _collect_term_locations(stmt.value) & sv
        ra.reads.update(refs)

    elif isinstance(stmt, RuleCallStmt):
        if isinstance(stmt.rule_name, VariableTerm):
            ra.direct_calls.add(stmt.rule_name.name)
        elif isinstance(stmt.rule_name, LiteralTerm) and isinstance(stmt.rule_name.value, str):
            ra.direct_calls.add(stmt.rule_name.value)
        for arg in stmt.arguments:
            refs = _collect_term_locations(arg) & sv
            ra.reads.update(refs)

    elif isinstance(stmt, LibCallStmt):
        for arg in stmt.arguments:
            refs = _collect_term_locations(arg) & sv
            ra.reads.update(refs)

    elif isinstance(stmt, (PrintStmt,)):
        refs = _collect_term_locations(stmt.expression) & sv
        ra.reads.update(refs)

    elif isinstance(stmt, ChooseStmt):
        col_refs = _collect_term_locations(stmt.collection) & sv
        ra.reads.update(col_refs)
        if stmt.guard:
            g = _collect_term_locations(stmt.guard) & sv
            ra.guard_vars.update(g)
            ra.reads.update(g)
        _walk_stmt(stmt.body, ra, sv, guard_ctx)

    elif isinstance(stmt, ParStmt):
        _walk_stmt(stmt.body, ra, sv, guard_ctx)

    elif isinstance(stmt, RndCallStmt):
        for arg in stmt.arguments:
            refs = _collect_term_locations(arg) & sv
            ra.reads.update(refs)


# ============================================================================
# Top-level analysis
# ============================================================================

def analyze_program(program: Program) -> ModelAnalysis:
    """
    Analyze a parsed Program and extract the scheduling graph
    and per-rule variable dependencies.
    """
    state_vars: Set[str] = set()
    constants: Set[str] = set()

    for v in program.variables:
        state_vars.add(v.name)
    for c in program.constants:
        constants.add(c.name)

    all_known = state_vars | constants

    rule_analyses: Dict[str, RuleAnalysis] = {}
    all_edges: List[SchedulingEdge] = []

    for rule_decl in program.rules:
        ra = _analyze_rule_body(rule_decl.body, rule_decl.name, all_known)
        rule_analyses[rule_decl.name] = ra
        all_edges.extend(ra.schedules)

    # Analyze main rule for direct calls
    if program.main_rule:
        main_ra = _analyze_rule_body(program.main_rule.body, "__main__", all_known)
        rule_analyses["__main__"] = main_ra

    infra = INFRA_VARS & all_known

    return ModelAnalysis(
        state_vars=state_vars,
        constants=constants,
        rules=rule_analyses,
        scheduling_edges=all_edges,
        infrastructure_vars=infra,
    )


def compute_dependencies(analysis: ModelAnalysis, w_vars: Set[str]) -> DependencyResult:
    """
    Given a ModelAnalysis and a set of W-relevant variable names,
    compute dead rules, observable rules, and variable classification.

    Works for all three formalisms:
    - EG/ACD: rules connected via FEL scheduling edges (event_rule pattern)
    - DEVS: rules connected via direct_calls (RuleCallStmt in simulator_step/route_output)
    Both paths feed into the same dead-rule fixed-point computation.
    """
    # W-observable rules: those that write at least one W variable
    w_observable = set()
    for name, ra in analysis.rules.items():
        if name == "__main__":
            continue
        if ra.writes & w_vars:
            w_observable.add(name)

    # Directly-called rules are always live (called via RuleCallStmt, not FEL)
    directly_called: Set[str] = set()
    for name, ra in analysis.rules.items():
        directly_called.update(ra.direct_calls)

    always_live = w_observable | directly_called

    # Dead rule computation (greatest fixed-point)
    # A rule is dead if:
    #   (a) NOT in always_live, AND
    #   (b) all rules it schedules are also dead
    candidate_dead = set(analysis.rules.keys()) - always_live - {"__main__"}

    changed = True
    while changed:
        changed = False
        still_dead = set()
        for name in candidate_dead:
            ra = analysis.rules[name]
            schedules_live = False
            for edge in ra.schedules:
                if edge.target_rule not in candidate_dead:
                    schedules_live = True
                    break
            if schedules_live:
                changed = True
            else:
                still_dead.add(name)
        if still_dead != candidate_dead:
            changed = True
        candidate_dead = still_dead

    dead_rules = candidate_dead
    live_rules = set(analysis.rules.keys()) - dead_rules

    # Variable classification
    all_vars = analysis.state_vars | analysis.constants
    eliminable = set()
    for v in all_vars:
        if v in w_vars:
            continue
        if v in analysis.infrastructure_vars:
            continue
        # Check if any live rule writes or guards on this var
        used_by_live = False
        for rname in live_rules:
            ra = analysis.rules.get(rname)
            if ra and v in (ra.writes | ra.guard_vars):
                used_by_live = True
                break
        if not used_by_live:
            eliminable.add(v)

    bridge = (all_vars - w_vars - eliminable - analysis.infrastructure_vars
              - {v for v in all_vars if v in EVENT_DYNAMIC_FUNCS})

    return DependencyResult(
        w_vars=w_vars,
        w_observable_rules=w_observable,
        dead_rules=dead_rules,
        live_rules=live_rules,
        eliminable_vars=eliminable,
        bridge_vars=bridge,
    )


def compute_safe_closure(analysis: ModelAnalysis, w_vars: Set[str]) -> Set[str]:
    """
    Compute the safe closure W_closed: the minimal superset of w_vars
    such that simplifying with W_closed guarantees stutter equivalence.

    Algorithm: starting from W-observable rules (those that write W vars),
    transitively follow scheduling edges and direct calls, collecting
    all variables that any reachable rule reads or guards on. These
    variables must remain updated for the scheduling chain to function
    identically to the original model.

    Returns the closed set of variable names (W_closed ⊇ w_vars).
    """
    all_vars = analysis.state_vars | analysis.constants

    # Step 1: find all rules reachable from W-observable rules
    # via scheduling edges (reverse direction: who schedules whom)
    # and direct calls
    w_observable = set()
    for name, ra in analysis.rules.items():
        if name == "__main__":
            continue
        if ra.writes & w_vars:
            w_observable.add(name)

    # Build reverse scheduling graph: target → set of sources
    reverse_sched: Dict[str, Set[str]] = {}
    for name, ra in analysis.rules.items():
        for edge in ra.schedules:
            reverse_sched.setdefault(edge.target_rule, set()).add(name)

    # Build reverse call graph: callee → set of callers
    reverse_calls: Dict[str, Set[str]] = {}
    for name, ra in analysis.rules.items():
        for callee in ra.direct_calls:
            reverse_calls.setdefault(callee, set()).add(name)

    # BFS forward from W-observable rules through scheduling + call edges
    # to find all rules on paths that feed W-observable state
    reachable: Set[str] = set()
    frontier = list(w_observable)
    while frontier:
        rule_name = frontier.pop()
        if rule_name in reachable:
            continue
        reachable.add(rule_name)
        ra = analysis.rules.get(rule_name)
        if not ra:
            continue
        # Follow scheduling edges forward (this rule schedules others)
        for edge in ra.schedules:
            if edge.target_rule not in reachable:
                frontier.append(edge.target_rule)
        # Follow direct calls forward
        for callee in ra.direct_calls:
            if callee not in reachable:
                frontier.append(callee)

    # Also BFS backward: who schedules/calls the W-observable rules?
    # Those upstream rules' guard variables must also be kept.
    upstream: Set[str] = set()
    frontier = list(w_observable)
    while frontier:
        rule_name = frontier.pop()
        if rule_name in upstream:
            continue
        upstream.add(rule_name)
        for src in reverse_sched.get(rule_name, set()):
            if src not in upstream:
                frontier.append(src)
        for caller in reverse_calls.get(rule_name, set()):
            if caller not in upstream:
                frontier.append(caller)

    all_relevant_rules = reachable | upstream

    # Step 2: collect all variables read or guarded by relevant rules
    w_closed = set(w_vars)
    for rname in all_relevant_rules:
        ra = analysis.rules.get(rname)
        if not ra:
            continue
        w_closed.update(ra.reads & all_vars)
        w_closed.update(ra.writes & all_vars)
        w_closed.update(ra.guard_vars & all_vars)

    # Remove infrastructure vars (they're always kept separately)
    w_closed -= analysis.infrastructure_vars
    # Remove event dynamic function names
    w_closed -= EVENT_DYNAMIC_FUNCS

    return w_closed


def compute_cone_of_influence(analysis: ModelAnalysis, w_vars: Set[str]) -> Set[str]:
    """
    Compute the cone of influence: backward data-flow slice from W.

    Tighter than safe closure because it follows data dependencies (read/write)
    rather than scheduling reachability. A variable v is in the cone iff there
    exists a chain of rules such that v is READ by a rule that (transitively)
    WRITES to a W variable.

    Returns the cone set (W_cone ⊇ w_vars, W_cone ⊆ W_safe_closure).
    """
    writers_of: Dict[str, Set[str]] = {}
    for rname, ra in analysis.rules.items():
        if rname == "__main__":
            continue
        for v in ra.writes:
            writers_of.setdefault(v, set()).add(rname)

    cone = set(w_vars)
    frontier = set(w_vars)
    visited_rules: Set[str] = set()
    infra = analysis.infrastructure_vars | EVENT_DYNAMIC_FUNCS

    while frontier:
        new_frontier: Set[str] = set()
        rules_to_visit: Set[str] = set()
        for v in frontier:
            for rname in writers_of.get(v, set()):
                if rname not in visited_rules:
                    rules_to_visit.add(rname)
                    visited_rules.add(rname)
        for rname in rules_to_visit:
            ra = analysis.rules[rname]
            new_vars = (ra.reads | ra.guard_vars) - cone - infra
            new_frontier.update(new_vars)
            cone.update(new_vars)
        frontier = new_frontier

    return cone
