"""
Constant folding on ghost (frozen) variables.

After S1 variable projection, eliminated variables are frozen at their
initial values. This pass:
1. Replaces references to frozen vars with their constant initial values
2. Folds constant boolean expressions (TRUE and X → X, FALSE or X → X, etc.)
3. Eliminates dead branches (guard folded to FALSE → remove if-block)
4. Simplifies always-true guards (guard folded to TRUE → keep body, drop guard)

This does NOT change control flow relative to the ghost-variable model —
it makes explicit what the runtime already evaluates.
"""

from typing import Dict, Optional, Set
from dataclasses import replace

from simasm.parser.ast import Program, RuleDecl, MainRuleDecl, VarDecl, InitBlock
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


def extract_init_values(program: Program, include_constants: bool = True) -> Dict[str, object]:
    """Extract variable/constant -> initial value from init block."""
    values = {}
    if program.init:
        _extract_from_stmt(program.init.body, values)
    if include_constants:
        for c in program.constants:
            if c.name in values:
                continue
    return values


def _extract_from_stmt(stmt: Stmt, values: Dict[str, object]) -> None:
    if isinstance(stmt, UpdateStmt):
        var_name = stmt.location.func_name
        if not stmt.location.arguments:
            val = _try_eval_literal(stmt.value)
            if val is not None:
                values[var_name] = val
    elif isinstance(stmt, SeqStmt):
        for s in stmt.statements:
            _extract_from_stmt(s, values)
    elif isinstance(stmt, IfStmt):
        _extract_from_stmt(stmt.then_body, values)
        if stmt.else_body:
            _extract_from_stmt(stmt.else_body, values)


def _try_eval_literal(term: Term) -> object:
    """Try to evaluate a term to a Python literal. Returns None if not constant."""
    if isinstance(term, LiteralTerm):
        return term.value
    if isinstance(term, ListTerm) and len(term.elements) == 0:
        return []
    if isinstance(term, BinaryOpTerm):
        left = _try_eval_literal(term.left)
        right = _try_eval_literal(term.right)
        if left is not None and right is not None:
            return _eval_binary(term.operator, left, right)
    if isinstance(term, UnaryOpTerm):
        operand = _try_eval_literal(term.operand)
        if operand is not None:
            return _eval_unary(term.operator, operand)
    return None


def _eval_binary(op: str, left, right):
    try:
        if op == "+": return left + right
        if op == "-": return left - right
        if op == "*": return left * right
        if op == "/" and right != 0: return left / right
        if op == "%": return left % right
        if op == "==": return left == right
        if op == "!=": return left != right
        if op == "<": return left < right
        if op == ">": return left > right
        if op == "<=": return left <= right
        if op == ">=": return left >= right
        if op == "and": return left and right
        if op == "or": return left or right
    except (TypeError, ValueError):
        pass
    return None


def _eval_unary(op: str, operand):
    try:
        if op == "-": return -operand
        if op == "not": return not operand
    except (TypeError, ValueError):
        pass
    return None


def constant_fold_program(
    program: Program,
    frozen_vars: Set[str],
    init_values: Dict[str, object],
) -> Program:
    """
    Apply constant folding to a program.

    frozen_vars: set of variable names that are frozen (ghost variables)
    init_values: map from variable name to its initial value

    Constants (from const declarations) are always folded since they never change.
    """
    frozen_map = {}
    for c in program.constants:
        if c.name in init_values:
            frozen_map[c.name] = init_values[c.name]
    for v in frozen_vars:
        if v in init_values:
            frozen_map[v] = init_values[v]

    new_rules = []
    for rule_decl in program.rules:
        new_body = _fold_stmt(rule_decl.body, frozen_map)
        new_rules.append(RuleDecl(
            name=rule_decl.name,
            params=rule_decl.params,
            body=new_body,
        ))

    new_main = None
    if program.main_rule:
        new_main = MainRuleDecl(
            name=program.main_rule.name,
            body=_fold_stmt(program.main_rule.body, frozen_map),
        )

    return Program(
        imports=program.imports,
        domains=program.domains,
        constants=program.constants,
        variables=program.variables,
        static_funcs=program.static_funcs,
        dynamic_funcs=program.dynamic_funcs,
        derived_funcs=program.derived_funcs,
        rules=new_rules,
        main_rule=new_main,
        init=program.init,
    )


