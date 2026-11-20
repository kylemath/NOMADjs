"""
Verification tests for Feature 2 (`src/core/montage_designer.py`).
"""

from pathlib import Path
import sys
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.matlab_nomad_legacy import MatlabMtgData
from src.core.constructive_solver import ConstructiveMultiplexSolver, check_uncolourability_certificates
from src.core.montage_designer import (
    DihedralHyperbraceletCache,
    constructive_final_swap_relocate,
    evaluate_candidate_optode_headroom,
    generate_icosahedral_goldberg_montage,
    generate_legacy_latitude_or_cartesian_montage,
    solve_multi_roi_cut_and_meet,
)


DATA_DIR = ROOT / "examples" / "nomad_matlab_data"


def test_icosahedral_goldberg_vs_latitude_rings():
    """
    Verify that the icosahedral Goldberg sixth-turn curvature grid (`Icosahedron.lean`)
    with tripartite $(C_0, C_1, C_2)$ S/D placement achieves lower maximum detector load
    and smaller $\\omega(G)$ than a latitude-ring grid of the same optode counts.
    """
    ico_prob, ico_info = generate_icosahedral_goldberg_montage(
        n_sources_target=64,
        n_detectors_target=24,
        head_radius_mm=95.0,
        n_colors=16,
        capacity=4,
        max_distance=50.0,
    )
    lat_prob = generate_legacy_latitude_or_cartesian_montage(
        mode="latitude_rings",
        n_sources=64,
        n_detectors=24,
        head_radius_mm=95.0,
        n_colors=16,
        capacity=4,
        max_distance=50.0,
    )

    ico_cert = check_uncolourability_certificates(ico_prob)
    lat_cert = check_uncolourability_certificates(lat_prob)

    assert ico_cert.omega_max_clique <= 16
    assert ico_cert.omega_max_clique < lat_cert.omega_max_clique
    sol = ConstructiveMultiplexSolver(max_retries=16, seed=42).solve(ico_prob)
    assert sol.validate(ico_prob)[0]
    assert sol.n_colored == 64


def test_live_optode_headroom_and_helly_guard():
    w_mtg = MatlabMtgData.from_mat_file(DATA_DIR / "working_test_montage.mat")
    prob = w_mtg.to_problem()
    # Increase capacity to 5 so adding a 65th source does not trigger global k*c=64 capacity limit
    prob.capacity = 5

    # Dropping a source far from crowded detectors -> green/amber
    res_safe = evaluate_candidate_optode_headroom(
        prob, candidate_position=(0.0, 0.0, 220.0), candidate_type="source"
    )
    assert res_safe["status"] in ("green", "amber")

    # Dropping a source right on top of a heavily loaded detector cluster
    crowded_det = prob.detectors[10].position
    res_crowded = evaluate_candidate_optode_headroom(
        prob, candidate_position=crowded_det, candidate_type="source"
    )
    assert res_crowded["new_omega_max_clique"] >= 14


def test_constructive_final_swap_relocates_lrgblkboth_to_64():
    """
    Verify that `constructive_final_swap_relocate` automatically relieves the 18-clique
    in `LrgBlkBoth.mat` using the helmet's open candidate holes and achieves 64/64!
    """
    l_mtg = MatlabMtgData.from_mat_file(DATA_DIR / "LrgBlkBoth.mat")
    e_from_close = ((l_mtg.close_dets @ l_mtg.close_dets.T) > 0).astype(int)
    np.fill_diagonal(e_from_close, 0)
    l_mtg.E_mat = e_from_close
    prob = l_mtg.to_problem()

    # Collect all open source holes from helm.xyz
    candidate_holes = []
    for ix, row_xyz in enumerate(l_mtg.helm_xyz):
        if l_mtg.helm_type[ix] == "S":
            for hole in row_xyz:
                candidate_holes.append((float(hole[0]), float(hole[1]), float(hole[2])))

    res = constructive_final_swap_relocate(prob, candidate_holes)
    assert res["initial_colored"] == 62
    assert res["final_colored"] == 64
    assert len(res["relocations"]) == 2
    assert res["solution"].validate(res["problem"])[0]


def test_multi_roi_cut_and_meet():
    """
    Verify multi-ROI cut-and-meet composition (`ClaimGlue.lean`) on two bilateral
    hemispheric patches (32 sources + 12 detectors each = 64S, 24D total).
    """
    roi_a_srcs = [(float(i * 18.0 - 80.0), float(j * 18.0), 0.0) for i in range(4) for j in range(8)]
    roi_a_dets = [(float(i * 22.0 - 75.0), float(j * 36.0 + 9.0), 0.0) for i in range(3) for j in range(4)]
    roi_b_srcs = [(float(i * 18.0 + 5.0), float(j * 18.0), 0.0) for i in range(4) for j in range(8)]
    roi_b_dets = [(float(i * 22.0 + 10.0), float(j * 36.0 + 9.0), 0.0) for i in range(3) for j in range(4)]

    res = solve_multi_roi_cut_and_meet(
        roi_a_srcs,
        roi_a_dets,
        roi_b_srcs,
        roi_b_dets,
        n_colors=16,
        capacity=4,
        max_distance=42.0,
    )
    sol = res["solution"]
    assert sol.validate(res["problem"])[0]
    assert sol.n_colored == 64


def test_dihedral_hyperbracelet_cache_symmetry_and_hit_rate():
    """
    Verify that rotated and reflected detector neighborhoods hash to the exact
    same canonical $D_{12}$ hyperbracelet key (`docs/navigator/bracelets.html`).
    """
    cache = DihedralHyperbraceletCache(n_angular_sectors=12)
    det_pos = np.array([0.0, 0.0, 90.0])
    srcs_base = np.array(
        [
            [22.0, 0.0, 90.0],
            [0.0, 32.0, 90.0],
            [-42.0, 0.0, 90.0],
            [0.0, -52.0, 90.0],
        ]
    )
    p1 = cache.lookup_or_compute_detector_profile(det_pos, srcs_base)

    # Rotate 90 degrees around Z and reflect X -> must hit the exact same canonical bracelet!
    srcs_rot = np.array([[-y, x, z] for x, y, z in srcs_base])
    srcs_ref = np.array([[-x, y, z] for x, y, z in srcs_base])
    p2 = cache.lookup_or_compute_detector_profile(det_pos, srcs_rot)
    p3 = cache.lookup_or_compute_detector_profile(det_pos, srcs_ref)

    assert p1["canonical_bracelet"] == p2["canonical_bracelet"] == p3["canonical_bracelet"]
    assert cache.hits == 2
    assert cache.misses == 1


if __name__ == "__main__":
    test_icosahedral_goldberg_vs_latitude_rings()
    test_live_optode_headroom_and_helly_guard()
    test_constructive_final_swap_relocates_lrgblkboth_to_64()
    test_multi_roi_cut_and_meet()
    test_dihedral_hyperbracelet_cache_symmetry_and_hit_rate()
    print("All Feature 2 montage designer tests passed!")
