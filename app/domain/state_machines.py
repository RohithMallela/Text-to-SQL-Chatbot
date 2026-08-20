import logging
import time
from typing import Tuple, Optional
from app.domain.models import Agent, AgentState, Call, CallState, CallStateVersion

logger = logging.getLogger(__name__)

# Valid transitions for AgentState
AGENT_TRANSITIONS = {
    AgentState.OFFLINE: {AgentState.AVAILABLE},
    AgentState.AVAILABLE: {AgentState.RESERVED, AgentState.DIALING, AgentState.PAUSED, AgentState.OFFLINE},
    AgentState.RESERVED: {AgentState.DIALING, AgentState.CONNECTED, AgentState.AVAILABLE, AgentState.OFFLINE},
    AgentState.DIALING: {AgentState.CONNECTED, AgentState.AVAILABLE, AgentState.WRAP_UP, AgentState.OFFLINE},
    AgentState.CONNECTED: {AgentState.WRAP_UP, AgentState.AVAILABLE, AgentState.OFFLINE},
    AgentState.WRAP_UP: {AgentState.AVAILABLE, AgentState.PAUSED, AgentState.OFFLINE},
    AgentState.PAUSED: {AgentState.AVAILABLE, AgentState.OFFLINE},
}

TERMINAL_CALL_STATES = {CallState.COMPLETED, CallState.FAILED, CallState.CANCELLED}


def transition_agent(agent: Agent, new_state: AgentState, call_id: Optional[str] = None) -> bool:
    """Transitions an agent to a new state if valid.
    Updates timestamp and current_call_id accordingly.
    """
    if new_state == agent.state:
        return True

    allowed = AGENT_TRANSITIONS.get(agent.state, set())
    if new_state not in allowed:
        logger.warning(
            f"Invalid Agent state transition for {agent.agent_id}: {agent.state} -> {new_state}"
        )
        return False

    agent.state = new_state
    agent.last_state_change = time.time()

    if new_state in {AgentState.RESERVED, AgentState.DIALING, AgentState.CONNECTED}:
        if call_id:
            agent.current_call_id = call_id
    elif new_state == AgentState.WRAP_UP:
        agent.wrap_up_start_time = time.time()
    elif new_state in {AgentState.AVAILABLE, AgentState.PAUSED, AgentState.OFFLINE}:
        agent.current_call_id = None
        agent.wrap_up_start_time = None

    return True


def transition_call(call: Call, new_state: CallState, event_id: Optional[str] = None) -> Tuple[bool, str]:
    """Applies versioned state transition logic to a Call instance.

    Rules:
    1. If call is in a terminal state (COMPLETED, FAILED, CANCELLED), ignore further non-terminal events.
    2. Enforce monotonic state versioning: incoming_version <= current_version are discarded/ignored.
    3. Terminal state events always transition to terminal regardless of intermediate missing states.
    """
    new_version = CallStateVersion[new_state.value].value
    current_version = call.state_version

    # Rule 1: Terminal state check
    if call.state in TERMINAL_CALL_STATES:
        logger.info(
            f"Call {call.call_id} is already in terminal state {call.state}. Ignoring transition to {new_state} (event {event_id})."
        )
        return False, f"Call already in terminal state {call.state}"

    # Special handling for transitioning to terminal state directly
    if new_state in TERMINAL_CALL_STATES:
        call.state = new_state
        call.state_version = new_version
        call.updated_at = time.time()
        return True, f"Transitioned to terminal state {new_state}"

    # Rule 2: Monotonic version check
    if new_version <= current_version:
        logger.info(
            f"Out-of-order or duplicate event for Call {call.call_id}: incoming version {new_version} ({new_state}) <= current version {current_version} ({call.state}). Discarding."
        )
        return False, f"Out-of-order event version {new_version} <= current version {current_version}"

    # Valid forward transition
    call.state = new_state
    call.state_version = new_version
    call.updated_at = time.time()
    return True, f"Transitioned to {new_state} (v={new_version})"
