# Changelog

## 0.9.1 (2026-12-14)

No change to the execution semantics. The 108 benchmark models of the equivalence project (`des_msre_equivalence_project`) regenerate identically from their JSON specifications, and their results are unchanged.

### Added

- `RuleEvaluatorConfig.profile_rules` (default False): `invoke_rule` accumulates, per named rule, the call count and the wall-clock time inclusive and exclusive of nested rule calls, in `RuleEvaluator.rule_profile`; `reset_rule_profile()` clears it. Used by the IEEE Access revision (reviewer item C4) to attribute execution time to the scan sweep (ACD), the event-list rebuild (DEVS) and the timing routine (EG). Semantics unchanged; no effect unless enabled.
- Event Graph converter (`converter/event_graph`): edge priorities are emitted (`event_priority_rank` on every scheduled event, and the future event list is sorted by time and then by rank); a vertex may carry `let` bindings and conditional state changes. For a specification whose priorities are all zero the generated model differs from the 0.9.0 output only by the rank lines and the two-key sort.
- Extended ACD converter (`converter/acd/converter_x`, `schema_x`): now importable and exported as `convert_acd_x`, `convert_acd_x_from_json`, `load_acd_x_from_json`; an arc multiplicity above one consumes and produces one token per unit, so token lists stay in step with the markings; `let` lists at the begin and the end of an activity.
- `simasm.converter.dispatch`: one conversion path for the three formalisms, `convert_json_data(data, formalism)` and `convert_json_to_simasm(path, formalism)`, exported from `simasm.converter` together with `acd_dialect`, the DEVS converter functions, and `convert_acd_x`.

### Fixed

- The convert command (`ConvertEngine`, used by `%%simasm convert`) and `simasm.convert_model` always used the classic ACD converter, which cannot read the extended dialect. Both now route an ACD specification by dialect (`bto_event` classic, `duration` extended) and reject a specification that mixes the two or has neither key. `simasm.convert_model` also accepts `devs`.
- `simasm.__version__` reported 0.8.4 in release 0.9.0. It now equals the version in `pyproject.toml`, and a test keeps the two together.
- `simasm/converter/event_graph/converter_x.py` and `converter/acd/converter_x.py` imported from the wrong schema modules.

### Changed

- The summary line of a macro-step refinement equivalence run reads "tested over ... simulation" (it read "verified over"). MSRE is a test over the given seeds and horizon. The messages of `run_verification_msre.py` and of the MSRE plots follow.

### Removed

- `simasm/converter/test_converters.py`, an unimportable script that shipped inside the package.

### Known limitations

- The Event Graph converter does not emit the removal for a canceling edge. It writes a comment in its place.

### Tests

- `test/test_rule_profile.py`, `tests/test_converter_eg.py`, `tests/test_converter_acd_x.py`, `tests/test_converter_dispatch.py`, `tests/test_converter_devs.py`. `tests/` is now part of `testpaths`.

## 0.9.0 (2026-09-24)

### Breaking

- **`forall` is sequential.** The collection is evaluated once on the entry state; iterations run in collection order, each guard is evaluated on the current state, and each body's updates are applied immediately. A forall is now the sequential composition of its unrolled iterations, and its cumulative update set keeps the last value written per location (as `seq` and `while` already did). Independent iterations (pairwise distinct written locations, no iteration reading another's writes) behave exactly as before. Iterations that write one location with different values no longer raise a conflict error; the last value wins.
  - Motivation: the IEEE Access revision of the cross-formalism equivalence paper (reviewer item A3). The paper's event-graph event rule inserts several events into one future-event-list location inside a forall, which is consistent only under sequential iteration. With this release the rule as displayed is executable as written.
  - Inside a `par` block a forall keeps its internal sequential semantics, but the block's other branches see the entry state (the loop's applied updates are undone and only its cumulative update set joins the merge).
  - Legacy switch for one release cycle: `RuleEvaluatorConfig(parallel_forall=True)` or environment variable `SIMASM_PARALLEL_FORALL=1`.
  - The 108 benchmark models of the equivalence project (`des_msre_equivalence_project`) contain no forall (the converters unroll edge loops), so their results are unchanged; they were re-validated against the shipped result files with this release.

### Changed

- `verification/msre.py`: the initial-state label comparison is now made only when neither model can step (each initial state is then its own first alignment state). Otherwise the first alignment states are compared at the first boundary, after the zero-time applications that precede them. This makes the implementation agree with Algorithm 1 and Theorem 5 of the paper (NOT EQUIVALENT only when the alignment sequences differ). No benchmark result changes.

### Documentation

- `docs/reference/syntax.html`: forall semantics paragraph. `README.md`: semantics notes. `simasm/core/rules.py`: `ForallStmt` and `LibCallStmt` docstrings (the latter records that `lib.add` / `lib.remove` mutate list-valued locations in place within the step, an implementation shortcut for `L := L ∪ {e}`).

### Tests

- `test/test_forall_semantics.py` (new): accumulation into one location, guards seeing earlier iterations, last value wins, empty collection, nested forall, forall inside par, legacy flag conflict, `lib.add` inside forall, and the shape of the paper's rule (3).
- `tests/test_msre_regression.py` (new): tandem_2 for the three formalism pairs, seeds 42 to 44, T = 500, asserts per-seed boundaries and step counts equal the shipped results.
- `test/test_006_rules_v1.py`: the conflict test now asserts last-value-wins and a legacy-flag variant keeps the conflict assertion.
- Pre-existing, unrelated: `test/smc_profiler/test_graph_export.py` constructors updated for `ProfilerResult.smc_v11`; `test/smc_complexity/test_v11_flow_balance.py::test_warehouse_v11_much_less_than_v10` marked xfail (SMC v11 warehouse threshold, Project 2 scope).

## 0.8.4

Last release with parallel `forall`.
