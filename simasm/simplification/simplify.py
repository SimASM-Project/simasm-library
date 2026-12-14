"""
simplify.py — Apply simplification rules to a parsed Program.

Rules:
  S1: Variable projection — remove non-W update statements from rules
  S2: Dead rule elimination — remove dead rules and their scheduling
  S3: Zero-delay chain merging — merge zero-delay unconditional chains

All rules operate on the immutable AST by constructing new nodes.
"""

from typing import Dict, Optional, Set, Tuple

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
    BinaryOpTerm, UnaryOpTerm,
)
from simasm.simplification.analysis import (
    ModelAnalysis, DependencyResult, EVENT_DYNAMIC_FUNCS, INFRA_VARS,
    _collect_term_locations,
)


# ============================================================================
# S1: Variable Projection
# ============================================================================

def apply_s1(stmt: Stmt, keep_vars: Set[str]) -> Stmt:
    """
    Remove update statements that write to variables not in keep_vars.
    Infrastructure vars (sim_clocktime, FEL, etc.) and event dynamic
    functions are always retained.
    """
    always_keep = keep_vars | INFRA_VARS | EVENT_DYNAMIC_FUNCS
    return _project_stmt(stmt, always_keep)


def _project_stmt(stmt: Stmt, keep: Set[str]) -> Stmt:
    if isinstance(stmt, SkipStmt):
        return stmt

    elif isinstance(stmt, UpdateStmt):
        loc_name = stmt.location.func_name
        if loc_name in keep:
            return stmt
        return SkipStmt()

    elif isinstance(stmt, SeqStmt):
        new_stmts = []
        for s in stmt.statements:
            projected = _project_stmt(s, keep)
            if not isinstance(projected, SkipStmt):
                new_stmts.append(projected)
        if not new_stmts:
            return SkipStmt()
        if len(new_stmts) == 1:
            return new_stmts[0]
        return SeqStmt(tuple(new_stmts))

    elif isinstance(stmt, IfStmt):
        then_proj = _project_stmt(stmt.then_body, keep)
        elseif_proj = tuple(
            (cond, _project_stmt(body, keep))
            for cond, body in stmt.elseif_branches
        )
        else_proj = _project_stmt(stmt.else_body, keep) if stmt.else_body else None
        return IfStmt(
            condition=stmt.condition,
            then_body=then_proj,
            elseif_branches=elseif_proj,
            else_body=else_proj,
        )

    elif isinstance(stmt, WhileStmt):
        return WhileStmt(
            condition=stmt.condition,
            body=_project_stmt(stmt.body, keep),
        )

    elif isinstance(stmt, ForallStmt):
        return ForallStmt(
            var_name=stmt.var_name,
            collection=stmt.collection,
            body=_project_stmt(stmt.body, keep),
            guard=stmt.guard,
        )

    elif isinstance(stmt, ChooseStmt):
        return ChooseStmt(
            var_name=stmt.var_name,
            collection=stmt.collection,
            body=_project_stmt(stmt.body, keep),
            guard=stmt.guard,
        )

    elif isinstance(stmt, ParStmt):
        return ParStmt(body=_project_stmt(stmt.body, keep))

    elif isinstance(stmt, (LetStmt, RuleCallStmt, LibCallStmt,
                           PrintStmt, RndCallStmt)):
        return stmt

    return stmt


# ============================================================================
# S2: Dead Rule Elimination
# ============================================================================

def apply_s2(program: Program, dead_rules: Set[str]) -> Program:
    """
    Remove dead rules from the program and remove scheduling edges to them.
    Returns a new Program with dead rules removed.
    """
    if not dead_rules:
        return program

    new_rules = []
    for rule_decl in program.rules:
        if rule_decl.name in dead_rules:
            continue
        new_body = _remove_dead_scheduling(rule_decl.body, dead_rules)
        new_rules.append(RuleDecl(
            name=rule_decl.name,
            params=rule_decl.params,
            body=new_body,
        ))

    new_prog = Program(
        imports=program.imports,
        domains=program.domains,
        constants=program.constants,
        variables=program.variables,
        static_funcs=program.static_funcs,
        dynamic_funcs=program.dynamic_funcs,
        derived_funcs=program.derived_funcs,
        rules=new_rules,
        main_rule=program.main_rule,
        init=program.init,
    )
    return new_prog


