import logging
from typing import List
from app.domain.models import Agent, AgentState, Borrower

logger = logging.getLogger(__name__)


class ProgressiveDialer:
    """Progressive Dialer Engine:
    Initiates calls at a strict 1:1 ratio.
    Dialing occurs ONLY when an agent is AVAILABLE.
    Max overdial multiplier = 1.0.
    """

    def __init__(self):
        pass

    def calculate_dial_capacity(
        self, available_agents: List[Agent], available_borrowers: List[Borrower]
    ) -> int:
        """1:1 matching: min(available_agents, available_borrowers)"""
        capacity = min(len(available_agents), len(available_borrowers))
        logger.debug(f"[ProgressiveDialer] Calculated dial capacity: {capacity}")
        return capacity
