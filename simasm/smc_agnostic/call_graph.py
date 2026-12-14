"""Build rule call graph from SimASM Program AST."""

from simasm.parser.ast import Program, RuleDecl, DerivedFuncDecl
from simasm.core.rules import (
    Stmt, SeqStmt, IfStmt, WhileStmt, ForallStmt, ChooseStmt, ParStmt,
    RuleCallStmt, LibCallStmt, LetStmt, UpdateStmt,
)
from simasm.core.terms import (
    Term, LiteralTerm, VariableTerm, LocationTerm, LibCallTerm,
)

from .models import CallGraph


def build_call_graph(program: Program) -> CallGraph:
    cg = CallGraph()

    rule_names = {r.name for r in program.rules}
    if program.main_rule:
        rule_names.add(program.main_rule.name)
    derived_names = {d.name for d in program.derived_funcs}

    dispatch_targets = _resolve_dispatch_targets(program)

    if program.main_rule:
        cg.nodes.add(program.main_rule.name)
        _scan_body_for_calls(
            program.main_rule.name, program.main_rule.body,
            cg, rule_names, derived_names, dispatch_targets,
        )

    for rule in program.rules:
        cg.nodes.add(rule.name)
        _scan_body_for_calls(
            rule.name, rule.body,
            cg, rule_names, derived_names, dispatch_targets,
        )

    for df in program.derived_funcs:
        cg.derived_function_nodes.add(df.name)

    return cg


def _resolve_dispatch_targets(program: Program) -> set:
    """Find all string literals assigned to event_rule/bto_activity fields.

    These are the possible targets of lib.apply_rule dynamic dispatch.
    """
    targets = set()
    rule_names = {r.name for r in program.rules}

    for rule in program.rules:
        _collect_dispatch_literals(rule.body, targets, rule_names)
    return targets


def _collect_dispatch_literals(stmt: Stmt, targets: set, rule_names: set):
    if isinstance(stmt, UpdateStmt):
        if isinstance(stmt.location, LocationTerm):
            fname = stmt.location.func_name
            if fname in ("event_rule", "bto_activity"):
                if isinstance(stmt.value, LiteralTerm) and isinstance(stmt.value.value, str):
                    targets.add(stmt.value.value)
    elif isinstance(stmt, SeqStmt):
        for s in stmt.statements:
            _collect_dispatch_literals(s, targets, rule_names)
    elif isinstance(stmt, IfStmt):
        _collect_dispatch_literals(stmt.then_body, targets, rule_names)
        for _, body in stmt.elseif_branches:
            _collect_dispatch_literals(body, targets, rule_names)
        if stmt.else_body:
            _collect_dispatch_literals(stmt.else_body, targets, rule_names)
    elif isinstance(stmt, (WhileStmt, ForallStmt, ChooseStmt)):
        _collect_dispatch_literals(stmt.body, targets, rule_names)
    elif isinstance(stmt, ParStmt):
        _collect_dispatch_literals(stmt.body, targets, rule_names)


def _scan_body_for_calls(
    caller: str,
    stmt: Stmt,
    cg: CallGraph,
    rule_names: set,
    derived_names: set,
    dispatch_targets: set,
):
    if isinstance(stmt, RuleCallStmt):
        callee = _resolve_rule_name(stmt.rule_name)
        if callee and callee in rule_names:
            cg.add_edge(caller, callee)

    elif isinstance(stmt, LibCallStmt):
        if stmt.func_name == "apply_rule":
            for target in dispatch_targets:
                if target in rule_names:
                    cg.add_edge(caller, target, is_dynamic=True)

    elif isinstance(stmt, SeqStmt):
        for s in stmt.statements:
            _scan_body_for_calls(caller, s, cg, rule_names, derived_names, dispatch_targets)

    elif isinstance(stmt, IfStmt):
        _scan_condition_for_derived(caller, stmt.condition, cg, derived_names)
        _scan_body_for_calls(caller, stmt.then_body, cg, rule_names, derived_names, dispatch_targets)
        for cond, body in stmt.elseif_branches:
            _scan_condition_for_derived(caller, cond, cg, derived_names)
            _scan_body_for_calls(caller, body, cg, rule_names, derived_names, dispatch_targets)
        if stmt.else_body:
            _scan_body_for_calls(caller, stmt.else_body, cg, rule_names, derived_names, dispatch_targets)

    elif isinstance(stmt, (WhileStmt, ForallStmt, ChooseStmt)):
        _scan_body_for_calls(caller, stmt.body, cg, rule_names, derived_names, dispatch_targets)

    elif isinstance(stmt, ParStmt):
        _scan_body_for_calls(caller, stmt.body, cg, rule_names, derived_names, dispatch_targets)


def _scan_condition_for_derived(caller: str, term: Term, cg: CallGraph, derived_names: set):
    if isinstance(term, LocationTerm):
        if term.func_name in derived_names and not term.arguments:
            cg.add_edge(caller, term.func_name)
            cg.derived_function_nodes.add(term.func_name)
        for arg in term.arguments:
            _scan_condition_for_derived(caller, arg, cg, derived_names)
    elif isinstance(term, LibCallTerm):
        for arg in term.arguments:
            _scan_condition_for_derived(caller, arg, cg, derived_names)
    elif hasattr(term, 'left') and hasattr(term, 'right'):
        _scan_condition_for_derived(caller, term.left, cg, derived_names)
        _scan_condition_for_derived(caller, term.right, cg, derived_names)
    elif hasattr(term, 'operand'):
        _scan_condition_for_derived(caller, term.operand, cg, derived_names)


def _resolve_rule_name(term: Term) -> str | None:
    if isinstance(term, LiteralTerm) and isinstance(term.value, str):
        return term.value
    if isinstance(term, VariableTerm):
        return term.name
    if isinstance(term, LocationTerm) and not term.arguments:
        return term.func_name
    return None
