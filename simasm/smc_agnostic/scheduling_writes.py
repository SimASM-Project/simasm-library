"""Detect scheduling writes in entity rules: naming, enabling, timing, output."""

from typing import Dict, List, Optional, Set, Tuple

from simasm.parser.ast import Program, DerivedFuncDecl
from simasm.core.rules import (
    Stmt, SeqStmt, IfStmt, WhileStmt, ForallStmt, ChooseStmt, ParStmt,
    UpdateStmt, LetStmt, RuleCallStmt, LibCallStmt,
)
from simasm.core.terms import (
    Term, LiteralTerm, VariableTerm, LocationTerm, BinaryOpTerm,
    LibCallTerm, RndCallTerm,
)

from .models import Entity, SchedulingWrite
from .entity_identifier import _strip_entity_prefix


SCHEDULING_TIME_FIELDS = {"event_scheduled_time", "bto_scheduled_time"}
NAMING_FIELDS = {"event_rule", "bto_activity"}
INFINITY_THRESHOLD = 999999.0


def extract_writes(
    program: Program,
    entities: List[Entity],
    stream_means: Dict[str, float],
) -> List[SchedulingWrite]:
    entity_by_rule = {}
    for ent in entities:
        for rn in ent.rule_names:
            entity_by_rule[rn] = ent.name

    entity_names = {e.name for e in entities}
    rule_bodies = _get_rule_bodies(program)

    enabling_map = _build_enabling_condition_map(program, entities)
    coupling_table = _build_coupling_table(program, entities)

    all_writes: List[SchedulingWrite] = []

    for ent in entities:
        for rule_name in ent.rule_names:
            body = rule_bodies.get(rule_name)
            if body is None:
                continue

            writes = _scan_rule_body(
                rule_name, ent.name, body,
                entity_by_rule, entity_names,
                stream_means, enabling_map, coupling_table,
            )
            all_writes.extend(writes)

    _resolve_indirect_delays(all_writes, entities, rule_bodies, stream_means)

    return all_writes


def _get_rule_bodies(program: Program) -> Dict[str, Stmt]:
    bodies = {}
    for rule in program.rules:
        bodies[rule.name] = rule.body
    if program.main_rule:
        bodies[program.main_rule.name] = program.main_rule.body
    return bodies


def _build_enabling_condition_map(
    program: Program,
    entities: List[Entity],
) -> Dict[str, Set[str]]:
    """Map: marking variable name -> set of entity names whose condition reads it."""
    var_to_entities: Dict[str, Set[str]] = {}

    for df in program.derived_funcs:
        if not df.name.startswith("at_begin_condition_"):
            continue
        suffix = df.name[len("at_begin_condition_"):]
        entity_name = suffix
        marking_vars = _extract_marking_reads(df.body)
        for mv in marking_vars:
            var_to_entities.setdefault(mv, set()).add(entity_name)

    return var_to_entities


def _extract_marking_reads(term: Term) -> Set[str]:
    """Find all marking(X) references in a derived function body."""
    result = set()
    if isinstance(term, LocationTerm):
        if term.func_name == "marking" and term.arguments:
            arg = term.arguments[0]
            if isinstance(arg, LocationTerm):
                result.add(arg.func_name)
            elif isinstance(arg, VariableTerm):
                result.add(arg.name)
        for a in term.arguments:
            result.update(_extract_marking_reads(a))
    elif isinstance(term, BinaryOpTerm):
        result.update(_extract_marking_reads(term.left))
        result.update(_extract_marking_reads(term.right))
    elif hasattr(term, 'operand'):
        result.update(_extract_marking_reads(term.operand))
    elif isinstance(term, LibCallTerm):
        for a in term.arguments:
            result.update(_extract_marking_reads(a))
    return result


def _build_coupling_table(
    program: Program,
    entities: List[Entity],
) -> Dict[str, str]:
    """Map: source component name -> target entity name, from route_output rule."""
    table = {}
    for rule in program.rules:
        if rule.name == "route_output":
            _extract_coupling_entries(rule.body, table, entities)
            break
    return table


