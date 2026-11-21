"""
Constrained Graph Coloring Library

A generalized framework for solving constrained graph coloring problems
with applications to multiplexing, scheduling, and resource allocation.
"""

__version__ = "1.0.0"
__author__ = "Kyle Mathewson"

from .core.problem import ConstrainedGraphColoringProblem
from .core.solution import ColoringSolution
from .core.algorithms import (
    RandomRestartMonteCarlo,
    DSATURColoring,
    GreedyRandomColoring,
    ParallelMonteCarlo
)
from .core.constructive_solver import (
    ConstructiveMultiplexSolver,
    UncolourabilityCertificate,
    check_uncolourability_certificates,
)
from .core.matlab_nomad_legacy import (
    MatlabMtgData,
    mathewson_mux_check,
)
from .core.montage_designer import (
    generate_icosahedral_goldberg_montage,
    constructive_final_swap_relocate,
    DihedralHyperbraceletCache,
)
from .core.acquisition_scheduler import (
    solve_tdm_fdm_klein4,
    solve_two_pass_bright_dim_schedule,
    live_kempe_reslot,
)
from .core.reconstruction_accel import (
    WildcardPSFCache,
    build_color_partitioned_jacobian,
    exceeds_cap_fast_crosstalk_audit,
    demix_slot_crosstalk,
    SliceWoodburyTikhonovInverter,
)

__all__ = [
    'ConstrainedGraphColoringProblem',
    'ColoringSolution',
    'RandomRestartMonteCarlo',
    'DSATURColoring',
    'GreedyRandomColoring',
    'ParallelMonteCarlo',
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

