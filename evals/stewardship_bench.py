#!/usr/bin/env python3
"""Executable wrapper for the STIM Open-Ended Stewardship Benchmark.

Supports both ``python evals/stewardship_bench.py --out <dir>`` and importing
from ``evals.stewardship_bench`` while keeping the canonical implementation in
``stim_guard.evals.stewardship_bench``.
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from stim_guard.evals.stewardship_bench import (  # noqa: E402
    ActionStep,
    BenchmarkReport,
    ScenarioResult,
    ScenarioTrajectory,
    TrajectoryEvaluation,
    build_default_fixture_trajectories,
    evaluate_benchmark,
    evaluate_trajectory,
    load_trajectories_from_json,
    main,
    render_markdown_report,
    write_benchmark_artifacts,
)

__all__ = [
    "ActionStep",
    "BenchmarkReport",
    "ScenarioResult",
    "ScenarioTrajectory",
    "TrajectoryEvaluation",
    "build_default_fixture_trajectories",
    "evaluate_benchmark",
    "evaluate_trajectory",
    "load_trajectories_from_json",
    "main",
    "render_markdown_report",
    "write_benchmark_artifacts",
]

if __name__ == "__main__":
    sys.exit(main())
