import pytest
import asyncio
import time
import uuid
import fakeredis.aioredis

from app.domain.models import Agent, AgentState, Borrower, Call, CallState, CallStateVersion
from app.domain.state_machines import transition_agent, transition_call
from app.concurrency.allocator import DistributedAllocator
from app.dialer.predictive import PredictivePacingEngine
from app.dialer.safety import SafetyController
from app.telecom.providers import MockProviderA, MockProviderB


@pytest.mark.asyncio
async def test_agent_state_transitions():
    agent = Agent(agent_id="ag1", state=AgentState.OFFLINE)

    # Valid transition OFFLINE -> AVAILABLE
    assert transition_agent(agent, AgentState.AVAILABLE) is True
    assert agent.state == AgentState.AVAILABLE

    # Valid transition AVAILABLE -> RESERVED
    assert transition_agent(agent, AgentState.RESERVED, call_id="c1") is True
    assert agent.state == AgentState.RESERVED

    # Invalid transition RESERVED -> PAUSED (not allowed directly)
    assert transition_agent(agent, AgentState.PAUSED) is False
    assert agent.state == AgentState.RESERVED


@pytest.mark.asyncio
async def test_call_state_monotonic_versioning_and_idempotency():
    call = Call(call_id="c1", borrower_id="b1")

    # Initial state QUEUED (v=1)
    assert call.state == CallState.QUEUED
    assert call.state_version == CallStateVersion.QUEUED

    # Transition to INITIATED (v=3)
    ok, _ = transition_call(call, CallState.INITIATED)
    assert ok is True
    assert call.state == CallState.INITIATED
    assert call.state_version == 3

    # Out-of-order event: attempt transition to RESERVED (v=2 <= 3) -> should be discarded
    ok, _ = transition_call(call, CallState.RESERVED)
    assert ok is False
    assert call.state == CallState.INITIATED

    # Transition to terminal state COMPLETED (v=7)
    ok, _ = transition_call(call, CallState.COMPLETED)
    assert ok is True
    assert call.state == CallState.COMPLETED

    # Late-arriving ANSWERED event (v=5) after terminal state COMPLETED -> should be ignored
    ok, msg = transition_call(call, CallState.ANSWERED)
    assert ok is False
    assert "terminal state" in msg
    assert call.state == CallState.COMPLETED


@pytest.mark.asyncio
async def test_double_reservation_prevention_with_redis():
    r = fakeredis.aioredis.FakeRedis()
    allocator = DistributedAllocator(r)
    await allocator.initialize()

    # Worker 1 reserves agent_1
    res1 = await allocator.reserve_agent("agent_1", "worker_1")
    assert res1 is True

    # Worker 2 attempts reserving same agent_1 concurrently
    res2 = await allocator.reserve_agent("agent_1", "worker_2")
    assert res2 is False

    # Worker 1 releases agent_1
    rel1 = await allocator.release_agent("agent_1", "worker_1")
    assert rel1 is True

    # Worker 2 now succeeds in reserving agent_1
    res3 = await allocator.reserve_agent("agent_1", "worker_2")
    assert res3 is True


@pytest.mark.asyncio
async def test_event_idempotency_check():
    r = fakeredis.aioredis.FakeRedis()
    allocator = DistributedAllocator(r)
    await allocator.initialize()

    evt_id = "evt_12345"
    assert await allocator.is_event_processed(evt_id) is False  # First time -> False (not processed yet)
    assert await allocator.is_event_processed(evt_id) is True   # Second time -> True (already processed)


@pytest.mark.asyncio
async def test_predictive_pacing_and_safety_clamps():
    predictive = PredictivePacingEngine(default_answer_rate=0.70)
    safety = SafetyController(max_overdial_multiplier=1.3)

    agents = [Agent(agent_id=f"a{i}", state=AgentState.AVAILABLE) for i in range(100)]
    active_calls = []

    c_target = predictive.calculate_target_burst(agents, active_calls, 200)
    # 100 / 0.70 = 143
    assert c_target == 143

    # Safety clamp evaluation under normal conditions (low abandon rate)
    c_allowed, reason = safety.evaluate_and_clamp(c_target, agents, abandon_rate=0.01)
    # cap_overdial = math.floor(100 * 1.3) = 130
    # cap_compliance = math.floor((1 - 0.03) * 100) = 97
    # min(143, 130, 97) = 97
    assert c_allowed == 97

    # High abandon rate >= 2.5% forces progressive mode (multiplier = 1.0)
    c_allowed_prog, reason_prog = safety.evaluate_and_clamp(c_target, agents, abandon_rate=0.028)
    assert "Abandon rate" in reason_prog
    assert safety.is_forced_progressive is True
    # cap_overdial = math.floor(100 * 1.0) = 100
    # min(143, 100, 97) = 97
    assert c_allowed_prog == 97


@pytest.mark.asyncio
async def test_provider_b_out_of_order_resilience():
    # Explicitly test out-of-order event handling: COMPLETED (v=7) delivered BEFORE ANSWERED (v=5)
    call = Call(call_id="out_of_order_call", borrower_id="b1")

    # 1. INITIATED (v=3)
    ok, _ = transition_call(call, CallState.INITIATED, "evt_1")
    assert ok is True
    assert call.state == CallState.INITIATED

    # 2. Out-of-order COMPLETED (v=7)
    ok, _ = transition_call(call, CallState.COMPLETED, "evt_2")
    assert ok is True
    assert call.state == CallState.COMPLETED

    # 3. Late ANSWERED (v=5) -> Should be rejected since call is in terminal state
    ok, msg = transition_call(call, CallState.ANSWERED, "evt_3")
    assert ok is False
    assert "terminal state" in msg
    assert call.state == CallState.COMPLETED
