import asyncio
import logging
import random
import time
import uuid
from typing import Dict, List, Optional
import fakeredis.aioredis

from app.domain.models import Agent, AgentState, Borrower, Call, CallState
from app.domain.state_machines import transition_agent, transition_call
from app.concurrency.allocator import DistributedAllocator
from app.telecom.providers import BaseTelecomProvider, MockProviderA, MockProviderB
from app.dialer.progressive import ProgressiveDialer
from app.dialer.predictive import PredictivePacingEngine
from app.dialer.safety import SafetyController

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("SimulationRunner")


class SmartDialerSimulator:
    def __init__(self, num_agents: int = 20, num_borrowers: int = 200, scenario_name: str = "Scenario A"):
        self.scenario_name = scenario_name
        self.num_agents = num_agents
        self.num_borrowers = num_borrowers

        self.redis_client = fakeredis.aioredis.FakeRedis()
        self.allocator = DistributedAllocator(self.redis_client)

        self.agents: Dict[str, Agent] = {
            f"agent_{i}": Agent(agent_id=f"agent_{i}", state=AgentState.AVAILABLE)
            for i in range(num_agents)
        }
        self.borrowers: Dict[str, Borrower] = {
            f"borrower_{i}": Borrower(borrower_id=f"borrower_{i}", phone_number=f"+1555000{i:04d}", name=f"Borrower {i}")
            for i in range(num_borrowers)
        }
        self.calls: Dict[str, Call] = {}

        self.predictive_engine = PredictivePacingEngine(default_answer_rate=0.70)
        self.safety_controller = SafetyController(max_overdial_multiplier=1.3)
        self.progressive_dialer = ProgressiveDialer()

        self.provider: Optional[BaseTelecomProvider] = None

        # Metrics collection
        self.total_calls_initiated = 0
        self.total_calls_answered = 0
        self.total_calls_connected = 0
        self.total_calls_abandoned = 0
        self.total_calls_failed = 0
        self.total_agent_busy_time = 0.0
        self.total_agent_idle_time = 0.0
        self.start_time = time.time()

    async def initialize(self, use_flaky_provider: bool = False):
        await self.allocator.initialize()
        if use_flaky_provider:
            self.provider = MockProviderB(callback=self.on_provider_event)
        else:
            self.provider = MockProviderA(callback=self.on_provider_event)

    async def on_provider_event(self, call_id: str, state: CallState, event_uuid: str, provider_name: str):
        # Deduplication check via Redis
        if await self.allocator.is_event_processed(event_uuid):
            logger.debug(f"Duplicate provider event {event_uuid} ignored for call {call_id}")
            return

        call = self.calls.get(call_id)
        if not call:
            return

        old_state = call.state
        success, msg = transition_call(call, state, event_uuid)
        if not success:
            logger.debug(f"Transition failed for call {call_id}: {msg}")
            return

        logger.debug(f"[Event] Call {call_id}: {old_state} -> {state}")

        if state == CallState.ANSWERED:
            self.total_calls_answered += 1
            self.predictive_engine.record_call_outcome(answered=True)
            await self._handle_call_answered(call)

        elif state == CallState.FAILED:
            self.total_calls_failed += 1
            self.predictive_engine.record_call_outcome(answered=False)
            await self._cleanup_failed_call(call)

        elif state == CallState.COMPLETED:
            await self._cleanup_completed_call(call)

    async def _handle_call_answered(self, call: Call):
        """When call is answered, connect to an available reserved agent.
        If no agent is ready, record abandonment and fallback/queue!
        """
        # Find an available reserved agent or reserve one on the fly
        target_agent = None
        for agent in self.agents.values():
            if agent.state == AgentState.RESERVED and (agent.current_call_id == call.call_id or agent.current_call_id is None):
                target_agent = agent
                break

        if not target_agent:
            for agent in self.agents.values():
                if agent.state == AgentState.AVAILABLE:
                    reserved = await self.allocator.reserve_agent(agent.agent_id, call.call_id)
                    if reserved:
                        transition_agent(agent, AgentState.RESERVED, call.call_id)
                        target_agent = agent
                        break

        if target_agent:
            transition_agent(target_agent, AgentState.CONNECTED, call.call_id)
            transition_call(call, CallState.CONNECTED)
            call.agent_id = target_agent.agent_id
            self.total_calls_connected += 1
            # Simulate call duration async
            asyncio.create_task(self._simulate_agent_call(target_agent, call))
        else:
            # Abandoned call - no agent available to take the connected call
            call.is_abandoned = True
            self.total_calls_abandoned += 1
            transition_call(call, CallState.FAILED)
            logger.warning(f"[ABANDONMENT] Call {call.call_id} answered but no agent available! Abandoned.")
            # Trigger safety controller forced progressive mode
            self.safety_controller.is_forced_progressive = True
            self.safety_controller.progressive_mode_until = time.time() + 60.0

    async def _simulate_agent_call(self, agent: Agent, call: Call):
        talk_time = random.uniform(1.0, 3.0)  # Talk for 1-3 seconds
        await asyncio.sleep(talk_time)
        transition_agent(agent, AgentState.WRAP_UP)
        transition_call(call, CallState.COMPLETED)

        # Wrap up duration
        wrap_time = random.uniform(0.5, 1.5)
        await asyncio.sleep(wrap_time)
        transition_agent(agent, AgentState.AVAILABLE)
        await self.allocator.release_agent(agent.agent_id, call.call_id)

    async def _cleanup_failed_call(self, call: Call):
        if call.agent_id:
            agent = self.agents.get(call.agent_id)
            if agent and agent.state == AgentState.RESERVED:
                transition_agent(agent, AgentState.AVAILABLE)
                await self.allocator.release_agent(agent.agent_id, call.call_id)
        # Release borrower lock
        await self.allocator.release_borrower(call.borrower_id, call.call_id)

    async def _cleanup_completed_call(self, call: Call):
        await self.allocator.release_borrower(call.borrower_id, call.call_id)

    async def run_dial_cycle(self):
        """Executes a single pacing & dispatch cycle."""
        available_agents = [a for a in self.agents.values() if a.state == AgentState.AVAILABLE]
        available_borrowers = [b for b in self.borrowers.values() if not b.is_reserved]

        if not available_borrowers:
            return

        active_calls = list(self.calls.values())

        # 1. Predictive Engine calculates C_target
        c_target = self.predictive_engine.calculate_target_burst(
            list(self.agents.values()), active_calls, len(available_borrowers)
        )

        # Calculate current abandon rate
        total_answers = max(1, self.total_calls_answered)
        current_abandon_rate = self.total_calls_abandoned / total_answers

        # Calculate provider error rate
        provider_error_rate = (
            self.provider.failed_requests / max(1, self.provider.total_requests)
            if self.provider else 0.0
        )

        # 2. Safety Controller clamps to C_allowed
        c_allowed, reason = self.safety_controller.evaluate_and_clamp(
            c_target, list(self.agents.values()), current_abandon_rate, provider_error_rate
        )

        if c_allowed <= 0:
            return

        # 3. Dispatch calls for approved capacity C_allowed
        for i in range(c_allowed):
            if i >= len(available_borrowers):
                break
            borrower = available_borrowers[i]
            call_id = f"call_{uuid.uuid4().hex[:8]}"

            # Attempt atomic reservation on borrower
            reserved_borrower = await self.allocator.reserve_borrower(borrower.borrower_id, call_id)
            if not reserved_borrower:
                continue

            borrower.is_reserved = True

            # Attempt pre-reserving an available agent if capacity allows
            assigned_agent = None
            for ag in available_agents:
                if ag.state == AgentState.AVAILABLE:
                    res_agent = await self.allocator.reserve_agent(ag.agent_id, call_id)
                    if res_agent:
                        transition_agent(ag, AgentState.RESERVED, call_id)
                        assigned_agent = ag
                        break

            call = Call(
                call_id=call_id,
                borrower_id=borrower.borrower_id,
                agent_id=assigned_agent.agent_id if assigned_agent else None,
                state=CallState.QUEUED,
            )
            self.calls[call_id] = call
            self.total_calls_initiated += 1

            # Dispatch call to Telecom Provider
            await self.provider.initiate_call(call_id, borrower.phone_number)

    async def run_simulation(self, duration_seconds: float = 10.0, cycle_interval: float = 0.5):
        end_time = time.time() + duration_seconds
        while time.time() < end_time:
            await self.run_dial_cycle()
            await asyncio.sleep(cycle_interval)

        # Drain pending calls
        await asyncio.sleep(2.0)
        self.print_summary()

    def print_summary(self):
        total_answers = max(1, self.total_calls_answered)
        abandon_rate = (self.total_calls_abandoned / total_answers) * 100.0
        busy_agents = sum(1 for a in self.agents.values() if a.state in {AgentState.CONNECTED, AgentState.DIALING, AgentState.WRAP_UP})
        utilization = (busy_agents / max(1, len(self.agents))) * 100.0

        print(f"\n=================== {self.scenario_name} SUMMARY ===================")
        print(f"Total Calls Initiated           : {self.total_calls_initiated}")
        print(f"Total Calls Answered            : {self.total_calls_answered}")
        print(f"Total Calls Connected           : {self.total_calls_connected}")
        print(f"Total Calls Abandoned           : {self.total_calls_abandoned}")
        print(f"Total Calls Failed              : {self.total_calls_failed}")
        print(f"Abandon Rate                    : {abandon_rate:.2f}%")
        print(f"Final Agent Utilization         : {utilization:.2f}%")
        print(f"Total Rejected by Safety Ctrlr  : {self.safety_controller.total_rejected_by_safety}")
        print("===================================================================\n")


