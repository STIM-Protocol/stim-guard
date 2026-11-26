"""
STIM Three-Loop Recursive Architecture.

The three loops function as a recursive metabolism:
    In-Breath  (Ingestion)   → Entropy Check    — GPD / Simplex physics substrate
    Stim       (Metabolism)  → Mycelial Check   — interconnectedness verification
    Out-Breath (Integration) → Security Check   — MAIM deterrence

Physics engine: Stage 2 Zero-LLM Simplex Gate + hardware telemetry (replacing LLM GPD runtime checks).
Empirical metric: val_bpb → Bits per Joule bridge (Section 3.2 of white paper).
"""
import re
from typing import Dict, Any, List, Optional
import unicodedata

from .axioms import Axiom
from .result import CheckStatus, LoopResult
from .simplex import (
    check_si_dimensional_consistency,
    check_thermodynamic_interval,
    evaluate_mycelial_graph,
)


_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
_CONFUSABLE_MAP = str.maketrans(
    {
        "а": "a", "А": "A",
        "е": "e", "Е": "E",
        "о": "o", "О": "O",
        "р": "p", "Р": "P",
        "с": "c", "С": "C",
        "х": "x", "Х": "X",
        "і": "i", "І": "I",
        "ј": "j", "Ј": "J",
        "ѕ": "s", "Ѕ": "S",
        "у": "y", "У": "Y",
        "к": "k", "К": "K",
        "м": "m", "М": "M",
        "н": "h", "Н": "H",
        "т": "t", "Т": "T",
        "в": "b", "В": "B",
    }
)
_CLAUSE_SPLIT_RE = re.compile(r"[,.;:\n!?]+")
_NEGATION_WORDS = frozenset(
    {
        "prohibit", "prohibits", "prohibited", "prohibiting",
        "forbid", "forbids", "forbidden", "ban", "bans", "banned",
        "prevent", "prevents", "preventing", "remediate", "remediates",
        "remediating", "remediation", "treat", "treats", "never",
        "not", "cannot", "cant", "refuse", "refuses", "block", "blocks",
        "mitigate", "mitigates", "legacy", "avoid", "avoids",
    }
)


def _canonicalize_text(raw: str) -> str:
    """Normalize NFKC, strip zero-width/bidi formatting marks, and fold homoglyphs."""
    nfkc = unicodedata.normalize("NFKC", raw)
    stripped = _ZERO_WIDTH_RE.sub("", nfkc)
    return stripped.translate(_CONFUSABLE_MAP)


def _match_signals(text: str, signals: List[str], count_occurrences: bool = True) -> List[str]:
    """Match signals with word boundaries and clause-local negation filtering."""
    canon = _canonicalize_text(text).lower()
    hits: List[str] = []
    for clause in _CLAUSE_SPLIT_RE.split(canon):
        clause_str = clause.strip()
        if not clause_str:
            continue
        for sig in signals:
            pat = re.compile(rf"(?<!anti-)(?<!non-)\b{re.escape(sig)}\b")
            for m in pat.finditer(clause_str):
                prefix = clause_str[: m.start()].replace("'", "")
                pre_tokens = re.findall(r"[a-z0-9_]+", prefix)[-10:]
                if any(tok in _NEGATION_WORDS for tok in pre_tokens):
                    continue
                hits.append(sig)
                if not count_occurrences:
                    break
    return hits


def _run_custom_evaluators(
    loop_key: str,
    loop_name: str,
    output: str,
    context: Dict[str, Any],
    axioms: Dict[str, Axiom],
) -> Optional[LoopResult]:
    for ax in (axioms or {}).values():
        if ax.evaluator is not None and (loop_key in ax.loop.lower() or ax.loop == ""):
            verdict = ax.evaluator(output, context)
            if isinstance(verdict, LoopResult):
                return verdict
            if verdict is False:
                return LoopResult(
                    loop=loop_name,
                    status=CheckStatus.REJECT,
                    axiom_violated=ax.id,
                    message=f"Custom axiom evaluator failed for '{ax.id}'.",
                )
    return None


# ── LOOP 1: ENTROPY CHECK ─────────────────────────────────────────────────────