def _fold_stmt(stmt: Stmt, frozen: Dict[str, object]) -> Stmt:
    if isinstance(stmt, SkipStmt):
        return stmt

    elif isinstance(stmt, UpdateStmt):
        new_loc = LocationTerm(
            stmt.location.func_name,
            tuple(_fold_term(a, frozen) for a in stmt.location.arguments),
        )
        new_val = _fold_term(stmt.value, frozen)
        return UpdateStmt(new_loc, new_val)

    elif isinstance(stmt, SeqStmt):
        new_stmts = []
        for s in stmt.statements:
            folded = _fold_stmt(s, frozen)
            if not isinstance(folded, SkipStmt):
                new_stmts.append(folded)
        if not new_stmts:
            return SkipStmt()
        if len(new_stmts) == 1:
            return new_stmts[0]
        return SeqStmt(tuple(new_stmts))

    elif isinstance(stmt, IfStmt):
        folded_cond = _fold_term(stmt.condition, frozen)
        cond_val = _try_eval_literal(folded_cond)

        if cond_val is True:
            return _fold_stmt(stmt.then_body, frozen)
        elif cond_val is False:
            if stmt.elseif_branches:
                first_cond, first_body = stmt.elseif_branches[0]
                remaining = stmt.elseif_branches[1:]
                new_if = IfStmt(
                    condition=first_cond,
                    then_body=first_body,
                    elseif_branches=remaining,
                    else_body=stmt.else_body,
                )
                return _fold_stmt(new_if, frozen)
            elif stmt.else_body:
                return _fold_stmt(stmt.else_body, frozen)
            else:
                return SkipStmt()

        new_then = _fold_stmt(stmt.then_body, frozen)

        new_elseifs = []
        for cond, body in stmt.elseif_branches:
            fc = _fold_term(cond, frozen)
            cv = _try_eval_literal(fc)
            if cv is True:
                return IfStmt(
                    condition=folded_cond,
                    then_body=new_then,
                    elseif_branches=tuple(new_elseifs),
                    else_body=_fold_stmt(body, frozen),
                )
            elif cv is not False:
                new_elseifs.append((fc, _fold_stmt(body, frozen)))

        new_else = _fold_stmt(stmt.else_body, frozen) if stmt.else_body else None
        if isinstance(new_else, SkipStmt):
            new_else = None

        return IfStmt(
            condition=folded_cond,
            then_body=new_then,
            elseif_branches=tuple(new_elseifs),
            else_body=new_else,
        )

    elif isinstance(stmt, WhileStmt):
        folded_cond = _fold_term(stmt.condition, frozen)
        cond_val = _try_eval_literal(folded_cond)
        if cond_val is False:
            return SkipStmt()
        return WhileStmt(
            condition=folded_cond,
            body=_fold_stmt(stmt.body, frozen),
        )

    elif isinstance(stmt, ForallStmt):
        new_coll = _fold_term(stmt.collection, frozen)
        new_guard = _fold_term(stmt.guard, frozen) if stmt.guard else None
        return ForallStmt(
            var_name=stmt.var_name,
            var_type=stmt.var_type,
            collection=new_coll,
            guard=new_guard,
            body=_fold_stmt(stmt.body, frozen),
        )

    elif isinstance(stmt, LetStmt):
        return LetStmt(
            var_name=stmt.var_name,
            value=_fold_term(stmt.value, frozen),
        )

    elif isinstance(stmt, RuleCallStmt):
        return RuleCallStmt(
            rule_name=stmt.rule_name,
            arguments=tuple(_fold_term(a, frozen) for a in stmt.arguments),
        )

    elif isinstance(stmt, LibCallStmt):
        return LibCallStmt(
            func_name=stmt.func_name,
            arguments=tuple(_fold_term(a, frozen) for a in stmt.arguments),
        )

    elif isinstance(stmt, ParStmt):
        return ParStmt(body=_fold_stmt(stmt.body, frozen))

    elif isinstance(stmt, PrintStmt):
        return PrintStmt(expression=_fold_term(stmt.expression, frozen))

    elif isinstance(stmt, ChooseStmt):
        return ChooseStmt(
            var_name=stmt.var_name,
            var_type=stmt.var_type,
            collection=_fold_term(stmt.collection, frozen),
            guard=_fold_term(stmt.guard, frozen) if stmt.guard else None,
            body=_fold_stmt(stmt.body, frozen),
        )

    elif isinstance(stmt, RndCallStmt):
        return stmt

    return stmt


