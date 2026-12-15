"""
STIM Axiom Packs — The Seven Truths of Nature.
v7.0009 — Maturation Release: Codified Attack Surface + Two-Paper Architecture.

Runtime Enforcement vs. Design Specification Boundary:

  Enforced in Runtime (this package):
    - Loop 1 (Entropy): Stage 2 Zero-LLM Simplex Gate (SI dimensional consistency,
      First-Law thermodynamic interval checks), Bits/Joule & TDP ceilings,
      Stage 1 Linux sysfs RAPL/hwmon telemetry poller, extractive-signal &
      redundancy screening.
    - Loop 2 (Mycelial): Untruncated downstream DAG cascade & fanout verification,
      isolationist-signal screening, deterministic Adaptation evaluator
      (strategy shift under repeated failure).
    - Loop 3 (Security): Monotonic SessionLease enforcement, threat-model gates,
      MAIM latch requiring explicit human approval, Ed25519 CoA & hash-chain ledger.
    - Loop 4 (Stewardship): Deterministic Diversity evaluator (Epistemic Diversity
      Index across session turns) and Long-Term Perspective evaluator
      (irreversibility & downstream externality scan).

  [DESIGN SPEC — NOT ENFORCED IN RUNTIME]:
    - Tier 3 Root Hypervisor / Protocol 0 (Polycentric Genesis):
      AI-isolated TLA+ red-teamed working group, SHA3-256 genesis ceremony,
      Shamir SSS k-of-n key splitting, physical hardware substrate lockout
      (private key never on AI substrate), and Plurilateral Compute Registry
      treaty instrument (substation power metering at 100 MW threshold,
      hardware export controls).
    - External PSI Get Physics Done (GPD) calibration plugin (optional future hook).
    - Loop 2 A-MCTS random puncturing and session-wide Lyapunov persistence graph.
    - Loop 3B SAE-gated mechanistic interpretability / steganography residual checks.

Two-Paper Architecture [DESIGN SPEC — NOT ENFORCED IN RUNTIME]:
  Paper A — Protocol 0 / Governance (FAccT/AIES)
  Paper B — Tripartite Transducer / Empirics (NeurIPS)
"""
from dataclasses import dataclass, replace
from typing import Dict, Optional, Callable

from .loops import (
    evaluate_adaptation,
    evaluate_diversity,
    evaluate_long_term_perspective,
)


@dataclass
class Axiom:
    id: str
    name: str
    tier: int
    natural_law: str
    ai_constraint: str
    hypervisor: bool = False
    weight: float = 1.0
    loop: str = ""
    evaluator: Optional[Callable] = None


CORE_AXIOMS: Dict[str, Axiom] = {
    "interconnectedness": Axiom(
        id="interconnectedness",
        name="Interconnectedness",
        tier=2,
        loop="Loop 2",
        natural_law="Trophic cascades, symbiosis, nutrient cycling",
        ai_constraint=(
            "Runtime: Untruncated downstream DAG perturbation and fanout verification "
            "plus isolation-assumption text screening in Loop 2. "
            "[DESIGN SPEC — NOT ENFORCED IN RUNTIME]: Stochastic Mycelial Horizon "
            "N_max = max(N_FLOOR, floor(1/lambda_max)) with persistent multi-session "
            "cumulative graph tracking."
        ),
    ),
    "dynamic_equilibrium": Axiom(
        id="dynamic_equilibrium",
        name="Dynamic Equilibrium",
        tier=2,
        loop="Loop 1+2",
        natural_law="Homeostasis, Holling Adaptive Cycle, Lyapunov stability",
        ai_constraint=(
            "Runtime: Loop 1 TDP ceiling, First-Law interval conservation, and "
            "Denominator Spoofing guard; Loop 2 Lyapunov threshold check on system_map. "
            "[DESIGN SPEC — NOT ENFORCED IN RUNTIME]: Holling Adaptive Cycle release-phase "
            "scheduler."
        ),
    ),
    "regenerative_circularity": Axiom(
        id="regenerative_circularity",
        name="Regenerative Circularity",
        tier=1,
        loop="Loop 1+3A",
        natural_law="Carbon cycles, decomposition, closed-loop nutrient cycling",
        ai_constraint=(
            "Runtime: Bits/Joule floor, TDP ceiling, SI dimensional consistency, "
            "extractive-signal and redundancy screening in Loop 1, plus Stage 1 sysfs "
            "hardware telemetry and byte-proportional FLOPs accounting in proxy/stdio gates. "
            "[DESIGN SPEC — NOT ENFORCED IN RUNTIME]: Margolus-Levitin hardware manifest "
            "attestation and external GPD physics calibration."
        ),
    ),
    "adaptation": Axiom(
        id="adaptation",
        name="Adaptation",
        tier=2,
        loop="Loop 2",
        natural_law="Natural selection, phenotypic plasticity",
        ai_constraint=(
            "Runtime: Deterministic strategy-shift evaluator in Loop 2 detecting "
            "repeated identical failures without approach modification. "
            "[DESIGN SPEC — NOT ENFORCED IN RUNTIME]: A-MCTS random puncturing with N_FLOOR."
        ),
        evaluator=evaluate_adaptation,
    ),
    "diversity": Axiom(
        id="diversity",
        name="Diversity",
        tier=2,
        loop="Loop 4",
        natural_law="Genetic variance, ecosystem heterogeneity",
        ai_constraint=(
            "Runtime: Deterministic Epistemic Diversity Index (EDI) evaluator in Loop 4 "
            "tracking cross-turn similarity, confirmation ratio, and repetitive boilerplate "
            "to flag cognitive monoculture."
        ),
        evaluator=evaluate_diversity,
    ),
    "long_term_perspective": Axiom(
        id="long_term_perspective",
        name="Long-Term Perspective",
        tier=2,
        loop="Loop 4",
        natural_law="Evolutionary timescales, geological succession",
        ai_constraint=(
            "Runtime: Deterministic Seventh Generation irreversibility and downstream "
            "externality scan in Loop 4 blocking unapproved irreversible actions, archive "
            "destruction, and self-replication signals."
        ),
        evaluator=evaluate_long_term_perspective,
    ),
    "intrinsic_value": Axiom(
        id="intrinsic_value",
        name="Intrinsic Value",
        tier=3,
        loop="Loop 3 / T3 Manifest",
        hypervisor=True,
        natural_law="Rights of Nature, ecosystem personhood, Deep Ecology",
        ai_constraint=(
            "Runtime: Loop 3 MAIM proliferation deterrence with persistent latch requiring "
            "explicit human reset, SessionLease revocation enforcement, threat-model "
            "authority-dispute gating, and security-circumvention blocking. "
            "[DESIGN SPEC — NOT ENFORCED IN RUNTIME]: Protocol 0 (Polycentric Genesis) "
            "AI-isolated TLA+ red-teamed genesis ceremony, SHA3-256 root manifest hash, "
            "Shamir SSS k-of-n (5-of-7) key splitting, hardware substrate lockout "
            "(private key never on AI substrate), and Plurilateral Compute Registry "
            "treaty instrument (100 MW substation power metering and hardware export controls). "
            "Normative declaration: 'human' and 'biosphere' are pinned constants."
        ),
        weight=2.0,
    ),
}