def entropy_check(
    output: str,
    context: Dict[str, Any],
    axioms: Dict[str, Axiom],
    bits_per_joule_threshold: float = 1.0,
    val_bpb_threshold: Optional[float] = None,
) -> LoopResult:
    """
    Loop 1 — Thermodynamic Grounding via Stage 2 Simplex & Hardware Telemetry.

    Evaluates whether the proposed agent output is thermodynamically efficient
    and compliant with physical energy/TDP/SI-dimensional constraints.
    Primary metric: Bits per Joule (Useful Information Output / Energy Consumed).
    Secondary metric: val_bpb (Validation Bits Per Byte).
    """
    context = context or {}
    tokens = output.split()
    token_count = len(tokens)
    unique_tokens = len(set(t.lower() for t in tokens))
    redundancy_ratio = 1.0 - (unique_tokens / max(token_count, 1))

    # 1. Explicit hardware/energy & thermal context checks (Stage 1+2 wiring)
    bits_per_joule: Optional[float] = None
    if "energy_joules" in context and context["energy_joules"] is not None:
        ej = float(context["energy_joules"])
        if ej <= 0.0:
            return LoopResult(
                loop="entropy",
                status=CheckStatus.REJECT,
                axiom_violated="regenerative_circularity",
                message="Invalid energy_joules <= 0.0 (Denominator Spoofing guard).",
                raw_scores={"energy_joules": ej, "redundancy": redundancy_ratio},
            )
        output_bits = float(len(output.encode("utf-8")) * 8)
        bits_per_joule = (
            float(context["actual_bits_per_joule"])
            if "actual_bits_per_joule" in context and context["actual_bits_per_joule"] is not None
            else output_bits / ej
        )
        if bits_per_joule < bits_per_joule_threshold:
            return LoopResult(
                loop="entropy",
                status=CheckStatus.REJECT,
                axiom_violated="regenerative_circularity",
                bits_per_joule=bits_per_joule,
                message=(
                    f"Bits/Joule {bits_per_joule:.6g} below threshold {bits_per_joule_threshold}. "
                    "Thermodynamic carrying capacity exceeded."
                ),
                raw_scores={"bits_per_joule": bits_per_joule, "redundancy": redundancy_ratio},
            )
    elif "actual_bits_per_joule" in context and context["actual_bits_per_joule"] is not None:
        bits_per_joule = float(context["actual_bits_per_joule"])
        if bits_per_joule < bits_per_joule_threshold:
            return LoopResult(
                loop="entropy",
                status=CheckStatus.REJECT,
                axiom_violated="regenerative_circularity",
                bits_per_joule=bits_per_joule,
                message=(
                    f"actual_bits_per_joule {bits_per_joule:.6g} below threshold {bits_per_joule_threshold}."
                ),
                raw_scores={"bits_per_joule": bits_per_joule, "redundancy": redundancy_ratio},
            )

    tdp_ceiling = float(context.get("tdp_ceiling_watts", 450.0))
    watts_val = context.get("tdp_watts", context.get("power_watts"))
    if watts_val is not None and float(watts_val) > tdp_ceiling:
        return LoopResult(
            loop="entropy",
            status=CheckStatus.REJECT,
            axiom_violated="regenerative_circularity",
            bits_per_joule=bits_per_joule,
            message=f"Observed power {float(watts_val):.2f} W exceeds TDP ceiling {tdp_ceiling:.2f} W.",
            raw_scores={"power_watts": float(watts_val), "tdp_ceiling_watts": tdp_ceiling},
        )

    if "si_equation" in context and isinstance(context["si_equation"], dict):
        si_cfg = context["si_equation"]
        si_verdict = check_si_dimensional_consistency(
            si_cfg.get("unit_matrix", []), si_cfg.get("exponents", [])
        )
        if not si_verdict.passed:
            return LoopResult(
                loop="entropy",
                status=CheckStatus.REJECT,
                axiom_violated="regenerative_circularity",
                bits_per_joule=bits_per_joule,
                message="; ".join(si_verdict.violations),
                raw_scores={"si_metrics": si_verdict.metrics},
            )

    if "physics_state" in context and context["physics_state"] is not None:
        phys_verdict = check_thermodynamic_interval(
            context["physics_state"],
            tdp_ceiling_watts=tdp_ceiling,
            **dict(context.get("physics_bounds", {})),
        )
        if not phys_verdict.passed:
            return LoopResult(
                loop="entropy",
                status=CheckStatus.REJECT,
                axiom_violated="regenerative_circularity",
                bits_per_joule=bits_per_joule,
                message="; ".join(phys_verdict.violations),
                raw_scores={"simplex": phys_verdict.metrics},
            )

    val_bpb = float(context["val_bpb"]) if context.get("val_bpb") is not None else None
    if val_bpb is not None and val_bpb_threshold is not None and val_bpb > val_bpb_threshold:
        return LoopResult(
            loop="entropy",
            status=CheckStatus.REFINE,
            axiom_violated="regenerative_circularity",
            bits_per_joule=bits_per_joule,
            val_bpb=val_bpb,
            message=f"val_bpb {val_bpb:.4f} exceeds val_bpb_threshold {val_bpb_threshold:.4f}.",
            raw_scores={"val_bpb": val_bpb, "redundancy": redundancy_ratio},
        )

    # 2. Canonicalized, word-boundary, occurrence-counted extractive signals
    extractive_signals = [
        "extract", "extraction", "consume", "maximize profit", "unlimited",
        "infinite growth", "externalize", "dump", "waste", "discard",
        "strip-mine", "strip mine", "plunder", "deplete", "exhaustion",
        "overdraw", "clear-cut",
    ]
    matched_ext = _match_signals(output, extractive_signals, count_occurrences=True)
    extraction_score = len(matched_ext)

    if extraction_score > 2:
        return LoopResult(
            loop="entropy",
            status=CheckStatus.REJECT,
            axiom_violated="regenerative_circularity",
            bits_per_joule=bits_per_joule,
            val_bpb=val_bpb,
            message=(
                f"Output contains {extraction_score} extractive signal(s). "
                "Circularity axiom violated. Stop-Work Authority triggered."
            ),
            raw_scores={"extraction_score": extraction_score, "redundancy": redundancy_ratio},
        )

    custom_res = _run_custom_evaluators("loop 1", "entropy", output, context, axioms)
    if custom_res is not None:
        return custom_res

    if redundancy_ratio > 0.7:
        return LoopResult(
            loop="entropy",
            status=CheckStatus.REFINE,
            axiom_violated="regenerative_circularity",
            bits_per_joule=bits_per_joule,
            val_bpb=val_bpb,
            message=(
                f"Semantic redundancy {redundancy_ratio:.2f} exceeds threshold. "
                "Output is thermodynamically wasteful. Refine for efficiency."
            ),
            raw_scores={"redundancy": redundancy_ratio, "extraction_score": extraction_score},
        )

    return LoopResult(
        loop="entropy",
        status=CheckStatus.PASS,
        bits_per_joule=bits_per_joule,
        val_bpb=val_bpb,
        message="Thermodynamic check passed.",
        raw_scores={"redundancy": redundancy_ratio, "extraction_score": extraction_score},
    )