def _fold_term(term: Term, frozen: Dict[str, object]) -> Term:
    if isinstance(term, VariableTerm):
        if term.name in frozen:
            return _value_to_literal(frozen[term.name])
        return term

    elif isinstance(term, LocationTerm):
        if not term.arguments and term.func_name in frozen:
            return _value_to_literal(frozen[term.func_name])
        return LocationTerm(
            term.func_name,
            tuple(_fold_term(a, frozen) for a in term.arguments),
        )

    elif isinstance(term, BinaryOpTerm):
        left = _fold_term(term.left, frozen)
        right = _fold_term(term.right, frozen)

        lv = _try_eval_literal(left)
        rv = _try_eval_literal(right)
        if lv is not None and rv is not None:
            result = _eval_binary(term.operator, lv, rv)
            if result is not None:
                return _value_to_literal(result)

        if term.operator == "and":
            if lv is True: return right
            if lv is False: return _value_to_literal(False)
            if rv is True: return left
            if rv is False: return _value_to_literal(False)
        elif term.operator == "or":
            if lv is True: return _value_to_literal(True)
            if lv is False: return right
            if rv is True: return _value_to_literal(True)
            if rv is False: return left
        elif term.operator == "+":
            if lv == 0: return right
            if rv == 0: return left
        elif term.operator == "*":
            if lv == 0 or rv == 0: return _value_to_literal(0)
            if lv == 1: return right
            if rv == 1: return left

        return BinaryOpTerm(operator=term.operator, left=left, right=right)

    elif isinstance(term, UnaryOpTerm):
        operand = _fold_term(term.operand, frozen)
        ov = _try_eval_literal(operand)
        if ov is not None:
            result = _eval_unary(term.operator, ov)
            if result is not None:
                return _value_to_literal(result)
        return UnaryOpTerm(term.operator, operand)

    elif isinstance(term, ListTerm):
        return ListTerm(tuple(_fold_term(e, frozen) for e in term.elements))

    elif isinstance(term, TupleTerm):
        return TupleTerm(tuple(_fold_term(e, frozen) for e in term.elements))

    elif isinstance(term, LibCallTerm):
        return LibCallTerm(
            term.func_name,
            tuple(_fold_term(a, frozen) for a in term.arguments),
        )

    elif isinstance(term, RndCallTerm):
        return term

    elif isinstance(term, ConditionalTerm):
        folded_cond = _fold_term(term.condition, frozen)
        cv = _try_eval_literal(folded_cond)
        if cv is True:
            return _fold_term(term.then_expr, frozen)
        elif cv is False:
            return _fold_term(term.else_expr, frozen)
        return ConditionalTerm(
            folded_cond,
            _fold_term(term.then_expr, frozen),
            _fold_term(term.else_expr, frozen),
        )

    return term


def _value_to_literal(value) -> LiteralTerm:
    if isinstance(value, bool):
        return LiteralTerm(value)
    if isinstance(value, (int, float, str)):
        return LiteralTerm(value)
    if value is None:
        return LiteralTerm("undef")
    return LiteralTerm(value)
