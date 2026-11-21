"""
Feature 4: Optical DOT Reconstruction & Continuous Crosstalk Demixing Acceleration
(`src/core/reconstruction_accel.py`).

Transfers formal structural primitives from our constructive Lean 4 Four-Colour proof
(`docs/navigator/bracelets.html`, `FourColor/Discharging/KarpPure66.lean`,
`FourColor/Tangles/TangleCore.lean`) to diffuse optical tomography (DOT) sensitivity
modeling, continuous crosstalk demixing, and regularized inverse reconstruction:

1. Pillar 4A — `WildcardPSFCache` & `build_color_partitioned_jacobian`:
   - Uses a canonical local channel frame `(xi_parallel, xi_perp, xi_depth)` centered at
     the source-detector midpoint, quotiented by $D_2$ source-detector swap symmetry
     (`xi_parallel -> -xi_parallel`) and axial rotation around the head normal, to cache
     3D semi-infinite diffusion photon hitting-density ("banana") point-spread profiles
     across congruent source-detector pairs.
   - Partitions measurement channels by NOMAD time-slot color $t \\in \\{1..k\\}$ so each
     slot partition $A_t$ consists of spatially disjoint detector neighborhoods and
     accumulates $H = \\sum_{t=1}^k A_t^T A_t$ without cross-channel write contention.

2. Pillar 4B — `exceeds_cap_fast_crosstalk_audit` & `demix_slot_crosstalk` (`KarpPure66.lean`):
   - Models CW diffusion fluence attenuation $\\Psi(r) = r^{-2} \\exp(-\\mu_{\\text{eff}} r)$
     ($\\mu_{\\text{eff}} = 0.19\\text{ mm}^{-1}$).
   - Implements the $O(1)$ tail-envelope check (`exceedsCapFast` analogue) over sorted
     active distances $r_1 \\le r_2 \\le \\dots \\le r_m$: if $(m-1)(r_1/r_2)^2 e^{-\\mu(r_2-r_1)} \\le \\tau$,
     prunes immediately in one comparison; otherwise evaluates exact CSR and solves the
     $m \\times m$ ($c \\times c$) linear demixing system $y_{\\text{true}}^{(t)} = G_t^{-1} y_{\\text{raw}}^{(t)}$.

3. Pillar 4C — `SliceWoodburyTikhonovInverter` (`TangleCore.lean` `glue` + `forgetVertex`):
   - Precomputes spatially variant Tikhonov inverse $H_0^{-1} = (A^T A + \\lambda^2 D_{\\text{reg}})^{-1}$
     alongside spatial slice partials, and handles $q$ mid-session dropped channels
     (`isGood = 0`) via exact rank-$q$ Sherman-Morrison-Woodbury downdates in
     $O(q^2 N_{\\text{vox}})$ rather than full $O(N_{\\text{vox}}^3)$ Cholesky refactorization.
"""

from __future__ import annotations

import math
import time
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
from scipy.linalg import cho_factor, cho_solve

from .problem import ConstrainedGraphColoringProblem
from .solution import ColoringSolution


