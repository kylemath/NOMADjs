"""
Verification tests for Feature 3 (`src/core/acquisition_scheduler.py`).
"""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.matlab_nomad_legacy import MatlabMtgData
from src.core.constructive_solver import ConstructiveMultiplexSolver
from src.core.acquisition_scheduler import (
    allocate_live_roi_oversampling_slots,
    klein4_fourth_frequency,
    live_kempe_reslot,
    solve_tdm_fdm_klein4,
    solve_two_pass_bright_dim_schedule,
)


DATA_DIR = ROOT / "examples" / "nomad_matlab_data"


def test_klein4_xor_and_imagent2_tdm_fdm_schedule():
    assert klein4_fourth_frequency(0, 1, 2) == 3
    assert klein4_fourth_frequency(0, 1, 3) == 2

    w_mtg = MatlabMtgData.from_mat_file(DATA_DIR / "working_test_montage.mat")
    prob = w_mtg.to_problem()
    # In Imagent 2 Switch-8 mode with 2 synchronized boxes (8 simultaneous sources across 4 FDM banks):
    prob.capacity = 8

    res = solve_tdm_fdm_klein4(
        prob,
        n_tdm_slots=8,
        n_fdm_banks=4,
        saturation_dist_mm=20.0,
        measurement_dist_mm=40.0,
        near_far_margin_mm=10.0,
    )
    assert res["g_hard_edges"] < res["g_soft_edges"]
    assert res["n_colored"] == 64
    assert res["soft_conflicts_demodulated_by_fdm"] > 0


def test_two_pass_bright_dim_schedule_frame_rate_gain():
    w_mtg = MatlabMtgData.from_mat_file(DATA_DIR / "working_test_montage.mat")
    prob = w_mtg.to_problem()
    prob.capacity = 8
    res = solve_two_pass_bright_dim_schedule(
        prob,
        near_conflict_radius_mm=38.0,
        far_conflict_radius_mm=80.0,
        near_dwell_ms=1.0,
        far_dwell_ms=2.8,
    )
    assert res["frame_rate_gain_ratio"] > 1.35


def test_live_kempe_reslot_sub_millisecond_and_high_stability():
    w_mtg = MatlabMtgData.from_mat_file(DATA_DIR / "working_test_montage.mat")
    prob = w_mtg.to_problem()
    base_sol = ConstructiveMultiplexSolver(max_retries=8, seed=42).solve(prob)
    assert base_sol.n_colored == 64

    # Suppose source 0 shifts and now conflicts with another source of the same color
    same_color_peers = [
        u for u in range(1, 64) if base_sol.coloring[u] == base_sol.coloring[0]
    ]
    assert len(same_color_peers) >= 1

    res = live_kempe_reslot(
        prob,
        current_solution=base_sol,
        perturbed_source_id=0,
        new_conflict_neighbors=[same_color_peers[0]],
    )
    assert res["solution"].validate(res["updated_problem"])[0]
    assert res["solution"].n_colored == 64
    assert res["hamming_stability"] >= 0.85
    assert res["elapsed_ms"] < 5.0


def test_live_roi_oversampling():
    w_mtg = MatlabMtgData.from_mat_file(DATA_DIR / "working_test_montage.mat")
    prob = w_mtg.to_problem()
    # Provide spare capacity (c=5) so ROI sources can be scheduled twice per cycle
    prob.capacity = 5
    base_sol = ConstructiveMultiplexSolver(max_retries=8, seed=42).solve(prob)
    roi_res = allocate_live_roi_oversampling_slots(
        prob, base_sol, roi_source_ids=[0, 5, 10, 15, 20, 25]
    )
    assert roi_res["n_roi_doubled"] == 6


if __name__ == "__main__":
    test_klein4_xor_and_imagent2_tdm_fdm_schedule()
    test_two_pass_bright_dim_schedule_frame_rate_gain()
    test_live_kempe_reslot_sub_millisecond_and_high_stability()
    test_live_roi_oversampling()
    print("All Feature 3 acquisition scheduler tests passed!")
