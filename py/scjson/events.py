"""
Agent Name: python-events

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Event primitives used by the runtime engine.
"""

from __future__ import annotations

from collections import deque
from typing import Any, Deque, Optional

from pydantic import BaseModel, Field


class Event(BaseModel):
    """Simple event container."""

    name: str
    data: Any | None = None
    send_id: str | None = None
    # SCXML Event I/O processor metadata
    origin: str | None = None
    origintype: str | None = None
    invokeid: str | None = None
    # Note: additional flags may be added in the future


class InternalEvent(Event):
    """An event addressed to its own session's internal queue."""


class LocalTimer(Event):
    """A delayed external event for the invoking child's own session."""


class InternalTimer(InternalEvent):
    """A delayed internal send that the invoked child must process locally."""


class InitializationErrorEvent(InternalEvent):
    """An error queued during early root datamodel initialization."""


class StateCompletion(InternalEvent):
    """Internal event emitted upon final entry in a compound or parallel state."""


class SessionCompletion(Event):
    """Notify the invoker after earlier outbound events from the completed child."""


class HostSend(Event):
    """Hold a send through the host Event I/O Processor; it leaves the session."""


class InvocationEvent(Event):
    """Carry a child notification in invocation delivery order."""

    run_finalize: bool = Field(default=True, exclude=True)


class InvocationCompletion(InvocationEvent):
    """A real child completion whose dispatch supplies the compatibility alias."""


class SessionSend(Event):
    """Hold a scheduled send addressed to a child session."""

    target: str


class EventQueue:
    """Deliver internal events first and retain FIFO order in each queue."""

    def __init__(self) -> None:
        """Create an empty queue."""
        self._internal: Deque[Event] = deque()
        self._external: Deque[Event] = deque()

    @property
    def _q(self) -> Deque[Event]:
        """Return the combined delivery order for existing debugging tools."""
        return self._internal + self._external

    def push(self, evt: Event) -> None:
        """Append ``evt`` to the queue.

        :param evt: ``Event`` instance to enqueue.
        :returns: ``None``
        """
        queue = self._internal if isinstance(evt, InternalEvent) else self._external
        queue.append(evt)

    def push_front(self, evt: Event) -> None:
        """Prepend ``evt`` to the queue with priority.

        This is used for engine-generated error events so they are observed
        before subsequently enqueued normal events.

        :param evt: ``Event`` instance to enqueue at the front.
        :returns: ``None``
        """
        queue = self._internal if isinstance(evt, InternalEvent) else self._external
        queue.appendleft(evt)

    def peek(self) -> Optional[Event]:
        """Return the next event without consuming it, or None if both queues are empty."""
        queue = self._internal or self._external
        return queue[0] if queue else None

    def pop(self) -> Optional[Event]:
        """Remove and return the next event if available.

        :returns: The next ``Event`` or ``None`` when empty.
        """
        queue = self._internal or self._external
        return queue.popleft() if queue else None

    def pop_state_completion(self) -> Optional[Event]:
        """Take a pending state completion without consuming an external event."""
        if isinstance(self.peek(), (StateCompletion, SessionCompletion)):
            return self.pop()
        return None

    def cancel(self, send_id: str) -> bool:
        """Remove all queued events matching ``send_id``.

        :returns: ``True`` when an event was removed.
        """

        before = len(self._internal) + len(self._external)
        self._internal = deque(event for event in self._internal if event.send_id != send_id)
        self._external = deque(event for event in self._external if event.send_id != send_id)
        return before != len(self._internal) + len(self._external)

    def close_invocation(self, invokeid: str, *, canceled: bool) -> None:
        """Drop canceled notifications and disarm finalizers on completed ones."""
        retained = deque()
        for event in self._external:
            if isinstance(event, InvocationEvent) and event.invokeid == invokeid:
                if canceled:
                    continue
                event.run_finalize = False
            retained.append(event)
        self._external = retained

    def __bool__(self) -> bool:
        """Return ``True`` if any events are queued."""
        return bool(self._internal or self._external)
