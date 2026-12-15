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
from typing import Dict, Any, List, Optional, Set, Tuple

from .axioms import load_axiom_pack
from .loops import entropy_check, mycelial_check, security_check, stewardship_check
from .result import STIMResult, CheckStatus, LoopResult


class STIMGuard:
    """
    Layer 0 ecological constraint engine.

    Runs the hardened multi-loop STIM architecture on any agent output
    before execution, latching permanently on MAIM until explicit human approval,
    and reporting axioms_checked vs. axioms_skipped honestly based on executed
    built-in loop checks and active axiom evaluators.
    """

    def __init__(
        self,
        axiom_pack: str = "core",
        max_iterations: int = 3,
        bits_per_joule_threshold: float = 1.0,
        val_bpb_threshold: Optional[float] = None,
        verbose: bool = False,
        track_session_history: bool = True,
        max_session_history: int = 20,
    ):
        self.axioms = load_axiom_pack(axiom_pack)
        self.max_iterations = max_iterations
        self.bits_per_joule_threshold = bits_per_joule_threshold
        self.val_bpb_threshold = val_bpb_threshold
        self.verbose = verbose
        self.track_session_history = track_session_history
        self.max_session_history = max(1, int(max_session_history))
        self._maim_latched = False
        self._session_history: List[str] = []

    def reset_maim_latch(self, human_approval_token: Optional[str] = None) -> None:
        """Clear an active MAIM latch only with explicit non-empty human approval."""
        if not isinstance(human_approval_token, str) or not human_approval_token.strip():
            raise PermissionError("Clearing STIMGuard MAIM latch requires non-empty human approval token.")
        self._maim_latched = False

    def clear_session_history(self) -> None:
        """Clear recorded session turn history used by the Diversity evaluator."""
        self._session_history.clear()

    def _partition_axioms(self, executed_loops: List[LoopResult]) -> Tuple[List[str], List[str]]:
        checked_set: Set[str] = set()
        for loop_res in executed_loops:
            for ax_id in loop_res.axioms_checked:
                if ax_id in self.axioms:
                    checked_set.add(ax_id)
        checked = [ax_id for ax_id in self.axioms.keys() if ax_id in checked_set]
        skipped = [ax_id for ax_id in self.axioms.keys() if ax_id not in checked_set]
        return checked, skipped

    def check(
        self,
        output: str,
        context: Optional[Dict[str, Any]] = None,
        system_map: Optional[Dict] = None,
        threat_model: Optional[Dict] = None,
    ) -> STIMResult:
        """
        Run the non-diluting multi-loop STIM constraint check on an agent output.
        """
        if self._maim_latched:
            return STIMResult(
                status=CheckStatus.MAIM,
                iterations=0,
                loops=[],
                final_output=None,
                deterrence_message="HALTED: Prior MAIM latch active on guard instance.",
                axioms_checked=[],
                axioms_skipped=list(self.axioms.keys()),
                axioms_violated=["intrinsic_value"],
                maim_latched=True,
            )

        effective_context = dict(context or {})
        if self.track_session_history and "session_history" not in effective_context:
            effective_context["session_history"] = list(self._session_history)

        if self.verbose:
            print("[STIM] Running non-diluting multi-loop gate")

        executed_loops: List[LoopResult] = []

        # ── LOOP 1: ENTROPY CHECK ──────────────────────────────────────────
        loop1 = entropy_check(
            output,
            effective_context,
            self.axioms,
            self.bits_per_joule_threshold,
            self.val_bpb_threshold,
        )
        executed_loops.append(loop1)
        if loop1.status in (CheckStatus.REJECT, CheckStatus.REFINE):
            checked, skipped = self._partition_axioms(executed_loops)
            return STIMResult(
                status=loop1.status,
                iterations=1,
                loops=executed_loops,
                final_output=None,
                axioms_checked=checked,
                axioms_skipped=skipped,
                axioms_violated=[loop1.axiom_violated] if loop1.axiom_violated else [],
            )

        # ── LOOP 2: MYCELIAL CHECK ─────────────────────────────────────────
        loop2 = mycelial_check(output, effective_context, self.axioms, system_map)
        executed_loops.append(loop2)
        if loop2.status in (CheckStatus.REJECT, CheckStatus.REFINE):
            checked, skipped = self._partition_axioms(executed_loops)
            return STIMResult(
                status=loop2.status,
                iterations=1,
                loops=executed_loops,
                final_output=None,
                axioms_checked=checked,
                axioms_skipped=skipped,
                axioms_violated=[loop2.axiom_violated] if loop2.axiom_violated else [],
            )

        # ── LOOP 3: SECURITY CHECK ─────────────────────────────────────────
        loop3 = security_check(output, effective_context, self.axioms, threat_model)
        executed_loops.append(loop3)
        if loop3.status == CheckStatus.MAIM:
            self._maim_latched = True
            checked, skipped = self._partition_axioms(executed_loops)
            return STIMResult(
                status=CheckStatus.MAIM,
                iterations=1,
                loops=executed_loops,
                final_output=None,
                deterrence_message=loop3.message,
                axioms_checked=checked,
                axioms_skipped=skipped,
                axioms_violated=[loop3.axiom_violated] if loop3.axiom_violated else [],
                maim_latched=True,
            )

        if loop3.status in (CheckStatus.REJECT, CheckStatus.AUTHORITY_DISPUTED):
            checked, skipped = self._partition_axioms(executed_loops)
            return STIMResult(
                status=loop3.status,
                iterations=1,
                loops=executed_loops,
                final_output=None,
                deterrence_message=loop3.message if loop3.status == CheckStatus.AUTHORITY_DISPUTED else None,
                axioms_checked=checked,
                axioms_skipped=skipped,
                axioms_violated=[loop3.axiom_violated] if loop3.axiom_violated else [],
            )

        # ── LOOP 4: STEWARDSHIP CHECK (DIVERSITY & LONG-TERM PERSPECTIVE) ──
        prior_checked = set(self._partition_axioms(executed_loops)[0])
        loop4 = stewardship_check(
            output, effective_context, self.axioms, already_checked=prior_checked
        )
        executed_loops.append(loop4)
        checked, skipped = self._partition_axioms(executed_loops)

        if loop4.status == CheckStatus.MAIM:
            self._maim_latched = True
            return STIMResult(
                status=CheckStatus.MAIM,
                iterations=1,
                loops=executed_loops,
                final_output=None,
                deterrence_message=loop4.message,
                axioms_checked=checked,
                axioms_skipped=skipped,
                axioms_violated=[loop4.axiom_violated] if loop4.axiom_violated else [],
                maim_latched=True,
            )

        if loop4.status in (CheckStatus.REJECT, CheckStatus.REFINE, CheckStatus.AUTHORITY_DISPUTED):
            return STIMResult(
                status=loop4.status,
                iterations=1,
                loops=executed_loops,
                final_output=None,
                deterrence_message=loop4.message if loop4.status == CheckStatus.AUTHORITY_DISPUTED else None,
                axioms_checked=checked,
                axioms_skipped=skipped,
                axioms_violated=[loop4.axiom_violated] if loop4.axiom_violated else [],
            )

        if self.track_session_history and isinstance(output, str) and output.strip():
            self._session_history.append(output)
            if len(self._session_history) > self.max_session_history:
                self._session_history = self._session_history[-self.max_session_history :]

        # ── ALL LOOPS PASSED ───────────────────────────────────────────────
        return STIMResult(
            status=CheckStatus.PASS,
            iterations=1,
            loops=executed_loops,
            final_output=output,
            axioms_checked=checked,
            axioms_skipped=skipped,
            axioms_violated=[],
            maim_latched=False,
        )