def _remove_dead_scheduling(stmt: Stmt, dead: Set[str]) -> Stmt:
    """Remove scheduling blocks that target dead rules."""
    if isinstance(stmt, SeqStmt):
        new_stmts = []
        skip_until_add = set()
        i = 0
        stmts = list(stmt.statements)
        while i < len(stmts):
            s = stmts[i]
            if isinstance(s, LetStmt) and _is_event_let(s):
                target = _find_scheduling_target(stmts, i, s.var_name)
                if target and target in dead:
                    # Skip this entire scheduling block (let + updates + lib.add)
                    skip_until_add.add(s.var_name)
                    i += 1
                    continue
            if isinstance(s, UpdateStmt) and _targets_event_var(s, skip_until_add):
                i += 1
                continue
            if isinstance(s, LibCallStmt) and _is_fel_add(s, skip_until_add):
                skip_until_add.discard(_get_add_var(s))
                i += 1
                continue
            projected = _remove_dead_scheduling(s, dead)
            if not isinstance(projected, SkipStmt):
                new_stmts.append(projected)
            i += 1

        if not new_stmts:
            return SkipStmt()
        if len(new_stmts) == 1:
            return new_stmts[0]
        return SeqStmt(tuple(new_stmts))

    elif isinstance(stmt, IfStmt):
        then_new = _remove_dead_scheduling(stmt.then_body, dead)
        elseif_new = tuple(
            (c, _remove_dead_scheduling(b, dead))
            for c, b in stmt.elseif_branches
        )
        else_new = (_remove_dead_scheduling(stmt.else_body, dead)
                    if stmt.else_body else None)

        # If the entire if-block becomes skip, collapse it
        all_skip = isinstance(then_new, SkipStmt)
        all_skip = all_skip and all(isinstance(b, SkipStmt) for _, b in elseif_new)
        all_skip = all_skip and (else_new is None or isinstance(else_new, SkipStmt))
        if all_skip:
            return SkipStmt()

        return IfStmt(
            condition=stmt.condition,
            then_body=then_new,
            elseif_branches=elseif_new,
            else_body=else_new,
        )

    return stmt


def _is_event_let(stmt: LetStmt) -> bool:
    from simasm.core.terms import NewTerm
    return isinstance(stmt.value, NewTerm) and stmt.value.domain == "Event"


def _find_scheduling_target(stmts: list, let_idx: int, var_name: str) -> Optional[str]:
    """Look ahead from a let-new-Event to find event_rule(var) := 'target'."""
    for j in range(let_idx + 1, min(let_idx + 6, len(stmts))):
        s = stmts[j]
        if isinstance(s, UpdateStmt):
            loc = s.location
            if (loc.func_name == "event_rule"
                    and len(loc.arguments) == 1
                    and isinstance(loc.arguments[0], VariableTerm)
                    and loc.arguments[0].name == var_name
                    and isinstance(s.value, LiteralTerm)
                    and isinstance(s.value.value, str)):
                return s.value.value
    return None


def _targets_event_var(stmt: UpdateStmt, skip_vars: Set[str]) -> bool:
    loc = stmt.location
    if loc.func_name in {"event_rule", "event_scheduled_time", "event_parameters"}:
        if len(loc.arguments) == 1 and isinstance(loc.arguments[0], VariableTerm):
            return loc.arguments[0].name in skip_vars
    return False


def _is_fel_add(stmt: LibCallStmt, skip_vars: Set[str]) -> bool:
    if stmt.func_name == "add" and len(stmt.arguments) == 2:
        arg0, arg1 = stmt.arguments
        if isinstance(arg1, VariableTerm) and arg1.name in skip_vars:
            return True
    return False


def _get_add_var(stmt: LibCallStmt) -> Optional[str]:
    if stmt.func_name == "add" and len(stmt.arguments) == 2:
        arg1 = stmt.arguments[1]
        if isinstance(arg1, VariableTerm):
            return arg1.name
    return None


