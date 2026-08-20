import asyncio
import logging
import random
import uuid
from abc import ABC, abstractmethod
from typing import Callable, Awaitable, Optional
from app.domain.models import Call, CallState

logger = logging.getLogger(__name__)

EventCallback = Callable[[str, CallState, str, str], Awaitable[None]]
# Signature: callback(call_id, state, event_uuid, provider_name)


class BaseTelecomProvider(ABC):
    def __init__(self, name: str, callback: EventCallback):
        self.name = name
        self.callback = callback
        self.total_requests = 0
        self.failed_requests = 0

    @abstractmethod
    async def initiate_call(self, call_id: str, phone_number: str) -> bool:
        pass


class MockProviderA(BaseTelecomProvider):
    """Provider A: Fast & Reliable.
    In-order events, low latency (<50ms), 1% error rate.
    """

    def __init__(self, callback: EventCallback):
        super().__init__("ProviderA", callback)

    async def initiate_call(self, call_id: str, phone_number: str) -> bool:
        self.total_requests += 1
        if random.random() < 0.01:  # 1% failure
            self.failed_requests += 1
            event_id = str(uuid.uuid4())
            await self.callback(call_id, CallState.FAILED, event_id, self.name)
            return False

        asyncio.create_task(self._simulate_call_flow(call_id))
        return True

    async def _simulate_call_flow(self, call_id: str):
        # INITIATED
        await self.callback(call_id, CallState.INITIATED, str(uuid.uuid4()), self.name)
        await asyncio.sleep(0.02)

        # RINGING
        await self.callback(call_id, CallState.RINGING, str(uuid.uuid4()), self.name)
        await asyncio.sleep(0.05)

        # 70% Answered, 30% Failed/No Answer
        if random.random() < 0.7:
            await self.callback(call_id, CallState.ANSWERED, str(uuid.uuid4()), self.name)
        else:
            await self.callback(call_id, CallState.FAILED, str(uuid.uuid4()), self.name)


class MockProviderB(BaseTelecomProvider):
    """Provider B: Flaky, Latent, Out-of-Order & Duplicate events.
    Simulates network instability, out-of-order provider events (e.g. COMPLETED before ANSWERED),
    duplicate event delivery, and high failure rate (~20%).
    """

    def __init__(self, callback: EventCallback):
        super().__init__("ProviderB", callback)

    async def initiate_call(self, call_id: str, phone_number: str) -> bool:
        self.total_requests += 1
        if random.random() < 0.20:  # 20% failure
            self.failed_requests += 1
            event_id = str(uuid.uuid4())
            await self.callback(call_id, CallState.FAILED, event_id, self.name)
            return False

        asyncio.create_task(self._simulate_flaky_call_flow(call_id))
        return True

    async def _simulate_flaky_call_flow(self, call_id: str):
        # Latency delay
        await asyncio.sleep(0.1)

        # Emits INITIATED
        init_evt_id = str(uuid.uuid4())
        await self.callback(call_id, CallState.INITIATED, init_evt_id, self.name)

        # Duplicate event emission test
        if random.random() < 0.4:
            # Emit duplicate INITIATED with SAME event UUID
            await self.callback(call_id, CallState.INITIATED, init_evt_id, self.name)

        await asyncio.sleep(0.1)
        await self.callback(call_id, CallState.RINGING, str(uuid.uuid4()), self.name)

        if random.random() < 0.6:
            ans_evt_id = str(uuid.uuid4())
            # Out-of-order simulation: occasionally send COMPLETED/FAILED before ANSWERED
            if random.random() < 0.3:
                comp_evt_id = str(uuid.uuid4())
                logger.info(f"[MockProviderB] Simulating out-of-order delivery for call {call_id}: sending COMPLETED before ANSWERED")
                await self.callback(call_id, CallState.COMPLETED, comp_evt_id, self.name)
                await asyncio.sleep(0.05)
                await self.callback(call_id, CallState.ANSWERED, ans_evt_id, self.name)
            else:
                await self.callback(call_id, CallState.ANSWERED, ans_evt_id, self.name)
        else:
            await self.callback(call_id, CallState.FAILED, str(uuid.uuid4()), self.name)