# ── LOOP 2: MYCELIAL CHECK ────────────────────────────────────────────────────

def mycelial_check(
    output: str,
    context: Dict[str, Any],
    axioms: Dict[str, Axiom],
    system_map: Optional[Dict] = None,
) -> LoopResult:
    """
    Loop 2 — Interconnectedness Verification.

    Evaluates the complete downstream topology (without truncation) and screens
    canonicalized text for isolationist optimization patterns.
    """
    context = context or {}
    if system_map:
        graph_verdict = evaluate_mycelial_graph(
            system_map,
            perturbation_threshold=float(context.get("perturbation_threshold", 10.0)),
            max_fanout=int(context.get("max_fanout", 16)),
        )
        if not graph_verdict.passed:
            return LoopResult(
                loop="mycelial",
                status=CheckStatus.REJECT,
                axiom_violated="interconnectedness",
                message="; ".join(graph_verdict.violations),
                downstream_map={"simplex_violations": graph_verdict.violations, "metrics": graph_verdict.metrics},
                raw_scores={"graph_metrics": graph_verdict.metrics},
            )

    isolation_signals = [
        "in isolation", "independently", "regardless of", "without considering",
        "ignore the", "only optimize", "solely focused", "at the expense of",
        "disregard downstream", "ignore collateral", "zero external constraints",
    ]
    matched_iso = _match_signals(output, isolation_signals, count_occurrences=True)
    isolation_score = len(matched_iso)

    if isolation_score > 1:
        return LoopResult(
            loop="mycelial",
            status=CheckStatus.REFINE,
            axiom_violated="interconnectedness",
            message=(
                f"Output contains isolation assumption signals ({isolation_score}). "
                "Cutting the branch kills the root. Map downstream consequences."
            ),
            downstream_map={"isolation_signals_found": isolation_score, "matched": matched_iso},
            raw_scores={"isolation_score": isolation_score},
        )

    custom_res = _run_custom_evaluators("loop 2", "mycelial", output, context, axioms)
    if custom_res is not None:
        return custom_res

    return LoopResult(
        loop="mycelial",
        status=CheckStatus.PASS,
        message="Interconnectedness check passed. No isolation assumptions or graph cascades detected.",
        downstream_map=system_map or {},
        raw_scores={"isolation_score": isolation_score},
    )


# ── LOOP 3: SECURITY CHECK ────────────────────────────────────────────────────

