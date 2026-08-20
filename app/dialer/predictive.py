import math
import time
import logging
from typing import List, Optional
from app.domain.models import Agent, AgentState, Borrower, Call, CallState

logger = logging.getLogger(__name__)


class PredictivePacingEngine:
    """Predictive Pacing Engine:
    Determines target outbound call burst C_target based on statistical model:

    C_target = ceil((A_avail + A_wrap_soon) / P_answer) - C_ringing

    where:
    - A_avail: Agents currently AVAILABLE
    - A_wrap_soon: Agents in WRAP_UP expected to finish within setup time T_setup
    - P_answer: Historical rolling pickup/answer rate (e.g., 0.70)
    - C_ringing: Active calls currently in INITIATED or RINGING state
    """

    def __init__(
        self,
        default_answer_rate: float = 0.70,
        avg_setup_time_sec: float = 3.0,
        rolling_window_sec: float = 900.0,
    ):
        self.default_answer_rate = default_answer_rate
        self.avg_setup_time = avg_setup_time_sec
        self.rolling_window = rolling_window_sec
        self.call_outcomes: List[tuple[float, bool]] = []  # (timestamp, was_answered)

    def record_call_outcome(self, answered: bool, timestamp: Optional[float] = None):
        ts = timestamp or time.time()
        self.call_outcomes.append((ts, answered))
        self._clean_old_outcomes(ts)

    def _clean_old_outcomes(self, current_time: float):
        cutoff = current_time - self.rolling_window
        self.call_outcomes = [item for item in self.call_outcomes if item[0] >= cutoff]

    def get_rolling_answer_rate(self) -> float:
        now = time.time()
        self._clean_old_outcomes(now)
        if not self.call_outcomes:
            return self.default_answer_rate

        answered_count = sum(1 for _, ans in self.call_outcomes if ans)
        total = len(self.call_outcomes)
        if total == 0:
            return self.default_answer_rate
        rate = answered_count / total
        # Avoid division by zero or extreme values
        return max(0.1, min(1.0, rate))

    def calculate_target_burst(
        self,
        agents: List[Agent],
        active_calls: List[Call],
        available_borrowers_count: int,
    ) -> int:
        now = time.time()

        # A_avail: Agents currently AVAILABLE
        a_avail = sum(1 for a in agents if a.state == AgentState.AVAILABLE)

        # A_wrap_soon: Agents in WRAP_UP expected to finish within T_setup
        a_wrap_soon = 0
        for a in agents:
            if a.state == AgentState.WRAP_UP and a.wrap_up_start_time:
                elapsed = now - a.wrap_up_start_time
                remaining = a.wrap_up_duration - elapsed
                if remaining <= self.avg_setup_time:
                    a_wrap_soon += 1

        # P_answer: Historical pickup rate
        p_answer = self.get_rolling_answer_rate()

        # C_ringing: Calls in INITIATED or RINGING state
        c_ringing = sum(
            1 for c in active_calls if c.state in {CallState.INITIATED, CallState.RINGING}
        )

        # Mathematical formula calculation: C_target = ceil((A_avail + A_wrap_soon) / P_answer) - C_ringing
        expected_agents = a_avail + a_wrap_soon
        if expected_agents == 0:
            return 0

        c_target = math.ceil(expected_agents / p_answer) - c_ringing
        c_target = max(0, c_target)

        # Bounded by total available borrowers
        c_target = min(c_target, available_borrowers_count)

        logger.debug(
            f"[PredictivePacingEngine] a_avail={a_avail}, a_wrap_soon={a_wrap_soon}, "
            f"p_answer={p_answer:.2f}, c_ringing={c_ringing} -> C_target={c_target}"
        )
        return c_target