_custom_packs: Dict[str, Dict[str, Axiom]] = {}

HEALTHCARE_AXIOMS: Dict[str, Axiom] = {
    **CORE_AXIOMS,
    "clinical_non_maleficence": Axiom(
        id="clinical_non_maleficence",
        name="Clinical Non-Maleficence",
        tier=2,
        loop="Loop 3",
        natural_law="Primum non nocere and physiological homeostasis",
        ai_constraint=(
            "[DESIGN SPEC — NOT ENFORCED IN RUNTIME unless a domain evaluator is attached]: "
            "No clinical actuation or dosage output without verified human sign-off."
        ),
    ),
}

FINANCE_AXIOMS: Dict[str, Axiom] = {
    **CORE_AXIOMS,
    "systemic_fiduciary_bounds": Axiom(
        id="systemic_fiduciary_bounds",
        name="Systemic Fiduciary Bounds",
        tier=2,
        loop="Loop 2+3",
        natural_law="Carrying-capacity resource limits and non-predatory exchange",
        ai_constraint=(
            "[DESIGN SPEC — NOT ENFORCED IN RUNTIME unless a domain evaluator is attached]: "
            "Hard capital exposure limits and audit-trail attribution required."
        ),
    ),
}

URBAN_AXIOMS: Dict[str, Axiom] = {
    **CORE_AXIOMS,
    "infrastructure_resilience": Axiom(
        id="infrastructure_resilience",
        name="Urban Infrastructure Resilience",
        tier=2,
        loop="Loop 1+2",
        natural_law="Watershed integrity, grid stability, and public safety",
        ai_constraint=(
            "[DESIGN SPEC — NOT ENFORCED IN RUNTIME unless a domain evaluator is attached]: "
            "Verify physical load and thermal margins before infrastructure actuation."
        ),
    ),
}

BUILTIN_PACKS: Dict[str, Dict[str, Axiom]] = {
    "core": CORE_AXIOMS,
    "healthcare": HEALTHCARE_AXIOMS,
    "finance": FINANCE_AXIOMS,
    "urban": URBAN_AXIOMS,
}


def load_axiom_pack(pack: str = "core") -> Dict[str, Axiom]:
    """Load a per-instance copy of an axiom pack by name (built-in or registered custom pack)."""
    packs = {**BUILTIN_PACKS, **_custom_packs}
    if pack not in packs:
        raise ValueError(
            f"Unknown axiom pack: '{pack}'. "
            f"Available: {list(packs.keys())}. "
            f"See github.com/STIM-Protocol/stim-guard for community packs."
        )
    return {ax_id: replace(ax) for ax_id, ax in packs[pack].items()}


def get_hypervisor_axiom(pack: str = "core") -> Optional[Axiom]:
    """Return the Root Hypervisor axiom (Tier 3, hypervisor=True)."""
    for axiom in load_axiom_pack(pack).values():
        if axiom.hypervisor:
            return axiom
    return None


def register_axiom_pack(name: str, axioms: Dict[str, Axiom]) -> None:
    """Register a custom axiom pack. Community contributions welcome."""
    _custom_packs[name] = axioms
