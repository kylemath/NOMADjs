"""
Archival 2012-2013 MATLAB NOMAD Toolbox Parity Module (`matlab_nomad_legacy.py`).

This module provides a faithful, bit-level and behavioral Python port of the original
MATLAB NOMAD (Near-infrared Optical Montage Automated Design) toolbox developed by
Kyle E. Mathewson at the Beckman Institute Cognitive Neuroimaging Laboratory (CNL),
University of Illinois at Urbana-Champaign (2012-2013):
https://github.com/kylemath/nomad

Ported routines and hardware export pipelines:
1. `MatlabNomadStruct`: Loads `.mat` structs (`working_test_montage.mat`, `LrgBlkBoth.mat`)
   or builds exact `mtg` and `helm` structures from `.elp` Polhemus 3D digitizer files.
2. Original `colourers/` routines (including optional `strict_bug_compatible=True` mode
   that reproduces three historical 2012-2013 MATLAB implementation quirks discovered
   during formal verification):
   - `matlab_assign_mux` (`colourers/assign_mux.m`): random detector order `det_swapper`,
     random slot-token permutation `mux_list = repmat(1:n_muxs, 1, n_banks)`, ordered
     sources `1:n_srcs` per detector with `det_mux_list(n_dets, n_muxs)`.
     *Historical bug (`strict_bug_compatible=True`)*: lines 66-70 zero out
     `det_mux_list(i_det, mux_list(end))` even when `good_mux == 0` (`mux_numbers(i_src) == 0`).
   - `matlab_assign_mux_src` (`colourers/assign_mux_src.m`): random `det_swapper` and
     random `src_list = randperm(n_srcs)` per detector.
   - `matlab_mc_det` & `matlab_mc_detmux` (`colourers/mc_det.m`, `colourers/mc_detmux.m`):
     `E_mat`-backed detector-walk without the `det_mux_list` zeroing bug.
   - `matlab_dsatur2_rand` (`colourers/dsatur2_rand.m`): DSATUR tie-broken by static degree
     with randomized `mux_list` token draw.
     *Historical bug (`strict_bug_compatible=True`)*: `assigned_color_v` is not reset when
     a vertex fails to color, incrementing neighbors' saturation with the previous color.
   - `matlab_greedy_rand` (`colourers/greedy_rand.m`): Largest-First (max static degree
     first, tie-broken by saturation degree) with randomized `mux_list`.
   - `matlab_final_swap` (`colourers/FinalSwap.m`): physical relocation of leftover
     uncolored sources to open helmet holes maximizing `clr(:,1) - clr(:,2)`.
     *Historical bug (`strict_bug_compatible=True`)*: lines 40-42 used `det_xyz(i_det, 1)`
     (the X coordinate) for all three axes (`dx, dy, dz`) during hole conflict checking.
3. `mathewson_mux_check` (`MathewsonMuxCheck.m`):
   - Computes Panel 1 (`E_mat` adjacency matrix with all co-slotted pairs and crosstalk pairs)
     and Panel 2 (`n_muxs` detector-by-replicate distance matrices, flagging any detector
     with `>= 2` sources in the same time slot within `max_dist`, plus `cross_diff` and
     `cross_ratio`).
4. Hardware export formatters (`helm_draw_mtg_out.m`, `Output_mtg_combined.m`,
   `GDFTextFileGenerator_KM.m`):
   - Dual-wavelength 1-indexed bank channel encoding:
     `mux_numbers_wvl(src) = 2 * mux_numbers(src) - (i_bank mod 2) in {1..32}`.
   - Dual-Oxyplex / Imagent master-slave uppercase/lowercase detector splitting
     (`CNL`: `'mnopABCDEFGHefghabcdijkl'`, `DOIL`: `'EFGHefghmnopijklabcdABCD'`).
   - `.mtg` (`opt2`/`opt3` or `doil1`/`doil2` tables for OCP / P_POD / OPT3D) and
     `.gds.1..4` Boxy display graph definition files with the 5 distance intervals
     `[0..minDist, minDist..25, 25..38, 38..49, 49..60] mm`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import scipy.io as sio

from .problem import ConstrainedGraphColoringProblem
from .solution import ColoringSolution


BOXY_COLOR_CODES: Dict[str, int] = {
    "Black": 0,
    "Blue": 1,
    "Cyan": 2,
    "Green": 3,
    "Brown": 4,
    "Yellow": 5,
    "Red": 6,
    "Magenta": 7,
    "Light Blue": 8,
    "Light Cyan": 9,
    "Light Green": 10,
    "Light Red": 11,
    "Light Magenta": 12,
    "Gray": 13,
    "Medium Gray": 14,
    "Light Gray": 15,
    "Pale Blue": 16,
    "Pale Green": 17,
    "White": 18,
}


@dataclass
class MatlabMtgData:
    """Exact representation of the MATLAB `mtg(i_mtg)` and `helm` structs."""

    name: str
    n_srcs: int
    n_dets: int
    n_muxs: int
    n_banks: int
    n_wvls: int
    min_dist: float
    max_dist: float
    src_xyz: np.ndarray          # (n_srcs, 3)
    det_xyz: np.ndarray          # (n_dets, 3)
    src_dist: np.ndarray         # (n_dets, n_srcs)
    close_dets: np.ndarray       # (n_srcs, n_dets) binary
    E_mat: np.ndarray            # (n_srcs, n_srcs) binary conflict matrix
    src_sch_rc: Optional[np.ndarray] = None      # (n_srcs, 2) 1-indexed [row, col]
    det_sch_rc: Optional[np.ndarray] = None      # (n_dets, 2) 1-indexed [row, col]
    src_sch_coords: Optional[np.ndarray] = None  # (n_srcs, 2)
    det_sch_coords: Optional[np.ndarray] = None  # (n_dets, 2)
    schem_clr: str = "DOIL"
    saved_mux_numbers: Optional[np.ndarray] = None  # (n_srcs,) 1-indexed (0 = unassigned)
    helm_xyz: Optional[List[np.ndarray]] = None     # Cell array of row hole coordinates
    helm_picked: Optional[List[np.ndarray]] = None  # Cell array of picked indicators
    helm_type: Optional[str] = None

    @classmethod
    def from_mat_file(cls, mat_path: str | Path, mtg_index: int = -1) -> "MatlabMtgData":
        """Load an archival MATLAB NOMAD `.mat` file (`working_test_montage.mat`, `LrgBlkBoth.mat`)."""
        path = Path(mat_path)
        mat = sio.loadmat(str(path), squeeze_me=True, struct_as_record=False)
        mtg_raw = mat["mtg"]
        if isinstance(mtg_raw, np.ndarray):
            if mtg_index < 0:
                current_idx = int(getattr(mtg_raw[0], "current", len(mtg_raw))) - 1
                m = mtg_raw[current_idx]
            else:
                m = mtg_raw[mtg_index]
        else:
            m = mtg_raw

        src_xyz = np.asarray(m.src_xyz, dtype=float)
        det_xyz = np.asarray(m.det_xyz, dtype=float)
        n_srcs = int(m.n_srcs)
        n_dets = int(m.n_dets)
        n_muxs = int(m.n_muxs)
        n_banks = int(m.n_banks)
        n_wvls = int(getattr(m, "n_wvls", 2))
        min_dist = float(getattr(m, "min_dist", 17.0))
        max_dist = float(getattr(m, "max_dist", 60.0))

        src_dist = np.asarray(m.src_dist, dtype=float)
        close_dets = np.asarray(m.close_dets, dtype=int)
        e_mat = np.asarray(m.E_mat, dtype=int)

        src_sch_rc = np.asarray(m.src_sch_rc, dtype=int) if hasattr(m, "src_sch_rc") else None
        det_sch_rc = np.asarray(m.det_sch_rc, dtype=int) if hasattr(m, "det_sch_rc") else None
        src_sch_coords = np.asarray(m.src_sch_coords, dtype=float) if hasattr(m, "src_sch_coords") else None
        det_sch_coords = np.asarray(m.det_sch_coords, dtype=float) if hasattr(m, "det_sch_coords") else None
        schem_clr = str(getattr(m, "schem_clr", "DOIL"))
        saved_mux = (
            np.asarray(m.mux_numbers, dtype=int).reshape(-1)
            if hasattr(m, "mux_numbers") and np.size(m.mux_numbers) == n_srcs
            else None
        )

        helm_xyz = None
        helm_picked = None
        helm_type = None
        if "helm" in mat:
            h = mat["helm"]
            if hasattr(h, "xyz"):
                helm_xyz = [np.atleast_2d(np.asarray(row, dtype=float)) for row in h.xyz]
            if hasattr(h, "picked"):
                helm_picked = [np.atleast_1d(np.asarray(row, dtype=int)).copy() for row in h.picked]
            elif helm_xyz is not None:
                helm_picked = [np.zeros(len(row), dtype=int) for row in helm_xyz]
                if src_sch_rc is not None:
                    for r1, c1 in src_sch_rc:
                        r0, c0 = int(r1) - 1, int(c1) - 1
                        if 0 <= r0 < len(helm_picked) and 0 <= c0 < len(helm_picked[r0]):
                            helm_picked[r0][c0] = 1
                if det_sch_rc is not None:
                    for r1, c1 in det_sch_rc:
                        r0, c0 = int(r1) - 1, int(c1) - 1
                        if 0 <= r0 < len(helm_picked) and 0 <= c0 < len(helm_picked[r0]):
                            helm_picked[r0][c0] = 1
            if hasattr(h, "type"):
                helm_type = "".join(str(c) for c in np.atleast_1d(h.type))

        return cls(
            name=path.stem,
            n_srcs=n_srcs,
            n_dets=n_dets,
            n_muxs=n_muxs,
            n_banks=n_banks,
            n_wvls=n_wvls,
            min_dist=min_dist,
            max_dist=max_dist,
            src_xyz=src_xyz,
            det_xyz=det_xyz,
            src_dist=src_dist,
            close_dets=close_dets,
            E_mat=e_mat,
            src_sch_rc=src_sch_rc,
            det_sch_rc=det_sch_rc,
            src_sch_coords=src_sch_coords,
            det_sch_coords=det_sch_coords,
            schem_clr=schem_clr,
            saved_mux_numbers=saved_mux,
            helm_xyz=helm_xyz,
            helm_picked=helm_picked,
            helm_type=helm_type,
        )

    @classmethod
    def from_problem(cls, problem: ConstrainedGraphColoringProblem, name: str = "problem") -> "MatlabMtgData":
        """Convert a `NOMADjs` `ConstrainedGraphColoringProblem` into a `MatlabMtgData` struct."""
        n_srcs = len(problem.nodes)
        n_dets = len(problem.detectors)
        src_xyz = np.array([node.position if node.position is not None else (0.0, 0.0, 0.0) for node in problem.nodes], dtype=float)
        det_xyz = np.array([det.position if det.position is not None else (0.0, 0.0, 0.0) for det in problem.detectors], dtype=float)
        src_dist = problem.distance_matrix.T.copy()  # (n_dets, n_srcs)
        close_dets = (problem.distance_matrix <= problem.max_distance).astype(int)
        e_mat = np.zeros((n_srcs, n_srcs), dtype=int)
        for u, v in problem.graph.edges():
            e_mat[u, v] = 1
            e_mat[v, u] = 1
        return cls(
            name=name,
            n_srcs=n_srcs,
            n_dets=n_dets,
            n_muxs=problem.n_colors,
            n_banks=problem.capacity,
            n_wvls=2,
            min_dist=17.0,
            max_dist=problem.max_distance,
            src_xyz=src_xyz,
            det_xyz=det_xyz,
            src_dist=src_dist,
            close_dets=close_dets,
            E_mat=e_mat,
        )

    def to_problem(self) -> ConstrainedGraphColoringProblem:
        """Convert this `MatlabMtgData` to a `ConstrainedGraphColoringProblem` preserving exact `E_mat`."""
        prob = ConstrainedGraphColoringProblem.from_positions(
            node_positions=[tuple(row) for row in self.src_xyz],
            detector_positions=[tuple(row) for row in self.det_xyz],
            n_colors=self.n_muxs,
            capacity=self.n_banks,
            max_distance=self.max_dist,
        )
        # Ensure exact parity with saved E_mat in case of < vs <= boundary ties
        prob.graph.clear_edges()
        rows, cols = np.where(np.triu(self.E_mat, k=1) > 0)
        for u, v in zip(rows.tolist(), cols.tolist()):
            prob.graph.add_edge(int(u), int(v))
        return prob


# ============================================================================
# 1. Original 2012-2013 MATLAB `colourers/` Port
# ============================================================================


def matlab_assign_mux_single(
    mtg: MatlabMtgData,
    rng: np.random.Generator,
    strict_bug_compatible: bool = True,
) -> Tuple[np.ndarray, int]:
    """
    Exact port of `colourers/assign_mux.m`.

    Returns:
        mux_numbers: (n_srcs,) 1-indexed color assignment (0 = unassigned)
        leftover: count of unassigned sources
    """
    mux_numbers = np.zeros(mtg.n_srcs, dtype=int)
    mux_list = list(np.tile(np.arange(1, mtg.n_muxs + 1, dtype=int), mtg.n_banks))
    mux_order = rng.permutation(len(mux_list))
    mux_list = [int(mux_list[idx]) for idx in mux_order]

    det_mux_list = np.tile(np.arange(1, mtg.n_muxs + 1, dtype=int), (mtg.n_dets, 1))
    det_swapper = rng.permutation(mtg.n_dets)

    for det_idx in det_swapper:
        for i_src in range(mtg.n_srcs):
            if len(mux_list) == 0:
                break
            if mtg.close_dets[i_src, det_idx] == 1 and mux_numbers[i_src] == 0:
                good_mux = 0
                last_idx = 0
                for i_mux_list, cand_mux in enumerate(mux_list):
                    last_idx = i_mux_list
                    good_mux = 1
                    for i_det in range(mtg.n_dets):
                        if mtg.src_dist[i_det, i_src] <= mtg.max_dist:
                            if det_mux_list[i_det, cand_mux - 1] == 0:
                                good_mux = 0
                                break
                    if good_mux == 1:
                        mux_numbers[i_src] = cand_mux
                        break

                if strict_bug_compatible:
                    # Exact 2013 assign_mux.m lines 66-71: runs even when good_mux == 0!
                    poisoned_mux = mux_list[last_idx]
                    for i_det in range(mtg.n_dets):
                        if mtg.src_dist[i_det, i_src] <= mtg.max_dist:
                            det_mux_list[i_det, poisoned_mux - 1] = 0
                    if mux_numbers[i_src] > 0:
                        mux_list.pop(last_idx)
                else:
                    if mux_numbers[i_src] > 0:
                        chosen_mux = mux_list[last_idx]
                        for i_det in range(mtg.n_dets):
                            if mtg.src_dist[i_det, i_src] <= mtg.max_dist:
                                det_mux_list[i_det, chosen_mux - 1] = 0
                        mux_list.pop(last_idx)

    leftover = int(np.sum(mux_numbers == 0))
    return mux_numbers, leftover


def matlab_assign_mux_src_single(
    mtg: MatlabMtgData,
    rng: np.random.Generator,
    strict_bug_compatible: bool = True,
) -> Tuple[np.ndarray, int]:
    """Exact port of `colourers/assign_mux_src.m` (random `det_swapper` and random `src_list`)."""
    mux_numbers = np.zeros(mtg.n_srcs, dtype=int)
    mux_list = list(np.tile(np.arange(1, mtg.n_muxs + 1, dtype=int), mtg.n_banks))
    mux_order = rng.permutation(len(mux_list))
    mux_list = [int(mux_list[idx]) for idx in mux_order]

    det_mux_list = np.tile(np.arange(1, mtg.n_muxs + 1, dtype=int), (mtg.n_dets, 1))
    det_swapper = rng.permutation(mtg.n_dets)
    src_list = rng.permutation(mtg.n_srcs)

    for det_idx in det_swapper:
        for i_src in src_list:
            if len(mux_list) == 0:
                break
            if mtg.close_dets[i_src, det_idx] == 1 and mux_numbers[i_src] == 0:
                good_mux = 0
                last_idx = 0
                for i_mux_list, cand_mux in enumerate(mux_list):
                    last_idx = i_mux_list
                    good_mux = 1
                    for i_det in range(mtg.n_dets):
                        if mtg.src_dist[i_det, i_src] <= mtg.max_dist:
                            if det_mux_list[i_det, cand_mux - 1] == 0:
                                good_mux = 0
                                break
                    if good_mux == 1:
                        mux_numbers[i_src] = cand_mux
                        break

                if strict_bug_compatible:
                    poisoned_mux = mux_list[last_idx]
                    for i_det in range(mtg.n_dets):
                        if mtg.src_dist[i_det, i_src] <= mtg.max_dist:
                            det_mux_list[i_det, poisoned_mux - 1] = 0
                    if mux_numbers[i_src] > 0:
                        mux_list.pop(last_idx)
                else:
                    if mux_numbers[i_src] > 0:
                        chosen_mux = mux_list[last_idx]
                        for i_det in range(mtg.n_dets):
                            if mtg.src_dist[i_det, i_src] <= mtg.max_dist:
                                det_mux_list[i_det, chosen_mux - 1] = 0
                        mux_list.pop(last_idx)

    leftover = int(np.sum(mux_numbers == 0))
    return mux_numbers, leftover


def matlab_mc_detmux_single(
    mtg: MatlabMtgData,
    rng: np.random.Generator,
    randomize_mux_each_detector: bool = True,
) -> Tuple[np.ndarray, int]:
    """
    Exact port of `colourers/mc_detmux.m` (`randomize_mux_each_detector=True`)
    and `colourers/mc_det.m` (`randomize_mux_each_detector=False`).
    Checks `E_mat` directly instead of `det_mux_list`.
    """
    mux_numbers = np.zeros(mtg.n_srcs, dtype=int)
    mux_list = list(np.tile(np.arange(1, mtg.n_muxs + 1, dtype=int), mtg.n_banks))
    if not randomize_mux_each_detector:
        mux_order = rng.permutation(len(mux_list))
        mux_list = [int(mux_list[idx]) for idx in mux_order]

    det_swapper = rng.permutation(mtg.n_dets)
    src_list = rng.permutation(mtg.n_srcs)
    nbrs = [np.where(mtg.E_mat[i] == 1)[0] for i in range(mtg.n_srcs)]

    for det_idx in det_swapper:
        if randomize_mux_each_detector and len(mux_list) > 0:
            mux_order = rng.permutation(len(mux_list))
            mux_list = [int(mux_list[idx]) for idx in mux_order]

        for i_src in src_list:
            if mtg.src_dist[det_idx, i_src] <= mtg.max_dist and mux_numbers[i_src] == 0:
                nbr_colors = set(mux_numbers[nbrs[i_src]])
                for i_mux_list, cand_mux in enumerate(mux_list):
                    if cand_mux not in nbr_colors:
                        mux_numbers[i_src] = cand_mux
                        mux_list.pop(i_mux_list)
                        break

    leftover = int(np.sum(mux_numbers == 0))
    return mux_numbers, leftover


def matlab_dsatur2_rand_single(
    mtg: MatlabMtgData,
    rng: np.random.Generator,
    largest_first_primary: bool = False,
    strict_bug_compatible: bool = True,
) -> Tuple[np.ndarray, int]:
    """
    Exact port of `colourers/dsatur2_rand.m` (`largest_first_primary=False`)
    and `colourers/greedy_rand.m` (`largest_first_primary=True`).
    """
    n = mtg.n_srcs
    coloring = np.zeros(n, dtype=int)
    mux_list = list(np.tile(np.arange(1, mtg.n_muxs + 1, dtype=int), mtg.n_banks))
    degrees = np.sum(mtg.E_mat, axis=1).astype(int)
    degrees_of_sat = np.zeros(n, dtype=int)
    nbrs = [np.where(mtg.E_mat[i] == 1)[0] for i in range(n)]

    assigned_color_v = 0
    for _ in range(n):
        if len(mux_list) > 0:
            mux_order = rng.permutation(len(mux_list))
            mux_list = [int(mux_list[idx]) for idx in mux_order]

        uncolored = np.where(coloring == 0)[0]
        if len(uncolored) == 0:
            break

        if not largest_first_primary:
            # dsatur2_rand.m: max saturation first, tie-break by static degree
            max_sat = np.max(degrees_of_sat[uncolored])
            cands = uncolored[degrees_of_sat[uncolored] == max_sat]
            best_local = int(np.argmax(degrees[cands]))
            v = int(cands[best_local])
        else:
            # greedy_rand.m: max static degree first, tie-break by saturation
            max_deg = np.max(degrees[uncolored])
            cands = uncolored[degrees[uncolored] == max_deg]
            best_local = int(np.argmax(degrees_of_sat[cands]))
            v = int(cands[best_local])

        neighbors_v = nbrs[v]
        nbr_cols = set(coloring[neighbors_v])
        if not strict_bug_compatible:
            assigned_color_v = 0

        colored_v = False
        for i_try, cand_mux in enumerate(mux_list):
            if cand_mux not in nbr_cols:
                assigned_color_v = cand_mux
                coloring[v] = assigned_color_v
                mux_list.pop(i_try)
                colored_v = True
                break

        if not colored_v:
            coloring[v] = -1  # Marked tried-and-failed in loop, zeroed at end

        if colored_v or strict_bug_compatible:
            for u in neighbors_v:
                if np.sum(coloring[nbrs[u]] == assigned_color_v) == 1:
                    degrees_of_sat[u] += 1

    coloring[coloring < 0] = 0
    leftover = int(np.sum(coloring == 0))
    return coloring, leftover


def matlab_final_swap(
    mtg: MatlabMtgData,
    mux_numbers: np.ndarray,
    strict_bug_compatible: bool = False,
) -> Tuple[np.ndarray, np.ndarray, List[Dict[str, Any]]]:
    """
    Port of `colourers/FinalSwap.m`.

    For each uncolored source (`mux_numbers[i_src] == 0`), searches all open helmet
    holes (`helm.picked{ix}(iy) == 0` in source rows `'S'`) that:
      1. Have no conflict with any already-colored source on at least one leftover mux token, and
      2. Maximize `clr(:,1) - clr(:,2)` (number of in-range detectors `[min_dist, max_dist]`
         minus number of too-close detectors `< min_dist`).

    Args:
        strict_bug_compatible: If True, reproduces the 2013 typo on lines 40-42 of
            `FinalSwap.m` where `det_xyz(i_det, 1)` (the X coordinate) was subtracted
            from X, Y, and Z of `helm.xyz`. If False (default), uses the true 3D
            Euclidean distance `det_xyz(i_det, 1:3) - helm.xyz{ix}(iy, 1:3)`.
    """
    new_mux = mux_numbers.copy()
    new_src_xyz = mtg.src_xyz.copy()
    relocations: List[Dict[str, Any]] = []

    if mtg.helm_xyz is None or mtg.helm_picked is None or mtg.helm_type is None:
        return new_mux, new_src_xyz, relocations

    # Compute leftover mux tokens
    full_tokens = list(np.tile(np.arange(1, mtg.n_muxs + 1, dtype=int), mtg.n_banks))
    for assigned in new_mux:
        if assigned > 0 and int(assigned) in full_tokens:
            full_tokens.remove(int(assigned))

    helm_picked = [row.copy() for row in mtg.helm_picked]
    src_dist = mtg.src_dist.copy()
    close_dets = mtg.close_dets.copy()

    uncolored_indices = np.where(new_mux == 0)[0]
    for i_src in uncolored_indices:
        if len(full_tokens) == 0:
            break
        candidates: List[Tuple[float, int, int, int]] = []  # (score, ix, iy, mux_token)
        for ix, row_xyz in enumerate(mtg.helm_xyz):
            if ix >= len(mtg.helm_type) or mtg.helm_type[ix] != "S":
                continue
            for iy in range(len(row_xyz)):
                if iy >= len(helm_picked[ix]) or helm_picked[ix][iy] != 0:
                    continue
                hole_xyz = row_xyz[iy]
                for cand_mux in sorted(set(full_tokens)):
                    clr_good = 0
                    clr_too_close = 0
                    conflict = False
                    for i_det in range(mtg.n_dets):
                        if strict_bug_compatible:
                            dx = mtg.det_xyz[i_det, 0] - hole_xyz[0]
                            dy = mtg.det_xyz[i_det, 0] - hole_xyz[1]
                            dz = mtg.det_xyz[i_det, 0] - hole_xyz[2]
                            dist = float(np.sqrt(dx * dx + dy * dy + dz * dz))
                        else:
                            dist = float(np.linalg.norm(mtg.det_xyz[i_det] - hole_xyz))
                        if dist < mtg.max_dist:
                            # Check if any existing source on cand_mux is within max_dist of i_det
                            co_srcs = np.where(new_mux == cand_mux)[0]
                            if np.any(close_dets[co_srcs, i_det] == 1):
                                conflict = True
                                break
                            if dist >= mtg.min_dist:
                                clr_good += 1
                            else:
                                clr_too_close += 1
                    if not conflict:
                        score = float(clr_good - clr_too_close)
                        candidates.append((score, ix, iy, cand_mux))

        if candidates:
            # Pick candidate with maximum (clr_good - clr_too_close)
            candidates.sort(key=lambda item: item[0], reverse=True)
            best_score, best_ix, best_iy, best_mux = candidates[0]
            old_xyz = new_src_xyz[i_src].copy()
            hole_xyz = mtg.helm_xyz[best_ix][best_iy].copy()

            # Free old hole if src_sch_rc is present
            if mtg.src_sch_rc is not None:
                old_r = int(mtg.src_sch_rc[i_src, 0]) - 1
                old_c = int(mtg.src_sch_rc[i_src, 1]) - 1
                if 0 <= old_r < len(helm_picked) and 0 <= old_c < len(helm_picked[old_r]):
                    helm_picked[old_r][old_c] = 0

            helm_picked[best_ix][best_iy] = 1
            new_src_xyz[i_src] = hole_xyz
            new_mux[i_src] = best_mux
            full_tokens.remove(best_mux)

            for i_det in range(mtg.n_dets):
                d_val = float(np.linalg.norm(mtg.det_xyz[i_det] - hole_xyz))
                src_dist[i_det, i_src] = d_val
                close_dets[i_src, i_det] = 1 if d_val < mtg.max_dist else 0

            relocations.append(
                {
                    "source_index_0": int(i_src),
                    "source_index_1": int(i_src + 1),
                    "old_xyz": old_xyz.tolist(),
                    "new_xyz": hole_xyz.tolist(),
                    "helm_row_1": int(best_ix + 1),
                    "helm_col_1": int(best_iy + 1),
                    "assigned_mux_1": int(best_mux),
                    "net_detector_score": best_score,
                }
            )

    return new_mux, new_src_xyz, relocations


def run_matlab_assign_the_mux(
    mtg: MatlabMtgData,
    colourer: str = "mc_src",
    n_Steps: int = 1000,
    seed: int = 42,
    strict_bug_compatible: bool = True,
    apply_final_swap: bool = False,
) -> Dict[str, Any]:
    """
    Port of `assign_the_mux.m` driving loop over any of the 5 original MATLAB colourers:
      - `'mc_det_order'` -> `assign_mux.m`
      - `'mc_src'`       -> `assign_mux_src.m`
      - `'mc_det'`       -> `mc_det.m`
      - `'mc_detmux'`    -> `mc_detmux.m`
      - `'dsatur'`       -> `dsatur2_rand.m`
      - `'greedy'`       -> `greedy_rand.m`
    """
    rng = np.random.default_rng(seed)
    min_leftover = mtg.n_srcs + 1
    best_mux = np.zeros(mtg.n_srcs, dtype=int)
    trials_run = 0
    history_min_leftover: List[int] = []

    for i_try in range(1, n_Steps + 1):
        trials_run = i_try
        if colourer == "mc_det_order":
            mux_numbers, leftover = matlab_assign_mux_single(
                mtg, rng, strict_bug_compatible=strict_bug_compatible
            )
        elif colourer == "mc_src":
            mux_numbers, leftover = matlab_assign_mux_src_single(
                mtg, rng, strict_bug_compatible=strict_bug_compatible
            )
        elif colourer == "mc_det":
            mux_numbers, leftover = matlab_mc_detmux_single(
                mtg, rng, randomize_mux_each_detector=False
            )
        elif colourer == "mc_detmux":
            mux_numbers, leftover = matlab_mc_detmux_single(
                mtg, rng, randomize_mux_each_detector=True
            )
        elif colourer == "dsatur":
            mux_numbers, leftover = matlab_dsatur2_rand_single(
                mtg, rng, largest_first_primary=False, strict_bug_compatible=strict_bug_compatible
            )
        elif colourer == "greedy":
            mux_numbers, leftover = matlab_dsatur2_rand_single(
                mtg, rng, largest_first_primary=True, strict_bug_compatible=strict_bug_compatible
            )
        else:
            raise ValueError(f"Unknown MATLAB colourer: {colourer}")

        if leftover < min_leftover:
            min_leftover = leftover
            best_mux = mux_numbers.copy()
        history_min_leftover.append(min_leftover)
        if min_leftover == 0:
            break

    relocations: List[Dict[str, Any]] = []
    if apply_final_swap and min_leftover > 0:
        best_mux, _, relocations = matlab_final_swap(
            mtg, best_mux, strict_bug_compatible=False
        )
        min_leftover = int(np.sum(best_mux == 0))

    return {
        "mux_numbers": best_mux,
        "leftover": int(min_leftover),
        "n_colored": int(np.sum(best_mux > 0)),
        "trials_run": trials_run,
        "history_min_leftover": history_min_leftover,
        "relocations": relocations,
    }


# ============================================================================
# 2. Port of `MathewsonMuxCheck.m` & Hardware Export Formatters
# ============================================================================


def mathewson_mux_check(
    mtg: MatlabMtgData,
    mux_numbers: Optional[np.ndarray] = None,
) -> Dict[str, Any]:
    """
    Exact port of `MathewsonMuxCheck.m` (Kyle Mathewson, August 2012).

    Evaluates:
      1. Direct graph conflicts in `E_mat` among co-slotted sources (`cross_count`).
      2. Per-mux `Detector x MuxReplicate` distance matrices (`src_dist(:, inds)`),
         identifying every `(mux, detector)` pair where `n_close_mux > 1` (two or more
         co-slotted sources strictly within `max_dist` of the same detector), together
         with `cross_diff = max(top_two) - min(top_two)` (mm) and
         `cross_ratio = max(top_two) / min(top_two)`.
    """
    if mux_numbers is None:
        if mtg.saved_mux_numbers is None:
            raise ValueError("mux_numbers must be provided when mtg has no saved_mux_numbers")
        mux_numbers = mtg.saved_mux_numbers

    mux_numbers = np.asarray(mux_numbers, dtype=int).reshape(-1)
    cross_count = 0
    co_slotted_pairs: List[Tuple[int, int, int]] = []
    crosstalk_pairs: List[Dict[str, Any]] = []

    for i_mux in range(1, mtg.n_muxs + 1):
        inds = np.where(mux_numbers == i_mux)[0]
        n_group = len(inds)
        for i_group in range(n_group):
            for i_pair in range(n_group):
                u = int(inds[i_group])
                v = int(inds[i_pair])
                co_slotted_pairs.append((u + 1, v + 1, i_mux))
                if u < v and mtg.E_mat[u, v] == 1:
                    cross_count += 1
                    crosstalk_pairs.append(
                        {
                            "mux_slot_1": i_mux,
                            "src_a_1": u + 1,
                            "src_b_1": v + 1,
                        }
                    )

    per_mux_panels: List[Dict[str, Any]] = []
    detector_collisions: List[Dict[str, Any]] = []

    for i_mux in range(1, mtg.n_muxs + 1):
        inds = np.where(mux_numbers == i_mux)[0]
        current_mux = mtg.src_dist[:, inds]  # (n_dets, len(inds))
        clamped_mux = np.clip(current_mux, 15.0, 60.0)
        panel_collisions: List[Dict[str, Any]] = []

        for i_det in range(mtg.n_dets):
            if current_mux.shape[1] == 0:
                continue
            close_mask = current_mux[i_det, :] < mtg.max_dist
            n_close_mux = int(np.sum(close_mask))
            if n_close_mux > 1:
                sorted_dists = np.sort(current_mux[i_det, :])
                top_two = sorted_dists[:2]
                cross_ratio = float(np.max(top_two) / max(np.min(top_two), 1e-9))
                cross_diff = float(np.max(top_two) - np.min(top_two))
                collision = {
                    "mux_slot_1": i_mux,
                    "detector_1": i_det + 1,
                    "n_close_mux": n_close_mux,
                    "closest_two_mm": [float(top_two[0]), float(top_two[1])],
                    "cross_diff_mm": cross_diff,
                    "cross_diff_rounded_mm": int(np.round(cross_diff)),
                    "cross_ratio": cross_ratio,
                    "sources_1": [int(s + 1) for s in inds[close_mask]],
                }
                panel_collisions.append(collision)
                detector_collisions.append(collision)

        per_mux_panels.append(
            {
                "mux_slot_1": i_mux,
                "sources_1": [int(s + 1) for s in inds],
                "distance_matrix_mm": current_mux,
                "clamped_distance_matrix_mm": clamped_mux,
                "collisions": panel_collisions,
            }
        )

    return {
        "cross_count": cross_count,
        "n_sources_with_crosstalk": cross_count * 2,
        "n_colored": int(np.sum(mux_numbers > 0)),
        "n_uncolored": int(np.sum(mux_numbers == 0)),
        "crosstalk_pairs": crosstalk_pairs,
        "detector_collisions": detector_collisions,
        "per_mux_panels": per_mux_panels,
    }


def compute_dual_wavelength_boxy_encoding(
    mtg: MatlabMtgData,
    mux_numbers: np.ndarray,
) -> Dict[str, Any]:
    """
    Port of `output/helm_draw_mtg_out.m` lines 30-36 and 122-178 + `Output_mtg_combined.m`.

    Computes:
      1. Master/slave Oxyplex detector letters (`CNL` vs `DOIL` uppercase/lowercase split).
      2. Spatial bank grouping (`source_order = sort(10 * row + col)`) and dual-wavelength
         1-indexed Boxy channel numbers:
         `mux_numbers_wvl(src) = 2 * mux_numbers(src) - (i_bank mod 2) in {1..32}`.
      3. Boxy 5-interval `.gds` color codes (`[0..minDist, minDist..25, 25..38, 38..49, 49..60]`).
    """
    if mtg.schem_clr in ("CNL", "Custom"):
        det_template = "mnopABCDEFGHefghabcdijkl" + ("x" * 60)
    else:
        det_template = "EFGHefghmnopijklabcdABCD" + ("x" * 60)
    det_names = det_template[: mtg.n_dets]

    if mtg.src_sch_rc is not None:
        keys = 10 * mtg.src_sch_rc[:, 0] + mtg.src_sch_rc[:, 1]
        source_order = np.argsort(keys, kind="stable")
    else:
        source_order = np.arange(mtg.n_srcs)

    picked_srcs = np.zeros(mtg.n_srcs, dtype=int)
    bank_assignment = np.zeros(mtg.n_srcs, dtype=int)
    mux_numbers_wvl = np.zeros(mtg.n_srcs, dtype=int)

    for i_bank in range(1, mtg.n_banks + 1):
        for i_mux in range(1, mtg.n_muxs + 1):
            for idx in source_order:
                if mux_numbers[idx] == i_mux and picked_srcs[idx] == 0:
                    picked_srcs[idx] = 1
                    bank_assignment[idx] = i_bank
                    if mtg.n_wvls == 2:
                        mux_numbers_wvl[idx] = 2 * int(mux_numbers[idx]) - (i_bank % 2)
                    else:
                        mux_numbers_wvl[idx] = int(mux_numbers[idx])
                    break

    # Boxy 5-interval color code assignment (GDFTextFileGenerator_KM.m lines 53-151)
    int_colors = ["Black", "Red", "Blue", "Light Blue", "Pale Blue", "Light Gray"]
    int_codes = [BOXY_COLOR_CODES[c] for c in int_colors]
    bounds = [mtg.min_dist, 25.0, 38.0, 49.0, 60.0]

    det_mux_min_dist = np.full((mtg.n_dets, mtg.n_muxs), 100.0, dtype=float)
    color_codes = np.full((mtg.n_dets, mtg.n_muxs), int_codes[-1], dtype=int)

    for d in range(mtg.n_dets):
        for m in range(1, mtg.n_muxs + 1):
            co_srcs = np.where(mux_numbers == m)[0]
            if len(co_srcs) > 0:
                s_dist = float(np.min(mtg.src_dist[d, co_srcs]))
            else:
                s_dist = 100.0
            det_mux_min_dist[d, m - 1] = s_dist
            if 0.0 <= s_dist < bounds[0]:
                color_codes[d, m - 1] = int_codes[0]
            elif bounds[0] <= s_dist < bounds[1]:
                color_codes[d, m - 1] = int_codes[1]
            elif bounds[1] <= s_dist < bounds[2]:
                color_codes[d, m - 1] = int_codes[2]
            elif bounds[2] <= s_dist < bounds[3]:
                color_codes[d, m - 1] = int_codes[3]
            elif bounds[3] <= s_dist < bounds[4]:
                color_codes[d, m - 1] = int_codes[4]
            else:
                color_codes[d, m - 1] = int_codes[5]

    master_dets = [i for i, ch in enumerate(det_names) if ch < "a"]
    slave_dets = [i for i, ch in enumerate(det_names) if ch >= "a"]

    return {
        "det_names": det_names,
        "master_detector_indices_0": master_dets,
        "slave_detector_indices_0": slave_dets,
        "bank_assignment_1": bank_assignment,
        "mux_numbers_wvl_1": mux_numbers_wvl,
        "det_mux_min_dist_mm": det_mux_min_dist,
        "boxy_color_codes": color_codes,
    }
