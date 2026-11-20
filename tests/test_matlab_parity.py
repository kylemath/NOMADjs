"""
Verification test suite for Step 0: Frozen v1 baseline and 2012-2013 MATLAB NOMAD parity.
"""

from pathlib import Path
import sys
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.matlab_nomad_legacy import (
    MatlabMtgData,
    compute_dual_wavelength_boxy_encoding,
    mathewson_mux_check,
    matlab_final_swap,
    run_matlab_assign_the_mux,
)


DATA_DIR = ROOT / "examples" / "nomad_matlab_data"


def test_archival_mat_loading_and_saved_solutions():
    w_path = DATA_DIR / "working_test_montage.mat"
    l_path = DATA_DIR / "LrgBlkBoth.mat"
    assert w_path.exists(), f"Missing {w_path}"
    assert l_path.exists(), f"Missing {l_path}"

    w_mtg = MatlabMtgData.from_mat_file(w_path)
    assert w_mtg.n_srcs == 64
    assert w_mtg.n_dets == 24
    assert w_mtg.n_muxs == 16
    assert w_mtg.n_banks == 4
    assert w_mtg.E_mat.shape == (64, 64)
    assert int(np.sum(w_mtg.E_mat) // 2) == 640

    # Verify saved mux_numbers in working_test_montage.mat via MathewsonMuxCheck
    w_check = mathewson_mux_check(w_mtg)
    assert w_check["n_colored"] == 64
    assert w_check["n_uncolored"] == 0
    assert w_check["cross_count"] == 0
    assert len(w_check["detector_collisions"]) == 0

    l_mtg = MatlabMtgData.from_mat_file(l_path)
    assert l_mtg.n_srcs == 64
    assert l_mtg.n_dets == 24
    assert l_mtg.n_muxs == 16
    assert l_mtg.n_banks == 4
    # Saved E_mat before FinalSwap has 766 edges; recomputed E_mat after FinalSwap has 750 edges
    assert int(np.sum(l_mtg.E_mat) // 2) == 766
    e_from_close = ((l_mtg.close_dets @ l_mtg.close_dets.T) > 0).astype(int)
    np.fill_diagonal(e_from_close, 0)
    assert int(np.sum(e_from_close) // 2) == 750

    # In LrgBlkBoth.mat, the saved 2013 MATLAB mux_numbers had FinalSwap applied with
    # the 2013 X-coordinate typo (lines 40-42 of FinalSwap.m), resulting in 5 crosstalk pairs
    # caught by MathewsonMuxCheck!
    l_check = mathewson_mux_check(l_mtg)
    assert l_check["n_colored"] == 64
    assert l_check["cross_count"] == 5
    assert len(l_check["detector_collisions"]) == 14


def test_all_six_matlab_colourers_produce_zero_crosstalk():
    w_mtg = MatlabMtgData.from_mat_file(DATA_DIR / "working_test_montage.mat")
    colourers = ["mc_det_order", "mc_src", "mc_det", "mc_detmux", "dsatur", "greedy"]

    for col in colourers:
        for bug_compat in (True, False):
            res = run_matlab_assign_the_mux(
                w_mtg,
                colourer=col,
                n_Steps=60,
                seed=123,
                strict_bug_compatible=bug_compat,
            )
            chk = mathewson_mux_check(w_mtg, res["mux_numbers"])
            assert chk["cross_count"] == 0, f"{col} (bug_compat={bug_compat}) produced crosstalk!"
            assert len(chk["detector_collisions"]) == 0


def test_assign_mux_line68_poisoning_bug_effect():
    """
    Verify that fixing the 2013 `assign_mux.m` line 68 poisoning bug
    (`det_mux_list` zeroed even when `good_mux == 0`) strictly improves or equals
    single-trial colored counts on `LrgBlkBoth.mat`.
    """
    l_mtg = MatlabMtgData.from_mat_file(DATA_DIR / "LrgBlkBoth.mat")
    e_from_close = ((l_mtg.close_dets @ l_mtg.close_dets.T) > 0).astype(int)
    np.fill_diagonal(e_from_close, 0)
    l_mtg.E_mat = e_from_close

    res_buggy = run_matlab_assign_the_mux(
        l_mtg, colourer="mc_det_order", n_Steps=50, seed=42, strict_bug_compatible=True
    )
    res_fixed = run_matlab_assign_the_mux(
        l_mtg, colourer="mc_det_order", n_Steps=50, seed=42, strict_bug_compatible=False
    )
    assert res_fixed["n_colored"] >= res_buggy["n_colored"]
    assert mathewson_mux_check(l_mtg, res_fixed["mux_numbers"])["cross_count"] == 0


def test_final_swap_relocates_uncolored_lrgblkboth_sources():
    """
    Verify that running a MATLAB colourer on `LrgBlkBoth.mat` (which leaves 3-4 sources
    uncolored due to the 17-clique) and then applying `matlab_final_swap` (with the
    line 40-42 X-axis coordinate typo fixed) relocates the uncolored sources to valid
    open helmet holes with zero conflicts among the relocated sources.
    """
    l_mtg = MatlabMtgData.from_mat_file(DATA_DIR / "LrgBlkBoth.mat")
    # Recompute E_mat from close_dets so E_mat matches current src_xyz
    e_from_close = ((l_mtg.close_dets @ l_mtg.close_dets.T) > 0).astype(int)
    np.fill_diagonal(e_from_close, 0)
    l_mtg.E_mat = e_from_close

    res = run_matlab_assign_the_mux(
        l_mtg, colourer="mc_detmux", n_Steps=100, seed=42
    )
    assert res["leftover"] > 0
    assert mathewson_mux_check(l_mtg, res["mux_numbers"])["cross_count"] == 0

    new_mux, new_src_xyz, relocations = matlab_final_swap(
        l_mtg, res["mux_numbers"], strict_bug_compatible=False
    )
    assert len(relocations) == res["leftover"]
    assert int(np.sum(new_mux > 0)) == 64

    # Verify zero conflicts on updated coordinates
    for d in range(l_mtg.n_dets):
        for m in range(1, l_mtg.n_muxs + 1):
            co_srcs = np.where(new_mux == m)[0]
            dists = np.linalg.norm(new_src_xyz[co_srcs] - l_mtg.det_xyz[d], axis=1)
            assert int(np.sum(dists < l_mtg.max_dist)) <= 1


def test_dual_wavelength_boxy_encoding():
    w_mtg = MatlabMtgData.from_mat_file(DATA_DIR / "working_test_montage.mat")
    enc = compute_dual_wavelength_boxy_encoding(w_mtg, w_mtg.saved_mux_numbers)
    assert len(enc["det_names"]) == 24
    # In 2-wavelength mode with 16 time slots and 4 banks, each channel number 1..32 appears twice (64 sources)
    vals, counts = np.unique(enc["mux_numbers_wvl_1"], return_counts=True)
    assert list(vals) == list(range(1, 33))
    assert np.all(counts == 2)
    assert enc["boxy_color_codes"].shape == (24, 16)


if __name__ == "__main__":
    test_archival_mat_loading_and_saved_solutions()
    test_all_six_matlab_colourers_produce_zero_crosstalk()
    test_assign_mux_line68_poisoning_bug_effect()
    test_final_swap_relocates_uncolored_lrgblkboth_sources()
    test_dual_wavelength_boxy_encoding()
    print("All Step 0 MATLAB parity tests passed!")