# ============================================================================
# S4: Guard-TRUE Replacement
# ============================================================================

def apply_s4(stmt: Stmt, w_vars: Set[str], infra_vars: Set[str],
             noncasc_targets: Optional[Set[str]] = None) -> Stmt:
    """
    Replace guards on eliminated variables with TRUE, but ONLY for
    if-blocks that schedule non-cascading targets. Cascading guards
    (zero-delay self-loops) are left as-is to prevent infinite loops.

    Args:
        stmt: Rule body
        w_vars: W-relevant variable names
        infra_vars: Infrastructure variable names
        noncasc_targets: Set of rule names that are non-cascading targets
            from this rule. If-blocks scheduling these targets get Guard-TRUE.
    """
    kept = w_vars | infra_vars | EVENT_DYNAMIC_FUNCS
    return _guard_true_selective(stmt, kept, noncasc_targets or set())


def _guard_true_selective(stmt: Stmt, kept: Set[str], noncasc: Set[str]) -> Stmt:
    """Apply Guard-TRUE only to if-blocks that schedule non-cascading targets."""
    if isinstance(stmt, SkipStmt):
        return stmt

    elif isinstance(stmt, SeqStmt):
        new_stmts = []
        for s in stmt.statements:
            r = _guard_true_selective(s, kept, noncasc)
            if not isinstance(r, SkipStmt):
                new_stmts.append(r)
        if not new_stmts:
            return SkipStmt()
        if len(new_stmts) == 1:
            return new_stmts[0]
        return SeqStmt(tuple(new_stmts))

    elif isinstance(stmt, IfStmt):
        cond_vars = _collect_term_locations(stmt.condition)
        has_eliminated = bool(cond_vars - kept)

        if has_eliminated and _if_schedules_noncascading(stmt.then_body, noncasc):
            all_eliminated = not bool(cond_vars & kept)
            then_new = _guard_true_selective(stmt.then_body, kept, noncasc)
            if all_eliminated:
                return then_new
            new_cond = _replace_eliminated_in_term(stmt.condition, kept)
            elseif_new = tuple(
                (_replace_eliminated_in_term(c, kept),
                 _guard_true_selective(b, kept, noncasc))
                for c, b in stmt.elseif_branches
            )
            else_new = (_guard_true_selective(stmt.else_body, kept, noncasc)
                        if stmt.else_body else None)
            return IfStmt(condition=new_cond, then_body=then_new,
                          elseif_branches=elseif_new, else_body=else_new)

        then_new = _guard_true_selective(stmt.then_body, kept, noncasc)
        elseif_new = tuple(
            (c, _guard_true_selective(b, kept, noncasc))
            for c, b in stmt.elseif_branches
        )
        else_new = (_guard_true_selective(stmt.else_body, kept, noncasc)
                    if stmt.else_body else None)
        return IfStmt(condition=stmt.condition, then_body=then_new,
                      elseif_branches=elseif_new, else_body=else_new)

    elif isinstance(stmt, WhileStmt):
        return WhileStmt(condition=stmt.condition,
                         body=_guard_true_selective(stmt.body, kept, noncasc))

    elif isinstance(stmt, ForallStmt):
        return ForallStmt(var_name=stmt.var_name, collection=stmt.collection,
                          body=_guard_true_selective(stmt.body, kept, noncasc),
                          guard=stmt.guard)

    elif isinstance(stmt, ChooseStmt):
        return ChooseStmt(var_name=stmt.var_name, collection=stmt.collection,
                          body=_guard_true_selective(stmt.body, kept, noncasc),
                          guard=stmt.guard)

    elif isinstance(stmt, ParStmt):
        return ParStmt(body=_guard_true_selective(stmt.body, kept, noncasc))

    return stmt