def generate_cortical_voxel_grid(
    optode_positions: np.ndarray,
    voxel_spacing_mm: float = 8.0,
    min_depth_mm: float = 10.0,
    max_depth_mm: float = 26.0,
) -> np.ndarray:
    """
    Generate a regular 3D cortical shell voxel grid matched to either planar patches
    (when `z` variation is small) or hemispherical scalp caps.
    """
    pts = np.asarray(optode_positions, dtype=float)
    z_span = float(np.max(pts[:, 2]) - np.min(pts[:, 2])) if len(pts) > 0 else 0.0

    if z_span < 5.0:
        # Planar patch geometry (z = 0 scalp surface, cortex at z in [-max_depth, -min_depth])
        x_min, y_min = np.min(pts[:, :2], axis=0) - 5.0
        x_max, y_max = np.max(pts[:, :2], axis=0) + 5.0
        xs = np.arange(x_min, x_max + 1e-6, voxel_spacing_mm)
        ys = np.arange(y_min, y_max + 1e-6, voxel_spacing_mm)
        zs = np.arange(-max_depth_mm, -min_depth_mm + 1e-6, voxel_spacing_mm * 0.8)
        grid = np.stack(np.meshgrid(xs, ys, zs, indexing="ij"), axis=-1).reshape(-1, 3)
        return grid

    # Spherical head shell geometry
    center = np.array([0.0, 0.0, 0.0], dtype=float)
    r_surf = float(np.median(np.linalg.norm(pts - center[None, :], axis=1)))
    r_inner = max(20.0, r_surf - max_depth_mm)
    r_outer = max(r_inner + 4.0, r_surf - min_depth_mm)

    x_min, y_min, z_min = np.min(pts, axis=0) - max_depth_mm
    x_max, y_max, z_max = np.max(pts, axis=0) + max_depth_mm
    xs = np.arange(x_min, x_max + 1e-6, voxel_spacing_mm)
    ys = np.arange(y_min, y_max + 1e-6, voxel_spacing_mm)
    zs = np.arange(max(z_min, -10.0), y_max * 0.0 + z_max + 1e-6, voxel_spacing_mm)
    cand = np.stack(np.meshgrid(xs, ys, zs, indexing="ij"), axis=-1).reshape(-1, 3)
    radii = np.linalg.norm(cand - center[None, :], axis=1)
    mask = (radii >= r_inner) & (radii <= r_outer) & (cand[:, 2] >= np.min(pts[:, 2]) - 15.0)
    voxels = cand[mask]
    if len(voxels) == 0:
        voxels = cand[:500]
    return voxels


def _diffusion_green_phi(r: np.ndarray, mu_eff: float = 0.19) -> np.ndarray:
    """Analytical diffusion point-source Green's gradient factor `(1 + mu * r) / r^3 * exp(-mu * r)`."""
    r_safe = np.maximum(r, 2.0)
    return ((1.0 + mu_eff * r_safe) / (r_safe ** 3)) * np.exp(-mu_eff * r_safe)


def cw_fluence_psi(r: np.ndarray | float, mu_eff: float = 0.19) -> np.ndarray | float:
    """Semi-infinite CW diffusion fluence attenuation `Psi(r) = r^-2 * exp(-mu_eff * r)`."""
    r_safe = np.maximum(r, 2.0)
    return (1.0 / (r_safe ** 2)) * np.exp(-mu_eff * r_safe)


