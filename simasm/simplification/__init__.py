"""
simasm/simplification/

ASM-based model simplification (Chapter 7).

Given an ASM M and observation level W (set of variable names),
produces a simplified ASM M' that is stutter-equivalent to M under W.

Simplification rules:
  S1: Variable projection — remove non-W assignments
  S2: Dead rule elimination — remove rules in closed non-W subsystems
  S3: Zero-delay chain merging — contract scheduling graph
"""

from simasm.simplification.api import simplify_model, analyze_model