def _if_schedules_noncascading(body: Stmt, noncasc: Set[str]) -> bool:
    """Check if a statement body schedules any non-cascading target."""
    if isinstance(body, SeqStmt):
        for s in body.statements:
            if isinstance(s, UpdateStmt):
                loc = s.location
                if (loc.func_name == "event_rule" and isinstance(s.value, LiteralTerm)
                        and isinstance(s.value.value, str)):
                    if s.value.value in noncasc:
                        return True
    elif isinstance(body, UpdateStmt):
        loc = body.location
        if (loc.func_name == "event_rule" and isinstance(body.value, LiteralTerm)
                and isinstance(body.value.value, str)):
            if body.value.value in noncasc:
                return True
    return False


def _replace_eliminated_in_term(term: Term, kept: Set[str]) -> Term:
    """
    In a boolean expression, replace subexpressions that reference only
    eliminated variables with LiteralTerm(True).
    """
    if isinstance(term, BinaryOpTerm):
        if term.operator in ("and", "or"):
            left_vars = _collect_term_locations(term.left)
            right_vars = _collect_term_locations(term.right)
            left_all_elim = not bool(left_vars & kept)
            right_all_elim = not bool(right_vars & kept)

            if left_all_elim and right_all_elim:
                return LiteralTerm(True)
            elif left_all_elim:
                new_right = _replace_eliminated_in_term(term.right, kept)
                if term.operator == "and":
                    return new_right
                else:
                    return LiteralTerm(True)
            elif right_all_elim:
                new_left = _replace_eliminated_in_term(term.left, kept)
                if term.operator == "and":
                    return new_left
                else:
                    return LiteralTerm(True)
            else:
                return BinaryOpTerm(
                    operator=term.operator,
                    left=_replace_eliminated_in_term(term.left, kept),
                    right=_replace_eliminated_in_term(term.right, kept),
                )

        refs = _collect_term_locations(term)
        if not bool(refs & kept):
            return LiteralTerm(True)
        return term

    elif isinstance(term, UnaryOpTerm):
        refs = _collect_term_locations(term)
        if not bool(refs & kept):
            return LiteralTerm(True)
        return term

    return term


# ============================================================================
# S3: Zero-Delay Chain Merging (placeholder — complex, implement later)
# ============================================================================

def apply_s3(program: Program, analysis: ModelAnalysis) -> Program:
    """
    Merge zero-delay unconditional scheduling chains.
    Currently a no-op placeholder — S3 requires careful analysis
    of chain safety conditions.
    """
    return program


# ============================================================================
# Combined simplification
# ============================================================================

def simplify_program(
    program: Program,
    w_vars: Set[str],
    analysis: ModelAnalysis,
    deps: DependencyResult,
    enable_s1: bool = True,
    enable_s2: bool = True,
    enable_s3: bool = False,
    enable_s4: bool = False,
) -> Program:
    """
    Apply simplification rules to a Program.

    Args:
        program: Parsed .simasm program
        w_vars: Set of W-relevant variable names
        analysis: ModelAnalysis from analyze_program()
        deps: DependencyResult from compute_dependencies()
        enable_s1: Apply variable projection
        enable_s2: Apply dead rule elimination
        enable_s3: Apply zero-delay chain merging

    Returns:
        New Program with simplification applied
    """
    result = program

    # S1: Variable projection on rule bodies
    if enable_s1:
        keep = w_vars | analysis.infrastructure_vars | analysis.constants
        new_rules = []
        for rd in result.rules:
            new_body = apply_s1(rd.body, keep)
            new_rules.append(RuleDecl(name=rd.name, params=rd.params, body=new_body))
        result = Program(
            imports=result.imports,
            domains=result.domains,
            constants=result.constants,
            variables=result.variables,
            static_funcs=result.static_funcs,
            dynamic_funcs=result.dynamic_funcs,
            derived_funcs=result.derived_funcs,
            rules=new_rules,
            main_rule=result.main_rule,
            init=result.init,
        )

    # S4: Guard-TRUE replacement (apply before S2 so dead rules see the change)
    if enable_s4:
        cascading_edges = _find_cascading_edges(analysis)
        new_rules = []
        for rd in result.rules:
            noncasc = _noncascading_targets_for_rule(rd.name, analysis, cascading_edges)
            new_body = apply_s4(rd.body, w_vars, analysis.infrastructure_vars, noncasc)
            new_rules.append(RuleDecl(name=rd.name, params=rd.params, body=new_body))
        result = Program(
            imports=result.imports,
            domains=result.domains,
            constants=result.constants,
            variables=result.variables,
            static_funcs=result.static_funcs,
            dynamic_funcs=result.dynamic_funcs,
            derived_funcs=result.derived_funcs,
            rules=new_rules,
            main_rule=result.main_rule,
            init=result.init,
        )

    # S2: Dead rule elimination
    if enable_s2:
        result = apply_s2(result, deps.dead_rules)

    # S3: Zero-delay chain merging
    if enable_s3:
        result = apply_s3(result, analysis)

    # Keep ALL variable declarations — eliminated vars become "ghost variables"
    # that retain their initial value so guards can still evaluate.
    # Only remove derived functions that reference eliminated variables.
    if enable_s1:
        all_kept = (w_vars | analysis.infrastructure_vars | analysis.constants
                    | {v.name for v in result.variables})
        new_derived = [d for d in result.derived_funcs
                       if _derived_only_references(d, all_kept, w_vars)]
        result.derived_funcs = new_derived

    # Keep ALL init values — ghost vars need their initial values for guards.
    # No init block simplification: every var must be initialized.

    return result


