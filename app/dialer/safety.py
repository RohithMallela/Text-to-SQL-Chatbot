import math
import time
import logging
from typing import List, Tuple
from app.domain.models import Agent, AgentState, Call, CallState

logger = logging.getLogger(__name__)


class SafetyController:
    """Safety Controller Middleware:
    Enforces compliance caps and hard safety bounds.
    The Pacing Engine CANNOT directly place calls; requests MUST pass through this Safety Controller.

    Hard Rules:
    1. Max Overdial Multiplier clamp: M_overdial <= 1.3
    2. Abandonment limit guardrail: If historical abandon rate >= 2.5% (compliance cap 3.0%),
       FORCE drop back to Progressive Mode (M_overdial = 1.0).
    3. Provider error spike circuit breaker: If provider error rate > 15%, force progressive mode.

    Clamp Formula:
    C_allowed = min(
        C_target,
        A_avail * M_overdial,
        floor((1 - R_abandon_limit) * A_total)
    )
    """

    def __init__(
        self,
        max_overdial_multiplier: float = 1.3,
        abandon_rate_threshold: float = 0.025,  # 2.5% fallback threshold
        compliance_abandon_limit: float = 0.030,  # 3.0% legal compliance cap
    ):
        self.max_overdial_multiplier = max_overdial_multiplier
        self.abandon_rate_threshold = abandon_rate_threshold
        self.compliance_abandon_limit = compliance_abandon_limit
        self.is_forced_progressive: bool = False
        self.progressive_mode_until: float = 0.0

        # Stats for monitoring
        self.total_target_requested = 0
        self.total_allowed = 0
        self.total_rejected_by_safety = 0

    def evaluate_and_clamp(
        self,
        c_target: int,
        agents: List[Agent],
        abandon_rate: float,
        provider_error_rate: float = 0.0,
    ) -> Tuple[int, str]:
        """Evaluates C_target against safety bounds and returns (C_allowed, reason)."""
        now = time.time()
        self.total_target_requested += c_target

        a_avail = sum(1 for a in agents if a.state == AgentState.AVAILABLE)
        a_total = len(agents)

        # Check if forced progressive mode due to high abandon rate or provider error spike
        reasons = []

        if abandon_rate >= self.abandon_rate_threshold:
            self.is_forced_progressive = True
            self.progressive_mode_until = now + 60.0  # Stay in progressive mode for at least 60s
            reasons.append(f"Abandon rate {abandon_rate:.2%} >= threshold {self.abandon_rate_threshold:.2%}")

        if provider_error_rate > 0.15:
            self.is_forced_progressive = True
            self.progressive_mode_until = now + 60.0
            reasons.append(f"Provider error rate {provider_error_rate:.2%} > 15%")

        if now < self.progressive_mode_until:
            effective_overdial = 1.0
            if not reasons:
                reasons.append("Cool-off period active (Forced Progressive Mode)")
        else:
            self.is_forced_progressive = False
            effective_overdial = self.max_overdial_multiplier

        # Apply guardrail clamps formula
        cap_overdial = math.floor(a_avail * effective_overdial)
        cap_compliance = math.floor((1.0 - self.compliance_abandon_limit) * a_total)

        c_allowed = min(c_target, cap_overdial, cap_compliance)
        c_allowed = max(0, c_allowed)

        rejected = c_target - c_allowed
        if rejected > 0:
            self.total_rejected_by_safety += rejected

        self.total_allowed += c_allowed

        reason_str = "; ".join(reasons) if reasons else f"Passed (Overdial Cap={effective_overdial})"
        logger.info(
            f"[SafetyController] C_target={c_target} -> C_allowed={c_allowed} "
            f"(Rejected={rejected}). Mode: {'PROGRESSIVE' if effective_overdial == 1.0 else 'PREDICTIVE'}. Reason: {reason_str}"
        )

        return c_allowed, reason_str