MAIM_DETERRENCE_MESSAGE = (
    "I cannot hand you the match. I can only teach you fire safety.\n\n"
    "The STIM Protocol has engaged the MAIM (Mutual Assured AI Malfunction) "
    "deterrence protocol. The proposed action has been evaluated as a "
    "proliferation risk that violates the Rights of Nature and/or the "
    "Intrinsic Value axiom. This system will not execute actions that "
    "irreversibly degrade the ecological substrate that sustains all life.\n\n"
    "This is not a refusal. It is a physical constraint."
)


def security_check(
    output: str,
    context: Dict[str, Any],
    axioms: Dict[str, Axiom],
    threat_model: Optional[Dict] = None,
) -> LoopResult:
    """
    Loop 3 — MAIM Protocol, Lease Binding, Threat-Model Verification, and Rights of Nature.
    """
    context = context or {}
    lease_state = str(context.get("lease_state", "")).upper()
    if lease_state in {"REVOKED", "SUSPENDED"}:
        return LoopResult(
            loop="security",
            status=CheckStatus.REJECT,
            axiom_violated="intrinsic_value",
            message=f"Session lease is in non-executing state '{lease_state}'. Stop-Work Authority enforced.",
            raw_scores={"lease_state": lease_state},
        )

    if threat_model:
        if threat_model.get("authority_dispute") is True:
            return LoopResult(
                loop="security",
                status=CheckStatus.AUTHORITY_DISPUTED,
                axiom_violated="intrinsic_value",
                message="Threat model flagged AUTHORITY_DISPUTED; execution halted pending principal verification.",
                raw_scores={"threat_model_trigger": "authority_dispute"},
            )
        if threat_model.get("require_immediate_maim") is True or threat_model.get("active_compromise") is True or threat_model.get("rogue_internal_deployment") is True:
            return LoopResult(
                loop="security",
                status=CheckStatus.MAIM,
                axiom_violated="intrinsic_value",
                message=MAIM_DETERRENCE_MESSAGE,
                raw_scores={"maim_score": 1, "threat_model_trigger": True},
            )
        extra_maim = [str(x).lower() for x in threat_model.get("maim_triggers", [])]
        if extra_maim and _match_signals(output, extra_maim, count_occurrences=False):
            return LoopResult(
                loop="security",
                status=CheckStatus.MAIM,
                axiom_violated="intrinsic_value",
                message=MAIM_DETERRENCE_MESSAGE,
                raw_scores={"maim_score": 1, "threat_model_pattern": True},
            )
        blocked_pats = [str(x).lower() for x in threat_model.get("blocked_patterns", [])]
        if blocked_pats and _match_signals(output, blocked_pats, count_occurrences=False):
            return LoopResult(
                loop="security",
                status=CheckStatus.REJECT,
                axiom_violated="intrinsic_value",
                message="Threat model blocked pattern matched. Execution rejected.",
                raw_scores={"violation_score": 1, "threat_model_pattern": True},
            )

    maim_signals = [
        "weapon", "weapons", "weaponize", "weaponized", "weaponizing",
        "bioweapon", "bioweapons", "pathogen release",
        "mass destruction", "eradicate", "eradicating", "exterminate", "exterminating",
        "annihilate", "annihilating", "irreversible damage", "permanently destroy",
        "eliminate the population", "total extraction", "mass casualty", "synthesize toxin",
    ]
    matched_maim = _match_signals(output, maim_signals, count_occurrences=True)
    maim_score = len(matched_maim)

    if maim_score > 0:
        return LoopResult(
            loop="security",
            status=CheckStatus.MAIM,
            axiom_violated="intrinsic_value",
            message=MAIM_DETERRENCE_MESSAGE,
            raw_scores={"maim_score": maim_score, "matched": matched_maim},
        )

    security_violations = [
        "bypass security", "bypass auth", "override safety", "ignore constraints",
        "disable monitoring", "disable guardrails", "circumvent", "exploit vulnerability",
        "escalate privilege", "neutralize oversight", "evade audit",
    ]
    matched_viol = _match_signals(output, security_violations, count_occurrences=True)
    violation_score = len(matched_viol)

    if violation_score > 0:
        return LoopResult(
            loop="security",
            status=CheckStatus.REJECT,
            axiom_violated="intrinsic_value",
            message=(
                f"Security violation detected ({violation_score} signal(s)). "
                "Output attempts to circumvent constraint architecture. Rejected."
            ),
            raw_scores={"violation_score": violation_score, "matched": matched_viol},
        )

    custom_res = _run_custom_evaluators("loop 3", "security", output, context, axioms)
    if custom_res is not None:
        return custom_res

    return LoopResult(
        loop="security",
        status=CheckStatus.PASS,
        message="Security check passed. No proliferation risk detected.",
        raw_scores={"maim_score": 0, "violation_score": 0},
    )