def _build_rule_stream_map(analysis: ModelAnalysis, program: Program) -> Dict[str, Set[str]]:
    """
    For each rule, find which random stream variables it draws
    via scheduling delay expressions (event_scheduled_time := ... + stream_var).
    """
    from simasm.parser.ast import RndStreamType
    stream_var_names = set()
    for v in program.variables:
        if isinstance(v.type_expr, RndStreamType):
            stream_var_names.add(v.name)

    rule_streams: Dict[str, Set[str]] = {}
    for rd in program.rules:
        streams = set()
        _find_streams_in_stmt(rd.body, stream_var_names, streams)
        if streams:
            rule_streams[rd.name] = streams
    return rule_streams


def _find_streams_in_stmt(stmt: Stmt, stream_names: Set[str], acc: Set[str]) -> None:
    if isinstance(stmt, UpdateStmt):
        refs = _collect_term_locations(stmt.value)
        acc.update(refs & stream_names)
    elif isinstance(stmt, SeqStmt):
        for s in stmt.statements:
            _find_streams_in_stmt(s, stream_names, acc)
    elif isinstance(stmt, IfStmt):
        _find_streams_in_stmt(stmt.then_body, stream_names, acc)
        for _, b in stmt.elseif_branches:
            _find_streams_in_stmt(b, stream_names, acc)
        if stmt.else_body:
            _find_streams_in_stmt(stmt.else_body, stream_names, acc)
    elif isinstance(stmt, (WhileStmt,)):
        _find_streams_in_stmt(stmt.body, stream_names, acc)
    elif isinstance(stmt, (ForallStmt, ChooseStmt)):
        _find_streams_in_stmt(stmt.body, stream_names, acc)
    elif isinstance(stmt, ParStmt):
        _find_streams_in_stmt(stmt.body, stream_names, acc)