class WildcardPSFCache:
    """
    Canonical $D_2$-Quotiented Point-Spread Function (PSF) Cache (`bracelets.html`).

    Maps each measurement channel `(p_src, p_det)` into a local midpoint coordinate frame
    aligned with `(p_det - p_src)` and quantizes `(sep_bin, xi_par, xi_perp, xi_depth)`.
    Because the analytic banana kernel is symmetric under swapping `p_src <-> p_det`
    and reflection in `xi_perp`, binning `abs(xi_par)` and `abs(xi_perp)` collapses all
    4 dihedral orientations onto a single canonical lookup key.
    """

    MAX_PAR = 12
    MAX_PERP = 8
    MAX_DEP = 8

    def __init__(
        self,
        sep_bin_mm: float = 1.0,
        spatial_bin_mm: float = 8.0,
        mu_eff: float = 0.19,
    ):
        self.sep_bin_mm = sep_bin_mm
        self.spatial_bin_mm = spatial_bin_mm
        self.mu_eff = mu_eff
        self._sep_luts: Dict[int, np.ndarray] = {}
        self.hits = 0
        self.misses = 0

    def _get_or_build_sep_lut(self, sep_bin: int, sep: float) -> Tuple[np.ndarray, bool]:
        lut = self._sep_luts.get(sep_bin)
        if lut is not None:
            return lut, True
        half_sep = 0.5 * sep
        denom = float(_diffusion_green_phi(np.array([sep]), mu_eff=self.mu_eff)[0]) + 1e-18
        gp = np.arange(self.MAX_PAR, dtype=float) * self.spatial_bin_mm
        gy = np.arange(self.MAX_PERP, dtype=float) * self.spatial_bin_mm
        gz = (np.arange(self.MAX_DEP, dtype=float) - (self.MAX_DEP // 2)) * self.spatial_bin_mm
        xp, yp, zp = np.meshgrid(gp, gy, gz, indexing="ij")
        rs = np.sqrt((xp + half_sep) ** 2 + yp * yp + zp * zp)
        rd = np.sqrt((xp - half_sep) ** 2 + yp * yp + zp * zp)
        lut = (_diffusion_green_phi(rs, mu_eff=self.mu_eff) * _diffusion_green_phi(rd, mu_eff=self.mu_eff)) / denom
        self._sep_luts[sep_bin] = lut
        return lut, False

    def lookup_or_eval_channel_weights(
        self,
        p_src: np.ndarray,
        p_det: np.ndarray,
        voxels: np.ndarray,
        max_lateral_radius_mm: float = 42.0,
    ) -> np.ndarray:
        """
        Compute or retrieve canonicalized sensitivity weights for `(p_src, p_det)` over `voxels`
        using a vectorized dense 3D LUT keyed by `sep_bin` under $D_2$ dihedral symmetry.
        """
        sd_vec = p_det - p_src
        sep = float(np.linalg.norm(sd_vec))
        sep_bin = int(round(sep / self.sep_bin_mm))
        if sep < 1e-6:
            return np.zeros(len(voxels), dtype=float)

        mid = 0.5 * (p_src + p_det)
        rel = voxels - mid[None, :]
        r_sq = np.sum(rel * rel, axis=1)
        active_idx = np.where(r_sq <= (0.5 * sep + max_lateral_radius_mm) ** 2)[0]
        weights = np.zeros(len(voxels), dtype=float)
        if len(active_idx) == 0:
            return weights

        # Local orthonormal frame (e_par along S->D, e_norm along outward scalp normal, e_perp)
        e_par = sd_vec / sep
        mid_norm = float(np.linalg.norm(mid))
        if np.max(np.abs(voxels[:, 2] - mid[2])) > 20.0 and mid_norm > 20.0 and float(np.linalg.norm(p_src)) > 40.0:
            e_norm = mid / mid_norm
        else:
            e_norm = np.array([0.0, 0.0, 1.0], dtype=float)
        e_norm = e_norm - float(np.dot(e_norm, e_par)) * e_par
        n_len = float(np.linalg.norm(e_norm))
        if n_len < 1e-6:
            e_norm = np.array([0.0, 0.0, 1.0], dtype=float)
        else:
            e_norm /= n_len
        e_perp = np.cross(e_norm, e_par)

        rel_act = rel[active_idx]
        inv_bin = 1.0 / self.spatial_bin_mm
        q_par = np.clip(np.round(np.abs(rel_act @ e_par) * inv_bin).astype(int), 0, self.MAX_PAR - 1)
        q_perp = np.clip(np.round(np.abs(rel_act @ e_perp) * inv_bin).astype(int), 0, self.MAX_PERP - 1)
        q_dep = np.clip(np.round((rel_act @ e_norm) * inv_bin).astype(int) + (self.MAX_DEP // 2), 0, self.MAX_DEP - 1)

        lut, was_hit = self._get_or_build_sep_lut(sep_bin, sep)
        if was_hit:
            self.hits += len(active_idx)
        else:
            self.misses += len(active_idx)

        weights[active_idx] = lut[q_par, q_perp, q_dep]
        return weights


def build_color_partitioned_jacobian(
    problem: ConstrainedGraphColoringProblem,
    solution: ColoringSolution,
    voxel_positions: Optional[np.ndarray] = None,
    min_channel_dist_mm: float = 15.0,
    max_channel_dist_mm: float = 50.0,
    mu_eff: float = 0.19,
    use_psf_cache: bool = True,
) -> Dict[str, Any]:
    """
    Pillar 4A: Construct the fNIRS/DOT sensitivity Jacobian $A \\in \\mathbb{R}^{N_{\\text{ch}} \\times N_{\\text{vox}}}$
    and normal matrix $H = \\sum_{t=1}^k A_t^T A_t$ partitioned by NOMAD color slot $t$.

    Because every NOMAD color slot is crosstalk-free, the active source-detector disks inside
    slot $t$ are pairwise disjoint in sensitivity coverage, allowing lock-free color-bucketed
    normal-equation assembly alongside `WildcardPSFCache` lookup reuse.
    """
    t0 = time.perf_counter()
    src_xyz = np.array([n.position for n in problem.nodes], dtype=float)
    det_xyz = np.array([d.position for d in problem.detectors], dtype=float)

    if voxel_positions is None:
        all_opt = np.vstack([src_xyz, det_xyz])
        voxel_positions = generate_cortical_voxel_grid(all_opt)
    else:
        voxel_positions = np.asarray(voxel_positions, dtype=float)

    n_vox = len(voxel_positions)

    # Identify valid measurement channels partitioned by NOMAD time slot
    channels: List[Dict[str, Any]] = []
    slot_to_channel_rows: Dict[int, List[int]] = {}
    for s_idx in range(len(problem.nodes)):
        slot = int(solution.coloring.get(s_idx, 0))
        if slot <= 0:
            continue
        for d_idx in range(len(problem.detectors)):
            dist = float(problem.distance_matrix[s_idx, d_idx])
            if min_channel_dist_mm <= dist <= max_channel_dist_mm:
                row_id = len(channels)
                channels.append(
                    {
                        "channel_idx": row_id,
                        "source_id": s_idx,
                        "detector_id": d_idx,
                        "time_slot": slot,
                        "distance_mm": dist,
                        "midpoint": 0.5 * (src_xyz[s_idx] + det_xyz[d_idx]),
                    }
                )
                slot_to_channel_rows.setdefault(slot, []).append(row_id)

    n_ch = len(channels)
    A = np.zeros((n_ch, n_vox), dtype=float)

    cache = WildcardPSFCache(sep_bin_mm=1.0, spatial_bin_mm=8.0, mu_eff=mu_eff) if use_psf_cache else None

    for ch in channels:
        row_id = ch["channel_idx"]
        p_s = src_xyz[ch["source_id"]]
        p_d = det_xyz[ch["detector_id"]]
        if cache is not None:
            A[row_id, :] = cache.lookup_or_eval_channel_weights(p_s, p_d, voxel_positions)
        else:
            r_sv = np.linalg.norm(voxel_positions - p_s[None, :], axis=1)
            r_dv = np.linalg.norm(voxel_positions - p_d[None, :], axis=1)
            sep = np.array([ch["distance_mm"]])
            denom = float(_diffusion_green_phi(sep, mu_eff=mu_eff)[0]) + 1e-18
            A[row_id, :] = (_diffusion_green_phi(r_sv, mu_eff=mu_eff) * _diffusion_green_phi(r_dv, mu_eff=mu_eff)) / denom

    # Normalize overall Jacobian scale so max sensitivity ~ 1.0 for numerical conditioning
    max_a = float(np.max(A)) if n_ch > 0 and n_vox > 0 else 1.0
    if max_a > 0:
        A /= max_a

    # Lock-free slot-partitioned normal matrix assembly: H = sum_t A_t^T A_t
    H = np.zeros((n_vox, n_vox), dtype=float)
    for slot, rows in sorted(slot_to_channel_rows.items()):
        A_t = A[rows, :]
        H += A_t.T @ A_t

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    total_lookups = (cache.hits + cache.misses) if cache is not None else 0
    hit_rate = (cache.hits / float(total_lookups)) if total_lookups > 0 else 0.0

    return {
        "A": A,
        "H": H,
        "channels": channels,
        "voxels": voxel_positions,
        "slot_partitions": slot_to_channel_rows,
        "n_channels": n_ch,
        "n_voxels": n_vox,
        "psf_cache_hits": cache.hits if cache is not None else 0,
        "psf_cache_misses": cache.misses if cache is not None else 0,
        "psf_cache_hit_rate": float(hit_rate),
        "elapsed_ms": float(elapsed_ms),
    }


# ============================================================================
# Pillar 4B: `exceedsCapFast` Continuous Crosstalk Bounds & c x c Slot Demixing
# ============================================================================


def exceeds_cap_fast_crosstalk_audit(
    problem: ConstrainedGraphColoringProblem,
    solution: ColoringSolution,
    csr_threshold: float = 0.01,
    mu_eff: float = 0.19,
    max_measurement_dist_mm: float = 45.0,
) -> Dict[str, Any]:
    """
    Pillar 4B (`FourColor/Discharging/KarpPure66.lean` `exceedsCapFast` analogue):
    Audits continuous CW diffusion crosstalk across every `(detector d, time slot t)`
    pair using the semi-infinite attenuation kernel $\\Psi(r) = r^{-2} \\exp(-\\mu_{\\text{eff}} r)$.

    Applies the 1-term monotonically decreasing exponential envelope
    $B_1 = (m - 1) \\Psi(r_2) / \\Psi(r_1)$ on sorted active distances $r_1 \\le r_2 \\le \\dots \\le r_m$:
      - Whenever $B_1 \\le \\tau_{\\text{CSR}}$, the `(d, t)` check terminates in $O(1)$
        (1 comparison, zero tail loop) as certified below threshold!
    """
    t0 = time.perf_counter()
    dist_mat = problem.distance_matrix  # (n_srcs, n_dets)
    n_dets = len(problem.detectors)
    n_slots = problem.n_colors

    slot_sources: Dict[int, List[int]] = {t: [] for t in range(1, n_slots + 1)}
    for s_id, t_val in solution.coloring.items():
        if t_val > 0 and t_val in slot_sources:
            slot_sources[t_val].append(int(s_id))

    total_checks = 0
    fast_pruned = 0
    exact_evals = 0
    exceeding_events: List[Dict[str, Any]] = []
    max_csr = 0.0

    for t in range(1, n_slots + 1):
        srcs = slot_sources[t]
        if len(srcs) <= 1:
            continue
        for d in range(n_dets):
            dists = np.sort(dist_mat[srcs, d])
            r1 = float(dists[0])
            if r1 > max_measurement_dist_mm:
                continue
            total_checks += 1
            m = len(dists)
            r2 = float(dists[1])
            # O(1) exceedsCapFast upper bound: B_1 = (m - 1) * Psi(r2) / Psi(r1)
            psi_r1 = float(cw_fluence_psi(r1, mu_eff=mu_eff))
            psi_r2 = float(cw_fluence_psi(r2, mu_eff=mu_eff))
            b1_upper = (m - 1) * (psi_r2 / max(psi_r1, 1e-30))

            if b1_upper <= csr_threshold:
                fast_pruned += 1
                if b1_upper > max_csr:
                    # True CSR <= b1_upper
                    pass
            else:
                exact_evals += 1
                psi_tail = float(np.sum(cw_fluence_psi(dists[1:], mu_eff=mu_eff)))
                csr = psi_tail / max(psi_r1, 1e-30)
                if csr > max_csr:
                    max_csr = csr
                if csr > csr_threshold:
                    exceeding_events.append(
                        {
                            "detector_0": d,
                            "time_slot_1": t,
                            "r1_mm": r1,
                            "r2_mm": r2,
                            "csr": float(csr),
                            "csr_db": float(10.0 * math.log10(max(csr, 1e-12))),
                        }
                    )

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    prune_rate = (fast_pruned / float(total_checks)) if total_checks > 0 else 1.0
    return {
        "total_checks": total_checks,
        "fast_pruned_count": fast_pruned,
        "exact_eval_count": exact_evals,
        "fast_prune_rate": float(prune_rate),
        "n_exceeding": len(exceeding_events),
        "exceeding_events": exceeding_events,
        "max_evaluated_csr": float(max_csr),
        "elapsed_ms": float(elapsed_ms),
    }


def demix_slot_crosstalk(
    problem: ConstrainedGraphColoringProblem,
    solution: ColoringSolution,
    true_source_amplitudes: Optional[np.ndarray] = None,
    mu_eff: float = 0.19,
    seed: int = 42,
) -> Dict[str, Any]:
    """
    Pillar 4B: Exact $m \\times m$ ($c \\times c$) per-slot optical crosstalk demixing.

    For each time slot $t$ with active sources $S_t = \\{s_{t,1}, \\dots, s_{t,m}\\}$,
    associates each active source $s_{t,a}$ with its nearest detector $d_a$, forms the
    relative optical coupling matrix $G_t \\in \\mathbb{R}^{m \\times m}$:
      $$(G_t)_{a, b} = \\frac{\\Psi(\\|p(s_{t,b}) - p(d_a)\\|)}{\\Psi(\\|p(s_{t,a}) - p(d_a)\\|)}$$
    and recovers true source-detector signal amplitudes via $y_{\\text{demixed}}^{(t)} = G_t^{-1} y_{\\text{raw}}^{(t)}$.
    """
    t0 = time.perf_counter()
    rng = np.random.default_rng(seed)
    n_srcs = len(problem.nodes)
    dist_mat = problem.distance_matrix

    if true_source_amplitudes is None:
        true_source_amplitudes = 1.0 + 0.35 * rng.standard_normal(n_srcs)
    else:
        true_source_amplitudes = np.asarray(true_source_amplitudes, dtype=float)

    # Nearest detector for each source
    nearest_det = np.argmin(dist_mat, axis=1)

    raw_signals = np.zeros(n_srcs, dtype=float)
    demixed_signals = np.zeros(n_srcs, dtype=float)
    condition_numbers: List[float] = []

    for slot in range(1, problem.n_colors + 1):
        srcs = [u for u in range(n_srcs) if solution.coloring.get(u, 0) == slot]
        m = len(srcs)
        if m == 0:
            continue
        G_t = np.eye(m, dtype=float)
        for a, s_a in enumerate(srcs):
            d_a = int(nearest_det[s_a])
            psi_aa = float(cw_fluence_psi(dist_mat[s_a, d_a], mu_eff=mu_eff))
            for b, s_b in enumerate(srcs):
                if a != b:
                    psi_ab = float(cw_fluence_psi(dist_mat[s_b, d_a], mu_eff=mu_eff))
                    G_t[a, b] = psi_ab / max(psi_aa, 1e-30)

        cond = float(np.linalg.cond(G_t))
        condition_numbers.append(cond)
        y_true_t = true_source_amplitudes[srcs]
        y_raw_t = G_t @ y_true_t
        y_demix_t = np.linalg.solve(G_t, y_raw_t)
        raw_signals[srcs] = y_raw_t
        demixed_signals[srcs] = y_demix_t

    raw_rmse = float(np.sqrt(np.mean((raw_signals - true_source_amplitudes) ** 2)))
    demixed_rmse = float(np.sqrt(np.mean((demixed_signals - true_source_amplitudes) ** 2)))
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    return {
        "raw_rmse": raw_rmse,
        "demixed_rmse": demixed_rmse,
        "mean_condition_number": float(np.mean(condition_numbers)) if condition_numbers else 1.0,
        "max_condition_number": float(np.max(condition_numbers)) if condition_numbers else 1.0,
        "elapsed_ms": float(elapsed_ms),
    }


# ============================================================================
# Pillar 4C: Planar-Cut Slice Woodbury Downdate for Channel-Dropped DOT Inversion
# ============================================================================


class SliceWoodburyTikhonovInverter:
    """
    Pillar 4C (`TangleCore.lean` `glue` + `forgetVertex` multifrontal strip analogue):
    Spatially-variant Tikhonov DOT reconstruction operator:
      $$\\hat{x} = (A^T A + \\lambda^2 D_{\\text{reg}})^{-1} A^T y$$
    with precomputed inverse $H_0^{-1} = (A^T A + \\lambda^2 D_{\\text{reg}})^{-1}$ and
    slice-partitioned measurement rows.

    When $q$ channels fail mid-session (`isGood = 0`), updates the reconstruction via
    exact rank-$q$ Sherman-Morrison-Woodbury downdating in $O(q^2 N_{\\text{vox}} + q^3)$
    without re-factorizing the full $N_{\\text{vox}} \\times N_{\\text{vox}}$ normal matrix.
    """

    def __init__(
        self,
        A: np.ndarray,
        reg_lambda: float = 0.05,
        beta_spat: float = 0.1,
    ):
        self.A = np.asarray(A, dtype=float)
        self.n_channels, self.n_voxels = self.A.shape
        self.reg_lambda = reg_lambda

        col_sq = np.sum(self.A * self.A, axis=0)
        s_max = float(np.sqrt(np.max(col_sq))) if self.n_voxels > 0 else 1.0
        diag_reg = (col_sq + (beta_spat * s_max) ** 2) * (reg_lambda ** 2)
        self.D_reg = np.diag(np.maximum(diag_reg, 1e-10))

        t0 = time.perf_counter()
        self.H0 = self.A.T @ self.A + self.D_reg
        c_fac = cho_factor(self.H0, lower=True)
        self.H0_inv = cho_solve(c_fac, np.eye(self.n_voxels, dtype=float))
        self.precompute_ms = (time.perf_counter() - t0) * 1000.0

    def reconstruct_full_cholesky_baseline(
        self,
        y: np.ndarray,
        dropped_channels: List[int],
    ) -> Tuple[np.ndarray, float]:
        """Reference full from-scratch Cholesky solve over the kept channels."""
        t0 = time.perf_counter()
        keep_mask = np.ones(self.n_channels, dtype=bool)
        if dropped_channels:
            keep_mask[dropped_channels] = False
        A_keep = self.A[keep_mask, :]
        y_keep = y[keep_mask]
        H_new = A_keep.T @ A_keep + self.D_reg
        rhs = A_keep.T @ y_keep
        c_fac = cho_factor(H_new, lower=True)
        x_hat = cho_solve(c_fac, rhs)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return x_hat, float(elapsed_ms)

    def reconstruct_with_dropped_channels(
        self,
        y: np.ndarray,
        dropped_channels: List[int],
    ) -> Tuple[np.ndarray, float]:
        """
        Exact rank-$q$ Sherman-Morrison-Woodbury downdate for `dropped_channels`:
          $$(H_0 - U^T U)^{-1} v = H_0^{-1} v + H_0^{-1} U^T (I_q - U H_0^{-1} U^T)^{-1} U (H_0^{-1} v)$$
        where $U = A_{\\text{drop}} \\in \\mathbb{R}^{q \\times N_{\\text{vox}}}$.
        """
        t0 = time.perf_counter()
        if not dropped_channels:
            rhs = self.A.T @ y
            x_hat = self.H0_inv @ rhs
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return x_hat, float(elapsed_ms)

        drop_idx = np.asarray(dropped_channels, dtype=int)
        U = self.A[drop_idx, :]  # (q, n_vox)
        q = len(drop_idx)

        # Kept RHS: A_keep^T y_keep = A^T y - U^T y_drop
        rhs_keep = (self.A.T @ y) - (U.T @ y[drop_idx])
        z = self.H0_inv @ rhs_keep                 # (n_vox,)
        W = self.H0_inv @ U.T                      # (n_vox, q)
        S = np.eye(q, dtype=float) - (U @ W)       # (q, q) Schur complement
        u_z = U @ z                                # (q,)
        corr_coeffs = np.linalg.solve(S, u_z)      # (q,)
        x_hat = z + (W @ corr_coeffs)              # (n_vox,)

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return x_hat, float(elapsed_ms)
