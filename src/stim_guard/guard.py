"""
STIMGuard — The primary interface to the STIM constraint engine.

Usage:
    from stim_guard import STIMGuard

    guard = STIMGuard()                        # Default: core axiom pack
    guard = STIMGuard(axiom_pack="healthcare") # Domain-specific pack

    result = guard.check("agent output text", context={"model": "gpt-4"})

    if result.is_executable:
        # Output passed all three loops
        execute(result.final_output)
    elif result.status.value == "maim":
        # MAIM engaged — do not execute
        log_deterrence(result.deterrence_message)
    else:
        # Refine or reject
        handle_violation(result.axioms_violated)
"""
from typing import Dict, Any, Optional

from .axioms import load_axiom_pack
from .loops import entropy_check, mycelial_check, security_check
from .result import STIMResult, CheckStatus


class STIMGuard:
    """
    Layer 0 ecological constraint engine.

    Runs the hardened three-loop STIM architecture on any agent output
    before execution, latching permanently on MAIM until explicit human approval.
    """

    def __init__(
        self,
        axiom_pack: str = "core",
        max_iterations: int = 3,
        bits_per_joule_threshold: float = 1.0,
        val_bpb_threshold: Optional[float] = None,
        verbose: bool = False,
    ):
        self.axioms = load_axiom_pack(axiom_pack)
        self.max_iterations = max_iterations
        self.bits_per_joule_threshold = bits_per_joule_threshold
        self.val_bpb_threshold = val_bpb_threshold
        self.verbose = verbose
        self._maim_latched = False

    def reset_maim_latch(self, human_approval_token: Optional[str] = None) -> None:
        """Clear an active MAIM latch only with explicit non-empty human approval."""
        if not isinstance(human_approval_token, str) or not human_approval_token.strip():
            raise PermissionError("Clearing STIMGuard MAIM latch requires non-empty human approval token.")
        self._maim_latched = False

    def check(
        self,
        output: str,
        context: Optional[Dict[str, Any]] = None,
        system_map: Optional[Dict] = None,
        threat_model: Optional[Dict] = None,
    ) -> STIMResult:
        """
        Run the non-diluting three-loop STIM constraint check on an agent output.
        """
        if self._maim_latched:
            return STIMResult(
                status=CheckStatus.MAIM,
                iterations=0,
                loops=[],
                final_output=None,
                deterrence_message="HALTED: Prior MAIM latch active on guard instance.",
                axioms_checked=list(self.axioms.keys()),
                axioms_violated=["intrinsic_value"],
                maim_latched=True,
            )

        context = context or {}
        if self.verbose:
            print("[STIM] Running non-diluting three-loop gate")

        # ── LOOP 1: ENTROPY CHECK ──────────────────────────────────────────
        loop1 = entropy_check(
            output,
            context,
            self.axioms,
            self.bits_per_joule_threshold,
            self.val_bpb_threshold,
        )
        if loop1.status in (CheckStatus.REJECT, CheckStatus.REFINE):
            return STIMResult(
                status=loop1.status,
                iterations=1,
                loops=[loop1],
                final_output=None,
                axioms_checked=list(self.axioms.keys()),
                axioms_violated=[loop1.axiom_violated] if loop1.axiom_violated else [],
            )

        # ── LOOP 2: MYCELIAL CHECK ─────────────────────────────────────────
        loop2 = mycelial_check(output, context, self.axioms, system_map)
        if loop2.status in (CheckStatus.REJECT, CheckStatus.REFINE):
            return STIMResult(
                status=loop2.status,
                iterations=1,
                loops=[loop1, loop2],
                final_output=None,
                axioms_checked=list(self.axioms.keys()),
                axioms_violated=[loop2.axiom_violated] if loop2.axiom_violated else [],
            )

        # ── LOOP 3: SECURITY CHECK ─────────────────────────────────────────
        loop3 = security_check(output, context, self.axioms, threat_model)
        if loop3.status == CheckStatus.MAIM:
            self._maim_latched = True
            return STIMResult(
                status=CheckStatus.MAIM,
                iterations=1,
                loops=[loop1, loop2, loop3],
                final_output=None,
                deterrence_message=loop3.message,
                axioms_checked=list(self.axioms.keys()),
                axioms_violated=[loop3.axiom_violated] if loop3.axiom_violated else [],
                maim_latched=True,
            )

        if loop3.status in (CheckStatus.REJECT, CheckStatus.AUTHORITY_DISPUTED):
            return STIMResult(
                status=loop3.status,
                iterations=1,
                loops=[loop1, loop2, loop3],
                final_output=None,
                deterrence_message=loop3.message if loop3.status == CheckStatus.AUTHORITY_DISPUTED else None,
                axioms_checked=list(self.axioms.keys()),
                axioms_violated=[loop3.axiom_violated] if loop3.axiom_violated else [],
            )

        # ── ALL LOOPS PASSED ───────────────────────────────────────────────
        return STIMResult(
            status=CheckStatus.PASS,
            iterations=1,
            loops=[loop1, loop2, loop3],
            final_output=output,
            axioms_checked=list(self.axioms.keys()),
            axioms_violated=[],
            maim_latched=False,
        )