def _extract_coupling_entries(
    stmt: Stmt,
    table: Dict[str, str],
    entities: List[Entity],
):
    if isinstance(stmt, IfStmt):
        source = _extract_imminent_check(stmt.condition)
        if source:
            target = _extract_external_transition_target(stmt.then_body, entities)
            if target:
                table[source] = target

        for cond, body in stmt.elseif_branches:
            source = _extract_imminent_check(cond)
            if source:
                target = _extract_external_transition_target(body, entities)
                if target:
                    table[source] = target

        if stmt.else_body:
            _extract_coupling_entries(stmt.else_body, table, entities)

    elif isinstance(stmt, SeqStmt):
        for s in stmt.statements:
            _extract_coupling_entries(s, table, entities)


def _extract_imminent_check(term: Term) -> Optional[str]:
    """Extract component name from `imminent_component == "Generator"`."""
    if isinstance(term, BinaryOpTerm) and term.operator == "==":
        if _is_imminent_ref(term.left) and isinstance(term.right, LiteralTerm):
            return str(term.right.value)
        if _is_imminent_ref(term.right) and isinstance(term.left, LiteralTerm):
            return str(term.left.value)
    return None


def _is_imminent_ref(term: Term) -> bool:
    if isinstance(term, LocationTerm):
        return term.func_name == "imminent_component" and not term.arguments
    if isinstance(term, VariableTerm):
        return term.name == "imminent_component"
    return False


def _extract_external_transition_target(
    stmt: Stmt,
    entities: List[Entity],
) -> Optional[str]:
    """Find the entity targeted by an external_transition call."""
    if isinstance(stmt, RuleCallStmt):
        name = _rule_call_name(stmt)
        if name and name.startswith("external_transition_"):
            suffix = name[len("external_transition_"):]
            return suffix
    elif isinstance(stmt, SeqStmt):
        for s in stmt.statements:
            result = _extract_external_transition_target(s, entities)
            if result:
                return result
    elif isinstance(stmt, IfStmt):
        result = _extract_external_transition_target(stmt.then_body, entities)
        if result:
            return result
        for _, body in stmt.elseif_branches:
            result = _extract_external_transition_target(body, entities)
            if result:
                return result
    return None


def _rule_call_name(stmt: RuleCallStmt) -> Optional[str]:
    t = stmt.rule_name
    if isinstance(t, LiteralTerm):
        return str(t.value)
    if isinstance(t, VariableTerm):
        return t.name
    if isinstance(t, LocationTerm) and not t.arguments:
        return t.func_name
    return None


def _scan_rule_body(
    rule_name: str,
    entity_name: str,
    body: Stmt,
    entity_by_rule: Dict[str, str],
    entity_names: Set[str],
    stream_means: Dict[str, float],
    enabling_map: Dict[str, Set[str]],
    coupling_table: Dict[str, str],
) -> List[SchedulingWrite]:
    writes = []
    let_vars: Set[str] = set()
    _collect_let_vars(body, let_vars)

    time_assignments: Dict[str, float] = {}
    _collect_time_assignments(body, stream_means, time_assignments, let_vars)

    _walk_for_writes(
        body, rule_name, entity_name,
        entity_names, stream_means,
        enabling_map, coupling_table,
        time_assignments, let_vars,
        writes,
    )
    return writes


def _collect_let_vars(stmt: Stmt, let_vars: Set[str]):
    if isinstance(stmt, LetStmt):
        let_vars.add(stmt.var_name)
    elif isinstance(stmt, SeqStmt):
        for s in stmt.statements:
            _collect_let_vars(s, let_vars)
    elif isinstance(stmt, IfStmt):
        _collect_let_vars(stmt.then_body, let_vars)
        for _, b in stmt.elseif_branches:
            _collect_let_vars(b, let_vars)
        if stmt.else_body:
            _collect_let_vars(stmt.else_body, let_vars)
    elif isinstance(stmt, (WhileStmt, ForallStmt, ChooseStmt)):
        _collect_let_vars(stmt.body, let_vars)
    elif isinstance(stmt, ParStmt):
        _collect_let_vars(stmt.body, let_vars)


