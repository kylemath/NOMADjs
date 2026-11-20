"""
Verification and stage-by-stage ablation tests for Feature 1 (`src/core/constructive_solver.py`).
"""

from pathlib import Path
import sys
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.problem import ConstrainedGraphColoringProblem
from src.core.matlab_nomad_legacy import MatlabMtgData
from src.core.constructive_solver import (
    ConstructiveMultiplexSolver,
    check_uncolourability_certificates,
    frontier_tangle_sweep,
)


DATA_DIR = ROOT / "examples" / "nomad_matlab_data"


def test_working_test_montage_single_pass_speed():
    w_mtg = MatlabMtgData.from_mat_file(DATA_DIR / "working_test_montage.mat")
    prob = w_mtg.to_problem()

    cert = check_uncolourability_certificates(prob)
    assert not cert.is_provably_uncolourable
    assert cert.omega_max_clique <= 16

    solver = ConstructiveMultiplexSolver(max_retries=16, seed=42)
    sol = solver.solve(prob)
    is_valid, violations = sol.validate(prob)
    assert is_valid, f"Validation failed: {violations}"
    assert sol.n_colored == 64
    assert sol.metadata["trials_run"] == 1
    assert sol.metadata["elapsed_ms"] < 15.0


def test_lrgblkboth_17_clique_certificate_and_certified_optimal_62():
    """
    Verify that Stage 1A catches BOTH:
      1. The 3-detector Helly-violating 17-clique on the saved 766-edge `E_mat` in
         `LrgBlkBoth.mat` (`[17..23, 33..39, 48, 51, 54]`), and
      2. The exact 18-clique (`omega(G) = 18 > 16`) on the 750-edge Euclidean conflict
         graph (`[15..18, 33..40, 46..48, 54, 62, 63]`), certifying that 64 - (18 - 16) = 62
         is the exact global maximum assignable sources!
    And verify that `ConstructiveMultiplexSolver` reaches 62/64 and certifies optimality!
    """
    l_mtg = MatlabMtgData.from_mat_file(DATA_DIR / "LrgBlkBoth.mat")
    prob_766 = l_mtg.to_problem()
    cert_766 = check_uncolourability_certificates(prob_766)
    assert cert_766.is_provably_uncolourable
    assert cert_766.omega_max_clique == 17
    expected_17_clique_1 = [17, 18, 19, 20, 21, 22, 23, 33, 34, 35, 36, 37, 38, 39, 48, 51, 54]
    assert [u + 1 for u in cert_766.max_clique_nodes] == expected_17_clique_1

    # Recompute E_mat from current src_xyz (750 edges)
    e_from_close = ((l_mtg.close_dets @ l_mtg.close_dets.T) > 0).astype(int)
    np.fill_diagonal(e_from_close, 0)
    l_mtg.E_mat = e_from_close
    prob = l_mtg.to_problem()

    cert = check_uncolourability_certificates(prob)
    assert cert.is_provably_uncolourable
    assert cert.omega_max_clique == 18
    assert cert.max_assignable_upper_bound == 62
    assert len(cert.helly_triangle_cliques) >= 1

    solver = ConstructiveMultiplexSolver(max_retries=32, seed=42)
    sol = solver.solve(prob)
    is_valid, violations = sol.validate(prob)
    assert is_valid, f"Validation failed: {violations}"
    assert sol.n_colored == 62
    assert sol.metadata["certified_optimal"] is True


def test_stage_by_stage_ablation_on_tight_hd_128():
    """
    Verify that adding Stage 1B (Peel), Stage 1C (S_k Canonical), and Stage 1D
    (Capacitated Kempe Moves A/B/C) progressively improves solve rate on a tight
    zero-slack 128-source, 48-detector, k=16, c=8 high-density montage.
    """
    rng = np.random.default_rng(101)
    # 128 sources in a 16x8 grid (21 mm pitch), 48 detectors in a 12x4 grid
    srcs = [
        (float(i * 21.0), float(j * 21.0), 0.0)
        for i in range(16)
        for j in range(8)
    ]
    dets = [
        (float(i * 27.0 + 10.5), float(j * 40.0 + 10.5), 0.0)
        for i in range(12)
        for j in range(4)
    ]
    prob = ConstrainedGraphColoringProblem.from_positions(
        node_positions=srcs,
        detector_positions=dets,
        n_colors=16,
        capacity=8,
        max_distance=44.0,
    )

    # 1. Greedy without Peel or Kempe (1 trial)
    s_raw = ConstructiveMultiplexSolver(
        max_retries=1,
        enable_stage_1b_peel=False,
        enable_stage_1c_sk_canonical=False,
        enable_stage_1d_kempe=False,
    ).solve(prob)

    # 2. Peel + S_k without Kempe (1 trial)
    s_peel = ConstructiveMultiplexSolver(
        max_retries=1,
        enable_stage_1b_peel=True,
        enable_stage_1c_sk_canonical=True,
        enable_stage_1d_kempe=False,
    ).solve(prob)

    # 3. Full Constructive (Peel + S_k + Capacitated Kempe Moves A/B/C, 1 trial)
    s_full = ConstructiveMultiplexSolver(
        max_retries=1,
        enable_stage_1b_peel=True,
        enable_stage_1c_sk_canonical=True,
        enable_stage_1d_kempe=True,
    ).solve(prob)

    assert s_raw.validate(prob)[0]
    assert s_peel.validate(prob)[0]
    assert s_full.validate(prob)[0]
    assert s_full.n_colored >= s_peel.n_colored >= s_raw.n_colored
    assert s_full.n_colored == 128


def test_stage_1e_frontier_tangle_sweep_on_occipital_strip():
    """
    Verify Stage 1E (`frontier_tangle_sweep`) on an elongated occipital strip montage
    (32 sources, 12 detectors, k=8, c=4).
    """
    srcs = [(float(i * 12.0), float(j * 14.0), 0.0) for i in range(16) for j in range(2)]
    dets = [(float(i * 24.0 + 6.0), float(j * 14.0 + 7.0), 0.0) for i in range(6) for j in range(2)]
    prob = ConstrainedGraphColoringProblem.from_positions(
        node_positions=srcs,
        detector_positions=dets,
        n_colors=8,
        capacity=4,
        max_distance=24.0,
    )

    solver = ConstructiveMultiplexSolver(
        max_retries=1,
        enable_stage_1e_tangle_sweep=True,
    )
    sol = solver.solve(prob)
    assert sol.validate(prob)[0]
    assert sol.n_colored == 32
    assert sol.metadata["stage_solved"] == "1E_frontier_tangle_sweep"


if __name__ == "__main__":
    test_working_test_montage_single_pass_speed()
    test_lrgblkboth_17_clique_certificate_and_certified_optimal_62()
    test_stage_by_stage_ablation_on_tight_hd_128()
    test_stage_1e_frontier_tangle_sweep_on_occipital_strip()
    print("All Feature 1 constructive solver tests passed!")
