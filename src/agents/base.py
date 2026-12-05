"""Base agent protocol and deterministic typed inter-agent message bus."""

from __future__ import annotations

from typing import Any, Dict, List
from pydantic import BaseModel, Field


class AgentMessage(BaseModel, frozen=True):
    """Typed message passed between specialized PMS agents."""

    day: int
    sender: str
    recipient: str
    topic: str
    payload: Dict[str, Any] = Field(default_factory=dict)


class MessageBus:
    """Deterministic in-memory message bus retaining bounded audit trace."""

    def __init__(self, retain_limit: int = 2000) -> None:
        self._retain_limit = retain_limit
        self.messages: List[AgentMessage] = []
        self.total_published: int = 0

    def publish(self, msg: AgentMessage) -> None:
        self.total_published += 1
        self.messages.append(msg)
        if len(self.messages) > self._retain_limit:
            self.messages = self.messages[-self._retain_limit :]