def _collect_time_assignments(
    stmt: Stmt,
    stream_means: Dict[str, float],
    result: Dict[str, float],
    let_vars: Set[str],
):
    """Collect event_scheduled_time(var) := sim_clocktime + delay patterns."""
    if isinstance(stmt, UpdateStmt):
        if isinstance(stmt.location, LocationTerm):
            fname = stmt.location.func_name
            if fname in SCHEDULING_TIME_FIELDS and stmt.location.arguments:
                arg = stmt.location.arguments[0]
                var_name = _term_var_name(arg)
                if var_name:
                    delay = _resolve_delay_expr(stmt.value, stream_means)
                    if delay is not None:
                        result[var_name] = delay
    elif isinstance(stmt, SeqStmt):
        for s in stmt.statements:
            _collect_time_assignments(s, stream_means, result, let_vars)
    elif isinstance(stmt, IfStmt):
        _collect_time_assignments(stmt.then_body, stream_means, result, let_vars)
        for _, b in stmt.elseif_branches:
            _collect_time_assignments(b, stream_means, result, let_vars)
        if stmt.else_body:
            _collect_time_assignments(stmt.else_body, stream_means, result, let_vars)
    elif isinstance(stmt, (WhileStmt, ForallStmt, ChooseStmt)):
        _collect_time_assignments(stmt.body, stream_means, result, let_vars)
    elif isinstance(stmt, ParStmt):
        _collect_time_assignments(stmt.body, stream_means, result, let_vars)


def _walk_for_writes(
    stmt: Stmt,
    rule_name: str,
    entity_name: str,
    entity_names: Set[str],
    stream_means: Dict[str, float],
    enabling_map: Dict[str, Set[str]],
    coupling_table: Dict[str, str],
    time_assignments: Dict[str, float],
    let_vars: Set[str],
    writes: List[SchedulingWrite],
):
    if isinstance(stmt, UpdateStmt):
        _check_update(
            stmt, rule_name, entity_name, entity_names,
            stream_means, enabling_map, coupling_table,
            time_assignments, let_vars, writes,
        )
    elif isinstance(stmt, SeqStmt):
        for s in stmt.statements:
            _walk_for_writes(
                s, rule_name, entity_name, entity_names,
                stream_means, enabling_map, coupling_table,
                time_assignments, let_vars, writes,
            )
    elif isinstance(stmt, IfStmt):
        _walk_for_writes(
            stmt.then_body, rule_name, entity_name, entity_names,
            stream_means, enabling_map, coupling_table,
            time_assignments, let_vars, writes,
        )
        for _, body in stmt.elseif_branches:
            _walk_for_writes(
                body, rule_name, entity_name, entity_names,
                stream_means, enabling_map, coupling_table,
                time_assignments, let_vars, writes,
            )
        if stmt.else_body:
            _walk_for_writes(
                stmt.else_body, rule_name, entity_name, entity_names,
                stream_means, enabling_map, coupling_table,
                time_assignments, let_vars, writes,
            )
    elif isinstance(stmt, (WhileStmt, ForallStmt, ChooseStmt)):
        _walk_for_writes(
            stmt.body, rule_name, entity_name, entity_names,
            stream_means, enabling_map, coupling_table,
            time_assignments, let_vars, writes,
        )
    elif isinstance(stmt, ParStmt):
        _walk_for_writes(
            stmt.body, rule_name, entity_name, entity_names,
            stream_means, enabling_map, coupling_table,
            time_assignments, let_vars, writes,
        )


