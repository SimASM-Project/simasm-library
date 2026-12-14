"""
writer.py — Serialize a Program AST back to .simasm source code.
"""

from typing import List, Optional

from simasm.parser.ast import (
    Program, ImportDecl, DomainDecl, ConstDecl, VarDecl,
    StaticFuncDecl, DynamicFuncDecl, DerivedFuncDecl,
    RuleDecl, MainRuleDecl, InitBlock,
    SimpleType, ParamType, RndStreamType, Param,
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


class SimASMWriter:
    """Serialize a Program AST to .simasm source text."""

    def __init__(self, indent_str: str = "    "):
        self._indent = indent_str
        self._level = 0
        self._lines: List[str] = []

    def write_program(self, program: Program, header: str = "") -> str:
        self._lines = []
        self._level = 0

        if header:
            for line in header.splitlines():
                self._line(f"// {line}")
            self._blank()

        if program.imports:
            self._section("IMPORT LIBRARIES")
            for imp in program.imports:
                self._line(f"import {imp.module} as {imp.alias}")
            self._blank()

        if program.domains:
            self._section("DOMAIN DECLARATIONS")
            for d in program.domains:
                if d.parent:
                    self._line(f"domain {d.name} <: {d.parent}")
                else:
                    self._line(f"domain {d.name}")
            self._blank()

        if program.constants:
            self._section("CONSTANT DECLARATIONS")
            for c in program.constants:
                self._line(f"const {c.name}: {self._type_str(c.type_expr)}")
            self._blank()

        if program.variables:
            self._section("DYNAMIC VARIABLE DECLARATIONS")
            for v in program.variables:
                self._write_var_decl(v)
            self._blank()

        if program.static_funcs:
            self._section("STATIC FUNCTION DECLARATIONS")
            for f in program.static_funcs:
                params = ", ".join(f"{p.name}: {self._type_str(p.type_expr)}" for p in f.params)
                self._line(f"static function {f.name}({params}): {self._type_str(f.return_type)}")
            self._blank()

        if program.dynamic_funcs:
            self._section("DYNAMIC FUNCTION DECLARATIONS")
            for f in program.dynamic_funcs:
                params = ", ".join(f"{p.name}: {self._type_str(p.type_expr)}" for p in f.params)
                self._line(f"dynamic function {f.name}({params}): {self._type_str(f.return_type)}")
            self._blank()

        if program.derived_funcs:
            self._section("DERIVED FUNCTIONS")
            for f in program.derived_funcs:
                params = ", ".join(f"{p.name}: {self._type_str(p.type_expr)}" for p in f.params)
                body = self._term_str(f.body)
                self._line(f"derived function {f.name}({params}): {self._type_str(f.return_type)} =")
                self._level += 1
                self._line(body)
                self._level -= 1
            self._blank()

        if program.rules:
            self._section("RULES")
            for rule in program.rules:
                self._write_rule(rule)
                self._blank()

        if program.init:
            self._section("INITIAL STATE")
            self._line("init:")
            self._level += 1
            self._write_stmt(program.init.body)
            self._level -= 1
            self._line("endinit")
            self._blank()

        if program.main_rule:
            self._section("MAIN RULE")
            self._line(f"main rule {program.main_rule.name} =")
            self._level += 1
            self._write_stmt(program.main_rule.body)
            self._level -= 1
            self._line("endrule")
            self._blank()

        return "\n".join(self._lines) + "\n"

    # ===== Declarations =====

    def _write_var_decl(self, v: VarDecl):
        if isinstance(v.type_expr, RndStreamType):
            rt = v.type_expr
            args = ", ".join(self._term_str(a) for a in rt.arguments)
            s = f"var {v.name}: rnd.{rt.distribution}({args})"
            if rt.stream_name:
                sn = rt.stream_name
                # Work around transformer bug: str(LiteralTerm('x'))[1:-1]
                if "iteral('" in sn:
                    import re
                    m = re.search(r"'(.+?)'", sn)
                    sn = m.group(1) if m else sn
                s += f' as "{sn}"'
            self._line(s)
        else:
            self._line(f"var {v.name}: {self._type_str(v.type_expr)}")

    def _write_rule(self, rule: RuleDecl):
        params = ", ".join(f"{p.name}: {self._type_str(p.type_expr)}" for p in rule.params)
        self._line(f"rule {rule.name}({params}) =")
        self._level += 1
        self._write_stmt(rule.body)
        self._level -= 1
        self._line("endrule")

    # ===== Statements =====

    def _write_stmt(self, stmt: Stmt):
        if isinstance(stmt, SkipStmt):
            self._line("skip")

        elif isinstance(stmt, UpdateStmt):
            loc = self._term_str(stmt.location)
            val = self._term_str(stmt.value)
            self._line(f"{loc} := {val}")

        elif isinstance(stmt, SeqStmt):
            for s in stmt.statements:
                self._write_stmt(s)

        elif isinstance(stmt, IfStmt):
            self._line(f"if {self._term_str(stmt.condition)} then")
            self._level += 1
            self._write_stmt(stmt.then_body)
            self._level -= 1
            for cond, body in stmt.elseif_branches:
                self._line(f"elseif {self._term_str(cond)} then")
                self._level += 1
                self._write_stmt(body)
                self._level -= 1
            if stmt.else_body:
                self._line("else")
                self._level += 1
                self._write_stmt(stmt.else_body)
                self._level -= 1
            self._line("endif")

        elif isinstance(stmt, WhileStmt):
            self._line(f"while {self._term_str(stmt.condition)} do")
            self._level += 1
            self._write_stmt(stmt.body)
            self._level -= 1
            self._line("endwhile")

        elif isinstance(stmt, ForallStmt):
            guard = f" with {self._term_str(stmt.guard)}" if stmt.guard else ""
            self._line(f"forall {stmt.var_name} in {self._term_str(stmt.collection)}{guard} do")
            self._level += 1
            self._write_stmt(stmt.body)
            self._level -= 1
            self._line("endforall")

        elif isinstance(stmt, LetStmt):
            self._line(f"let {stmt.var_name} = {self._term_str(stmt.value)}")

        elif isinstance(stmt, RuleCallStmt):
            args = ", ".join(self._term_str(a) for a in stmt.arguments)
            rn = stmt.rule_name
            if isinstance(rn, LiteralTerm) and isinstance(rn.value, str):
                name = rn.value
            else:
                name = self._term_str(rn)
            self._line(f"{name}({args})")

        elif isinstance(stmt, LibCallStmt):
            args = ", ".join(self._term_str(a) for a in stmt.arguments)
            self._line(f"lib.{stmt.func_name}({args})")

        elif isinstance(stmt, RndCallStmt):
            args = ", ".join(self._term_str(a) for a in stmt.arguments)
            if stmt.stream:
                self._line(f"rnd.{stmt.stream}.{stmt.func_name}({args})")
            else:
                self._line(f"rnd.{stmt.func_name}({args})")

        elif isinstance(stmt, PrintStmt):
            self._line(f"print({self._term_str(stmt.expression)})")

        elif isinstance(stmt, ChooseStmt):
            guard = f" with {self._term_str(stmt.guard)}" if stmt.guard else ""
            self._line(f"choose {stmt.var_name} in {self._term_str(stmt.collection)}{guard} do")
            self._level += 1
            self._write_stmt(stmt.body)
            self._level -= 1
            self._line("endchoose")

        elif isinstance(stmt, ParStmt):
            self._line("par")
            self._level += 1
            self._write_stmt(stmt.body)
            self._level -= 1
            self._line("endpar")

    # ===== Terms =====

    def _term_str(self, term: Term) -> str:
        if isinstance(term, LiteralTerm):
            v = term.value
            if isinstance(v, str):
                return f'"{v}"'
            if isinstance(v, bool):
                return "true" if v else "false"
            if v is None:
                return "undef"
            return str(v)

        elif isinstance(term, VariableTerm):
            return term.name

        elif isinstance(term, LocationTerm):
            if not term.arguments:
                return term.func_name
            args = ", ".join(self._term_str(a) for a in term.arguments)
            return f"{term.func_name}({args})"

        elif isinstance(term, BinaryOpTerm):
            left = self._term_str(term.left)
            right = self._term_str(term.right)
            return f"{left} {term.operator} {right}"

        elif isinstance(term, UnaryOpTerm):
            operand = self._term_str(term.operand)
            if term.operator == "not":
                return f"not {operand}"
            return f"{term.operator}{operand}"

        elif isinstance(term, ListTerm):
            if not term.elements:
                return "[]"
            elems = ", ".join(self._term_str(e) for e in term.elements)
            return f"[{elems}]"

        elif isinstance(term, TupleTerm):
            elems = ", ".join(self._term_str(e) for e in term.elements)
            return f"({elems})"

        elif isinstance(term, NewTerm):
            return f"new {term.domain}"

        elif isinstance(term, LibCallTerm):
            args = ", ".join(self._term_str(a) for a in term.arguments)
            return f"lib.{term.func_name}({args})"

        elif isinstance(term, RndCallTerm):
            args = ", ".join(self._term_str(a) for a in term.arguments)
            if term.stream:
                return f"rnd.{term.stream}.{term.func_name}({args})"
            return f"rnd.{term.func_name}({args})"

        elif isinstance(term, ConditionalTerm):
            c = self._term_str(term.condition)
            t = self._term_str(term.then_expr)
            e = self._term_str(term.else_expr)
            return f"if {c} then {t} else {e}"

        return f"<unknown:{type(term).__name__}>"

    # ===== Type formatting =====

    def _type_str(self, t) -> str:
        if isinstance(t, SimpleType):
            return t.name
        elif isinstance(t, ParamType):
            return f"{t.name}<{self._type_str(t.param)}>"
        elif isinstance(t, RndStreamType):
            args = ", ".join(self._term_str(a) for a in t.arguments)
            s = f"rnd.{t.distribution}({args})"
            if t.stream_name:
                s += f' as "{t.stream_name}"'
            return s
        return str(t)

    # ===== Helpers =====

    def _line(self, text: str = ""):
        if text:
            self._lines.append(f"{self._indent * self._level}{text}")
        else:
            self._lines.append("")

    def _blank(self):
        self._lines.append("")

    def _section(self, title: str):
        sep = "=" * 77
        self._line(f"// {sep}")
        self._line(f"// {title}")
        self._line(f"// {sep}")
        self._blank()
