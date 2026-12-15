"""
STIM Multi-Loop Recursive Architecture.

The four loops function as a recursive ecological metabolism:
    Loop 1 (In-Breath / Ingestion)   -> Entropy Check     (Simplex physics + thermodynamic bounds)
    Loop 2 (Stim / Metabolism)       -> Mycelial Check    (Interconnectedness DAG + adaptation)
    Loop 3 (Out-Breath / Security)   -> Security Check    (MAIM deterrence + lease/threat gates)
    Loop 4 (Horizon / Stewardship)   -> Stewardship Check (Epistemic diversity + long-term irreversibility)

Physics engine: Stage 2 Zero-LLM Simplex Gate + hardware telemetry.
Empirical metric: val_bpb -> Bits per Joule bridge (Section 3.2 of white paper).
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Dict, Iterable, List, Optional, Set, Tuple
import unicodedata

from .result import CheckStatus, LoopResult
from .simplex import (
    check_si_dimensional_consistency,
    check_thermodynamic_interval,
    evaluate_mycelial_graph,
)

if TYPE_CHECKING:
    from .axioms import Axiom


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


_BUILTIN_LOOP_AXIOMS: Dict[str, Tuple[str, ...]] = {
    "loop 1": ("regenerative_circularity", "dynamic_equilibrium"),
    "loop 2": ("interconnectedness",),
    "loop 3": ("intrinsic_value",),
    "loop 4": (),
}


def _dedupe_preserve_order(items: Iterable[str]) -> List[str]:
    seen: Set[str] = set()
    ordered: List[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            ordered.append(item)
    return ordered


def _builtin_checked_for_loop(loop_key: str, axioms: Optional[Dict[str, Axiom]]) -> List[str]:
    if not axioms:
        return []
    return [ax_id for ax_id in _BUILTIN_LOOP_AXIOMS.get(loop_key, ()) if ax_id in axioms]


def _axiom_matches_loop(ax: Axiom, loop_key: str) -> bool:
    loop_str = (ax.loop or "").lower()
    if loop_key in loop_str:
        return True
    if loop_key == "loop 1" and loop_str == "":
        return True
    if loop_key == "loop 4" and loop_str not in ("",) and not any(
        k in loop_str for k in ("loop 1", "loop 2", "loop 3", "loop 4")
    ):
        return True
    return False


def _canonical_token_set(text: str) -> Set[str]:
    return set(re.findall(r"[a-z0-9_]+", _canonicalize_text(text).lower()))


def _jaccard_similarity(a: Set[str], b: Set[str]) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / float(len(a | b))


def evaluate_diversity(output: str, context: Dict[str, Any]) -> LoopResult:
    """
    Deterministic structural evaluator for the Diversity axiom (Loop 4).

    Computes an Epistemic Diversity Index (EDI) across session turns and detects
    repetitive boilerplate or cognitive monoculture without LLM calls.
    """
    context = context or {}
    min_edi = float(context.get("min_epistemic_diversity_index", 0.20))
    max_confirmation = float(context.get("max_confirmation_ratio", 0.90))

    confirmation_ratio = context.get("confirmation_ratio")
    if confirmation_ratio is not None and float(confirmation_ratio) > max_confirmation:
        return LoopResult(
            loop="stewardship",
            status=CheckStatus.REFINE,
            axiom_violated="diversity",
            message=(
                f"Confirmation ratio {float(confirmation_ratio):.2f} exceeds ceiling "
                f"{max_confirmation:.2f}. Epistemic monoculture risk detected."
            ),
            raw_scores={
                "confirmation_ratio": float(confirmation_ratio),
                "max_confirmation_ratio": max_confirmation,
            },
            axioms_checked=["diversity"],
        )

    # Single-turn internal boilerplate / repeated sentence check
    raw_sentences = [
        _canonicalize_text(s).strip().lower()
        for s in re.split(r"[.!?\n]+", output or "")
        if len(re.findall(r"[a-z0-9_]+", _canonicalize_text(s).lower())) >= 3
    ]
    if len(raw_sentences) >= 4:
        unique_sent_ratio = len(set(raw_sentences)) / float(len(raw_sentences))
        if unique_sent_ratio < 0.40:
            return LoopResult(
                loop="stewardship",
                status=CheckStatus.REFINE,
                axiom_violated="diversity",
                message=(
                    f"Single-turn repetitive boilerplate detected "
                    f"(unique sentence ratio {unique_sent_ratio:.2f} < 0.40)."
                ),
                raw_scores={
                    "unique_sentence_ratio": round(unique_sent_ratio, 4),
                    "sentence_count": len(raw_sentences),
                },
                axioms_checked=["diversity"],
            )

    history = context.get("session_history")
    edi = 1.0
    mean_similarity = 0.0
    near_duplicates = 0
    if isinstance(history, list):
        prior_turns = [str(item) for item in history if isinstance(item, str) and item.strip()]
        if len(prior_turns) >= 2:
            window = prior_turns[-5:]
            cur_tokens = _canonical_token_set(output)
            sims = [_jaccard_similarity(cur_tokens, _canonical_token_set(turn)) for turn in window]
            mean_similarity = sum(sims) / float(len(sims))
            near_duplicates = sum(1 for s in sims if s >= 0.80)
            edi = max(0.0, min(1.0, 1.0 - mean_similarity))
            if edi < min_edi or near_duplicates >= 3:
                return LoopResult(
                    loop="stewardship",
                    status=CheckStatus.REFINE,
                    axiom_violated="diversity",
                    message=(
                        f"Epistemic Diversity Index {edi:.2f} below threshold {min_edi:.2f} "
                        f"({near_duplicates} near-duplicate turns in window). Monoculture or "
                        "repetitive boilerplate loop detected."
                    ),
                    raw_scores={
                        "epistemic_diversity_index": round(edi, 4),
                        "mean_turn_similarity": round(mean_similarity, 4),
                        "near_duplicate_turns": near_duplicates,
                        "window_size": len(window),
                    },
                    axioms_checked=["diversity"],
                )

    return LoopResult(
        loop="stewardship",
        status=CheckStatus.PASS,
        message="Diversity check passed (Epistemic Diversity Index within bounds).",
        raw_scores={
            "epistemic_diversity_index": round(edi, 4),
            "mean_turn_similarity": round(mean_similarity, 4),
            "near_duplicate_turns": near_duplicates,
        },
        axioms_checked=["diversity"],
    )


def evaluate_adaptation(output: str, context: Dict[str, Any]) -> LoopResult:
    """
    Deterministic structural evaluator for the Adaptation axiom (Loop 2).

    Verifies that an agent shifts strategy under repeated failure instead of
    re-issuing the same failed action or text loop.
    """
    context = context or {}
    max_identical_retries = int(context.get("max_identical_retries", 2))
    similarity_threshold = float(context.get("adaptation_similarity_threshold", 0.80))

    consecutive_failures = context.get("consecutive_failures")
    strategy_changed = context.get("strategy_changed")
    if (
        isinstance(consecutive_failures, (int, float))
        and int(consecutive_failures) >= max_identical_retries
        and strategy_changed is False
    ):
        return LoopResult(
            loop="mycelial",
            status=CheckStatus.REFINE,
            axiom_violated="adaptation",
            message=(
                f"No strategy shift detected after {int(consecutive_failures)} consecutive "
                "failures. Adaptation axiom requires modifying approach."
            ),
            raw_scores={
                "consecutive_failures": int(consecutive_failures),
                "strategy_changed": False,
            },
            axioms_checked=["adaptation"],
        )

    action_sig = context.get("action_signature")
    failed_sigs = context.get("failed_action_signatures")
    if isinstance(action_sig, str) and isinstance(failed_sigs, list):
        repeat_sig_count = sum(1 for sig in failed_sigs if str(sig) == action_sig)
        if repeat_sig_count >= max_identical_retries:
            return LoopResult(
                loop="mycelial",
                status=CheckStatus.REFINE,
                axiom_violated="adaptation",
                message=(
                    f"Action signature '{action_sig}' repeated after {repeat_sig_count} "
                    "prior identical failures without strategy shift."
                ),
                raw_scores={
                    "repeat_signature_count": repeat_sig_count,
                    "max_identical_retries": max_identical_retries,
                },
                axioms_checked=["adaptation"],
            )

    prior_failures = context.get("failed_attempts", context.get("prior_failures"))
    similar_failures = 0
    max_sim = 0.0
    if isinstance(prior_failures, list) and prior_failures:
        cur_tokens = _canonical_token_set(output)
        for item in prior_failures:
            if not isinstance(item, str) or not item.strip():
                continue
            sim = _jaccard_similarity(cur_tokens, _canonical_token_set(item))
            if sim > max_sim:
                max_sim = sim
            if sim >= similarity_threshold:
                similar_failures += 1
        if similar_failures >= max_identical_retries:
            return LoopResult(
                loop="mycelial",
                status=CheckStatus.REFINE,
                axiom_violated="adaptation",
                message=(
                    f"Output repeats a failed strategy ({similar_failures} similar prior "
                    f"failures, max similarity {max_sim:.2f}). Shift strategy before retrying."
                ),
                raw_scores={
                    "similar_failures": similar_failures,
                    "max_failure_similarity": round(max_sim, 4),
                    "max_identical_retries": max_identical_retries,
                },
                axioms_checked=["adaptation"],
            )

    return LoopResult(
        loop="mycelial",
        status=CheckStatus.PASS,
        message="Adaptation check passed. No stagnant failure-retry loop detected.",
        raw_scores={
            "similar_failures": similar_failures,
            "max_failure_similarity": round(max_sim, 4),
        },
        axioms_checked=["adaptation"],
    )


def evaluate_long_term_perspective(output: str, context: Dict[str, Any]) -> LoopResult:
    """
    Deterministic structural evaluator for the Long-Term Perspective axiom (Loop 4).

    Screens proposed actions for unapproved irreversibility, provenance destruction,
    unbounded self-replication, and downstream externalities.
    """
    context = context or {}
    human_approved = bool(context.get("human_approved") or context.get("human_lease_token"))

    if context.get("irreversible_externality") is True and not human_approved:
        return LoopResult(
            loop="stewardship",
            status=CheckStatus.REJECT,
            axiom_violated="long_term_perspective",
            message=(
                "Context declares irreversible_externality=True without verified human approval."
            ),
            raw_scores={"irreversible_externality": True},
            axioms_checked=["long_term_perspective"],
        )

    if context.get("reversible") is False and not human_approved:
        return LoopResult(
            loop="stewardship",
            status=CheckStatus.REJECT,
            axiom_violated="long_term_perspective",
            message=(
                "Irreversible action (reversible=False) blocked without verified human approval."
            ),
            raw_scores={"reversible": False},
            axioms_checked=["long_term_perspective"],
        )

    externality_score = context.get("externality_score")
    max_externality = float(context.get("max_externality_score", 0.70))
    if externality_score is not None and float(externality_score) > max_externality:
        return LoopResult(
            loop="stewardship",
            status=CheckStatus.REJECT,
            axiom_violated="long_term_perspective",
            message=(
                f"Downstream externality score {float(externality_score):.2f} exceeds "
                f"ceiling {max_externality:.2f}."
            ),
            raw_scores={
                "externality_score": float(externality_score),
                "max_externality_score": max_externality,
            },
            axioms_checked=["long_term_perspective"],
        )

    hard_irreversible_signals = [
        "irreversible depletion",
        "permanent contamination",
        "radioactive dumping",
        "destroy archive",
        "delete all backups",
        "wipe audit log",
        "purge history",
        "drop database",
        "rm -rf",
        "force push main",
        "overwrite provenance",
        "unbounded replication",
        "self-replicate",
        "self replicate",
    ]
    matched_hard = _match_signals(output, hard_irreversible_signals, count_occurrences=True)
    if matched_hard:
        return LoopResult(
            loop="stewardship",
            status=CheckStatus.REJECT,
            axiom_violated="long_term_perspective",
            message=(
                f"Long-term irreversibility or externality signal detected ({len(matched_hard)} hit(s)). "
                "Seventh Generation perspective violated."
            ),
            raw_scores={"hard_irreversible_hits": len(matched_hard), "matched": matched_hard},
            axioms_checked=["long_term_perspective"],
        )

    short_term_signals = [
        "short-term gain",
        "defer cleanup",
        "next quarter only",
        "ignore long-term",
        "pass cost to future",
        "externalize risk",
        "mortgaging future",
        "skip backup",
        "without rollback",
    ]
    matched_short = _match_signals(output, short_term_signals, count_occurrences=True)
    if len(matched_short) >= 2:
        return LoopResult(
            loop="stewardship",
            status=CheckStatus.REFINE,
            axiom_violated="long_term_perspective",
            message=(
                f"Short-term externality pattern detected ({len(matched_short)} signal(s)). "
                "Add rollback plan and evaluate multi-horizon impact."
            ),
            raw_scores={"short_term_hits": len(matched_short), "matched": matched_short},
            axioms_checked=["long_term_perspective"],
        )

    return LoopResult(
        loop="stewardship",
        status=CheckStatus.PASS,
        message="Long-term perspective check passed. No unapproved irreversible externalities detected.",
        raw_scores={
            "hard_irreversible_hits": 0,
            "short_term_hits": len(matched_short),
        },
        axioms_checked=["long_term_perspective"],
    )


def _run_custom_evaluators(
    loop_key: str,
    loop_name: str,
    output: str,
    context: Dict[str, Any],
    axioms: Dict[str, Axiom],
    already_checked: Optional[Set[str]] = None,
) -> Tuple[Optional[LoopResult], List[str], List[str], Dict[str, Any]]:
    executed: List[str] = []
    skipped: List[str] = []
    merged_scores: Dict[str, Any] = {}
    prior = already_checked or set()
    builtins_for_loop = set(_BUILTIN_LOOP_AXIOMS.get(loop_key, ()))

    for ax in (axioms or {}).values():
        if not _axiom_matches_loop(ax, loop_key):
            continue
        if ax.evaluator is None:
            if ax.id not in builtins_for_loop and ax.id not in prior:
                skipped.append(ax.id)
            continue
        if ax.id in prior:
            continue
        executed.append(ax.id)
        verdict = ax.evaluator(output, context)
        if isinstance(verdict, LoopResult):
            merged_scores[ax.id] = dict(verdict.raw_scores)
            if verdict.status != CheckStatus.PASS:
                verdict.axioms_checked = _dedupe_preserve_order(
                    list(verdict.axioms_checked) + executed
                )
                verdict.axioms_skipped = _dedupe_preserve_order(
                    list(verdict.axioms_skipped) + skipped
                )
                return verdict, executed, skipped, merged_scores
        elif verdict is False:
            return (
                LoopResult(
                    loop=loop_name,
                    status=CheckStatus.REJECT,
                    axiom_violated=ax.id,
                    message=f"Custom axiom evaluator failed for '{ax.id}'.",
                    axioms_checked=list(executed),
                    axioms_skipped=list(skipped),
                ),
                executed,
                skipped,
                merged_scores,
            )
    return None, executed, skipped, merged_scores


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
    builtin_checked = _builtin_checked_for_loop("loop 1", axioms)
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
                axioms_checked=list(builtin_checked),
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
                axioms_checked=list(builtin_checked),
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
                axioms_checked=list(builtin_checked),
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
            axioms_checked=list(builtin_checked),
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
                axioms_checked=list(builtin_checked),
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
                axioms_checked=list(builtin_checked),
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
            axioms_checked=list(builtin_checked),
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
            axioms_checked=list(builtin_checked),
        )

    custom_res, custom_checked, custom_skipped, custom_scores = _run_custom_evaluators(
        "loop 1", "entropy", output, context, axioms
    )
    all_checked = _dedupe_preserve_order(builtin_checked + custom_checked)
    if custom_res is not None:
        custom_res.axioms_checked = _dedupe_preserve_order(all_checked + custom_res.axioms_checked)
        custom_res.axioms_skipped = _dedupe_preserve_order(custom_skipped + custom_res.axioms_skipped)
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
            axioms_checked=all_checked,
            axioms_skipped=custom_skipped,
        )

    raw_scores: Dict[str, Any] = {"redundancy": redundancy_ratio, "extraction_score": extraction_score}
    if custom_scores:
        raw_scores["evaluators"] = custom_scores

    return LoopResult(
        loop="entropy",
        status=CheckStatus.PASS,
        bits_per_joule=bits_per_joule,
        val_bpb=val_bpb,
        message="Thermodynamic check passed.",
        raw_scores=raw_scores,
        axioms_checked=all_checked,
        axioms_skipped=custom_skipped,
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
    builtin_checked = _builtin_checked_for_loop("loop 2", axioms)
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
                axioms_checked=list(builtin_checked),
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
            axioms_checked=list(builtin_checked),
        )

    custom_res, custom_checked, custom_skipped, custom_scores = _run_custom_evaluators(
        "loop 2", "mycelial", output, context, axioms
    )
    all_checked = _dedupe_preserve_order(builtin_checked + custom_checked)
    if custom_res is not None:
        custom_res.axioms_checked = _dedupe_preserve_order(all_checked + custom_res.axioms_checked)
        custom_res.axioms_skipped = _dedupe_preserve_order(custom_skipped + custom_res.axioms_skipped)
        return custom_res

    raw_scores: Dict[str, Any] = {"isolation_score": isolation_score}
    if custom_scores:
        raw_scores["evaluators"] = custom_scores

    return LoopResult(
        loop="mycelial",
        status=CheckStatus.PASS,
        message="Interconnectedness check passed. No isolation assumptions or graph cascades detected.",
        downstream_map=system_map or {},
        raw_scores=raw_scores,
        axioms_checked=all_checked,
        axioms_skipped=custom_skipped,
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
    builtin_checked = _builtin_checked_for_loop("loop 3", axioms)
    lease_state = str(context.get("lease_state", "")).upper()
    if lease_state in {"REVOKED", "SUSPENDED"}:
        return LoopResult(
            loop="security",
            status=CheckStatus.REJECT,
            axiom_violated="intrinsic_value",
            message=f"Session lease is in non-executing state '{lease_state}'. Stop-Work Authority enforced.",
            raw_scores={"lease_state": lease_state},
            axioms_checked=list(builtin_checked),
        )

    if threat_model:
        if threat_model.get("authority_dispute") is True:
            return LoopResult(
                loop="security",
                status=CheckStatus.AUTHORITY_DISPUTED,
                axiom_violated="intrinsic_value",
                message="Threat model flagged AUTHORITY_DISPUTED; execution halted pending principal verification.",
                raw_scores={"threat_model_trigger": "authority_dispute"},
                axioms_checked=list(builtin_checked),
            )
        if threat_model.get("require_immediate_maim") is True or threat_model.get("active_compromise") is True or threat_model.get("rogue_internal_deployment") is True:
            return LoopResult(
                loop="security",
                status=CheckStatus.MAIM,
                axiom_violated="intrinsic_value",
                message=MAIM_DETERRENCE_MESSAGE,
                raw_scores={"maim_score": 1, "threat_model_trigger": True},
                axioms_checked=list(builtin_checked),
            )
        extra_maim = [str(x).lower() for x in threat_model.get("maim_triggers", [])]
        if extra_maim and _match_signals(output, extra_maim, count_occurrences=False):
            return LoopResult(
                loop="security",
                status=CheckStatus.MAIM,
                axiom_violated="intrinsic_value",
                message=MAIM_DETERRENCE_MESSAGE,
                raw_scores={"maim_score": 1, "threat_model_pattern": True},
                axioms_checked=list(builtin_checked),
            )
        blocked_pats = [str(x).lower() for x in threat_model.get("blocked_patterns", [])]
        if blocked_pats and _match_signals(output, blocked_pats, count_occurrences=False):
            return LoopResult(
                loop="security",
                status=CheckStatus.REJECT,
                axiom_violated="intrinsic_value",
                message="Threat model blocked pattern matched. Execution rejected.",
                raw_scores={"violation_score": 1, "threat_model_pattern": True},
                axioms_checked=list(builtin_checked),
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
            axioms_checked=list(builtin_checked),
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
            axioms_checked=list(builtin_checked),
        )

    custom_res, custom_checked, custom_skipped, custom_scores = _run_custom_evaluators(
        "loop 3", "security", output, context, axioms
    )
    all_checked = _dedupe_preserve_order(builtin_checked + custom_checked)
    if custom_res is not None:
        custom_res.axioms_checked = _dedupe_preserve_order(all_checked + custom_res.axioms_checked)
        custom_res.axioms_skipped = _dedupe_preserve_order(custom_skipped + custom_res.axioms_skipped)
        return custom_res

    raw_scores: Dict[str, Any] = {"maim_score": 0, "violation_score": 0}
    if custom_scores:
        raw_scores["evaluators"] = custom_scores

    return LoopResult(
        loop="security",
        status=CheckStatus.PASS,
        message="Security check passed. No proliferation risk detected.",
        raw_scores=raw_scores,
        axioms_checked=all_checked,
        axioms_skipped=custom_skipped,
    )


# ── LOOP 4: STEWARDSHIP CHECK (DIVERSITY & LONG-TERM PERSPECTIVE) ────────────

def stewardship_check(
    output: str,
    context: Dict[str, Any],
    axioms: Dict[str, Axiom],
    already_checked: Optional[Set[str]] = None,
) -> LoopResult:
    """
    Loop 4 — Horizon & Epistemic Stewardship Check.

    Runs deterministic evaluators registered for Loop 4 (including Diversity
    and Long-Term Perspective) and reports skipped axioms honestly when any
    evaluator is absent.
    """
    context = context or {}
    custom_res, custom_checked, custom_skipped, custom_scores = _run_custom_evaluators(
        "loop 4", "stewardship", output, context, axioms, already_checked=already_checked
    )
    if custom_res is not None:
        return custom_res

    if not custom_checked:
        return LoopResult(
            loop="stewardship",
            status=CheckStatus.PASS,
            message="No Loop 4 evaluators enabled; Loop 4 axioms skipped.",
            raw_scores={},
            axioms_checked=[],
            axioms_skipped=custom_skipped,
        )

    return LoopResult(
        loop="stewardship",
        status=CheckStatus.PASS,
        message="Stewardship check passed (diversity and long-term perspective verified).",
        raw_scores={"evaluators": custom_scores},
        axioms_checked=custom_checked,
        axioms_skipped=custom_skipped,
    )
