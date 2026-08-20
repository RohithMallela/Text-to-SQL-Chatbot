import time
import logging
from typing import Optional, Any
import redis.asyncio as aioredis

logger = logging.getLogger(__name__)

# Lua script for atomic reservation with lock expiration
RESERVE_LUA_SCRIPT = """
if redis.call("EXISTS", KEYS[1]) == 0 then
    redis.call("SET", KEYS[1], ARGV[1], "EX", ARGV[2]) -- Auto-expire after ARGV[2] seconds
    return 1
else
    return 0
end
"""

RELEASE_LUA_SCRIPT = """
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("DEL", KEYS[1])
else
    return 0
end
"""


class DistributedAllocator:
    """Handles atomic agent and borrower reservation using Redis distributed locks / Lua scripts.
    Prevents race conditions when 100 concurrent workers try reserving the same agent/borrower.
    """

    def __init__(self, redis_client: aioredis.Redis):
        self.redis = redis_client
        self._reserve_sha = None
        self._release_sha = None

    async def initialize(self):
        try:
            self._reserve_sha = await self.redis.script_load(RESERVE_LUA_SCRIPT)
            self._release_sha = await self.redis.script_load(RELEASE_LUA_SCRIPT)
        except Exception:
            logger.debug("script_load not supported by Redis client/fakeredis, falling back to EVAL or SET NX")
            self._reserve_sha = None
            self._release_sha = None

    async def reserve_agent(self, agent_id: str, lock_holder: str, ttl_seconds: int = 15) -> bool:
        key = f"agent:{agent_id}:lock"
        try:
            if self._reserve_sha:
                res = await self.redis.evalsha(self._reserve_sha, 1, key, lock_holder, str(ttl_seconds))
                return bool(res == 1)
            else:
                try:
                    res = await self.redis.eval(RESERVE_LUA_SCRIPT, 1, key, lock_holder, str(ttl_seconds))
                    return bool(res == 1)
                except Exception:
                    # Fallback to SET NX EX
                    res = await self.redis.set(key, lock_holder, nx=True, ex=ttl_seconds)
                    return bool(res)
        except Exception as e:
            logger.error(f"Error reserving agent {agent_id}: {e}")
            return False

    async def release_agent(self, agent_id: str, lock_holder: str) -> bool:
        key = f"agent:{agent_id}:lock"
        try:
            if self._release_sha:
                res = await self.redis.evalsha(self._release_sha, 1, key, lock_holder)
                return bool(res == 1)
            else:
                try:
                    res = await self.redis.eval(RELEASE_LUA_SCRIPT, 1, key, lock_holder)
                    return bool(res == 1)
                except Exception:
                    # Fallback check and del
                    val = await self.redis.get(key)
                    if val and (val == lock_holder or val.decode() == lock_holder):
                        await self.redis.delete(key)
                        return True
                    return False
        except Exception as e:
            logger.error(f"Error releasing agent {agent_id}: {e}")
            return False

    async def reserve_borrower(self, borrower_id: str, lock_holder: str, ttl_seconds: int = 30) -> bool:
        key = f"borrower:{borrower_id}:lock"
        try:
            if self._reserve_sha:
                res = await self.redis.evalsha(self._reserve_sha, 1, key, lock_holder, str(ttl_seconds))
                return bool(res == 1)
            else:
                try:
                    res = await self.redis.eval(RESERVE_LUA_SCRIPT, 1, key, lock_holder, str(ttl_seconds))
                    return bool(res == 1)
                except Exception:
                    res = await self.redis.set(key, lock_holder, nx=True, ex=ttl_seconds)
                    return bool(res)
        except Exception as e:
            logger.error(f"Error reserving borrower {borrower_id}: {e}")
            return False

    async def release_borrower(self, borrower_id: str, lock_holder: str) -> bool:
        key = f"borrower:{borrower_id}:lock"
        try:
            if self._release_sha:
                res = await self.redis.evalsha(self._release_sha, 1, key, lock_holder)
                return bool(res == 1)
            else:
                try:
                    res = await self.redis.eval(RELEASE_LUA_SCRIPT, 1, key, lock_holder)
                    return bool(res == 1)
                except Exception:
                    val = await self.redis.get(key)
                    if val and (val == lock_holder or val.decode() == lock_holder):
                        await self.redis.delete(key)
                        return True
                    return False
        except Exception as e:
            logger.error(f"Error releasing borrower {borrower_id}: {e}")
            return False

    async def is_event_processed(self, event_uuid: str) -> bool:
        """Idempotency check: uses Redis set/key to check if an event UUID has been seen."""
        key = f"event:{event_uuid}"
        added = await self.redis.set(key, "1", nx=True, ex=3600)
        return not bool(added)
