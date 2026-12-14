"""
api.py — Public entry points for model simplification.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Set

from simasm.parser.parser import SimASMParser
from simasm.parser.ast import Program
from simasm.simplification.analysis import (
    ModelAnalysis, DependencyResult,
    analyze_program, compute_dependencies, compute_safe_closure,
    compute_cone_of_influence,
)
from simasm.simplification.simplify import simplify_program
from simasm.simplification.writer import SimASMWriter


@dataclass
class SimplificationResult:
    """Result of simplify_model()."""
    original_program: Program
    simplified_program: Program
    analysis: ModelAnalysis
    dependencies: DependencyResult
    simplified_source: str
    output_path: Optional[str] = None
    mode: str = "safe"
    w_user: Set[str] = None  # type: ignore
    w_effective: Set[str] = None  # type: ignore


def analyze_model(model_path: str, w_vars: Set[str]) -> DependencyResult:
    """
    Analyze a .simasm model and return dependency analysis for given W.

    Args:
        model_path: Path to .simasm file
        w_vars: Set of W-relevant variable names

    Returns:
        DependencyResult with dead rules, variable classification, etc.
    """
    parser = SimASMParser()
    source = Path(model_path).read_text(encoding="utf-8")
    program = parser.parse(source, filename=model_path)
    analysis = analyze_program(program)
    return compute_dependencies(analysis, w_vars)


def simplify_model(
    model_path: str,
    w_vars: Set[str],
    output_path: Optional[str] = None,
    mode: str = "safe",
    enable_s1: bool = True,
    enable_s2: bool = True,
    enable_s3: bool = False,
) -> SimplificationResult:
    """
    Simplify a .simasm model given an observation level W.

    Args:
        model_path: Path to source .simasm file
        w_vars: Set of W-relevant variable names (user-specified)
        output_path: Optional path to write simplified .simasm
        mode: "safe" expands W via scheduling-graph closure;
              "cone" (default) expands W via data-flow cone of influence (tighter);
              "exact" uses user W with Guard-TRUE replacement (S4);
              "aggressive" uses user W with frozen guards (fastest but may break equiv)
        enable_s1: Apply variable projection
        enable_s2: Apply dead rule elimination
        enable_s3: Apply zero-delay chain merging

    Returns:
        SimplificationResult containing all intermediate results
    """
    parser = SimASMParser()
    source = Path(model_path).read_text(encoding="utf-8")
    program = parser.parse(source, filename=model_path)

    analysis = analyze_program(program)

    w_user = set(w_vars)
    if mode == "safe":
        w_effective = compute_safe_closure(analysis, w_user)
    elif mode == "cone":
        w_effective = compute_cone_of_influence(analysis, w_user)
    else:
        w_effective = set(w_user)

    deps = compute_dependencies(analysis, w_effective)

    enable_s4 = (mode == "exact")
    simplified = simplify_program(
        program, w_effective, analysis, deps,
        enable_s1=enable_s1,
        enable_s2=enable_s2,
        enable_s3=enable_s3,
        enable_s4=enable_s4,
    )

    model_name = Path(model_path).stem
    mode_labels = {
        "safe": f"safe (W_closed={len(w_effective)})",
        "cone": f"cone (W_cone={len(w_effective)})",
        "exact": "exact (S1+S4)",
        "aggressive": "aggressive",
    }
    mode_str = mode_labels.get(mode, mode)
    header = (
        f"Simplified Model: {model_name}\n"
        f"Original: {Path(model_path).name}\n"
        f"W_user = {{{', '.join(sorted(w_user))}}}\n"
        f"W_effective = {{{', '.join(sorted(w_effective))}}}\n"
        f"Mode: {mode_str}\n"
        f"Rules applied: "
        f"{'S1' if enable_s1 else ''}"
        f"{'+S2' if enable_s2 else ''}"
        f"{'+S3' if enable_s3 else ''}"
    )
    writer = SimASMWriter()
    simplified_source = writer.write_program(simplified, header=header)

    if output_path:
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_text(simplified_source, encoding="utf-8")

    return SimplificationResult(
        original_program=program,
        simplified_program=simplified,
        analysis=analysis,
        dependencies=deps,
        simplified_source=simplified_source,
        output_path=output_path,
        mode=mode,
        w_user=w_user,
        w_effective=w_effective,
    )


def print_analysis(model_path: str, w_vars: Set[str]) -> None:
    """Print a human-readable analysis of simplification potential."""
    parser = SimASMParser()
    source = Path(model_path).read_text(encoding="utf-8")
    program = parser.parse(source, filename=model_path)
    analysis = analyze_program(program)

    w_closed = compute_safe_closure(analysis, w_vars)
    w_cone = compute_cone_of_influence(analysis, w_vars)
    deps_aggressive = compute_dependencies(analysis, w_vars)
    deps_safe = compute_dependencies(analysis, w_closed)
    deps_cone = compute_dependencies(analysis, w_cone)

    print(f"Model: {Path(model_path).name}")
    print(f"W_user = {{{', '.join(sorted(w_vars))}}}")
    print(f"W_cone = {{{', '.join(sorted(w_cone))}}}  ({len(w_cone)} vars)")
    print(f"W_closed = {{{', '.join(sorted(w_closed))}}}  ({len(w_closed)} vars)")
    print(f"Cone improvement: {len(w_closed) - len(w_cone)} fewer vars than safe closure")
    print()
    print(f"State variables:     {len(analysis.state_vars)}")
    print(f"Constants:           {len(analysis.constants)}")
    print(f"Rules:               {len(analysis.rules)}")
    print(f"Scheduling edges:    {len(analysis.scheduling_edges)}")
    print()
    print(f"--- AGGRESSIVE mode (W_user) ---")
    print(f"  W-observable rules:  {len(deps_aggressive.w_observable_rules)}")
    print(f"  Dead rules:          {len(deps_aggressive.dead_rules)}")
    print(f"  Eliminable vars:     {len(deps_aggressive.eliminable_vars)}")
    print(f"  Bridge vars:         {len(deps_aggressive.bridge_vars)}")
    print()
    print(f"--- CONE mode (W_cone) ---")
    print(f"  W-observable rules:  {len(deps_cone.w_observable_rules)}")
    print(f"  Dead rules:          {len(deps_cone.dead_rules)}")
    print(f"  Eliminable vars:     {len(deps_cone.eliminable_vars)}")
    print(f"  Bridge vars:         {len(deps_cone.bridge_vars)}")
    print()
    print(f"--- SAFE mode (W_closed) ---")
    print(f"  W-observable rules:  {len(deps_safe.w_observable_rules)}")
    print(f"  Dead rules:          {len(deps_safe.dead_rules)}")
    print(f"  Eliminable vars:     {len(deps_safe.eliminable_vars)}")
    print(f"  Bridge vars:         {len(deps_safe.bridge_vars)}")
    print()

    print("Scheduling graph:")
    for edge in analysis.scheduling_edges:
        guard = f" [guard: {', '.join(sorted(edge.guard_vars))}]" if edge.guard_vars else ""
        print(f"  {edge.source_rule} --({edge.delay_type})--> {edge.target_rule}{guard}")