async def run_all_scenarios():
    print("\n------------------------------------------------------------")
    print("RUNNING SMARTDIALER SIMULATION SUITE (SCENARIOS A, B, C, D)")
    print("------------------------------------------------------------\n")

    # Scenario A: Baseline Progressive Dialer
    sim_a = SmartDialerSimulator(num_agents=20, num_borrowers=100, scenario_name="Scenario A: Progressive Baseline")
    await sim_a.initialize(use_flaky_provider=False)
    sim_a.safety_controller.max_overdial_multiplier = 1.0  # Strict progressive ratio
    await sim_a.run_simulation(duration_seconds=5.0)

    # Scenario B: Predictive Pacing with Provider A (Reliable)
    sim_b = SmartDialerSimulator(num_agents=20, num_borrowers=100, scenario_name="Scenario B: Predictive Pacing (Reliable)")
    await sim_b.initialize(use_flaky_provider=False)
    await sim_b.run_simulation(duration_seconds=5.0)

    # Scenario C: Predictive Pacing with Provider B (Flaky / Out-of-Order Events)
    sim_c = SmartDialerSimulator(num_agents=20, num_borrowers=100, scenario_name="Scenario C: Predictive Pacing (Flaky Provider B)")
    await sim_c.initialize(use_flaky_provider=True)
    await sim_c.run_simulation(duration_seconds=5.0)

    # Scenario D: Sudden Agent Drop Off / Mass Unavailability Event
    sim_d = SmartDialerSimulator(num_agents=20, num_borrowers=100, scenario_name="Scenario D: Agent Drop Off & Safety Valve")
    await sim_d.initialize(use_flaky_provider=False)
    # Simulate 12 of 20 agents instantly going offline mid-run
    for i in range(12):
        transition_agent(sim_d.agents[f"agent_{i}"], AgentState.OFFLINE)
    await sim_d.run_simulation(duration_seconds=5.0)


if __name__ == "__main__":
    asyncio.run(run_all_scenarios())
