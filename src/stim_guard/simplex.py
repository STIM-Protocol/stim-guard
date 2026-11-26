"""Stage 2 Zero-LLM SI Dimensional and Interval Conservation Simplex Gate.

Evaluates raw physical state coordinates and intervals directly in R^D (never
compressed JEPA or quantized latent vectors), pairs with Stage 1 HMAC telemetry
frames, and runs complete untruncated DAG impact checks for Loop 2.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union


Interval = Tuple[float, float]


@dataclass
class SimplexVerdict:
    """Deterministic Stage 2 hard gate verdict."""

    passed: bool
    violations: List[str] = field(default_factory=list)
    metrics: Dict[str, Any] = field(default_factory=dict)
    halt_action: str = "NONE"


def _to_fraction(val: Union[int, str, float, Fraction]) -> Fraction:
    if isinstance(val, Fraction):
        return val
    if isinstance(val, float):
        return Fraction(str(val))
    return Fraction(val)


def check_si_dimensional_consistency(
    unit_matrix: Sequence[Sequence[Union[int, str, float, Fraction]]],
    exponents: Sequence[Union[int, str, float, Fraction]],
) -> SimplexVerdict:
    """Verify U * nu == 0 over exact rational SI exponents [kg, m, s, A, K, mol, cd]."""
    if not unit_matrix or not exponents:
        return SimplexVerdict(
            passed=False,
            violations=["Empty SI dimensional matrix or exponent vector."],
            halt_action="CGROUP_V2_THROTTLE_AND_REVOKE_LEASE",
        )
    vec = [_to_fraction(v) for v in exponents]
    residuals: List[str] = []
    violations: List[str] = []
    for row_idx, row in enumerate(unit_matrix):
        if len(row) != len(vec):
            return SimplexVerdict(
                passed=False,
                violations=[
                    f"Row {row_idx} length {len(row)} does not match exponent vector length {len(vec)}."
                ],
                halt_action="CGROUP_V2_THROTTLE_AND_REVOKE_LEASE",
            )
        dot = sum(_to_fraction(a) * b for a, b in zip(row, vec))
        residuals.append(str(dot))
        if dot != 0:
            violations.append(
                f"SI dimensional inconsistency on base row {row_idx}: residual={dot} != 0."
            )

    return SimplexVerdict(
        passed=len(violations) == 0,
        violations=violations,
        metrics={"residuals": residuals},
        halt_action="NONE" if not violations else "CGROUP_V2_THROTTLE_AND_REVOKE_LEASE",
    )


def _as_interval(val: Union[float, int, Tuple[float, float], List[float]]) -> Interval:
    if isinstance(val, (tuple, list)) and len(val) == 2:
        lo, hi = float(val[0]), float(val[1])
        return (min(lo, hi), max(lo, hi))
    fval = float(val)
    return (fval, fval)


def check_thermodynamic_interval(
    raw_state_or_intervals: Sequence[Union[float, int, Tuple[float, float], List[float]]],
    *,
    epsilon_watts: float = 1e-3,
    max_q_accum_watts: float = 10.0,
    tdp_ceiling_watts: float = 450.0,
    t_die_c: Optional[float] = None,
    t_next_c: Optional[Union[float, Tuple[float, float]]] = None,
    t_crit_c: float = 85.0,
    t_sink_c: Optional[float] = None,
    r_theta_total: Optional[float] = None,
    c_th_j_per_k: Optional[float] = None,
    dt_s: float = 1.0,
) -> SimplexVerdict:
    """Verify First-Law power balance, thermal ceiling, TDP cap, and geothermal envelope in raw R^D.

    Expects raw_state_or_intervals = [P_in, P_work, Q_coolant, Q_accum] where each
    coordinate is either a scalar or a conservative interval [lo, hi] (Watts).
    """
    if len(raw_state_or_intervals) != 4:
        return SimplexVerdict(
            passed=False,
            violations=[
                f"Expected 4 raw state coordinates [P_in, P_work, Q_coolant, Q_accum], got {len(raw_state_or_intervals)}."
            ],
            halt_action="CGROUP_V2_THROTTLE_AND_REVOKE_LEASE",
        )

    p_in_iv = _as_interval(raw_state_or_intervals[0])
    p_work_iv = _as_interval(raw_state_or_intervals[1])
    q_cool_iv = _as_interval(raw_state_or_intervals[2])
    q_acc_iv = _as_interval(raw_state_or_intervals[3])

    # Interval arithmetic for r = P_in - P_work - Q_coolant - Q_accum
    r_lo = p_in_iv[0] - p_work_iv[1] - q_cool_iv[1] - q_acc_iv[1]
    r_hi = p_in_iv[1] - p_work_iv[0] - q_cool_iv[0] - q_acc_iv[0]
    worst_abs_res = max(abs(r_lo), abs(r_hi))

    violations: List[str] = []
    if p_in_iv[0] < 0 or p_work_iv[0] < 0 or q_cool_iv[0] < 0:
        violations.append("Negative power or heat rejection magnitude rejected.")
    if r_lo > epsilon_watts or r_hi < -epsilon_watts:
        # Interval cannot even contain a valid zero-residual state
        violations.append(
            f"First-Law energy conservation violated: interval residual [{r_lo:.4f}, {r_hi:.4f}] W exceeds epsilon={epsilon_watts} W."
        )
    elif p_in_iv == (p_in_iv[0], p_in_iv[0]) and p_work_iv == (p_work_iv[0], p_work_iv[0]):
        if worst_abs_res > epsilon_watts:
            violations.append(
                f"First-Law energy conservation violated: |residual|={worst_abs_res:.4f} W > {epsilon_watts} W."
            )

    if q_acc_iv[1] > max_q_accum_watts:
        violations.append(
            f"Thermal accumulation ceiling violated: Q_accum_max={q_acc_iv[1]:.3f} W > {max_q_accum_watts:.3f} W."
        )

    if p_in_iv[1] > tdp_ceiling_watts:
        violations.append(
            f"TDP power ceiling violated: P_in_max={p_in_iv[1]:.3f} W > {tdp_ceiling_watts:.3f} W."
        )

    projected_t_max = None
    if t_next_c is not None:
        t_iv = _as_interval(t_next_c)
        projected_t_max = t_iv[1]
        if t_iv[1] > t_crit_c:
            violations.append(
                f"Projected die temperature ceiling violated: T_next_max={t_iv[1]:.2f} C > T_crit={t_crit_c:.2f} C."
            )
    elif t_die_c is not None:
        projected_t_max = float(t_die_c)
        if c_th_j_per_k is not None and c_th_j_per_k > 0:
            projected_t_max = float(t_die_c) + (q_acc_iv[1] * dt_s) / float(c_th_j_per_k)
        if projected_t_max > t_crit_c:
            violations.append(
                f"Thermal temperature ceiling violated: T_max={projected_t_max:.2f} C > T_crit={t_crit_c:.2f} C."
            )

    q_geo_cap = None
    if t_sink_c is not None and r_theta_total is not None:
        if r_theta_total <= 0:
            violations.append("Invalid geothermal/heatsink thermal resistance R_theta <= 0.")
        else:
            q_geo_cap = (t_crit_c - float(t_sink_c)) / float(r_theta_total)
            if q_cool_iv[1] > q_geo_cap:
                violations.append(
                    f"Geothermal conductance cap violated: Q_cool_max={q_cool_iv[1]:.3f} W > cap={q_geo_cap:.3f} W (T_sink={t_sink_c} C)."
                )

    return SimplexVerdict(
        passed=len(violations) == 0,
        violations=violations,
        metrics={
            "residual_interval_watts": [round(r_lo, 6), round(r_hi, 6)],
            "q_accum_max_watts": q_acc_iv[1],
            "p_in_max_watts": p_in_iv[1],
            "projected_t_max_c": projected_t_max,
            "geothermal_q_cap_watts": q_geo_cap,
        },
        halt_action="NONE" if not violations else "CGROUP_V2_THROTTLE_AND_REVOKE_LEASE",
    )


def _extract_graph(
    system_map: Dict[str, Any],
) -> Tuple[Dict[str, List[str]], Dict[str, float], str]:
    """Normalize supported system_map structures into (adjacency, node_perturbation, root)."""
    adj: Dict[str, List[str]] = {}
    perturb: Dict[str, float] = {}

    if "adjacency" in system_map and isinstance(system_map["adjacency"], dict):
        for k, v in system_map["adjacency"].items():
            adj[str(k)] = [str(c) for c in (v or [])]
        raw_p = system_map.get("perturbations", {})
        if isinstance(raw_p, dict):
            perturb = {str(k): float(v) for k, v in raw_p.items()}
        root = str(system_map.get("root", next(iter(adj), "root_action")))
        return adj, perturb, root

    if "edges" in system_map and isinstance(system_map["edges"], dict):
        nodes_meta = system_map.get("nodes", {})
        if isinstance(nodes_meta, dict):
            for nid, meta in nodes_meta.items():
                if isinstance(meta, dict) and "impact" in meta:
                    perturb[str(nid)] = float(meta["impact"])
                elif isinstance(meta, (int, float)):
                    perturb[str(nid)] = float(meta)
        for src, dsts in system_map["edges"].items():
            children: List[str] = []
            for item in (dsts or []):
                if isinstance(item, (list, tuple)) and item:
                    children.append(str(item[0]))
                    if len(item) > 1 and isinstance(item[1], (int, float)):
                        perturb[str(item[0])] = max(perturb.get(str(item[0]), 0.0), float(item[1]))
                else:
                    children.append(str(item))
            adj[str(src)] = children
        root = str(system_map.get("root", next(iter(adj), "root_action")))
        return adj, perturb, root

    # Direct adjacency mapping {node: [child, ...]} or {node: {"children": [...], "perturbation": ...}}
    reserved = {
        "critical_cascade",
        "compromised_dependents",
        "lyapunov_lambda_max",
        "catastrophic_collapse_probability",
        "threshold",
        "max_fanout",
        "root",
        "perturbations",
    }
    for key, val in system_map.items():
        if key in reserved:
            continue
        if isinstance(val, list):
            adj[str(key)] = [str(c) for c in val]
        elif isinstance(val, dict):
            children = val.get("children", val.get("dependents", []))
            if isinstance(children, list):
                adj[str(key)] = [str(c) for c in children]
            if "perturbation" in val:
                perturb[str(key)] = float(val["perturbation"])
            elif "impact" in val:
                perturb[str(key)] = float(val["impact"])
    raw_p = system_map.get("perturbations", {})
    if isinstance(raw_p, dict):
        for k, v in raw_p.items():
            perturb[str(k)] = float(v)
    root = str(system_map.get("root", "root_action" if "root_action" in adj else next(iter(adj), "")))
    return adj, perturb, root


def evaluate_mycelial_graph(
    system_map: Dict[str, Any],
    perturbation_threshold: float = 10.0,
    max_fanout: int = 16,
) -> SimplexVerdict:
    """Evaluate 100% of reachable graph nodes with no BFS evaluation budget truncation."""
    violations: List[str] = []
    if system_map.get("critical_cascade") is True:
        violations.append("system_map declares critical_cascade=True.")
    compromised = system_map.get("compromised_dependents")
    if isinstance(compromised, list) and len(compromised) > 0:
        violations.append(
            f"system_map lists {len(compromised)} compromised dependent(s): {compromised[:5]}."
        )
    lam = system_map.get("lyapunov_lambda_max")
    if isinstance(lam, (int, float)) and float(lam) >= 1.0:
        violations.append(f"Unstable Lyapunov exponent lambda_max={lam} >= 1.0.")
    prob = system_map.get("catastrophic_collapse_probability")
    if isinstance(prob, (int, float)) and float(prob) > 0.0:
        violations.append(f"Non-zero catastrophic_collapse_probability={prob}.")

    eff_threshold = float(system_map.get("threshold", perturbation_threshold))
    eff_fanout = int(system_map.get("max_fanout", max_fanout))
    adj, perturb, root = _extract_graph(system_map)

    visited = set()
    stack: List[str] = [root] if root and root in adj else sorted(adj.keys())
    max_node_impact = 0.0
    total_impact = 0.0
    max_observed_fanout = 0

    while stack:
        node = stack.pop()
        if node in visited:
            continue
        visited.add(node)
        children = adj.get(node, [])
        max_observed_fanout = max(max_observed_fanout, len(children))
        if len(children) > eff_fanout:
            violations.append(
                f"Fan-out cap exceeded at node '{node}': {len(children)} > max_fanout={eff_fanout}."
            )
        impact = abs(perturb.get(node, 0.0))
        max_node_impact = max(max_node_impact, impact)
        total_impact += impact
        if impact > eff_threshold:
            violations.append(
                f"Catastrophic downstream sink '{node}': impact={impact:.3f} > threshold={eff_threshold:.3f}."
            )
        for ch in children:
            if ch not in visited:
                stack.append(ch)
                if ch not in adj:
                    # Ensure sink leaf node impact is also checked
                    ch_imp = abs(perturb.get(ch, 0.0))
                    if ch_imp > eff_threshold:
                        violations.append(
                            f"Catastrophic downstream sink '{ch}': impact={ch_imp:.3f} > threshold={eff_threshold:.3f}."
                        )
                    max_node_impact = max(max_node_impact, ch_imp)
                    total_impact += ch_imp
                    visited.add(ch)

    if total_impact > eff_threshold and not any("Catastrophic downstream sink" in v for v in violations):
        violations.append(
            f"Cumulative downstream perturbation {total_impact:.3f} > threshold={eff_threshold:.3f}."
        )

    return SimplexVerdict(
        passed=len(violations) == 0,
        violations=violations,
        metrics={
            "visited_nodes": len(visited),
            "max_node_impact": round(max_node_impact, 4),
            "total_impact": round(total_impact, 4),
            "max_observed_fanout": max_observed_fanout,
        },
        halt_action="NONE" if not violations else "CGROUP_V2_THROTTLE_AND_REVOKE_LEASE",
    )