def apply_stream_sync(stmt: Stmt, rule_name: str, analysis: ModelAnalysis,
                      cascading_edges: Set[Tuple[str, str]],
                      rule_streams: Dict[str, Set[str]],
                      kept: Set[str]) -> Stmt:
    """
    For frozen cascading guards: add dummy random draws in else branch
    to keep random streams synchronized with the original model.
    """
    if isinstance(stmt, SeqStmt):
        new_stmts = []
        for s in stmt.statements:
            r = apply_stream_sync(s, rule_name, analysis, cascading_edges,
                                  rule_streams, kept)
            new_stmts.append(r)
        return SeqStmt(tuple(new_stmts))

    elif isinstance(stmt, IfStmt):
        cond_vars = _collect_term_locations(stmt.condition)
        has_eliminated = bool(cond_vars - kept)

        if has_eliminated:
            target = _get_scheduling_target_from_body(stmt.then_body)
            if target and (rule_name, target) in cascading_edges:
                streams_needed = rule_streams.get(target, set())
                if streams_needed:
                    dummy_stmts = [
                        LetStmt(var_name=f"_sync_{sn}", value=VariableTerm(sn))
                        for sn in sorted(streams_needed)
                    ]
                    if len(dummy_stmts) == 1:
                        else_body = dummy_stmts[0]
                    else:
                        else_body = SeqStmt(tuple(dummy_stmts))

                    then_new = apply_stream_sync(
                        stmt.then_body, rule_name, analysis,
                        cascading_edges, rule_streams, kept)
                    return IfStmt(
                        condition=stmt.condition,
                        then_body=then_new,
                        elseif_branches=stmt.elseif_branches,
                        else_body=else_body,
                    )

        then_new = apply_stream_sync(stmt.then_body, rule_name, analysis,
                                     cascading_edges, rule_streams, kept)
        elseif_new = tuple(
            (c, apply_stream_sync(b, rule_name, analysis, cascading_edges,
                                  rule_streams, kept))
            for c, b in stmt.elseif_branches
        )
        else_new = (apply_stream_sync(stmt.else_body, rule_name, analysis,
                                      cascading_edges, rule_streams, kept)
                    if stmt.else_body else None)
        return IfStmt(condition=stmt.condition, then_body=then_new,
                      elseif_branches=elseif_new, else_body=else_new)

    return stmt


def _get_scheduling_target_from_body(body: Stmt) -> Optional[str]:
    """Extract the target rule name from a scheduling block."""
    stmts = []
    if isinstance(body, SeqStmt):
        stmts = list(body.statements)
    else:
        stmts = [body]
    for s in stmts:
        if isinstance(s, UpdateStmt):
            if (s.location.func_name == "event_rule"
                    and isinstance(s.value, LiteralTerm)
                    and isinstance(s.value.value, str)):
                return s.value.value
    return None


def _find_cascading_edges(analysis: ModelAnalysis) -> Set[Tuple[str, str]]:
    """
    Find cascading edges: zero-delay scheduling edges (A → B) where B can
    reach A via any path (forming a cycle). Returns set of (source, target) tuples.
    """
    any_targets: dict = {}
    for edge in analysis.scheduling_edges:
        any_targets.setdefault(edge.source_rule, set()).add(edge.target_rule)

    cascading = set()
    for edge in analysis.scheduling_edges:
        if edge.delay_type != "zero":
            continue
        if _can_reach(edge.target_rule, edge.source_rule, any_targets):
            cascading.add((edge.source_rule, edge.target_rule))

    return cascading


def _noncascading_targets_for_rule(
    rule_name: str, analysis: ModelAnalysis,
    cascading_edges: Set[Tuple[str, str]]
) -> Set[str]:
    """
    For a given rule, find which zero-delay scheduling targets are
    non-cascading (safe for Guard-TRUE).
    """
    ra = analysis.rules.get(rule_name)
    if not ra:
        return set()
    noncasc = set()
    for edge in ra.schedules:
        if edge.delay_type == "zero" and edge.guard_vars:
            if (rule_name, edge.target_rule) not in cascading_edges:
                noncasc.add(edge.target_rule)
    return noncasc


def _can_reach(start: str, target: str, adj: dict, max_depth: int = 20) -> bool:
    """BFS: can start reach target via adjacency edges?"""
    visited = set()
    frontier = [start]
    for _ in range(max_depth):
        if not frontier:
            return False
        next_frontier = []
        for node in frontier:
            if node == target:
                return True
            if node in visited:
                continue
            visited.add(node)
            for neighbor in adj.get(node, set()):
                if neighbor not in visited:
                    next_frontier.append(neighbor)
        frontier = next_frontier
    return False


def _derived_only_references(decl: DerivedFuncDecl, all_vars: Set[str],
                             w_vars: Set[str]) -> bool:
    """Keep a derived function only if ALL referenced state vars are in W or infra."""
    from simasm.simplification.analysis import _collect_term_locations, INFRA_VARS
    refs = _collect_term_locations(decl.body)
    state_refs = refs & all_vars
    allowed = w_vars | INFRA_VARS
    return state_refs.issubset(allowed)
