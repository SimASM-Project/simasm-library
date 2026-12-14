"""
Round-trip tests for the simplification pipeline.

Tests:
  1. Parse → analyze → simplify → write → re-parse (no crash)
  2. Variable counts correct after simplification
  3. Derived functions with eliminated vars are dropped
  4. Dead rule count correct for each topology
  5. DEVS models handled correctly
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from simasm.parser.parser import SimASMParser
from simasm.simplification.api import simplify_model, analyze_model
from simasm.simplification.analysis import analyze_program, compute_dependencies

MODELS_DIR = Path(__file__).parent.parent.parent / "experiments" / "project_3" / "models"
EG_DIR = MODELS_DIR / "eg" / "20260420_project_2_event_graph_complexity"
ACD_DIR = MODELS_DIR / "acd" / "20260421_project_2_acd_complexity"
DEVS_DIR = MODELS_DIR / "devs" / "20260422_project_2_devs_complexity"
WAREHOUSE_DIR = MODELS_DIR / "warehouse"

passed = 0
failed = 0


def check(name: str, condition: bool, detail: str = ""):
    global passed, failed
    if condition:
        passed += 1
        print(f"  PASS: {name}")
    else:
        failed += 1
        print(f"  FAIL: {name} — {detail}")


def test_round_trip(model_path: str, w_vars: set, label: str):
    """Parse → simplify → write → re-parse. Verify no crash."""
    print(f"\n--- {label} ---")
    print(f"  Model: {Path(model_path).name}")
    print(f"  W = {sorted(w_vars)}")

    try:
        result = simplify_model(str(model_path), w_vars)
        check("simplify_model() succeeds", True)
    except Exception as e:
        check("simplify_model() succeeds", False, str(e))
        return None

    check("simplified source is non-empty", len(result.simplified_source) > 100,
          f"only {len(result.simplified_source)} chars")

    parser = SimASMParser()
    try:
        reparsed = parser.parse(result.simplified_source, filename="<simplified>")
        check("re-parse succeeds", True)
    except Exception as e:
        check("re-parse succeeds", False, str(e))
        return result

    check("re-parsed has rules", len(reparsed.rules) > 0,
          f"got {len(reparsed.rules)}")
    check("re-parsed has main rule", reparsed.main_rule is not None)
    check("re-parsed has init block", reparsed.init is not None)

    return result


def test_tandem_5_eg():
    model = EG_DIR / "tandem" / "tandem_5_eg.simasm"
    w = {"queue_count_1", "server_count_1", "queue_count_5", "server_count_5", "departure_count"}
    result = test_round_trip(model, w, "Tandem-5 EG (W=endpoints)")
    if not result:
        return

    # All 21 original vars should be kept (ghost variables)
    check("all var declarations kept (ghost vars)",
          len(result.simplified_program.variables) == len(result.original_program.variables),
          f"orig={len(result.original_program.variables)} simplified={len(result.simplified_program.variables)}")

    # in_system() and L_q_total() reference eliminated vars — should be dropped
    orig_derived = {d.name for d in result.original_program.derived_funcs}
    simp_derived = {d.name for d in result.simplified_program.derived_funcs}
    check("in_system() derived dropped", "in_system" not in simp_derived,
          f"still present: {simp_derived}")
    check("L_q_total() derived dropped", "L_q_total" not in simp_derived,
          f"still present: {simp_derived}")
    check("departure_count() derived kept", "departure_count" in simp_derived)

    # Dead rules = 0 for tandem (bridge vars)
    check("dead rules = 0", len(result.dependencies.dead_rules) == 0,
          f"got {result.dependencies.dead_rules}")

    # 17 scheduling edges
    check("scheduling edges = 17", len(result.analysis.scheduling_edges) == 17,
          f"got {len(result.analysis.scheduling_edges)}")


def test_warehouse_eg():
    model = WAREHOUSE_DIR / "warehouse_eg.simasm"
    if not model.exists():
        print(f"\n--- SKIP: Warehouse EG (file not found: {model}) ---")
        return
    w = {"Q1", "Q2", "Q6", "departures"}
    result = test_round_trip(model, w, "Warehouse EG (W=pick+release)")
    if not result:
        return

    check("dead rules = 0", len(result.dependencies.dead_rules) == 0,
          f"got {result.dependencies.dead_rules}")
    check("bridge vars > 10", len(result.dependencies.bridge_vars) > 10,
          f"got {len(result.dependencies.bridge_vars)}")


def test_tandem_2_devs():
    model = DEVS_DIR / "tandem" / "tandem_2_devs.simasm"
    w = {"Server_1_queue_count", "Server_1_server_count",
         "Server_2_queue_count", "Server_2_server_count", "Sink_departure_count"}
    result = test_round_trip(model, w, "Tandem-2 DEVS (W=all stations)")
    if not result:
        return

    check("scheduling edges = 0 (DEVS uses direct calls)",
          len(result.analysis.scheduling_edges) == 0,
          f"got {len(result.analysis.scheduling_edges)}")

    # Most rules should be live via direct_calls
    check("live rules >= 15", len(result.dependencies.live_rules) >= 15,
          f"got {len(result.dependencies.live_rules)}")

    # Only external_transition_Generator should be dead (skip, nobody calls it)
    check("dead rules <= 1", len(result.dependencies.dead_rules) <= 1,
          f"got {result.dependencies.dead_rules}")


def test_feedback_3_eg():
    model = EG_DIR / "feedback" / "feedback_3_eg.simasm"
    w = {"queue_count_1", "server_count_1", "queue_count_3", "server_count_3", "departure_count"}
    result = test_round_trip(model, w, "Feedback-3 EG (W=endpoints)")
    if not result:
        return

    check("dead rules = 0", len(result.dependencies.dead_rules) == 0,
          f"got {result.dependencies.dead_rules}")


def test_tandem_5_acd():
    model = ACD_DIR / "tandem" / "tandem_5_acd.simasm"
    if not model.exists():
        print(f"\n--- SKIP: Tandem-5 ACD (file not found) ---")
        return
    w = {"marking_Q_1", "marking_S_1", "marking_Q_5", "marking_S_5", "departure_count"}

    # First check what vars actually exist
    parser = SimASMParser()
    source = model.read_text(encoding="utf-8")
    prog = parser.parse(source)
    var_names = {v.name for v in prog.variables}
    actual_w = w & var_names
    if not actual_w:
        # Try ACD naming convention
        w = {"marking_Q_1", "marking_S_1", "marking_Q_5", "marking_S_5", "departure_count"}
        actual_w = w & var_names
    if not actual_w:
        print(f"\n--- SKIP: Tandem-5 ACD (no matching W vars in {sorted(var_names)[:10]}...) ---")
        return

    test_round_trip(model, actual_w, "Tandem-5 ACD (W=endpoints)")


if __name__ == "__main__":
    print("=" * 70)
    print("SIMPLIFICATION ROUND-TRIP TESTS")
    print("=" * 70)

    test_tandem_5_eg()
    test_warehouse_eg()
    test_tandem_2_devs()
    test_feedback_3_eg()
    test_tandem_5_acd()

    print(f"\n{'=' * 70}")
    print(f"RESULTS: {passed} passed, {failed} failed")
    print(f"{'=' * 70}")

    sys.exit(1 if failed > 0 else 0)
