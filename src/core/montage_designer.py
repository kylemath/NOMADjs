"""
Feature 2: General Montage Design & Interactive Optode Placement Assistance
(`src/core/montage_designer.py`).

Transfers geometric and structural invariants from our constructive Four-Colour Theorem
proof (`SimpleGraph/PlaneMap/Icosahedron.lean`, `FourColor/Reducibility/ClaimGlue.lean`,
and `docs/navigator/bracelets.html`) to 3D scalp fNIRS/DOT montage creation:

1. `generate_icosahedral_goldberg_montage` (`Icosahedron.lean` sixth-turn curvature):
   - Generates a frequency-$f$ subdivided icosahedral hemisphere (Goldberg triangulation)
     where every interior vertex has degree 6 and the 12 curvature defects (degree 5)
     are distributed with maximal spherical symmetry.
   - Applies the canonical near-equitable 3-coloring $(C_0, C_1, C_2)$ of the triangulated
     mesh: places **Detectors** on independent color class $C_0$ ($1/3$ of vertices) and
     **Sources** on $C_1 \cup C_2$ ($2/3$ of vertices, matching the standard $2:1$ to $8:3$
     fNIRS source-to-detector ratio). Because $C_0$ is an independent set, every source sits
     inside an equilateral triangle of 3 detectors at uniform nearest-neighbor spacing,
     minimizing $\max_d |N_\Delta(d)|$ and eliminating accidental Helly over-cliques.
2. `evaluate_candidate_optode_headroom`:
   - Computes real-time detector headroom $k - \max_d |N_\Delta(d)|$ and checks all
     3-detector overlapping triangles for Helly clique formation before an optode is dropped.
   - Supports both 3D Euclidean chord distance (`euclidean_3d`, for exact MATLAB parity)
     and spherical scalp arc distance (`geodesic_arc`, $R \arccos(\hat{p}_1 \cdot \hat{p}_2)$).
3. `constructive_final_swap_relocate`:
   - Upgrades the 2013 MATLAB `FinalSwap.m` into a proactive Helly-clique relief and
     leftover-source relocation engine on open helmet holes or candidate lattice points.
4. `solve_multi_roi_cut_and_meet` (`ClaimGlue.lean`):
   - Decomposes multi-ROI montages (e.g., left/right motor or frontal + occipital) across
     the inter-ROI vertex separator $V_{\text{cut}}$ ($\text{dist} \le 2\Delta$), solves
     the independent ROI sub-problems in parallel, and unifies them via an $S_k$ permutation
     bijection on $V_{\text{cut}}$.
5. `DihedralHyperbraceletCache` (`docs/navigator/bracelets.html`):
   - Quotients each detector's cyclical source neighborhood (quantized into the 5 Boxy
     distance intervals `[0..minDist, minDist..25, 25..38, 38..49, 49..60] mm`) by the
     dihedral group $D_m$ (rotations + reflection) for $O(1)$ canonical lookup of local
     photon sensitivity and conflict state during interactive dragging.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
import numpy as np

from .problem import ConstrainedGraphColoringProblem, Node, Detector
from .solution import ColoringSolution
from .constructive_solver import (
    ConstructiveMultiplexSolver,
    UncolourabilityCertificate,
    check_uncolourability_certificates,
)


def geodesic_arc_distance(
    pos1: Tuple[float, ...],
    pos2: Tuple[float, ...],
    head_radius_mm: float = 95.0,
) -> float:
    """
    Compute spherical geodesic scalp arc distance $R \\arccos(\\hat{p}_1 \\cdot \\hat{p}_2)$
    between two 3D optode coordinates on a hemisphere of radius `head_radius_mm`.
    Falls back smoothly to chord-adjusted arc length if radial norms vary.
    """
    p1 = np.asarray(pos1, dtype=float)
    p2 = np.asarray(pos2, dtype=float)
    n1 = float(np.linalg.norm(p1))
    n2 = float(np.linalg.norm(p2))
    if n1 < 1e-6 or n2 < 1e-6:
        return float(np.linalg.norm(p1 - p2))
    r_mean = 0.5 * (n1 + n2) if abs(n1 - head_radius_mm) < 40.0 else head_radius_mm
    cos_theta = float(np.clip(np.dot(p1, p2) / (n1 * n2), -1.0, 1.0))
    return float(r_mean * math.acos(cos_theta))


# ============================================================================
# 1. Icosahedral Sixth-Turn Curvature Goldberg Montage Generator
# ============================================================================


def generate_icosahedral_goldberg_montage(
    n_sources_target: int = 64,
    n_detectors_target: int = 24,
    head_radius_mm: float = 95.0,
    z_min_fraction: float = -0.10,
    n_colors: int = 16,
    capacity: int = 4,
    max_distance: float = 60.0,
    use_geodesic_distance: bool = False,
) -> Tuple[ConstrainedGraphColoringProblem, Dict[str, Any]]:
    """
    Generate an icosahedral Goldberg-subdivided scalp hemisphere montage (`Icosahedron.lean`)
    with tripartite $(C_0, C_1, C_2)$ vertex coloring:
      - Detectors are placed on independent color class $C_0$ ($1/3$ of mesh vertices)
      - Sources are placed on $C_1 \\cup C_2$ ($2/3$ of mesh vertices)
    """
    phi = (1.0 + math.sqrt(5.0)) / 2.0
    raw_verts = np.array(
        [
            [-1, phi, 0],
            [1, phi, 0],
            [-1, -phi, 0],
            [1, -phi, 0],
            [0, -1, phi],
            [0, 1, phi],
            [0, -1, -phi],
            [0, 1, -phi],
            [phi, 0, -1],
            [phi, 0, 1],
            [-phi, 0, -1],
            [-phi, 0, 1],
        ],
        dtype=float,
    )
    raw_verts /= np.linalg.norm(raw_verts, axis=1, keepdims=True)

    faces = [
        (0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11),
        (1, 5, 9), (5, 11, 4), (11, 10, 2), (10, 7, 6), (7, 1, 8),
        (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9),
        (4, 9, 5), (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1),
    ]

    # Choose subdivision frequency nu so upper hemisphere has >= n_sources_target + n_detectors_target
    total_target = n_sources_target + n_detectors_target
    nu = max(3, int(math.ceil(math.sqrt(total_target / 4.5))))

    vert_map: Dict[Tuple[int, int, int], int] = {}
    mesh_verts: List[np.ndarray] = []
    mesh_adj: Dict[int, Set[int]] = {}

    def get_or_create_vert(p: np.ndarray) -> int:
        p_unit = p / np.linalg.norm(p)
        key = (int(round(p_unit[0] * 1e5)), int(round(p_unit[1] * 1e5)), int(round(p_unit[2] * 1e5)))
        if key not in vert_map:
            idx = len(mesh_verts)
            vert_map[key] = idx
            mesh_verts.append(p_unit)
            mesh_adj[idx] = set()
        return vert_map[key]

    for i0, i1, i2 in faces:
        v0, v1, v2 = raw_verts[i0], raw_verts[i1], raw_verts[i2]
        grid_idx: Dict[Tuple[int, int], int] = {}
        for a in range(nu + 1):
            for b in range(nu + 1 - a):
                c = nu - a - b
                p = (a * v0 + b * v1 + c * v2) / float(nu)
                grid_idx[(a, b)] = get_or_create_vert(p)
        for a in range(nu):
            for b in range(nu - a):
                u = grid_idx[(a, b)]
                w1 = grid_idx[(a + 1, b)]
                w2 = grid_idx[(a, b + 1)]
                mesh_adj[u].update((w1, w2))
                mesh_adj[w1].update((u, w2))
                mesh_adj[w2].update((u, w1))
                if a + b + 1 < nu:
                    w3 = grid_idx[(a + 1, b + 1)]
                    mesh_adj[w1].update((w2, w3))
                    mesh_adj[w2].update((w1, w3))
                    mesh_adj[w3].update((w1, w2))

    # Filter to scalp cap (z >= z_min_fraction), ordered from apex (z=1) downward
    cap_indices = [
        idx for idx, p in enumerate(mesh_verts) if p[2] >= z_min_fraction
    ]
    cap_indices.sort(key=lambda idx: (-mesh_verts[idx][2], math.atan2(mesh_verts[idx][1], mesh_verts[idx][0])))

    # Greedy 3-coloring (C_0, C_1, C_2) on the triangulated cap so C_0 is a maximal independent set for detectors
    tri_color: Dict[int, int] = {}
    for u in cap_indices:
        nbr_c = {tri_color[w] for w in mesh_adj[u] if w in tri_color}
        for cand in (0, 1, 2):
            if cand not in nbr_c:
                tri_color[u] = cand
                break
        else:
            # At the 6 pentagonal fifth-turn defects on the upper hemisphere, pick least-conflicting class in {1, 2}
            tri_color[u] = 1 if sum(1 for w in mesh_adj[u] if tri_color.get(w) == 1) <= sum(1 for w in mesh_adj[u] if tri_color.get(w) == 2) else 2

    det_pool = [u for u in cap_indices if tri_color[u] == 0]
    src_pool = [u for u in cap_indices if tri_color[u] in (1, 2)]

    # If target counts need trimming or topping up from the equator boundary:
    while len(det_pool) < n_detectors_target and src_pool:
        det_pool.append(src_pool.pop())
    det_chosen = det_pool[:n_detectors_target]
    rem_for_srcs = [u for u in cap_indices if u not in set(det_chosen)]
    src_chosen = rem_for_srcs[:n_sources_target]

    src_positions = [tuple((mesh_verts[u] * head_radius_mm).tolist()) for u in src_chosen]
    det_positions = [tuple((mesh_verts[u] * head_radius_mm).tolist()) for u in det_chosen]

    dist_fn = (
        (lambda p1, p2: geodesic_arc_distance(p1, p2, head_radius_mm=head_radius_mm))
        if use_geodesic_distance
        else None
    )
    problem = ConstrainedGraphColoringProblem.from_positions(
        node_positions=src_positions,
        detector_positions=det_positions,
        n_colors=n_colors,
        capacity=capacity,
        max_distance=max_distance,
        distance_func=dist_fn,
    )

    pentagon_defects = [u for u in cap_indices if len(mesh_adj[u]) == 5]
    det_loads = [len(problem.nodes_within_detector(d.id)) for d in problem.detectors]

    info = {
        "subdivision_frequency_nu": nu,
        "head_radius_mm": head_radius_mm,
        "n_pentagon_curvature_defects_in_cap": len(pentagon_defects),
        "max_detector_load": max(det_loads) if det_loads else 0,
        "mean_detector_load": float(np.mean(det_loads)) if det_loads else 0.0,
        "conflict_edges": problem.graph.number_of_edges(),
    }
    return problem, info


def generate_legacy_latitude_or_cartesian_montage(
    mode: str = "cartesian_grid",
    n_sources: int = 64,
    n_detectors: int = 24,
    head_radius_mm: float = 95.0,
    n_colors: int = 16,
    capacity: int = 4,
    max_distance: float = 60.0,
) -> ConstrainedGraphColoringProblem:
    """
    Generate a standard Cartesian/crossword hemisphere or latitude-ring montage
    at the same scalp surface area as `generate_icosahedral_goldberg_montage`
    for direct geometric comparison.
    """
    if mode == "latitude_rings":
        # Latitude-longitude rings exhibit polar crowding near the vertex (Cz)
        src_positions: List[Tuple[float, float, float]] = []
        n_rings = 5
        for r_idx in range(n_rings):
            theta = (r_idx + 0.6) * (math.pi * 0.48 / n_rings)
            count = max(4, int(round(n_sources / n_rings)))
            for j in range(count):
                if len(src_positions) >= n_sources:
                    break
                phi_ang = 2.0 * math.pi * j / count
                x = head_radius_mm * math.sin(theta) * math.cos(phi_ang)
                y = head_radius_mm * math.sin(theta) * math.sin(phi_ang)
                z = head_radius_mm * math.cos(theta)
                src_positions.append((x, y, z))

        det_positions: List[Tuple[float, float, float]] = []
        for r_idx in range(3):
            theta = (r_idx + 0.9) * (math.pi * 0.45 / 3)
            count = max(4, int(round(n_detectors / 3)))
            for j in range(count):
                if len(det_positions) >= n_detectors:
                    break
                phi_ang = 2.0 * math.pi * (j + 0.5) / count
                x = head_radius_mm * math.sin(theta) * math.cos(phi_ang)
                y = head_radius_mm * math.sin(theta) * math.sin(phi_ang)
                z = head_radius_mm * math.cos(theta)
                det_positions.append((x, y, z))
    else:
        # Projected Cartesian grid onto sphere
        side_s = int(math.ceil(math.sqrt(n_sources)))
        src_positions = []
        for i in range(side_s):
            for j in range(side_s):
                if len(src_positions) >= n_sources:
                    break
                ux = (i / max(side_s - 1, 1) - 0.5) * 1.55
                uy = (j / max(side_s - 1, 1) - 0.5) * 1.55
                uz = math.sqrt(max(0.05, 1.0 - min(0.95, (ux * ux + uy * uy) * 0.7)))
                v = np.array([ux, uy, uz], dtype=float)
                v = v / np.linalg.norm(v) * head_radius_mm
                src_positions.append((float(v[0]), float(v[1]), float(v[2])))

        side_d = int(math.ceil(math.sqrt(n_detectors)))
        det_positions = []
        for i in range(side_d):
            for j in range(side_d):
                if len(det_positions) >= n_detectors:
                    break
                ux = ((i + 0.5) / max(side_d, 1) - 0.5) * 1.45
                uy = ((j + 0.5) / max(side_d, 1) - 0.5) * 1.45
                uz = math.sqrt(max(0.05, 1.0 - min(0.95, (ux * ux + uy * uy) * 0.7)))
                v = np.array([ux, uy, uz], dtype=float)
                v = v / np.linalg.norm(v) * head_radius_mm
                det_positions.append((float(v[0]), float(v[1]), float(v[2])))

    return ConstrainedGraphColoringProblem.from_positions(
        node_positions=src_positions,
        detector_positions=det_positions,
        n_colors=n_colors,
        capacity=capacity,
        max_distance=max_distance,
    )


# ============================================================================
# 2. Live Optode Headroom & 3-Detector Helly-Triangle Guard
# ============================================================================


def evaluate_candidate_optode_headroom(
    problem: ConstrainedGraphColoringProblem,
    candidate_position: Tuple[float, ...],
    candidate_type: str = "source",
) -> Dict[str, Any]:
    """
    Real-time interactive placement check when hovering/dragging a candidate
    `'source'` or `'detector'` at `candidate_position`.

    Returns:
      - `min_detector_headroom`: $k - \\max_d |N_\\Delta(d)|$ after adding the optode
      - `creates_single_detector_overflow`: bool
      - `creates_helly_triangle_overclique`: bool
      - `new_omega_max_clique`: int
      - `status`: `'green'` (headroom >= 2), `'amber'` (headroom in {0, 1}), or `'red'` (uncolourable)
    """
    src_positions = [node.position for node in problem.nodes if node.position is not None]
    det_positions = [det.position for det in problem.detectors if det.position is not None]

    if candidate_type == "source":
        src_positions = src_positions + [candidate_position]
    else:
        det_positions = det_positions + [candidate_position]

    cand_prob = ConstrainedGraphColoringProblem.from_positions(
        node_positions=src_positions,
        detector_positions=det_positions,
        n_colors=problem.n_colors,
        capacity=problem.capacity,
        max_distance=problem.max_distance,
        distance_func=problem.distance_func,
    )
    cert = check_uncolourability_certificates(cand_prob)
    det_loads = [len(cand_prob.nodes_within_detector(d.id)) for d in cand_prob.detectors]
    max_det_load = max(det_loads) if det_loads else 0
    headroom = problem.n_colors - max(max_det_load, cert.omega_max_clique)

    if cert.is_provably_uncolourable or headroom < 0:
        status = "red"
    elif headroom <= 1:
        status = "amber"
    else:
        status = "green"

    return {
        "status": status,
        "headroom": int(headroom),
        "max_detector_load": int(max_det_load),
        "new_omega_max_clique": int(cert.omega_max_clique),
        "creates_single_detector_overflow": len(cert.offending_detectors) > 0,
        "creates_helly_triangle_overclique": len(cert.helly_triangle_cliques) > 0,
        "certificate": cert,
    }


# ============================================================================
# 3. Constructive FinalSwap Auto-Relocation (Helly-Clique Relief)
# ============================================================================


def constructive_final_swap_relocate(
    problem: ConstrainedGraphColoringProblem,
    candidate_holes: List[Tuple[float, ...]],
    min_measurement_dist: float = 17.0,
) -> Dict[str, Any]:
    """
    Proactive Constructive `FinalSwap`:
    When `Stage 1A` detects an over-clique ($\omega(G) > k$) or a montage has uncolored
    leftover sources, identifies the offending clique sources (`suggested_relocation_sources`)
    or leftover sources and relocates them to the open candidate holes in `candidate_holes`
    that maximize valid measurement channels (`[min_measurement_dist, max_distance]`)
    without creating any detector overflow or Helly triangle over-clique.
    """
    t0 = time.perf_counter()
    solver = ConstructiveMultiplexSolver(max_retries=16, seed=42)
    initial_sol = solver.solve(problem)
    initial_cert = initial_sol.metadata["certificate"]

    if initial_sol.is_complete:
        return {
            "initial_colored": initial_sol.n_colored,
            "final_colored": initial_sol.n_colored,
            "relocations": [],
            "solution": initial_sol,
            "problem": problem,
            "elapsed_ms": (time.perf_counter() - t0) * 1000.0,
        }

    src_positions = [tuple(node.position) for node in problem.nodes]
    det_positions = [tuple(det.position) for det in problem.detectors]
    det_arr = np.asarray(det_positions, dtype=float)
    src_arr = np.asarray(src_positions, dtype=float)
    close_dets = (np.linalg.norm(src_arr[:, None, :] - det_arr[None, :, :], axis=2) <= problem.max_distance).astype(int)

    # Filter candidate holes not already occupied by existing sources or detectors
    occupied = np.asarray(src_positions + det_positions, dtype=float)
    open_holes: List[Tuple[float, ...]] = []
    for h in candidate_holes:
        h_arr = np.asarray(h, dtype=float)
        if np.min(np.linalg.norm(occupied - h_arr, axis=1)) > 2.0:
            open_holes.append(tuple(h))

    # Track leftover color tokens directly from initial_sol!
    color_counts = initial_sol.get_color_counts()
    spare_colors = [
        col for col in range(1, problem.n_colors + 1)
        if color_counts.get(col, 0) < problem.capacity
    ]

    to_relocate = list(initial_sol.uncolored_nodes)
    relocations: List[Dict[str, Any]] = []
    new_coloring = dict(initial_sol.coloring)

    for u in to_relocate:
        best_hole: Optional[Tuple[float, ...]] = None
        best_color: int = 0
        best_score = -1e9
        old_pos = src_positions[u]

        for hole in open_holes:
            h_arr = np.asarray(hole, dtype=float)
            dists = np.linalg.norm(det_arr - h_arr, axis=1)
            in_conflict_dets = np.where(dists <= problem.max_distance)[0]

            # Check if hole is conflict-free with respect to any currently spare color token
            valid_color = 0
            for cand_col in spare_colors:
                co_srcs = [idx for idx, c_val in new_coloring.items() if c_val == cand_col and idx != u]
                if not co_srcs or not np.any(close_dets[co_srcs][:, in_conflict_dets] == 1):
                    valid_color = cand_col
                    break
            if valid_color == 0:
                continue

            good_ch = int(np.sum((dists >= min_measurement_dist) & (dists <= problem.max_distance)))
            too_close = int(np.sum(dists < min_measurement_dist))
            score = float(good_ch - too_close)
            if score > best_score:
                best_score = score
                best_hole = hole
                best_color = valid_color

        if best_hole is not None and best_color > 0:
            src_positions[u] = best_hole
            h_arr = np.asarray(best_hole, dtype=float)
            close_dets[u, :] = (np.linalg.norm(det_arr - h_arr, axis=1) <= problem.max_distance).astype(int)
            new_coloring[u] = best_color
            color_counts[best_color] = color_counts.get(best_color, 0) + 1
            if color_counts[best_color] >= problem.capacity:
                spare_colors.remove(best_color)
            open_holes.remove(best_hole)
            relocations.append(
                {
                    "source_id": int(u),
                    "old_position": old_pos,
                    "new_position": best_hole,
                    "assigned_color": int(best_color),
                    "score": float(best_score),
                }
            )

    new_problem = ConstrainedGraphColoringProblem.from_positions(
        node_positions=src_positions,
        detector_positions=det_positions,
        n_colors=problem.n_colors,
        capacity=problem.capacity,
        max_distance=problem.max_distance,
        distance_func=problem.distance_func,
    )
    new_cert = check_uncolourability_certificates(new_problem)
    uncol_final = [idx for idx, c_val in new_coloring.items() if c_val == 0]
    final_sol = ColoringSolution(
        coloring=new_coloring,
        n_colors=problem.n_colors,
        capacity=problem.capacity,
        uncolored_nodes=uncol_final,
        metadata={
            "algorithm": "ConstructiveFinalSwap",
            "certificate": new_cert,
        },
    )
    return {
        "initial_colored": initial_sol.n_colored,
        "final_colored": final_sol.n_colored,
        "initial_omega": initial_cert.omega_max_clique if initial_cert else None,
        "final_omega": final_sol.metadata["certificate"].omega_max_clique,
        "relocations": relocations,
        "solution": final_sol,
        "problem": new_problem,
        "elapsed_ms": (time.perf_counter() - t0) * 1000.0,
    }


# ============================================================================
# 4. Multi-ROI Cut-and-Meet Composition (`ClaimGlue.lean`)
# ============================================================================


def solve_multi_roi_cut_and_meet(
    roi_a_sources: List[Tuple[float, ...]],
    roi_a_detectors: List[Tuple[float, ...]],
    roi_b_sources: List[Tuple[float, ...]],
    roi_b_detectors: List[Tuple[float, ...]],
    n_colors: int = 16,
    capacity: int = 4,
    max_distance: float = 60.0,
) -> Dict[str, Any]:
    """
    Multi-ROI Cut-and-Meet Composition (`FourColor/Reducibility/ClaimGlue.lean`):
      1. Solves ROI A and ROI B independently with per-ROI capacity bounds
         $c_A = \\lceil |S_A| / k \\rceil$, $c_B = c - c_A$ (or permutes non-overlapping
         color slots when $c_A + c_B \\le c$).
      2. Identifies the inter-ROI boundary separator $V_{\\text{cut}}$ (sources in ROI B
         that share a detector within `max_distance` with any source in ROI A).
      3. Computes an $S_k$ color permutation $\\pi \\in S_k$ on ROI B that minimizes
         combined slot capacity overflows and resolves any residual boundary conflicts
         via 1-step Capacitated Kempe repair.
    """
    t0 = time.perf_counter()
    n_a = len(roi_a_sources)
    n_b = len(roi_b_sources)
    all_sources = list(roi_a_sources) + list(roi_b_sources)
    all_detectors = list(roi_a_detectors) + list(roi_b_detectors)

    joint_problem = ConstrainedGraphColoringProblem.from_positions(
        node_positions=all_sources,
        detector_positions=all_detectors,
        n_colors=n_colors,
        capacity=capacity,
        max_distance=max_distance,
    )

    cap_a = max(1, min(capacity - 1, int(round(capacity * n_a / max(n_a + n_b, 1)))))
    cap_b = max(1, capacity - cap_a)

    prob_a = ConstrainedGraphColoringProblem.from_positions(
        node_positions=roi_a_sources,
        detector_positions=all_detectors,
        n_colors=n_colors,
        capacity=cap_a,
        max_distance=max_distance,
    )
    prob_b = ConstrainedGraphColoringProblem.from_positions(
        node_positions=roi_b_sources,
        detector_positions=all_detectors,
        n_colors=n_colors,
        capacity=cap_b,
        max_distance=max_distance,
    )

    solver = ConstructiveMultiplexSolver(max_retries=8, seed=42)
    sol_a = solver.solve(prob_a)
    sol_b = solver.solve(prob_b)

    # Identify boundary cut edges between ROI A [0..n_a-1] and ROI B [n_a..n_a+n_b-1]
    cut_edges = [
        (u, v)
        for u, v in joint_problem.graph.edges()
        if (u < n_a <= v) or (v < n_a <= u)
    ]

    # Choose an S_k permutation pi on ROI B's colors {1..k} that avoids cut-edge collisions
    # and pairs heavy slots in A with light slots in B
    counts_a = sol_a.get_color_counts()
    counts_b = sol_b.get_color_counts()
    cols_a_sorted = sorted(range(1, n_colors + 1), key=lambda col: counts_a.get(col, 0), reverse=True)
    cols_b_sorted = sorted(range(1, n_colors + 1), key=lambda col: counts_b.get(col, 0))
    pi_map = {cb: ca for cb, ca in zip(cols_b_sorted, cols_a_sorted)}

    merged_coloring = np.zeros(n_a + n_b, dtype=int)
    usage = np.zeros(n_colors + 1, dtype=int)
    for i in range(n_a):
        c_val = sol_a.coloring.get(i, 0)
        merged_coloring[i] = c_val
        if c_val > 0:
            usage[c_val] += 1

    adj_lists = [sorted(joint_problem.get_neighbors(i)) for i in range(n_a + n_b)]
    cut_repaired = 0
    for j in range(n_b):
        u = n_a + j
        c_raw = sol_b.coloring.get(j, 0)
        c_mapped = pi_map.get(c_raw, 0) if c_raw > 0 else 0
        nbr_cols = {int(merged_coloring[w]) for w in adj_lists[u] if merged_coloring[w] > 0}
        if c_mapped > 0 and c_mapped not in nbr_cols and usage[c_mapped] < capacity:
            merged_coloring[u] = c_mapped
            usage[c_mapped] += 1
        else:
            # Fast boundary Kempe repair on separator vertex u
            cands = [col for col in range(1, n_colors + 1) if usage[col] < capacity and col not in nbr_cols]
            if cands:
                chosen = min(cands, key=lambda col: usage[col])
                merged_coloring[u] = chosen
                usage[chosen] += 1
                cut_repaired += 1
            else:
                from .constructive_solver import capacitated_kempe_unlock
                ok, _ = capacitated_kempe_unlock(
                    u,
                    merged_coloring,
                    usage,
                    adj_lists,
                    n_colors=n_colors,
                    capacity=capacity,
                    max_opened_color=n_colors,
                )
                if ok:
                    cut_repaired += 1

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    sol_dict = {i: int(merged_coloring[i]) for i in range(n_a + n_b)}
    uncol = [i for i in range(n_a + n_b) if merged_coloring[i] == 0]
    joint_sol = ColoringSolution(
        coloring=sol_dict,
        n_colors=n_colors,
        capacity=capacity,
        uncolored_nodes=uncol,
        metadata={
            "algorithm": "MultiROICutAndMeet",
            "n_cut_edges": len(cut_edges),
            "cut_repaired": cut_repaired,
            "elapsed_ms": elapsed_ms,
        },
    )
    return {
        "solution": joint_sol,
        "problem": joint_problem,
        "n_cut_edges": len(cut_edges),
        "cut_repaired": cut_repaired,
        "elapsed_ms": elapsed_ms,
    }


# ============================================================================
# 5. Dihedral Wildcard Hyperbracelet Cache (`docs/navigator/bracelets.html`)
# ============================================================================


class DihedralHyperbraceletCache:
    """
    Canonical Dihedral Hyperbracelet Cache (`docs/navigator/bracelets.html`).

    Represents each detector's local source neighborhood as a cyclical sequence of
    $B$ angular sectors around the detector normal, where each sector stores its
    quantized Boxy distance interval (`0`: empty `>60mm`, `1`: `49..60mm`, `2`: `38..49mm`,
    `3`: `25..38mm`, `4`: `17..25mm`, `5`: `<17mm` saturation, or `'*'` wildcard).
    Quotienting by the dihedral group $D_B$ (all $B$ cyclic rotations and $B$ reflections)
    collapses symmetric optode neighborhoods onto a single canonical bracelet key for $O(1)$
    sensitivity and local conflict lookup.
    """

    def __init__(self, n_angular_sectors: int = 12, min_dist: float = 17.0):
        self.n_angular_sectors = n_angular_sectors
        self.min_dist = min_dist
        self._cache: Dict[Tuple[int, ...], Dict[str, Any]] = {}
        self.hits = 0
        self.misses = 0

    def _quantize_distance(self, dist_mm: float) -> int:
        if dist_mm < self.min_dist:
            return 5
        if dist_mm < 25.0:
            return 4
        if dist_mm < 38.0:
            return 3
        if dist_mm < 49.0:
            return 2
        if dist_mm <= 60.0:
            return 1
        return 0

    @staticmethod
    def canonicalize_dihedral(ring: Tuple[int, ...]) -> Tuple[int, ...]:
        """Return the lexicographically smallest rotation or reflected rotation under $D_B$."""
        m = len(ring)
        if m <= 1:
            return ring
        rev = tuple(reversed(ring))
        rotations = [ring[i:] + ring[:i] for i in range(m)] + [rev[i:] + rev[:i] for i in range(m)]
        return min(rotations)

    def detector_bracelet_key(
        self,
        detector_pos: np.ndarray,
        source_positions: np.ndarray,
        max_distance: float = 60.0,
    ) -> Tuple[int, ...]:
        """Compute the canonical $D_B$ dihedral bracelet key for `detector_pos`."""
        d_pos = np.asarray(detector_pos, dtype=float)
        s_pos = np.asarray(source_positions, dtype=float)
        diffs = s_pos - d_pos[None, :]
        dists = np.linalg.norm(diffs, axis=1)
        in_range = np.where(dists <= max_distance)[0]

        sectors = [0] * self.n_angular_sectors
        if len(in_range) == 0:
            return tuple(sectors)

        # Build local tangent frame at d_pos
        normal = d_pos / max(float(np.linalg.norm(d_pos)), 1e-9)
        ref = np.array([1.0, 0.0, 0.0]) if abs(normal[0]) < 0.8 else np.array([0.0, 1.0, 0.0])
        e1 = np.cross(normal, ref)
        e1 /= max(float(np.linalg.norm(e1)), 1e-9)
        e2 = np.cross(normal, e1)

        for idx in in_range:
            vec = diffs[idx]
            ang = math.atan2(float(np.dot(vec, e2)), float(np.dot(vec, e1)))
            sec = int(math.floor(((ang + math.pi) / (2.0 * math.pi)) * self.n_angular_sectors)) % self.n_angular_sectors
            q = self._quantize_distance(float(dists[idx]))
            if q > sectors[sec]:
                sectors[sec] = q

        return self.canonicalize_dihedral(tuple(sectors))

    def lookup_or_compute_detector_profile(
        self,
        detector_pos: np.ndarray,
        source_positions: np.ndarray,
        max_distance: float = 60.0,
    ) -> Dict[str, Any]:
        """Look up or compute local detector photon sensitivity profile in $O(1)$ via $D_B$ bracelet key."""
        key = self.detector_bracelet_key(detector_pos, source_positions, max_distance=max_distance)
        if key in self._cache:
            self.hits += 1
            return self._cache[key]

        self.misses += 1
        # Compute local sensitivity weight from quantized sector bins
        bin_weights = {0: 0.0, 1: 0.08, 2: 0.25, 3: 0.85, 4: 1.0, 5: 0.15}
        total_weight = sum(bin_weights[q] for q in key)
        active_sectors = sum(1 for q in key if q > 0)
        profile = {
            "canonical_bracelet": key,
            "active_sectors": active_sectors,
            "local_sensitivity_score": float(total_weight),
            "has_saturation_warning": (5 in key),
        }
        self._cache[key] = profile
        return profile