def _check_update(
    stmt: UpdateStmt,
    rule_name: str,
    entity_name: str,
    entity_names: Set[str],
    stream_means: Dict[str, float],
    enabling_map: Dict[str, Set[str]],
    coupling_table: Dict[str, str],
    time_assignments: Dict[str, float],
    let_vars: Set[str],
    writes: List[SchedulingWrite],
):
    loc = stmt.location
    if isinstance(loc, LocationTerm):
        fname = loc.func_name
        loc_args = loc.arguments
    elif isinstance(loc, VariableTerm):
        fname = loc.name
        loc_args = ()
    else:
        return

    # --- Naming write ---
    if fname in NAMING_FIELDS:
        target = _resolve_naming_target(stmt.value, entity_names)
        if target:
            var_name = _term_var_name(loc_args[0]) if loc_args else None
            delay = time_assignments.get(var_name, 0.0) if var_name else 0.0
            writes.append(SchedulingWrite(
                source_entity=entity_name,
                target_entity=target,
                form="naming",
                delay=delay,
                source_rule=rule_name,
                detail=f"{fname} := {target}",
            ))
        return

    # --- Timing write (tn_X := sim_clocktime + delay) ---
    if fname.startswith("tn_"):
        component = fname[3:]
        if component in entity_names:
            delay = _resolve_timing_delay(stmt.value, stream_means)
            if delay is not None and delay > 0 and delay < INFINITY_THRESHOLD:
                writes.append(SchedulingWrite(
                    source_entity=entity_name,
                    target_entity=component,
                    form="timing",
                    delay=delay,
                    source_rule=rule_name,
                    detail=f"{fname} := sim_clocktime + {delay}",
                ))
        return

    # --- Enabling write (marking(X) := ... + 1) ---
    if fname == "marking" and loc_args:
        arg = loc_args[0]
        queue_name = _term_location_name(arg)
        if queue_name and _is_increment(stmt.value, queue_name):
            targets = enabling_map.get(queue_name, set())
            for target in targets:
                writes.append(SchedulingWrite(
                    source_entity=entity_name,
                    target_entity=target,
                    form="enabling",
                    delay=0.0,  # resolved later
                    source_rule=rule_name,
                    detail=f"marking({queue_name}) += 1 -> {target}",
                ))
        return

    # --- Output write (output_value := "out") ---
    if fname == "output_value":
        target = coupling_table.get(entity_name)
        if target:
            writes.append(SchedulingWrite(
                source_entity=entity_name,
                target_entity=target,
                form="output",
                delay=0.0,  # resolved later
                source_rule=rule_name,
                detail=f"output_value -> {target}",
            ))
        return


def _resolve_naming_target(value: Term, entity_names: Set[str]) -> Optional[str]:
    """Resolve the target entity from a naming write's RHS."""
    if isinstance(value, LiteralTerm) and isinstance(value.value, str):
        raw = value.value
        suffix = _strip_entity_prefix(raw)
        if suffix and suffix in entity_names:
            return suffix
        if raw in entity_names:
            return raw

    name = None
    if isinstance(value, LocationTerm) and not value.arguments:
        name = value.func_name
    elif isinstance(value, VariableTerm):
        name = value.name

    if name:
        name_lower = name.lower()
        for en in entity_names:
            if en.lower() == name_lower:
                return en
            if name_lower == en.lower().replace("_", ""):
                return en
        suffix = _strip_entity_prefix(name)
        if suffix and suffix in entity_names:
            return suffix

    return None


def _resolve_timing_delay(value: Term, stream_means: Dict[str, float]) -> Optional[float]:
    """Check if value is `sim_clocktime + <positive constant/stream>`.

    Only matches direct `sim_clocktime + X` where X resolves to a
    known stream mean or a positive literal. Indirect expressions
    (like ft_time(earliest)) are excluded.
    """
    if not isinstance(value, BinaryOpTerm) or value.operator != "+":
        return None

    if not _is_sim_clocktime(value.left):
        return None

    return _resolve_delay_term(value.right, stream_means)


def _resolve_delay_expr(value: Term, stream_means: Dict[str, float]) -> Optional[float]:
    """Resolve delay from `sim_clocktime + X` or just `sim_clocktime` (delay=0)."""
    if _is_sim_clocktime(value):
        return 0.0

    if isinstance(value, BinaryOpTerm) and value.operator == "+":
        if _is_sim_clocktime(value.left):
            d = _resolve_delay_term(value.right, stream_means)
            return d if d is not None else None
    return None


def _resolve_delay_term(term: Term, stream_means: Dict[str, float]) -> Optional[float]:
    if isinstance(term, LiteralTerm):
        if isinstance(term.value, (int, float)):
            return float(term.value)

    if isinstance(term, LocationTerm) and not term.arguments:
        name = term.func_name
        if name in stream_means:
            return stream_means[name]

    if isinstance(term, VariableTerm):
        if term.name in stream_means:
            return stream_means[term.name]

    if isinstance(term, RndCallTerm):
        return None

    return None


def _is_sim_clocktime(term: Term) -> bool:
    if isinstance(term, LocationTerm):
        return term.func_name == "sim_clocktime" and not term.arguments
    if isinstance(term, VariableTerm):
        return term.name == "sim_clocktime"
    return False


