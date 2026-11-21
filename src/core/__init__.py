"""Core graph coloring algorithms and data structures."""

from .problem import ConstrainedGraphColoringProblem
from .solution import ColoringSolution
from .algorithms import (
    # Classical Heuristics
    DSATURColoring,
    LargestFirstColoring,
    GreedyRandomColoring,
    # Metaheuristics
    RandomRestartMonteCarlo,
    TabuSearchColoring,
    SimulatedAnnealingColoring,
    IteratedLocalSearch,
    ParallelMonteCarlo,
)
from .constructive_solver import (
    ConstructiveMultiplexSolver,
    UncolourabilityCertificate,
    check_uncolourability_certificates,
)
from .matlab_nomad_legacy import (
    MatlabMtgData,
    mathewson_mux_check,
)
from .montage_designer import (
    generate_icosahedral_goldberg_montage,
    constructive_final_swap_relocate,
    DihedralHyperbraceletCache,
)
from .acquisition_scheduler import (
    solve_tdm_fdm_klein4,
    solve_two_pass_bright_dim_schedule,
    live_kempe_reslot,
)
from .reconstruction_accel import (
    WildcardPSFCache,
    build_color_partitioned_jacobian,
    exceeds_cap_fast_crosstalk_audit,
    demix_slot_crosstalk,
    SliceWoodburyTikhonovInverter,
)

__all__ = [
    'ConstrainedGraphColoringProblem',
    'ColoringSolution',
    # Classical Heuristics
    'DSATURColoring',
    'LargestFirstColoring',
    'GreedyRandomColoring',
    # Metaheuristics
    'RandomRestartMonteCarlo',
    'TabuSearchColoring',
    'SimulatedAnnealingColoring',
    'IteratedLocalSearch',
    'ParallelMonteCarlo',
    # Constructive Proof & 4 Pillars
    'ConstructiveMultiplexSolver',
    'UncolourabilityCertificate',
    'check_uncolourability_certificates',
    'MatlabMtgData',
    'mathewson_mux_check',
    'generate_icosahedral_goldberg_montage',
    'constructive_final_swap_relocate',
    'DihedralHyperbraceletCache',
    'solve_tdm_fdm_klein4',
    'solve_two_pass_bright_dim_schedule',
    'live_kempe_reslot',
    'WildcardPSFCache',
    'build_color_partitioned_jacobian',
    'exceeds_cap_fast_crosstalk_audit',
    'demix_slot_crosstalk',
    'SliceWoodburyTikhonovInverter',
]

