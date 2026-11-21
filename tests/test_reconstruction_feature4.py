"""
Verification tests for Feature 4 (`src/core/reconstruction_accel.py`).
"""

from pathlib import Path
import sys
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.matlab_nomad_legacy import MatlabMtgData
from src.core.constructive_solver import ConstructiveMultiplexSolver
from src.core.montage_designer import generate_icosahedral_goldberg_montage
from src.core.reconstruction_accel import (
    SliceWoodburyTikhonovInverter,
    build_color_partitioned_jacobian,
    demix_slot_crosstalk,
    exceeds_cap_fast_crosstalk_audit,
)


DATA_DIR = ROOT / "examples" / "nomad_matlab_data"


def test_color_partitioned_jacobian_and_wildcard_psf_cache():
    prob, _ = generate_icosahedral_goldberg_montage(
        n_sources_target=64,
        n_detectors_target=24,
        head_radius_mm=95.0,
        n_colors=16,
        capacity=4,
        max_distance=50.0,
    )
    sol = ConstructiveMultiplexSolver(max_retries=16, seed=42).solve(prob)
    assert sol.is_complete

    jac_cached = build_color_partitioned_jacobian(prob, sol, use_psf_cache=True)
    assert jac_cached["n_channels"] > 50
    assert jac_cached["n_voxels"] > 100
    assert jac_cached["psf_cache_hit_rate"] > 0.70

    # Verify slot-partitioned normal matrix exact equality H == A^T A
    A = jac_cached["A"]
    H = jac_cached["H"]
    assert np.allclose(H, A.T @ A, atol=1e-10)


def test_exceeds_cap_fast_and_slot_demixing():
    w_mtg = MatlabMtgData.from_mat_file(DATA_DIR / "working_test_montage.mat")
    prob = w_mtg.to_problem()
    sol = ConstructiveMultiplexSolver(max_retries=16, seed=42).solve(prob)
    assert sol.is_complete

    audit = exceeds_cap_fast_crosstalk_audit(prob, sol, csr_threshold=0.01)
    assert audit["n_exceeding"] == 0
    assert audit["fast_prune_rate"] >= 0.85

    demix = demix_slot_crosstalk(prob, sol)
    assert demix["demixed_rmse"] < 1e-12
    assert demix["max_condition_number"] < 1.05


def test_slice_woodbury_tikhonov_inverter_exact_downdate():
    w_mtg = MatlabMtgData.from_mat_file(DATA_DIR / "working_test_montage.mat")
    prob = w_mtg.to_problem()
    sol = ConstructiveMultiplexSolver(max_retries=16, seed=42).solve(prob)
    jac = build_color_partitioned_jacobian(prob, sol, use_psf_cache=True)
    A = jac["A"]
    n_ch, n_vox = A.shape

    rng = np.random.default_rng(7)
    x_true = rng.standard_normal(n_vox) * 0.05
    y_meas = A @ x_true + 0.005 * rng.standard_normal(n_ch)

    inverter = SliceWoodburyTikhonovInverter(A, reg_lambda=0.05)
    dropped = [2, 11, 23, 35]

    x_ref, ms_ref = inverter.reconstruct_full_cholesky_baseline(y_meas, dropped)
    x_wb, ms_wb = inverter.reconstruct_with_dropped_channels(y_meas, dropped)

    rel_err = float(np.linalg.norm(x_wb - x_ref) / max(np.linalg.norm(x_ref), 1e-12))
    assert rel_err < 1e-10, f"Woodbury relative error too high: {rel_err}"
    assert ms_wb < ms_ref


if __name__ == "__main__":
    test_color_partitioned_jacobian_and_wildcard_psf_cache()
    test_exceeds_cap_fast_and_slot_demixing()
    test_slice_woodbury_tikhonov_inverter_exact_downdate()
    print("All Feature 4 reconstruction acceleration tests passed!")