def _is_increment(value: Term, queue_name: str) -> bool:
    """Check if value is marking(X) + 1 (an increment)."""
    if isinstance(value, BinaryOpTerm) and value.operator == "+":
        if _is_marking_read(value.left, queue_name):
            if isinstance(value.right, LiteralTerm) and value.right.value == 1:
                return True
        if _is_marking_read(value.right, queue_name):
            if isinstance(value.left, LiteralTerm) and value.left.value == 1:
                return True
    return False


def _is_marking_read(term: Term, queue_name: str) -> bool:
    if isinstance(term, LocationTerm) and term.func_name == "marking":
        if term.arguments:
            arg = term.arguments[0]
            return _term_location_name(arg) == queue_name
    return False


def _term_var_name(term: Term) -> Optional[str]:
    if isinstance(term, VariableTerm):
        return term.name
    if isinstance(term, LocationTerm) and not term.arguments:
        return term.func_name
    return None


def _term_location_name(term: Term) -> Optional[str]:
    if isinstance(term, LocationTerm) and not term.arguments:
        return term.func_name
    if isinstance(term, VariableTerm):
        return term.name
    return None


def _resolve_indirect_delays(
    writes: List[SchedulingWrite],
    entities: List[Entity],
    rule_bodies: Optional[Dict[str, "Stmt"]] = None,
    stream_means: Optional[Dict[str, float]] = None,
):
    """Resolve delays for enabling and output writes using source entity's self-loop delay."""
    self_delays: Dict[str, float] = {}
    for w in writes:
        if w.source_entity == w.target_entity and w.delay > 0:
            if w.source_entity not in self_delays or w.delay < self_delays[w.source_entity]:
                self_delays[w.source_entity] = w.delay

    if rule_bodies and stream_means:
        for ent in entities:
            if ent.name not in self_delays:
                char_delay = _extract_characteristic_delay(ent, rule_bodies, stream_means)
                if char_delay and char_delay > 0:
                    self_delays[ent.name] = char_delay

    resolved = []
    for w in writes:
        if w.form in ("enabling", "output") and w.delay == 0.0:
            source_delay = self_delays.get(w.source_entity, 0.0)
            resolved.append(SchedulingWrite(
                source_entity=w.source_entity,
                target_entity=w.target_entity,
                form=w.form,
                delay=source_delay,
                source_rule=w.source_rule,
                detail=w.detail,
            ))
        else:
            resolved.append(w)

    writes.clear()
    writes.extend(resolved)


def _extract_characteristic_delay(
    entity: Entity,
    rule_bodies: Dict[str, "Stmt"],
    stream_means: Dict[str, float],
) -> Optional[float]:
    """Find the characteristic delay of an entity from sim_clocktime + stream patterns."""
    for rule_name in entity.rule_names:
        body = rule_bodies.get(rule_name)
        if body is None:
            continue
        delays = []
        _collect_clocktime_plus_stream(body, stream_means, delays)
        if delays:
            return min(d for d in delays if d > 0) if any(d > 0 for d in delays) else None
    return None


def _collect_clocktime_plus_stream(stmt: "Stmt", stream_means: Dict[str, float], delays: list):
    if isinstance(stmt, UpdateStmt):
        delay = _resolve_delay_expr(stmt.value, stream_means)
        if delay is not None and delay > 0 and delay < INFINITY_THRESHOLD:
            delays.append(delay)
    elif isinstance(stmt, SeqStmt):
        for s in stmt.statements:
            _collect_clocktime_plus_stream(s, stream_means, delays)
    elif isinstance(stmt, IfStmt):
        _collect_clocktime_plus_stream(stmt.then_body, stream_means, delays)
        for _, b in stmt.elseif_branches:
            _collect_clocktime_plus_stream(b, stream_means, delays)
        if stmt.else_body:
            _collect_clocktime_plus_stream(stmt.else_body, stream_means, delays)
    elif isinstance(stmt, (WhileStmt, ForallStmt, ChooseStmt)):
        _collect_clocktime_plus_stream(stmt.body, stream_means, delays)
    elif isinstance(stmt, ParStmt):
        _collect_clocktime_plus_stream(stmt.body, stream_means, delays)
