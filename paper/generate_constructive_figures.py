"""
Publication-Quality Scientific Figure Generator (`paper/generate_constructive_figures.py`).

Generates 4 multi-panel figures in both vector `.pdf` and 300-DPI `.png` formats inside
`paper/figures/`, strictly adhering to the `clean-scientific-figures` design guidelines:
  - Zero text boxes (`bbox`), callouts, or statistical paragraphs floating inside axes.
  - Top and right spines removed (`despine`), concise series-only legends with headroom.
  - Clear bold external panel letters (`A`, `B`, `C`, `D`) and descriptive axis labels/units.

Figures:
  1. `fig1_archival_nomad_and_helly`: (A) `working_test_montage.mat` 16-slot solution,
     (B) `LrgBlkBoth.mat` 3-detector Helly clique obstruction and `ConstructiveFinalSwap`
     relocations.
  2. `fig2_feature1_speed_and_ablation`: (A) Solve time (ms, log scale) across solvers
     on archival & high-density montages, (B) Stage-by-stage solve rate (`S0..S5`)
     across zero-slack arrays.
  3. `fig3_cross_domain_families`: (A) Full-coloring solve rate (%) and (B) Mean
     runtime (ms, log scale) across 6 graph families.
  4. `fig4_montage_acquisition_recon`: (A) Max clique vs. conflict radius across scalp
     lattices, (B) Effective frame rate across acquisition schemes, (C) Live re-slotting
     channel persistence %, (D) Tikhonov update latency vs. dropped channels q.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.matlab_nomad_legacy import MatlabMtgData
from src.core.constructive_solver import ConstructiveMultiplexSolver, check_uncolourability_certificates
from src.core.montage_designer import constructive_final_swap_relocate


RESULTS_JSON = ROOT / "paper" / "results" / "comprehensive_benchmarks.json"
DATA_DIR = ROOT / "examples" / "nomad_matlab_data"
FIG_DIR = ROOT / "paper" / "figures"
FIG_DIR.mkdir(parents=True, exist_ok=True)

plt.rcParams.update(
    {
        "font.family": "sans-serif",
        "font.sans-serif": ["DejaVu Sans", "Arial", "Helvetica"],
        "font.size": 9.5,
        "axes.titlesize": 10.5,
        "axes.labelsize": 9.5,
        "xtick.labelsize": 8.5,
        "ytick.labelsize": 8.5,
        "legend.fontsize": 8.0,
        "figure.dpi": 300,
    }
)


def _clean_ax(ax: plt.Axes) -> None:
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.grid(axis="y", linestyle=":", alpha=0.35, zorder=0)


def _panel_label(ax: plt.Axes, letter: str, x: float = -0.11, y: float = 1.06) -> None:
    ax.text(
        x,
        y,
        letter,
        transform=ax.transAxes,
        fontsize=12,
        fontweight="bold",
        va="bottom",
        ha="left",
    )


def _save_fig(fig: plt.Figure, stem: str) -> None:
    fig.savefig(FIG_DIR / f"{stem}.pdf", bbox_inches="tight")
    fig.savefig(FIG_DIR / f"{stem}.png", dpi=300, bbox_inches="tight")
    plt.close(fig)


def _project_scalp_2d(pts: np.ndarray) -> np.ndarray:
    """Azimuthal equidistant projection of 3D head optodes centered near vertex."""
    pts = np.asarray(pts, dtype=float)
    center = np.array([0.0, 0.0, 0.0], dtype=float)
    # Center around mean sphere center if head coords are offset along Z
    # Archival Beckman Polhemus coords are centered near (0, 0, ~45)
    z_base = float(np.min(pts[:, 2])) - 30.0
    rel = pts - np.array([0.0, 0.0, z_base])
    norms = np.linalg.norm(rel, axis=1, keepdims=True)
    unit = rel / np.maximum(norms, 1e-9)
    r_xy = np.hypot(unit[:, 0], unit[:, 1])
    theta = np.arctan2(r_xy, np.maximum(unit[:, 2], -0.99))
    ang = np.arctan2(unit[:, 1], unit[:, 0])
    proj_r = theta * 100.0
    return np.column_stack([proj_r * np.cos(ang), proj_r * np.sin(ang)])


def make_fig1_archival_and_helly() -> None:
    w_mtg = MatlabMtgData.from_mat_file(DATA_DIR / "working_test_montage.mat")
    w_prob = w_mtg.to_problem()
    w_sol = ConstructiveMultiplexSolver(max_retries=16, seed=42).solve(w_prob)

    l_mtg = MatlabMtgData.from_mat_file(DATA_DIR / "LrgBlkBoth.mat")
    e_close = ((l_mtg.close_dets @ l_mtg.close_dets.T) > 0).astype(int)
    np.fill_diagonal(e_close, 0)
    l_mtg.E_mat = e_close
    l_prob = l_mtg.to_problem()
    cert_l = check_uncolourability_certificates(l_prob)
    candidate_holes = [
        (float(hole[0]), float(hole[1]), float(hole[2]))
        for ix, row_xyz in enumerate(l_mtg.helm_xyz)
        if l_mtg.helm_type[ix] == "S"
        for hole in row_xyz
    ]
    reloc_res = constructive_final_swap_relocate(l_prob, candidate_holes)

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.2, 4.8))

    # Panel A: working_test_montage.mat (64/64 colored)
    w_src_2d = _project_scalp_2d(w_mtg.src_xyz)
    w_det_2d = _project_scalp_2d(w_mtg.det_xyz)
    cmap = plt.cm.get_cmap("tab20", 16)
    colors_w = [w_sol.coloring[i] for i in range(64)]

    # Draw subtle conflict edges
    for u, v in w_prob.graph.edges():
        ax1.plot(
            [w_src_2d[u, 0], w_src_2d[v, 0]],
            [w_src_2d[u, 1], w_src_2d[v, 1]],
            color="#d0d7de",
            linewidth=0.35,
            alpha=0.45,
            zorder=1,
        )
    ax1.scatter(
        w_src_2d[:, 0],
        w_src_2d[:, 1],
        c=colors_w,
        cmap=cmap,
        vmin=1,
        vmax=16,
        s=48,
        edgecolors="black",
        linewidths=0.6,
        zorder=3,
        label="Sources (16 slots)",
    )
    ax1.scatter(
        w_det_2d[:, 0],
        w_det_2d[:, 1],
        marker="^",
        color="#d62728",
        s=52,
        edgecolors="black",
        linewidths=0.6,
        zorder=4,
        label="Detectors (n=24)",
    )
    ax1.set_title("working_test_montage.mat (64/64 Complete)", loc="left", pad=10)
    ax1.set_xlabel("Medial-Lateral Projection (a.u.)")
    ax1.set_ylabel("Posterior-Anterior Projection (a.u.)")
    ax1.set_aspect("equal")
    y_lo, y_hi = ax1.get_ylim()
    ax1.set_ylim(y_lo - 10, y_hi + 28)
    ax1.legend(loc="upper left", frameon=True, framealpha=0.92, ncol=2)
    _clean_ax(ax1)
    _panel_label(ax1, "A")

    # Panel B: LrgBlkBoth.mat Helly clique + FinalSwap relocations
    l_src_2d = _project_scalp_2d(l_mtg.src_xyz)
    l_det_2d = _project_scalp_2d(l_mtg.det_xyz)
    clique_set = set(cert_l.max_clique_nodes)
    non_clique = [i for i in range(64) if i not in clique_set]
    in_clique = sorted(clique_set)

    ax2.scatter(
        l_src_2d[non_clique, 0],
        l_src_2d[non_clique, 1],
        color="#8da0cb",
        s=36,
        edgecolors="black",
        linewidths=0.5,
        zorder=2,
        label="Other sources",
    )
    ax2.scatter(
        l_src_2d[in_clique, 0],
        l_src_2d[in_clique, 1],
        color="#e41a1c",
        s=62,
        edgecolors="black",
        linewidths=0.8,
        zorder=4,
        label="Max clique (18 sources)",
    )
    ax2.scatter(
        l_det_2d[:, 0],
        l_det_2d[:, 1],
        marker="^",
        color="#333333",
        s=42,
        zorder=3,
        label="Detectors",
    )

    # Plot ConstructiveFinalSwap relocation vectors
    for idx_r, rel in enumerate(reloc_res["relocations"]):
        old_2d = _project_scalp_2d(np.array([rel["old_position"]]))[0]
        new_2d = _project_scalp_2d(np.array([rel["new_position"]]))[0]
        lbl = "FinalSwap relocation" if idx_r == 0 else None
        ax2.annotate(
            "",
            xy=(new_2d[0], new_2d[1]),
            xytext=(old_2d[0], old_2d[1]),
            arrowprops=dict(arrowstyle="->", color="#1b9e77", lw=2.0),
            zorder=5,
        )
        ax2.scatter(
            [new_2d[0]],
            [new_2d[1]],
            marker="s",
            color="#1b9e77",
            s=58,
            edgecolors="black",
            linewidths=0.8,
            zorder=6,
            label=lbl,
        )

    ax2.set_title("LrgBlkBoth.mat Helly Obstruction & FinalSwap", loc="left", pad=10)
    ax2.set_xlabel("Medial-Lateral Projection (a.u.)")
    ax2.set_ylabel("Posterior-Anterior Projection (a.u.)")
    ax2.set_aspect("equal")
    y_lo2, y_hi2 = ax2.get_ylim()
    ax2.set_ylim(y_lo2 - 10, y_hi2 + 34)
    ax2.legend(loc="upper left", frameon=True, framealpha=0.92, ncol=2)
    _clean_ax(ax2)
    _panel_label(ax2, "B")

    fig.tight_layout()
    _save_fig(fig, "fig1_archival_nomad_and_helly")


def make_fig2_speed_and_ablation(data: Dict[str, Any]) -> None:
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.4, 4.6))

    # Panel A: Log-scale solve time across working_test_montage, Tight-64, Tight-HD-128, WholeHead-256
    w_res = data["exp1"]["working_test_montage"]["results"]
    e2 = data["exp2"]
    suites = [
        ("NOMAD-64\n(working_test)", w_res["NOMADjs MC v1 (Frozen)"]["mean_ms"], w_res["NOMADjs DSATUR v1 (Frozen)"]["mean_ms"], w_res["Constructive Peel+Kempe (Ours)"]["mean_ms"]),
        ("Tight-64\n(k=8, c=8)", e2["Tight-64 (64S, k=8, c=8)"]["Baseline: Frozen MC(300)"]["mean_ms"], e2["Tight-64 (64S, k=8, c=8)"]["Baseline: Frozen DSATUR(50)"]["mean_ms"], e2["Tight-64 (64S, k=8, c=8)"]["S5: Full 1A-1D (+Move C)"]["mean_ms"]),
        ("Tight-HD-128\n(k=16, c=8)", e2["Tight-HD-128 (128S, k=16, c=8)"]["Baseline: Frozen MC(300)"]["mean_ms"], e2["Tight-HD-128 (128S, k=16, c=8)"]["Baseline: Frozen DSATUR(50)"]["mean_ms"], e2["Tight-HD-128 (128S, k=16, c=8)"]["S5: Full 1A-1D (+Move C)"]["mean_ms"]),
        ("WholeHead-256\n(k=16, c=16)", e2["WholeHead-256 (256S, k=16, c=16)"]["Baseline: Frozen MC(300)"]["mean_ms"], e2["WholeHead-256 (256S, k=16, c=16)"]["Baseline: Frozen DSATUR(50)"]["mean_ms"], e2["WholeHead-256 (256S, k=16, c=16)"]["S5: Full 1A-1D (+Move C)"]["mean_ms"]),
    ]
    x = np.arange(len(suites))
    w = 0.25
    mc_vals = [s[1] for s in suites]
    ds_vals = [s[2] for s in suites]
    ck_vals = [s[3] for s in suites]

    ax1.bar(x - w, mc_vals, width=w, color="#d95f02", label="Frozen MC")
    ax1.bar(x, ds_vals, width=w, color="#7570b3", label="Frozen DSATUR")
    ax1.bar(x + w, ck_vals, width=w, color="#1b9e77", label="Constructive Peel+Kempe")
    ax1.set_yscale("log")
    ax1.set_xticks(x)
    ax1.set_xticklabels([s[0] for s in suites])
    ax1.set_ylabel("Mean Runtime (ms, log scale)")
    ax1.set_title("Solver Runtime Scaling Across Array Sizes", loc="left", pad=10)
    y_min, y_max = ax1.get_ylim()
    ax1.set_ylim(max(0.1, y_min), y_max * 6.0)
    ax1.legend(loc="upper left", frameon=True, framealpha=0.92)
    _clean_ax(ax1)
    _panel_label(ax1, "A")

    # Panel B: Stage-by-stage solve rate ablation S0..S5
    stage_keys = [
        ("S0: Greedy (1 pass)", "S0"),
        ("S1: + Peel (1B)", "S1\n+Peel"),
        ("S2: + S_k Canon (1C)", "S2\n+S_k"),
        ("S3: + Move A (1D-A)", "S3\n+MoveA"),
        ("S4: + Move B Split (1D-B)", "S4\n+MoveB"),
        ("S5: Full 1A-1D (+Move C)", "S5\nFull"),
    ]
    xs = np.arange(len(stage_keys))
    palette = {
        "Tight-64 (64S, k=8, c=8)": ("Tight-64 (64S)", "#1f78b4", "o"),
        "Tight-HD-128 (128S, k=16, c=8)": ("Tight-HD-128 (128S)", "#1b9e77", "s"),
        "WholeHead-256 (256S, k=16, c=16)": ("WholeHead-256 (256S)", "#e7298a", "^"),
    }
    for suite_k, (lbl, col, mkr) in palette.items():
        ys = [e2[suite_k][sk]["solve_rate_pct"] for sk, _ in stage_keys]
        ax2.plot(xs, ys, marker=mkr, linewidth=2.2, markersize=6.5, color=col, label=lbl, zorder=3)

    ax2.set_xticks(xs)
    ax2.set_xticklabels([disp for _, disp in stage_keys])
    ax2.set_ylabel("Full-Montage Solve Rate (%)")
    ax2.set_title("Constructive Proof Component Ablation", loc="left", pad=10)
    ax2.set_ylim(-5, 130)
    ax2.set_yticks([0, 25, 50, 75, 100])
    ax2.legend(loc="upper left", frameon=True, framealpha=0.92, ncol=2)
    _clean_ax(ax2)
    _panel_label(ax2, "B")

    fig.tight_layout()
    _save_fig(fig, "fig2_feature1_speed_and_ablation")


def make_fig3_cross_domain(data: Dict[str, Any]) -> None:
    e3 = data["exp3"]
    fams = list(e3.keys())
    short_fams = [
        "fNIRS Disk\n(128V)",
        "TDMxFDM\n(64V)",
        "Icosahedral\n(96V)",
        "Planar 4-Col\n(100V)",
        "Unit-Disk\nRGG (120V)",
        "Register\nAlloc (96V)",
    ]
    solvers = [
        ("Constructive Peel+Kempe", "Peel+Kempe", "#1b9e77"),
        ("Frozen MC (300)", "Frozen MC", "#d95f02"),
        ("Frozen DSATUR (50)", "DSATUR", "#7570b3"),
        ("TabuSearch (300)", "TabuSearch", "#e7298a"),
    ]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.2, 4.7))
    x = np.arange(len(fams))
    w = 0.2

    for idx, (s_key, s_lbl, col) in enumerate(solvers):
        offset = (idx - 1.5) * w
        solve_rates = [e3[f]["solvers"][s_key]["solve_rate_pct"] for f in fams]
        runtimes = [e3[f]["solvers"][s_key]["mean_ms"] for f in fams]
        ax1.bar(x + offset, solve_rates, width=w, color=col, label=s_lbl)
        ax2.bar(x + offset, runtimes, width=w, color=col, label=s_lbl)

    ax1.set_xticks(x)
    ax1.set_xticklabels(short_fams)
    ax1.set_ylabel("Full-Coloring Solve Rate (%)")
    ax1.set_title("Solve Rate Across Six Graph Families", loc="left", pad=10)
    ax1.set_ylim(0, 128)
    ax1.set_yticks([0, 25, 50, 75, 100])
    ax1.legend(loc="upper left", frameon=True, framealpha=0.92, ncol=2)
    _clean_ax(ax1)
    _panel_label(ax1, "A")

    ax2.set_yscale("log")
    ax2.set_xticks(x)
    ax2.set_xticklabels(short_fams)
    ax2.set_ylabel("Mean Runtime per Instance (ms, log)")
    ax2.set_title("Runtime Comparison Across Six Graph Families", loc="left", pad=10)
    y_min, y_max = ax2.get_ylim()
    ax2.set_ylim(max(0.05, y_min), y_max * 5.0)
    ax2.legend(loc="upper left", frameon=True, framealpha=0.92, ncol=2)
    _clean_ax(ax2)
    _panel_label(ax2, "B")

    fig.tight_layout()
    _save_fig(fig, "fig3_cross_domain_families")


def make_fig4_systems_pillars(data: Dict[str, Any]) -> None:
    e4 = data["exp4"]
    fig, ((ax1, ax2), (ax3, ax4)) = plt.subplots(2, 2, figsize=(11.4, 8.2))

    # Panel A: Feature 2 geometry sweep (max clique omega vs radius Delta)
    gs = e4["feature2"]["geometry_sweep"]
    rads = gs["radii_mm"]
    ax1.plot(rads, [x["omega"] for x in gs["icosahedral"]], "o-", lw=2.0, color="#1b9e77", label="Icosahedral Goldberg")
    ax1.plot(rads, [x["omega"] for x in gs["cartesian"]], "s--", lw=1.8, color="#7570b3", label="Cartesian Projection")
    ax1.plot(rads, [x["omega"] for x in gs["latitude"]], "^:", lw=1.8, color="#d95f02", label="Latitude Rings")
    ax1.axhline(16, color="#666666", linestyle="-.", linewidth=1.2, label="16-Slot Threshold")
    ax1.set_xlabel("Conflict Radius (mm)")
    ax1.set_ylabel("Max Conflict Clique Size")
    ax1.set_title("Scalp Lattice Geometry vs. Max Clique", loc="left", pad=10)
    y_lo, y_hi = ax1.get_ylim()
    ax1.set_ylim(max(0, y_lo - 1), y_hi + 9)
    ax1.legend(loc="upper left", frameon=True, framealpha=0.92)
    _clean_ax(ax1)
    _panel_label(ax1, "A")

    # Panel B: Feature 3 acquisition effective frame rate
    f3 = e4["feature3"]
    modes = ["Uniform 80mm\nTDM", "Pure 16-Slot\nTDM", "Two-Pass\nBright/Dim", "Hybrid TDM-8 x\nKlein-4 FDM"]
    hz_vals = [
        f3["two_pass_uniform_hz"],
        f3["pure_tdm_16_hz"],
        f3["two_pass_bright_dim_hz"],
        f3["tdm_fdm_8x4_hz"],
    ]
    bar_cols = ["#999999", "#7570b3", "#386cb0", "#1b9e77"]
    ax2.bar(np.arange(len(modes)), hz_vals, color=bar_cols, width=0.58)
    ax2.set_xticks(np.arange(len(modes)))
    ax2.set_xticklabels(modes)
    ax2.set_ylabel("Effective Frame Rate (Hz)")
    ax2.set_title("Acquisition Speedup Across Multiplex Modes", loc="left", pad=10)
    ax2.set_ylim(0, max(hz_vals) * 1.25)
    _clean_ax(ax2)
    _panel_label(ax2, "B")

    # Panel C: Feature 3 Live Re-slotting Hamming stability
    stabs = [f3["live_reslot_kempe_stability_pct"], f3["live_reslot_mc_stability_pct"]]
    ax3.bar(["Live Kempe\nRepair", "Full MC\nRestart"], stabs, color=["#1b9e77", "#d95f02"], width=0.5)
    ax3.set_ylabel("Unchanged Channels (%)")
    ax3.set_title("Live Fault Re-Slotting Channel Persistence", loc="left", pad=10)
    ax3.set_ylim(0, 120)
    ax3.set_yticks([0, 25, 50, 75, 100])
    _clean_ax(ax3)
    _panel_label(ax3, "C")

    # Panel D: Feature 4 Woodbury vs Cholesky vs dropped channels q
    ds = e4["feature4"]["woodbury_drop_sweep"]
    qs = [d["q"] for d in ds]
    ax4.plot(qs, [d["cholesky_ms"] for d in ds], "s--", lw=2.0, color="#d95f02", label="Full Cholesky Refactor")
    ax4.plot(qs, [d["woodbury_ms"] for d in ds], "o-", lw=2.2, color="#1b9e77", label="Slice Woodbury Downdate")
    ax4.set_yscale("log")
    ax4.set_xlabel("Dropped Channels (q)")
    ax4.set_ylabel("Inversion Update Time (ms, log)")
    ax4.set_title("Channel-Dropped DOT Reconstruction Latency", loc="left", pad=10)
    ax4.set_xticks(qs)
    y_lo4, y_hi4 = ax4.get_ylim()
    ax4.set_ylim(max(0.05, y_lo4 * 0.6), y_hi4 * 3.5)
    ax4.legend(loc="upper left", frameon=True, framealpha=0.92)
    _clean_ax(ax4)
    _panel_label(ax4, "D")

    fig.tight_layout()
    _save_fig(fig, "fig4_montage_acquisition_recon")


def main() -> None:
    data = json.loads(RESULTS_JSON.read_text())
    make_fig1_archival_and_helly()
    make_fig2_speed_and_ablation(data)
    make_fig3_cross_domain(data)
    make_fig4_systems_pillars(data)
    print("Generated all 4 publication figures (PDF + 300 DPI PNG) in paper/figures/.")


if __name__ == "__main__":
    main()
