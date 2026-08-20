from enum import Enum, IntEnum
from typing import Optional, Dict, Any
from pydantic import BaseModel, Field
import time


class AgentState(str, Enum):
    OFFLINE = "OFFLINE"
    AVAILABLE = "AVAILABLE"
    RESERVED = "RESERVED"
    DIALING = "DIALING"
    CONNECTED = "CONNECTED"
    WRAP_UP = "WRAP_UP"
    PAUSED = "PAUSED"


class CallState(str, Enum):
    QUEUED = "QUEUED"
    RESERVED = "RESERVED"
    INITIATED = "INITIATED"
    RINGING = "RINGING"
    ANSWERED = "ANSWERED"
    CONNECTED = "CONNECTED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class CallStateVersion(IntEnum):
    QUEUED = 1
    RESERVED = 2
    INITIATED = 3
    RINGING = 4
    ANSWERED = 5
    CONNECTED = 6
    COMPLETED = 7
    FAILED = 7
    CANCELLED = 7


class Agent(BaseModel):
    agent_id: str
    state: AgentState = AgentState.OFFLINE
    last_state_change: float = Field(default_factory=time.time)
    current_call_id: Optional[str] = None
    wrap_up_start_time: Optional[float] = None
    wrap_up_duration: float = 10.0  # expected wrap up duration in seconds


class Borrower(BaseModel):
    borrower_id: str
    phone_number: str
    name: str
    is_reserved: bool = False


class Call(BaseModel):
    call_id: str
    borrower_id: str
    agent_id: Optional[str] = None
    state: CallState = CallState.QUEUED
    state_version: int = CallStateVersion.QUEUED
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    provider_id: Optional[str] = None
    is_abandoned: bool = False
    metadata: Dict[str, Any] = Field(default_factory=dict)
