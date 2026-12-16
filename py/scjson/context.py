from __future__ import annotations

"""
Agent Name: python-context

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Runtime execution context with onentry/onexit and history support.
"""

import ast
import json
import math
import os
import re
import time
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Set, Tuple
import logging
from enum import Enum
from collections import defaultdict
from uuid import uuid4
from xml.etree import ElementTree as ET

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from .payload_policy import PayloadObserver, PayloadPolicy, PayloadRuntime, binary64
from .SCXMLDocumentHandler import SCXMLDocumentHandler
from .pydantic import (
    History,
    Scxml,
    ScxmlParallelType,
    ScxmlFinalType,
    State,
)
from .events import (
    Event, EventQueue, HostSend, InitializationErrorEvent, InternalEvent, InvocationEvent,
    InternalTimer, InvocationCompletion, LocalTimer, SessionCompletion, SessionSend, StateCompletion,
)
from .state_tree import anonymous_state_ids, structural_children
from .inline_data import inline_data_value
from .safe_eval import SafeExpressionEvaluator, SafeEvaluationError
from .activation import ActivationRecord, TransitionSpec, ActivationStatus
from .invoke import InvokeRegistry, InvokeHandler, SCXMLChildHandler, SCXML_PROCESSOR
from . import dataclasses as dataclasses_module
from .ecmascript_array import prepare_array_calls
from .ecmascript_normalizer import (
    ECMAScriptNormalizationError,
    normalize as _normalize_ecmascript,
    normalize_script as _normalize_ecmascript_script,
)


logger = logging.getLogger(__name__)


def _seconds(value: float | Fraction) -> Fraction:
    """Interpret a float by its decimal spelling, keeping exact inputs intact."""
    return Fraction(str(value)) if isinstance(value, float) else Fraction(value)


class _ActionError(Exception):
    """Stop the current block of executable content and deliver its error event."""

    def __init__(self, event_name: str, *, alias_front: bool = False):
        super().__init__(event_name)
        self.event_name = event_name
        self.alias_front = alias_front


class _EventDataProxy(dict):
    """Mapping wrapper that exposes dictionary entries as attributes."""

    def __getattr__(self, name: str) -> Any:
        if name in self:
            return self[name]
        raise AttributeError(name)

    def __setattr__(self, name: str, value: Any) -> None:
        self[name] = value

    def __delattr__(self, name: str) -> None:
        if name in self:
            del self[name]
            return
        raise AttributeError(name)


# EXTENSION (not W3C SCXML): a platform-defined Event I/O Processor, admitted by
# SCXML 1.0 section 6.2.5 ("Processors MAY support other types"). A <send> of
# this type has no target and leaves the session: it is never enqueued here and
# the host reads it with DocumentContext.take_host_outbox(). Names are proposals.
HOST_PROCESSOR = "https://softoboros.com/istate/host"
HOST_PROCESSOR_TYPES = frozenset({HOST_PROCESSOR, "x-host"})
SCXML_PROCESSOR_TYPES = frozenset({"scxml", SCXML_PROCESSOR})
# Off by default: any other <send type> is still treated as SCXML (scjson's
# historical deviation). On: SCXML 1.0 section 6.2.5 error.execution instead.
REJECT_UNSUPPORTED_SEND_TYPES_ENV = "SCJSON_REJECT_UNSUPPORTED_SEND_TYPES"


def _system_variables(session_id: str) -> dict[str, Any]:
    # Build a fresh view so expression-side mutations cannot alter routing.
    return {
        "_sessionid": session_id,
        "_ioprocessors": {
            SCXML_PROCESSOR: _EventDataProxy(location=f"#_scxml_{session_id}"),
            # The host reaches the session through the API, not an address.
            HOST_PROCESSOR: _EventDataProxy(location=None),
        },
    }


SCXMLNode = State | ScxmlParallelType | ScxmlFinalType | History | Scxml


_ACTION_SERIALIZER = SCXMLDocumentHandler(
    pretty=False,
    omit_empty=False,
    fail_on_unknown_properties=False,
)

class ExecutionMode(str, Enum):
    """Execution conformance modes supported by the interpreter."""

    STRICT = "strict"
    LAX = "lax"


class DocumentContext(BaseModel):
    """Holds global execution state for one SCXML document instance."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    doc: Scxml
    data_model: Dict[str, Any] = Field(default_factory=dict)
    root_activation: ActivationRecord
    configuration: Set[str] = Field(default_factory=set)
    events: EventQueue = Field(default_factory=EventQueue)
    activations: Dict[str, ActivationRecord] = Field(default_factory=dict)
    history: Dict[str, List[str]] = Field(default_factory=dict)
    history_deep: Dict[str, List[str]] = Field(default_factory=dict)
    action_log: List[str] = Field(default_factory=list)
    activation_order: Dict[str, int] = Field(default_factory=dict)
    json_lookup: Dict[int, Any] = Field(default_factory=dict, exclude=True)
    json_order: Dict[int, List[str]] = Field(default_factory=dict, exclude=True)
    delayed_events: List[tuple[Fraction, Event]] = Field(default_factory=list, exclude=True)
    _timer_now: float | Fraction = PrivateAttr(default_factory=time.monotonic)
    _use_wall_clock: bool = PrivateAttr(default=True)
    _current_event: Event | None = PrivateAttr(default=None)
    execution_mode: ExecutionMode = ExecutionMode.STRICT
    allow_unsafe_eval: bool = False
    evaluator: SafeExpressionEvaluator = Field(default_factory=SafeExpressionEvaluator)
    # Invoke runtime
    invoke_registry: InvokeRegistry = Field(default_factory=InvokeRegistry)
    invocations: Dict[str, InvokeHandler] = Field(default_factory=dict)
    invocations_by_state: Dict[str, List[str]] = Field(default_factory=dict)
    _invoke_specs: Dict[str, tuple[Any, ActivationRecord]] = PrivateAttr(default_factory=dict)
    invocations_autoforward: Dict[str, bool] = Field(default_factory=dict)
    _invocations_started_for_state: Set[str] = PrivateAttr(default_factory=set)
    _session_id: str = PrivateAttr(default_factory=lambda: uuid4().hex)
    _parent_location: str | None = PrivateAttr(default=None)
    _base_dir: Optional[Path] = PrivateAttr(default=None)
    _external_emitter: Optional[Any] = PrivateAttr(default=None)
    # Ordering policy for parent queue emission from child invokes
    ordering_mode: str = "tolerant"  # tolerant | strict | scion
    _leaf_ids: Set[str] = PrivateAttr(default_factory=set)
    reject_unsupported_send_types: bool = Field(
        default_factory=lambda: os.environ.get(REJECT_UNSUPPORTED_SEND_TYPES_ENV) == "1"
    )
    _payload: PayloadRuntime | None = PrivateAttr(default=None)
    _host_outbox: List[Event] = PrivateAttr(default_factory=list)

    # ------------------------------------------------------------------ #
    # Interpreter API – the real engine would call these
    # ------------------------------------------------------------------ #

    def enqueue(self, evt_name: str, data: Any | None = None) -> None:
        """Add an event to the queue for later processing.

        :param evt_name: Name of the event to enqueue.
        :param data: Optional payload for the event.
        :returns: ``None``
        """

        self.events.push(Event(name=evt_name, data=data))

    def take_host_outbox(self) -> List[Event]:
        """Return and clear the host-processor sends, oldest first (EXTENSION)."""
        taken, self._host_outbox = self._host_outbox, []
        return taken

    def microstep(self) -> None:
        """Execute one microstep of the interpreter."""
        self._release_delayed_events()
        evt = self.events.pop()
        event_consumed = evt is not None
        triggered = False

        def execute(event: Event | None) -> bool:
            self._current_event = event
            try:
                result = self._execute_transitions(event)
            finally:
                self._current_event = None
            if result:
                for act, trans in result[0]:
                    logger.info("[microstep] %s -> %s on %s", act.id, ",".join(trans.target),
                                event.name if event else "<epsilon>")
            return result is not None

        # Autoforward external events to active invocations before processing
        if evt is not None and not isinstance(evt, InternalEvent):
            self._autoforward_event(evt)

        # Preserve same-step completion for compatibility handlers. Real
        # child events stay queued behind the event currently being handled.
        try:
            while (head := self.events.peek()) is not None:
                if isinstance(head, InvocationEvent) or not head.name.startswith("done.invoke"):
                    break
                head_evt = self.events.pop()
                if head_evt is None:
                    break
                triggered = execute(head_evt) or triggered
        except Exception:
            pass

        if evt is not None:
            triggered = execute(evt) or triggered
        while execute(None):
            triggered = True

        if event_consumed and not triggered and evt is not None:
            logger.info("[microstep] consumed event: %s", evt.name)
        # At the end of the microstep, start invocations for states that
        # remain active after all transitions in this step.
        try:
            self._start_invocations_for_active_states()
        except Exception:
            pass

    def _activation_order_key(self, state_id: str) -> int:
        return self.activation_order.get(state_id, len(self.activation_order) + 1)

    def _wrap_event_payload(self, value: Any) -> Any:
        """Return event payloads with attribute access for mapping entries."""

        if isinstance(value, Mapping):
            return _EventDataProxy({k: self._wrap_event_payload(v) for k, v in value.items()})
        if isinstance(value, list):
            return [self._wrap_event_payload(v) for v in value]
        return value

    def _select_transitions(self, evt: Event | None) -> list[tuple[ActivationRecord, TransitionSpec]]:
        """Select enabled, nonconflicting transitions from one configuration."""
        def matches(trans: TransitionSpec) -> bool:
            if evt is None:
                return trans.event is None
            if evt.name is None:
                return False
            for token in (trans.event or "").split():
                if token == "*":
                    return True
                # SCXML 3.12.1 treats "go", "go.", and "go.*" as the same token prefix.
                prefix = token[:-2] if token.endswith(".*") else token.removesuffix(".")
                if prefix and (evt.name == prefix or evt.name.startswith(prefix + ".")):
                    return True
            return False

        enabled = {}
        candidates = {}
        for sid in sorted(self.configuration, key=self._activation_order_key):
            leaf = self.activations[sid]
            if any(c.id in self.configuration for c in leaf.children):
                continue
            for owner in reversed(leaf.path()):
                if owner.id not in enabled:
                    enabled[owner.id] = next((t for t in owner.transitions
                        if matches(t) and (t.cond is None or self._eval_condition(t.cond, owner, t.container))), None)
                chosen = enabled[owner.id]
                if chosen is not None:
                    candidates[owner.id] = (owner, chosen)
                    break

        # Two candidates conflict when their exit sets overlap. A descendant
        # source preempts its ancestor. Otherwise the earlier candidate wins.
        selected = []
        for owner, trans in candidates.values():
            roots = {a.id for a in self._compute_exit_roots(owner, trans)}
            exited = {sid for sid in self.configuration
                      if any(a.id in roots for a in self.activations[sid].path())}
            conflicts = [item for item in selected if item[2] & exited]
            ancestors = {a.id for a in owner.path()[:-1]}
            if any(other.id not in ancestors for other, _, _ in conflicts):
                continue
            preempted = {other.id for other, _, _ in conflicts}
            selected = [item for item in selected if item[0].id not in preempted]
            selected.append((owner, trans, exited))
        return sorted(((a, t) for a, t, _ in selected), key=lambda item: self._activation_order_key(item[0].id))

    def _execute_transitions(self, evt: Event | None):
        """Run all exits, then all transition actions, then all entries."""
        if isinstance(evt, InvocationCompletion):
            # Only the qualified completion travels from child to parent. Keep
            # its origin-free compatibility alias ahead of later external events.
            self.events.push_front(InvocationEvent(
                name="done.invoke", data=evt.data, send_id=evt.send_id,
                invokeid=evt.invokeid, run_finalize=False,
            ))
        if isinstance(evt, InvocationEvent) and evt.run_finalize:
            registered = self._invoke_specs.get(evt.invokeid)
            if registered is not None:
                spec, owner = registered
                if owner.id in self.configuration:
                    for block in spec.finalize:
                        self._run_actions(block, owner)
        selected = self._select_transitions(evt)
        if not selected:
            return None
        exit_roots = {root.id for owner, trans in selected
                      for root in self._compute_exit_roots(owner, trans)}
        exited = set()
        for sid in sorted(exit_roots, key=self._activation_order_key, reverse=True):
            exited.update(self._exit_state(self.activations[sid]))
        targets = []
        for owner, trans in selected:
            if trans.container is not None:
                self._run_actions(trans.container, owner)
            targets.extend(trans.target)
        before_enter = set(self.configuration)
        self._enter_target_paths(self.root_activation, targets)
        return selected, self.configuration - before_enter, exited

    def trace_step(self, evt: Event | None = None) -> dict:
        """Execute one microstep and return a standardized trace entry."""

        self._release_delayed_events()
        if evt is not None:
            event_obj = evt
        else:
            event_obj = self.events.pop()

        config_before = set(self.configuration)
        dm_before = dict(self.data_model)
        action_count_before = len(self.action_log)
        fired: List[Dict[str, Any]] = []
        entered: Set[str] = set()
        exited: Set[str] = set()

        def record(event: Event | None) -> bool:
            self._current_event = event
            try:
                result = self._execute_transitions(event)
            finally:
                self._current_event = None
            if result is None:
                return False
            selected, ent, ex = result
            for act, trans in selected:
                fired.append({"source": act.id, "targets": list(trans.target),
                              "event": trans.event, "cond": trans.cond})
            entered.update(ent)
            exited.update(ex)
            return True

        if event_obj is not None:
            if not isinstance(event_obj, InternalEvent):
                self._autoforward_event(event_obj, children_only=True)
            record(event_obj)
        while record(None):
            pass
        if self.ordering_mode == "scion":
            while (completion := self.events.pop_state_completion()) is not None:
                record(completion)
                while record(None):
                    pass

        dm_delta: Dict[str, Any] = {
            k: self.data_model[k]
            for k in self.data_model
            if dm_before.get(k) != self.data_model[k]
        }
        for key in dm_before:
            if key not in self.data_model:
                dm_delta[key] = None
        actions = self.action_log[action_count_before:]

        event_payload = (
            {"name": event_obj.name, "data": event_obj.data}
            if event_obj is not None
            else None
        )

        config_after = set(self.configuration)
        if not entered:
            entered = config_after - config_before
        if not exited:
            exited = config_before - config_after

        filtered_entered = self._filter_states(entered)
        if not filtered_entered:
            filtered_entered = self._filter_states(config_after - config_before)

        filtered_exited = self._filter_states(exited)
        if not filtered_exited:
            filtered_exited = self._filter_states(config_before - config_after)

        filtered_config = self._filter_states(self.configuration)

        filtered_transitions: List[Dict[str, Any]] = []
        for item in fired:
            src = item["source"]
            targets = [t for t in item["targets"] if self._is_user_state(t)]
            if not self._is_user_state(src):
                if not targets:
                    continue
                continue  # skip synthetic transitions entirely
            filtered_transitions.append(
                {
                    "source": src,
                    "targets": targets,
                    "event": item["event"],
                    "cond": item["cond"],
                }
            )

        result = {
            "event": event_payload,
            "firedTransitions": filtered_transitions,
            "enteredStates": sorted(filtered_entered, key=self._activation_order_key),
            "exitedStates": sorted(filtered_exited, key=self._activation_order_key),
            "configuration": sorted(filtered_config, key=self._activation_order_key),
            "actionLog": actions,
            "datamodelDelta": dm_delta,
        }
        # Start pending invocations for active states post-step
        try:
            self._start_invocations_for_active_states()
        except Exception:
            pass
        return result

    def _is_user_state(self, state_id: str) -> bool:
        return bool(state_id) and state_id != self.root_activation.id and not state_id.startswith("$generated-")

    def _filter_states(self, ids: Iterable[str]) -> List[str]:
        if not self._leaf_ids:
            try:
                self._leaf_ids = self.leaf_state_ids()
            except Exception:
                self._leaf_ids = set()
        return [
            sid
            for sid in ids
            if self._is_user_state(sid) and (not self._leaf_ids or sid in self._leaf_ids)
        ]

    # ------------------------------------------------------------------ #
    # Construction helpers
    # ------------------------------------------------------------------ #

    @classmethod
    def from_doc(
        cls,
        doc: Scxml,
        *,
        allow_unsafe_eval: bool = False,
        evaluator: SafeExpressionEvaluator | None = None,
        execution_mode: ExecutionMode | str = ExecutionMode.STRICT,
        ordering_mode: str = "tolerant",
        payload_policy: PayloadPolicy | None = None,
        payload_observer: PayloadObserver | None = None,
    ) -> "DocumentContext":
        """Parse the <scxml> element and build initial configuration.

        Parameters
        ----------
        doc:
            Root ``<scxml>`` element to execute.
        allow_unsafe_eval:
            When ``True`` fall back to Python's ``eval`` for expressions.
        evaluator:
            Optional pre-configured safe evaluator instance.
        execution_mode:
            Controls schema strictness; ``"strict"`` enforces schema fidelity
            while ``"lax"`` tolerates unknown elements and attributes.
        """
        dm_attr = getattr(doc, "datamodel_attribute", "null")
        if not dm_attr or dm_attr == "null":
            doc.datamodel_attribute = "python"
        elif dm_attr not in ("python", "ecmascript"):
            raise ValueError("Only the python and ecmascript datamodels are supported")
        raw_data = doc.model_dump(mode="python")
        raw_data["datamodel_attribute"] = doc.datamodel_attribute

        mode = (
            execution_mode
            if isinstance(execution_mode, ExecutionMode)
            else ExecutionMode(str(execution_mode).lower())
        )

        return cls._from_model(
            doc,
            raw_data,
            allow_unsafe_eval=allow_unsafe_eval,
            evaluator=evaluator,
            execution_mode=mode,
            payload_policy=payload_policy,
            payload_observer=payload_observer,
            source_xml=None,
            ordering_mode=ordering_mode,
        )

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #

    @staticmethod
    def _build_activation_tree(
        node: SCXMLNode,
        parent: Optional[ActivationRecord],
        session_id: str,
        evaluator: SafeExpressionEvaluator,
        allow_unsafe_eval: bool,
        ecmascript_mode: bool = False,
        anonymous_ids: Optional[Dict[int, str]] = None,
        payload: PayloadRuntime | None = None,
    ) -> ActivationRecord:
        """Recursively create activations and collect datamodel entries.

        When ``ecmascript_mode`` is ``True``, ``<data>`` expressions are
        normalized through the ECMAScript normalizer before evaluation so that
        JS literals evaluate correctly in Python (M1P6 D-M1P6-1).
        """
        # The Scxml root has no `id` attribute -- its `name` is metadata, not an
        # identifier, and using it as the activation id collides with state ids
        # of the same value (e.g. <scxml name="menu">...<state id="menu"/></scxml>).
        # The collision wipes the matching state from `_filter_states` outputs
        # because `_is_user_state` rejects anything == root_activation.id.
        if anonymous_ids is None:
            anonymous_ids = anonymous_state_ids(node)
        if isinstance(node, Scxml):
            ident = "__scxml_root__"
        else:
            ident = getattr(node, "id", None) or anonymous_ids[id(node)]
        act = ActivationRecord(id=ident, node=node, parent=parent)
        act.local_data.update(
            DocumentContext._extract_datamodel(
                node, session_id, evaluator, allow_unsafe_eval, ecmascript_mode=ecmascript_mode,
                payload=payload,
            )
        )

        for t in getattr(node, "transition", []):
            trans = TransitionSpec(
                event=getattr(t, "event", None),
                target=list(getattr(t, "target", [])),
                cond=getattr(t, "cond", None),
                container=t,
            )
            act.transitions.append(trans)

        # Collect invocations declared on state-like nodes
        try:
            invokes = getattr(node, "invoke", [])
            if invokes:
                act.invokes = list(invokes)
        except Exception:
            pass

        for _, child in structural_children(node):
            act.add_child(
                DocumentContext._build_activation_tree(
                    child, act, session_id, evaluator, allow_unsafe_eval,
                    ecmascript_mode=ecmascript_mode,
                    anonymous_ids=anonymous_ids, payload=payload,
                )
            )
        return act

    @staticmethod
    def _extract_datamodel(
        node: SCXMLNode,
        session_id: str,
        evaluator: SafeExpressionEvaluator,
        allow_unsafe_eval: bool,
        ecmascript_mode: bool = False,
        payload: PayloadRuntime | None = None,
    ) -> Dict[str, Any]:
        """Return a dict mapping data IDs to values for *node*'s datamodel.

        When ``ecmascript_mode`` is ``True``, ``data.expr`` values are first
        normalized through the ECMAScript normalizer so that JS literals
        (``true``, ``false``, ``null``, object/array expressions) evaluate
        correctly in the Python sandbox (M1P6 D-M1P6-1).
        """
        result: Dict[str, Any] = {}
        for dm in getattr(node, "datamodel", []):
            for data in dm.data:
                value: Any = None
                if data.expr is not None:
                    try:
                        value = DocumentContext._evaluate_static(
                            data.expr, _system_variables(session_id), evaluator, allow_unsafe_eval,
                            ecmascript_mode=ecmascript_mode, payload=payload,
                        )
                    except (SafeEvaluationError, Exception):
                        value = data.expr
                elif data.src:
                    try:
                        value = Path(data.src).read_text(encoding="utf-8")
                    except Exception:
                        value = None
                elif data.content:
                    if all(isinstance(part, str) for part in data.content):
                        value = inline_data_value(data.content)
                    else:
                        value = "".join(str(x) for x in data.content)
                result[data.id] = binary64(value) if payload else value
        return result

    @staticmethod
    def _evaluate_static(
        expr: str,
        env: Mapping[str, Any],
        evaluator: SafeExpressionEvaluator,
        allow_unsafe_eval: bool,
        ecmascript_mode: bool = False,
        payload: PayloadRuntime | None = None,
    ) -> Any:
        """Evaluate ``expr`` during context construction.

        When ``ecmascript_mode`` is ``True`` the expression is first normalized
        from the admitted ECMAScript subset to Python via the
        ``ecmascript_normalizer`` before evaluation (M1P6 D-M1P6-1).
        """
        if ecmascript_mode:
            try:
                expr = _normalize_ecmascript(expr)
            except ECMAScriptNormalizationError:
                pass  # let the evaluator handle (will produce an error value)
            expr, env = prepare_array_calls(expr, env)
        if payload:
            evaluate = (lambda code, local: eval(code, {}, dict(local))) if allow_unsafe_eval else evaluator.evaluate
            return payload.evaluate(None, "expr", expr, env, evaluate, ecmascript_mode)
        if allow_unsafe_eval:
            return eval(expr, {}, dict(env))
        return evaluator.evaluate(expr, env)

    # ------------------------------------------------------------------ #
    # Index and entry helpers
    # ------------------------------------------------------------------ #

    def _index_activations(self, act: ActivationRecord) -> None:
        """Populate ``self.activations`` with the activation tree."""
        self.activations[act.id] = act
        if act.id not in self.activation_order:
            self.activation_order[act.id] = len(self.activation_order)
        for child in act.children:
            self._index_activations(child)

    def _enter_initial_states(self, act: ActivationRecord) -> None:
        """Recursively enter initial states for *act*."""
        node = act.node
        targets: List[str] = []
        if isinstance(node, Scxml):
            targets = node.initial or [c.id for c in act.children[:1]]
        elif isinstance(node, State):
            if node.initial_attribute:
                targets = list(node.initial_attribute)
            elif node.initial:
                transition = node.initial[0].transition
                self._run_actions(transition, act)
                targets = list(transition.target)
            elif act.children:
                targets = [c.id for c in act.children if not isinstance(c.node, History)][:1]
        elif isinstance(node, ScxmlParallelType):
            targets = [c.id for c in act.children if not isinstance(c.node, History)]

        self._enter_target_paths(act, targets)

    def _eval_condition(self, expr: str, act: ActivationRecord, node: Any = None) -> bool:
        """Evaluate a condition using the active datamodel's truth semantics."""
        env = self._scope_env(act)
        env["In"] = self._in_state
        try:
            value = self._evaluate_expr(expr, env, node=node, kind="cond")
            if self._ecmascript_mode:
                # ECMAScript objects (including empty arrays) are truthy.
                if value is not None and not isinstance(value, (bool, int, float, str)):
                    return True
                if isinstance(value, float) and math.isnan(value):
                    return False
            return bool(value)
        except Exception:
            # Signal evaluation failure via error.execution and treat as false
            self._emit_error("error.execution", front=True)
            return False

    # ------------------------------------------------------------------ #
    # State entry/exit helpers
    # ------------------------------------------------------------------ #

    def _run_actions(self, container: Any, act: ActivationRecord) -> None:
        # Each handler or transition is one SCXML executable block. Nested
        # if/foreach actions propagate failures back to this boundary.
        try:
            for kind, payload in self._iter_actions(container):
                self._dispatch_action(kind, payload, act)
        except _ActionError as error:
            self._emit_error(error.event_name, front=error.event_name == "error.execution",
                             alias_front=error.alias_front)

    def _iter_actions(self, container: Any) -> List[tuple[str, Any]]:
        cache = getattr(self, "_action_cache", None)
        if cache is None:
            cache = {}
            setattr(self, "_action_cache", cache)
        key = id(container)
        if key in cache:
            return cache[key]

        sequence = self._build_action_sequence(container)
        cache[key] = sequence
        return sequence

    def _build_action_sequence(self, container: Any) -> List[tuple[str, Any]]:
        from .execution_order import ACTION_FIELDS, ordered_children

        children = ordered_children(container)
        if children is not None:
            return [(kind, item) for kind, item in children if kind in ACTION_FIELDS]
        # Prefer the original XML child order when available
        try:
            order_seq = self.json_order.get(id(container))
        except Exception:
            order_seq = None
        if order_seq is not None:
            counters: Dict[str, int] = defaultdict(int)
            ordered: List[tuple[str, Any]] = []
            for local in order_seq:
                action = self._lookup_action(container, local, counters)
                if action is not None:
                    ordered.append(action)
            return ordered

        raw = self.json_lookup.get(id(container))
        if isinstance(raw, dict):
            ordered = self._build_action_sequence_from_json(container, raw)
            if ordered is not None:
                return ordered

        if hasattr(container, "__dataclass_fields__"):
            dataclass_obj = container
        elif hasattr(container, "model_dump"):
            try:
                cls = getattr(dataclasses_module, type(container).__name__)
            except AttributeError:
                return []
            # Read only the child order from a rebuilt dataclass. Leave out None
            # fields: a body-less <content> dumps ``content: None``, which the
            # rebuild cannot iterate (ERRATA-029). No element field has a
            # non-None default, so the child elements are unchanged.
            data = container.model_dump(mode="python", exclude_none=True)
            dataclass_obj = _ACTION_SERIALIZER._to_dataclass(cls, data)
        else:
            return []

        try:
            xml_str = _ACTION_SERIALIZER.to_string(dataclass_obj)
        except Exception:
            return []

        try:
            root = ET.fromstring(xml_str)
        except ET.ParseError:
            return []

        indices: Dict[str, int] = defaultdict(int)
        ordered: List[tuple[str, Any]] = []

        for child in list(root):
            local = self._local_name(child.tag)
            if local == "raise" and hasattr(container, "raise_value"):
                items = getattr(container, "raise_value", [])
                idx = indices["raise_value"]
                if idx < len(items):
                    ordered.append(("raise", items[idx]))
                indices["raise_value"] += 1
            elif local == "if" and hasattr(container, "if_value"):
                items = getattr(container, "if_value", [])
                idx = indices["if_value"]
                if idx < len(items):
                    ordered.append(("if", items[idx]))
                indices["if_value"] += 1
            elif local == "foreach" and hasattr(container, "foreach"):
                items = getattr(container, "foreach", [])
                idx = indices["foreach"]
                if idx < len(items):
                    ordered.append(("foreach", items[idx]))
                indices["foreach"] += 1
            elif local == "assign" and hasattr(container, "assign"):
                items = getattr(container, "assign", [])
                idx = indices["assign"]
                if idx < len(items):
                    ordered.append(("assign", items[idx]))
                indices["assign"] += 1
            elif local == "log" and hasattr(container, "log"):
                items = getattr(container, "log", [])
                idx = indices["log"]
                if idx < len(items):
                    ordered.append(("log", items[idx]))
                indices["log"] += 1
            elif local == "script" and hasattr(container, "script"):
                items = getattr(container, "script", [])
                idx = indices["script"]
                if idx < len(items):
                    ordered.append(("script", items[idx]))
                indices["script"] += 1
            elif local == "send" and hasattr(container, "send"):
                items = getattr(container, "send", [])
                idx = indices["send"]
                if idx < len(items):
                    ordered.append(("send", items[idx]))
                indices["send"] += 1
            elif local == "cancel" and hasattr(container, "cancel"):
                items = getattr(container, "cancel", [])
                idx = indices["cancel"]
                if idx < len(items):
                    ordered.append(("cancel", items[idx]))
                indices["cancel"] += 1
            elif local == "elseif" and getattr(container, "elseif", None) is not None:
                ordered.append(("elseif", container.elseif))
            elif local == "else" and getattr(container, "else_value", None) is not None:
                ordered.append(("else", container.else_value))
            else:
                # ignore unsupported executable content for now
                continue

        return ordered

    @staticmethod
    def _local_name(tag: str) -> str:
        return tag.rsplit("}", 1)[-1] if "}" in tag else tag

    def _build_action_sequence_from_json(
        self, container: Any, raw: Dict[str, Any]
    ) -> Optional[List[tuple[str, Any]]]:
        if "elseif" in raw or "else_value" in raw:
            return None

        # Only use JSON ordering when the structure contains a single action type;
        # mixed types rely on XML round-tripping for fidelity.
        action_keys = [key for key in raw.keys() if key in {
            "raise_value",
            "if_value",
            "foreach",
            "assign",
            "log",
            "script",
            "send",
            "cancel",
        }]
        if len(set(action_keys)) <= 1:
            ordered: List[tuple[str, Any]] = []
            list_map: Dict[str, tuple[str, str]] = {
                "raise_value": ("raise_value", "raise"),
                "if_value": ("if_value", "if"),
                "foreach": ("foreach", "foreach"),
                "assign": ("assign", "assign"),
                "log": ("log", "log"),
                "script": ("script", "script"),
                "send": ("send", "send"),
                "cancel": ("cancel", "cancel"),
            }
            for key in action_keys:
                attr_name, action_kind = list_map[key]
                items = list(getattr(container, attr_name, []) or [])
                for item in items:
                    ordered.append((action_kind, item))
            return ordered

        return None

    def _dispatch_action(self, kind: str, payload: Any, act: ActivationRecord) -> None:
        if kind == "assign":
            self._do_assign(payload, act)
        elif kind == "log":
            self._do_log(payload, act)
        elif kind == "raise":
            self.events.push(InternalEvent(name=payload.event))
        elif kind == "if":
            self._do_if(payload, act)
        elif kind == "foreach":
            self._do_foreach(payload, act)
        elif kind == "send":
            self._do_send(payload, act)
        elif kind == "cancel":
            self._do_cancel(payload, act)
        elif kind == "script":
            self._do_script(payload, act)
        else:
            logger.debug("Ignoring unsupported executable action: %s", kind)

    def _do_if(self, block: Any, act: ActivationRecord) -> None:
        branches = self._split_if_branches(block)
        for branch in branches:
            if branch["kind"] != "else" and not self._eval_condition(
                branch.get("cond") or "False", act, branch.get("marker", block)
            ):
                continue
            for action_kind, payload in branch["actions"]:
                self._dispatch_action(action_kind, payload, act)
            break

    def _do_foreach(self, block: Any, act: ActivationRecord) -> None:
        env = self._scope_env(act)
        try:
            iterable = self._evaluate_expr(block.array or "[]", env)
        except (SafeEvaluationError, Exception):
            raise _ActionError("error.execution")
        # Validate index/item identifiers
        def _valid_ident(name: str) -> bool:
            return isinstance(name, str) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name) is not None

        index_name = getattr(block, "index", None)
        item_name = getattr(block, "item", None)
        if (index_name and not _valid_ident(index_name)) or (item_name and not _valid_ident(item_name)):
            raise _ActionError("error.execution")

        try:
            iterator = list(iterable)
        except TypeError:
            raise _ActionError("error.execution")
        for idx, item in enumerate(iterator):
            if index_name:
                self._set_variable(index_name, idx, act)
            if item_name:
                self._set_variable(item_name, item, act)
            for kind, payload in self._iter_actions(block):
                self._dispatch_action(kind, payload, act)

    def _do_send(self, send: Any, act: ActivationRecord) -> None:
        env = self._scope_env(act)
        event_name = getattr(send, "event", None)
        if event_name is None and getattr(send, "eventexpr", None) is not None:
            try:
                event_name = self._evaluate_expr(send.eventexpr, env)
            except (SafeEvaluationError, Exception):
                event_name = None
        if not event_name:
            logger.warning("<send> missing event name; action skipped")
            return

        send_type = self._send_type(send, env)
        if send_type in HOST_PROCESSOR_TYPES:
            self._do_host_send(send, event_name, env, act)
            return
        if send_type not in SCXML_PROCESSOR_TYPES and self.reject_unsupported_send_types:
            raise _ActionError("error.execution")  # SCXML 1.0 section 6.2.5

        target = getattr(send, "target", None)
        if target is None and getattr(send, "targetexpr", None) is not None:
            try:
                target = self._evaluate_expr(send.targetexpr, env)
            except Exception as exc:
                raise _ActionError("error.execution") from exc
            if not isinstance(target, str) or not target:
                raise _ActionError("error.execution")
        # Special target to bubble to parent as an external event
        if target and (target in {"#_parent", "#_scxml_parent"} or target == self._parent_location):
            payload = self._build_send_payload(send, env, act)
            send_id = getattr(send, "id", None)
            if not send_id:
                # mark as parent-bubble event for the invoker pump
                send_id = f"$to-parent:{uuid4()}"
            event_obj = Event(name=str(event_name), data=payload, send_id=send_id)
            # Respect delay/delayexpr semantics: schedule on the child's queue,
            # then the invoker will bubble to the parent when due.
            if getattr(send, "delayexpr", None) is not None:
                try:
                    delay_value = self._evaluate_expr(send.delayexpr, env)
                except (SafeEvaluationError, Exception):
                    delay_value = None
                delay_seconds = self._parse_delay(delay_value)
            else:
                delay_seconds = self._parse_delay(getattr(send, "delay", None))
            if delay_seconds is None:
                delay_seconds = 0.0
            self._schedule_event(event_obj, delay_seconds)
            return

        # Special target to send to invoked child(ren) from this state or nearest ancestor
        if target and str(target) in {"#_child", "#_scxml_child", "#_invokedChild"}:
            payload = self._build_send_payload(send, env, act)
            # Find invocations associated with this state or nearest ancestor with invocations
            ids: list[str] = []
            cur = act
            while cur is not None and not ids:
                ids = list(self.invocations_by_state.get(cur.id, []))
                cur = cur.parent
            if not ids:
                raise _ActionError("error.communication")
            for inv_id in ids:
                handler = self.invocations.get(inv_id)
                if handler:
                    try:
                        handler.send(str(event_name), payload)
                    except Exception:
                        raise _ActionError("error.communication")
            return
        # An SCXML processor location addresses this session's event queue.
        self_target = target == f"#_scxml_{self._session_id}"
        child_target = isinstance(target, str) and target.startswith("#_scxml_") and not self_target
        # Explicit target to a specific invocation by id: target="#_<id>"
        if isinstance(target, str) and target.startswith("#_") and target != "#_internal" and not (self_target or child_target):
            inv_id = target[2:]
            payload = self._build_send_payload(send, env, act)
            handler = self.invocations.get(inv_id)
            if handler:
                try:
                    handler.send(str(event_name), payload)
                except Exception:
                    raise _ActionError("error.communication")
            else:
                raise _ActionError("error.communication")
            return

        if target and not (self_target or child_target) and str(target) not in {"#_internal", "_internal"}:
            logger.warning(
                "External <send> target '%s' is not supported yet; skipping", target
            )
            # Signal communication error per SCXML error event guidance
            raise _ActionError("error.communication")

        delay_seconds = self._send_delay_seconds(send, env)
        send_id = self._send_id(send, act)
        payload = self._build_send_payload(send, env, act)
        if child_target:
            self._schedule_event(SessionSend(
                name=str(event_name), data=payload, send_id=send_id, target=target,
                origin=f"#_scxml_{self._session_id}", origintype=SCXML_PROCESSOR,
            ), delay_seconds)
            return
        internal = target in ("#_internal", "_internal")
        # An external event from this session's SCXML processor, addressed to
        # itself or untargeted, names this session as its origin (ERRATA-028).
        event_type = InternalEvent if internal else Event
        if self._parent_location is not None and delay_seconds > 0:
            event_type = InternalTimer if internal else LocalTimer
        event_obj = event_type(
            name=str(event_name), data=payload, send_id=send_id,
            origin=None if internal else f"#_scxml_{self._session_id}",
            origintype=None if internal else SCXML_PROCESSOR,
        )
        self._schedule_event(event_obj, delay_seconds)

    def _send_type(self, send: Any, env: Mapping[str, Any]) -> str:
        if getattr(send, "typeexpr", None) is not None:
            try:
                return str(self._evaluate_expr(send.typeexpr, env))
            except Exception as exc:
                if self.reject_unsupported_send_types:
                    raise _ActionError("error.execution") from exc
                return "scxml"  # historical behaviour: type not consulted
        return str(getattr(send, "type_value", None) or "scxml")

    def _send_delay_seconds(self, send: Any, env: Mapping[str, Any]) -> Fraction:
        delay_seconds: Optional[Fraction]
        if getattr(send, "delayexpr", None) is not None:
            try:
                delay_value = self._evaluate_expr(send.delayexpr, env)
            except (SafeEvaluationError, Exception):
                delay_value = None
            delay_seconds = self._parse_delay(delay_value)
        else:
            delay_seconds = self._parse_delay(getattr(send, "delay", None))
        if delay_seconds is None:
            logger.warning(
                "Unable to parse <send> delay '%s'; treating as immediate",
                getattr(send, "delay", None),
            )
            delay_seconds = Fraction(0)
        return delay_seconds

    def _send_id(self, send: Any, act: ActivationRecord) -> Optional[str]:
        send_id = getattr(send, "id", None)
        if not send_id and getattr(send, "idlocation", None):
            send_id = str(uuid4())
            self._set_variable(send.idlocation, send_id, act)
        return send_id

    def _do_host_send(self, send: Any, event_name: Any, env: Mapping[str, Any],
                      act: ActivationRecord) -> None:
        """Hand a message to the host: it leaves the session (EXTENSION)."""
        if getattr(send, "target", None) is not None or getattr(send, "targetexpr", None) is not None:
            raise _ActionError("error.execution")  # no addresses: section 6.2.4
        delay_seconds = self._send_delay_seconds(send, env)
        send_id = self._send_id(send, act)
        payload = self._build_send_payload(send, env, act, host=True)
        self._schedule_event(HostSend(name=str(event_name), data=payload, send_id=send_id),
                             delay_seconds)
        if self._payload:
            self._payload.observe(send, "send", payload)

    def _do_cancel(self, cancel: Any, act: ActivationRecord) -> None:
        env = self._scope_env(act)
        send_id = getattr(cancel, "sendid", None)
        if send_id is None and getattr(cancel, "sendidexpr", None) is not None:
            try:
                send_id = self._evaluate_expr(cancel.sendidexpr, env)
            except (SafeEvaluationError, Exception):
                send_id = None
        if not send_id:
            logger.warning("<cancel> missing send identifier; action skipped")
            return

        queued = self.events.cancel(str(send_id))
        delayed = self._cancel_delayed_event(str(send_id))
        if not (queued or delayed):
            logger.warning("<cancel> could not find pending send with id '%s'", send_id)

    def _do_script(self, script: Any, act: ActivationRecord) -> None:
        """Execute a ``<script>`` block.

        For the ``python`` datamodel, script execution is not yet implemented
        and emits a warning.  For the ``ecmascript`` datamodel (M1P6 D-M1P6-2),
        the script body is normalized from the admitted ECMAScript subset to
        Python statements and then executed via ``exec()`` against the current
        datamodel scope so that assignments to datamodel locations take effect.
        """
        if not getattr(self, "_ecmascript_mode", False):
            logger.warning("<script> execution is not yet implemented; skipping block")
            return

        # Collect the script body from the script element.
        # The pydantic schema wraps the text as: content=[{'content': ['text']}]
        body: str = ""
        if isinstance(script, str):
            body = script
        elif hasattr(script, "content") and script.content:
            parts = []
            def _extract_text(node):
                if isinstance(node, str):
                    parts.append(node)
                elif isinstance(node, dict):
                    for v in node.values():
                        _extract_text(v)
                elif isinstance(node, list):
                    for item in node:
                        _extract_text(item)
            _extract_text(script.content)
            body = "".join(parts)
        if not body or not body.strip():
            return

        env = self._scope_env(act)
        try:
            py_body = _normalize_ecmascript_script(body, datamodel_names=env.keys())
        except ECMAScriptNormalizationError as exc:
            logger.warning(
                "<script> body contains unsupported ECMAScript (%s): %s",
                exc.diagnostic,
                exc,
            )
            raise _ActionError("error.execution")

        # Build a mutable local namespace from the current scope so that
        # assignments within the script propagate back to the datamodel.
        py_body, script_env = prepare_array_calls(py_body, env, mode="exec")
        local_ns = dict(script_env)
        try:
            exec(py_body, {}, local_ns)  # noqa: S102
        except Exception as exc:
            logger.warning("<script> execution failed: %s", exc)
            raise _ActionError("error.execution")

        # Write back any variables that changed to their canonical location.
        # We always write back dicts and lists because they may have been
        # mutated in-place (e.g. t_INPUTS['key'] = val changes the dict
        # without replacing the reference, so an identity check would miss it).
        for varname, new_value in local_ns.items():
            if varname.startswith("_") or varname == "In":
                continue
            old_value = env.get(varname)
            changed = new_value is not old_value
            if not changed and isinstance(new_value, (dict, list)):
                # Mutable container: always write back in case of in-place mutation.
                changed = True
            if changed:
                try:
                    self._set_variable(varname, new_value, act)
                except Exception:
                    pass

    def _build_send_payload(
        self, send: Any, env: Mapping[str, Any], act: ActivationRecord, *, host: bool = False
    ) -> Any:
        payload: Dict[str, Any] = {}

        for param in getattr(send, "param", []) or []:
            name = getattr(param, "name", None)
            if not name:
                continue
            value: Any = None
            if getattr(param, "expr", None) is not None:
                try:
                    value = self._evaluate_expr(param.expr, env, node=param if host else None)
                except Exception:
                    if host and self._payload:
                        self._emit_error("error.execution")
                        continue
                    value = None
            elif getattr(param, "location", None):
                value = self._resolve_variable(param.location, act)
            payload[name] = value

        namelist = getattr(send, "namelist", None)
        if namelist:
            for name in namelist.split():
                payload[name] = env.get(name)

        content_items = getattr(send, "content", []) or []
        if content_items:
            content_value = self._resolve_send_content(content_items, env, host=host)
            if content_value is not None:
                payload.setdefault("content", content_value)

        if host and self._payload:
            return binary64(payload) or None
        return payload or None

    def _resolve_send_content(
        self, content_items: Iterable[Any], env: Mapping[str, Any], *, host: bool = False
    ) -> Any:
        for content in content_items:
            materialized = self._materialize_content_value(content, env, host=host)
            if materialized is not None:
                return materialized
        return None

    def _materialize_content_value(
        self, content_obj: Any, env: Mapping[str, Any], *, host: bool = False
    ) -> Any:
        expr = getattr(content_obj, "expr", None)
        if expr is not None:
            try:
                return self._evaluate_expr(expr, env, node=content_obj if host else None)
            except Exception:
                if host and self._payload:
                    self._emit_error("error.execution")
                return None

        raw = self.json_lookup.get(id(content_obj))
        if raw is None:
            if hasattr(content_obj, "model_dump"):
                raw = content_obj.model_dump(mode="json", exclude_unset=True)
            else:
                raw = content_obj

        items = raw.get("content") if isinstance(raw, dict) else raw
        if items is None:
            return ""
        if isinstance(items, list) and all(isinstance(item, str) for item in items):
            return "".join(items)
        return items

    def _split_if_branches(self, block: Any) -> List[Dict[str, Any]]:
        from .execution_order import ACTION_FIELDS, MARKER_FIELDS, ordered_children

        children = ordered_children(block)
        if children is not None:
            branches = [{"kind": "if", "cond": block.cond, "actions": []}]
            for kind, item in children:
                if kind in MARKER_FIELDS:
                    branches.append({"kind": kind, "cond": getattr(item, "cond", None), "marker": item, "actions": []})
                elif kind in ACTION_FIELDS:
                    branches[-1]["actions"].append((kind, item))
            return branches
        order_seq = self.json_order.get(id(block))
        if order_seq is None:
            try:
                cls = getattr(dataclasses_module, type(block).__name__)
            except AttributeError:
                return []
            data = block.model_dump(mode="python", exclude_none=True)  # ERRATA-029
            dataclass_obj = _ACTION_SERIALIZER._to_dataclass(cls, data)
            try:
                xml_str = _ACTION_SERIALIZER.to_string(dataclass_obj)
                root = ET.fromstring(xml_str)
                order_seq = [self._local_name(child.tag) for child in list(root)]
            except Exception:
                order_seq = []

        counters: Dict[str, int] = defaultdict(int)
        branches: List[Dict[str, Any]] = [
            {"kind": "if", "cond": block.cond, "actions": []}
        ]
        current = branches[0]

        for local in order_seq:
            if local == "elseif":
                markers = block.elseif if isinstance(block.elseif, list) else [block.elseif]
                index = counters["elseif"]
                counters["elseif"] += 1
                cond = getattr(markers[index], "cond", None) if index < len(markers) else None
                current = {"kind": "elseif", "cond": cond, "actions": [],
                           "marker": markers[index] if index < len(markers) else None}
                branches.append(current)
                continue
            if local == "else":
                current = {"kind": "else", "cond": None, "actions": []}
                branches.append(current)
                continue

            action = self._lookup_action(block, local, counters)
            if action is not None:
                current["actions"].append(action)

        return branches

    def _lookup_action(
        self,
        container: Any,
        local: str,
        counters: Dict[str, int],
    ) -> Optional[tuple[str, Any]]:
        mapping: Dict[str, tuple[str, str]] = {
            "raise": ("raise_value", "raise"),
            "if": ("if_value", "if"),
            "foreach": ("foreach", "foreach"),
            "assign": ("assign", "assign"),
            "log": ("log", "log"),
            "script": ("script", "script"),
            "send": ("send", "send"),
            "cancel": ("cancel", "cancel"),
        }
        if local not in mapping:
            return None
        attr_name, kind = mapping[local]
        items = getattr(container, attr_name, []) or []
        idx = counters[attr_name]
        counters[attr_name] += 1
        if idx >= len(items):
            return None
        return kind, items[idx]

    def _set_variable(self, name: str, value: Any, act: ActivationRecord) -> None:
        for frame in reversed(act.path()):
            if name in frame.local_data:
                frame.local_data[name] = value
                return
        if name in self.data_model:
            self.data_model[name] = value
        else:
            # Default to the global datamodel for new variables
            self.data_model[name] = value

    def _resolve_variable(self, name: str, act: ActivationRecord) -> Any:
        env = self._scope_env(act)
        return env.get(name)

    @property
    def logical_clock_seconds(self) -> Fraction:
        """Return the last sampled or explicitly advanced session time in seconds."""
        return _seconds(self._timer_now)

    def _schedule_event(self, event: Event, delay: float | Fraction) -> None:
        if delay <= 0:
            self._dispatch_scheduled_event(event)
            return
        # All sends in this dispatch share a scheduling instant.
        if self._use_wall_clock and not self.delayed_events:
            self._timer_now = _seconds(time.monotonic())
        due = self.logical_clock_seconds + _seconds(delay)
        self.delayed_events.append((due, event))
        self.delayed_events.sort(key=lambda item: item[0])

    def _dispatch_scheduled_event(self, event: Event) -> None:
        """Deliver a send that is due now.

        A host send leaves the session through the host outbox (EXTENSION);
        a send addressed to a child session goes to that live child, or raises
        ``error.communication``; any other send enters this session's queue.
        """
        if isinstance(event, HostSend):
            self._host_outbox.append(event)
            return
        if not isinstance(event, SessionSend):
            self.events.push(event)
            return
        for handler in self.invocations.values():
            if isinstance(handler, SCXMLChildHandler) and handler.location == event.target:
                handler.send_event(Event(
                    name=event.name, data=event.data, send_id=event.send_id,
                    origin=event.origin, origintype=event.origintype,
                ))
                return
        raise _ActionError("error.communication")

    def _cancel_delayed_event(self, send_id: str) -> bool:
        before = len(self.delayed_events)
        self.delayed_events = [(due, evt) for due, evt in self.delayed_events if evt.send_id != send_id]
        return len(self.delayed_events) != before

    def _release_delayed_events(self) -> None:
        if not self.delayed_events:
            return
        if self._use_wall_clock:
            self._timer_now = _seconds(time.monotonic())
        ready: List[tuple[Fraction, Event]] = []
        remaining: List[tuple[Fraction, Event]] = []
        for due, evt in self.delayed_events:
            if due <= self._timer_now:
                ready.append((due, evt))
            else:
                remaining.append((due, evt))
        self.delayed_events = remaining
        for _, evt in sorted(ready, key=lambda item: item[0]):
            try:
                self._dispatch_scheduled_event(evt)
            except _ActionError as exc:
                self._emit_error(exc.event_name, front=False)

    def _next_timer_delay(self) -> Fraction | None:
        """Return the least remaining delay across live SCXML sessions."""
        delay = None
        if self.delayed_events:
            delay = max(Fraction(0), self.delayed_events[0][0] - self.logical_clock_seconds)
        for handler in self.invocations.values():
            if isinstance(handler, SCXMLChildHandler) and handler.child is not None:
                child_delay = handler.child._next_timer_delay()
                if child_delay is not None and (delay is None or child_delay < delay):
                    delay = child_delay
        return delay

    def _move_clocks(self, seconds: Fraction) -> Callable[[], None]:
        """Move the whole live tree before any addressed send can start a timer."""
        self._use_wall_clock = False
        self._timer_now = self.logical_clock_seconds + seconds
        children = []
        for handler in self.invocations.values():
            if isinstance(handler, SCXMLChildHandler):
                if handler.child is not None:
                    children.append((handler, handler.child._move_clocks(seconds)))
            elif seconds:
                children.append((handler, None))

        def release() -> None:
            self._release_delayed_events()
            for handler, release_child in children:
                if release_child is None:
                    handler.advance_time(float(seconds))
                elif handler.child is not None:
                    release_child()
                    handler._pump()

        return release

    def run_for(self, seconds: float | Fraction, steps: int | None = None) -> None:
        """Settle ready events and each deadline through a logical interval.

        :param seconds: Nonnegative interval in seconds.
        :param steps: Bound root microsteps and deadline visits separately.
        :returns: None. Stop at the current instant if the limit is reached.
        """
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("Expected a finite nonnegative interval")
        remaining = _seconds(seconds)
        visits = steps
        interval = Fraction(0)
        while steps is None or steps > 0:
            release = self._move_clocks(interval)
            release()
            remaining -= interval
            while self.events:
                self.microstep()
                if steps is not None:
                    steps -= 1
                    if steps == 0:
                        return
            if not remaining or visits == 0:
                return
            delay = self._next_timer_delay()
            interval = remaining if delay is None else min(delay, remaining)
            if interval <= 0 or remaining - interval == remaining:
                raise RuntimeError("Timer advance made no progress")
            if visits is not None:
                visits -= 1

    def advance_time(self, seconds: float | Fraction) -> None:
        """Release due sends without consuming the root event queue."""
        if seconds < 0:
            return
        elapsed = _seconds(seconds)
        self._use_wall_clock = False
        self._timer_now = self.logical_clock_seconds + elapsed
        self._release_delayed_events()
        # Propagate time to active invocations (child machines)
        for handler in list(self.invocations.values()):
            try:
                handler.advance_time(elapsed if isinstance(handler, SCXMLChildHandler) else float(seconds))
            except Exception:
                continue

    # -------------------------------
    # Invoke lifecycle
    # -------------------------------
    def _start_invocations_for_state(self, act: ActivationRecord) -> None:
        for inv in getattr(act, "invokes", []) or []:
            explicit_id = getattr(inv, "id", None)
            inv_id = explicit_id or f"$invoke-{uuid4()}"
            # Reflect the chosen invocation id into idlocation, when provided
            if getattr(inv, "idlocation", None):
                self._set_variable(inv.idlocation, inv_id, act)

            # Evaluate type and src if expressions provided
            env = self._scope_env(act)
            inv_type = getattr(inv, "type_value", None) or "scxml"
            if getattr(inv, "typeexpr", None):
                try:
                    inv_type = str(self._evaluate_expr(inv.typeexpr, env))
                except Exception:
                    # signal evaluation failure
                    try:
                        self._emit_error("error.execution", front=True)
                    except Exception:
                        self._emit_error("error.execution", front=False)
            # Normalize well-known SCXML type URI
            if str(inv_type).strip().lower() in {"http://www.w3.org/tr/scxml", "http://www.w3.org/tr/scxml/", "w3c:scxml"}:
                inv_type = "scxml"
            inv_src = getattr(inv, "src", None)
            if getattr(inv, "srcexpr", None):
                try:
                    inv_src = self._evaluate_expr(inv.srcexpr, env)
                except Exception:
                    try:
                        self._emit_error("error.execution", front=True)
                    except Exception:
                        self._emit_error("error.execution", front=False)
            # Resolve file: URIs and relative paths using the parent's base_dir
            if isinstance(inv_src, str):
                src_text = inv_src
                if src_text.startswith("file:"):
                    src_text = src_text[5:]
                try:
                    p = Path(src_text)
                    if not p.is_absolute() and self._base_dir is not None:
                        inv_src = (self._base_dir / p).resolve()
                    else:
                        inv_src = p
                except Exception:
                    pass

            payload = self._build_invoke_payload(inv, env, act)

            try:
                handler = self.invoke_registry.create(
                    inv_type, inv_src, payload, autostart=True,
                    on_done=lambda data, _id=inv_id: self._on_invoke_done(_id, data)
                )
                try:
                    mode = str(self.ordering_mode).lower()
                    if isinstance(handler, SCXMLChildHandler) or mode in {"strict", "scion"}:
                        handler.set_emitter(self.events.push)
                    else:
                        handler.set_emitter(self.events.push_front)
                except Exception:
                    pass
                if isinstance(handler, SCXMLChildHandler):
                    handler.parent_location = f"#_scxml_{self._session_id}"
                    if not self._use_wall_clock:
                        handler.logical_start = self.logical_clock_seconds
                # Inform handler of invocation id for SCXML Event I/O metadata if supported
                try:
                    setattr(handler, 'invoke_id', inv_id)
                except Exception:
                    pass
                self.invocations[inv_id] = handler
                self.invocations_by_state.setdefault(act.id, []).append(inv_id)
                self._invoke_specs[inv_id] = (inv, act)
                # Record autoforward setting
                af = getattr(inv, "autoforward", None)
                self.invocations_autoforward[inv_id] = str(af).lower().endswith("true") if af is not None else False
                handler.start()
                # If a child-machine handler failed to initialize (e.g., bad src),
                # surface a communication error to the parent queue.
                try:
                    tname = getattr(handler, 'type_name', '')
                    if inv_id in self.invocations and tname in {"scxml", "scjson"} and handler.child is None:
                        self._emit_error("error.communication", front=False)
                except Exception:
                    pass
            except Exception:
                self.events.push(InternalEvent(name="error.communication"))
            if self.ordering_mode == "scion":
                # The synchronous startup/input snapshot precedes delivery from
                # an invoked session. Leave its real completion in the queue.
                continue
            # Process any immediately available done.invoke events so that
            # generic/specific done transitions can fire during initialization.
            try:
                while (head := self.events.peek()) is not None:
                    if not getattr(head, "name", "").startswith("done.invoke"):
                        break
                    head_evt = self.events.pop()
                    if head_evt is None:
                        break
                    # Only consume now when a transition for this event exists; otherwise
                    # keep the event queued for normal processing.
                    self._current_event = head_evt
                    if isinstance(head_evt, InvocationEvent) and head_evt.run_finalize:
                        try:
                            self._execute_transitions(head_evt)
                        finally:
                            self._current_event = None
                        continue
                    sel = self._select_transitions(head_evt)
                    if not sel:
                        # If an id-specific event is at the head but only a
                        # generic done.invoke transition exists, consume the
                        # next generic event now and restore the id-specific
                        # to the front.
                        name = getattr(head_evt, "name", "")
                        if name.startswith("done.invoke.") and (nxt := self.events.peek()) is not None:
                            if getattr(nxt, "name", "") == "done.invoke":
                                # Check if generic would fire
                                gen_evt = Event(name="done.invoke", data=head_evt.data, send_id=getattr(head_evt, "send_id", None))
                                sel_gen = self._select_transitions(gen_evt)
                                if sel_gen:
                                    # Pop the generic event and process it
                                    _ = self.events.pop()
                                    self._current_event = gen_evt
                                    self._execute_transitions(gen_evt)
                                    self._current_event = None
                                    # Restore id-specific to the front
                                    self.events.push_front(head_evt)
                                    self._current_event = None
                                    continue
                        # If a generic event is at the head but only an
                        # id-specific transition exists, consume the
                        # id-specific next and restore the generic to the
                        # front.
                        if name == "done.invoke" and (nxt := self.events.peek()) is not None:
                            if isinstance(getattr(nxt, "name", None), str) and nxt.name.startswith("done.invoke."):
                                sel_id = self._select_transitions(nxt)
                                if sel_id:
                                    # Pop the id-specific now, then restore generic
                                    _ = self.events.pop()
                                    self.events.push_front(head_evt)
                                    self._current_event = nxt
                                    self._execute_transitions(nxt)
                                    self._current_event = None
                                    continue
                        # put back at front and stop consuming
                        try:
                            self.events.push_front(head_evt)
                        finally:
                            self._current_event = None
                        break
                    self._execute_transitions(head_evt)
                    self._current_event = None
            except Exception:
                pass

    def _build_invoke_payload(self, inv: Any, env: Dict[str, Any], act: ActivationRecord) -> Any:
        payload: Dict[str, Any] = {}
        for param in getattr(inv, "param", []) or []:
            name = getattr(param, "name", None)
            if not name:
                continue
            value: Any = None
            if getattr(param, "expr", None) is not None:
                try:
                    value = self._evaluate_expr(param.expr, env)
                except Exception:
                    value = None
            elif getattr(param, "location", None):
                value = self._resolve_variable(param.location, act)
            payload[name] = value
        namelist = getattr(inv, "namelist", None)
        if namelist:
            for name in namelist.split():
                if name not in env:
                    raise ValueError(f"namelist variable '{name}' is not defined")
                payload[name] = env.get(name)
        content_items = getattr(inv, "content", []) or []
        if content_items:
            cv = self._resolve_send_content(content_items, env)
            if cv is not None:
                payload.setdefault("content", cv)
        return payload or None

    def _on_invoke_done(self, inv_id: str, data: Any = None) -> None:
        handler = self.invocations.get(inv_id)
        completion = Event(name=f"done.invoke.{inv_id}", data=data, send_id=inv_id)
        if isinstance(handler, SCXMLChildHandler):
            # Deliver real completion after earlier child outputs.
            self.events.push(handler.child_event(completion, completion=True))
        else:
            alias = Event(name="done.invoke", data=data, send_id=inv_id)
            spec_act = self._invoke_specs.get(inv_id)
            if spec_act is not None:
                spec, act = spec_act
                try:
                    self._run_finalize(spec, act, inv_id, data)
                except Exception:
                    pass
            # Keep mock and custom-handler completion ordering.
            if self.ordering_mode == "scion":
                self.events.push_front(alias)
                self.events.push_front(completion)
            elif getattr(handler, "_prefer_front_done", False):
                self.events.push_front(completion)
                self.events.push_front(alias)
            else:
                self.events.push(completion)
                self.events.push(alias)
        handler = self.invocations.pop(inv_id, None)
        if handler:
            try:
                handler.stop()
            except Exception:
                pass

    def _cancel_invocations_for_state(self, act: ActivationRecord) -> None:
        ids = list(self.invocations_by_state.get(act.id, []))
        for inv_id in ids:
            handler = self.invocations.get(inv_id)
            spec_act = self._invoke_specs.pop(inv_id, None)
            live_child = isinstance(handler, SCXMLChildHandler) and handler.child is not None
            self.events.close_invocation(inv_id, canceled=live_child)
            if handler:
                try:
                    handler.cancel()
                except Exception:
                    pass
                # Preserve the compatibility hook for mock or unavailable children.
                if spec_act is not None and not live_child:
                    spec, inv_act = spec_act
                    try:
                        self._run_finalize(spec, inv_act, inv_id, None)
                    except Exception:
                        pass
            # Keep handler mapping for post-microstep inspection, but mark canceled via handler.cancel().
        # Clear ancestor lookup to prevent future parent->child sends to canceled invocations
        if ids:
            self.invocations_by_state[act.id] = [x for x in self.invocations_by_state.get(act.id, []) if x not in set(ids)]
        # Mark state as no longer started
        try:
            self._invocations_started_for_state.discard(act.id)
        except Exception:
            pass

    def _start_invocations_for_active_states(self) -> None:
        """Start invocations for states that are active and not yet started.

        According to spec, invokes are executed at macrostep end for states
        entered and not exited during the step.
        """
        pending = [act for sid in self.configuration
                   if sid not in self._invocations_started_for_state
                   and (act := self.activations.get(sid)) is not None and act.invokes]
        if len(pending) > 1 and any(
            (getattr(ancestor.node, "region_order", None) is not None
             or getattr(ancestor.node, "state_order", None) is not None)
            for act in pending for ancestor in act.path()[:-1]
        ):
            pending.sort(key=lambda act: self._activation_order_key(act.id))
        for act in pending:
            self._start_invocations_for_state(act)
            self._invocations_started_for_state.add(act.id)

    def _run_finalize(self, spec: Any, act: ActivationRecord, inv_id: str, data: Any) -> None:
        # Inject _event during finalize execution; use a dict for bracket access
        saved = act.local_data.pop("_event", None)
        try:
            act.local_data["_event"] = {"name": f"done.invoke.{inv_id}", "data": data}
            for fin in getattr(spec, "finalize", []) or []:
                self._run_actions(fin, act)
        finally:
            if saved is not None:
                act.local_data["_event"] = saved
            else:
                act.local_data.pop("_event", None)

    def _autoforward_event(self, evt: Event, *, children_only: bool = False) -> None:
        # Skip obvious engine-internal categories
        name = evt.name or ""
        if (
            name.startswith("__")
            or name.startswith("error.")
            or name.startswith("done.state.")
            or name.startswith("done.invoke.")
            # The parent-only compatibility alias has no child origin.
            or (name == "done.invoke" and isinstance(evt, InvocationEvent)
                and not evt.run_finalize and evt.origin is None)
        ):
            return
        # Real children opt in. Mock and custom handlers keep the legacy
        # convenience forwarding used by mock:deferred and mock:record.
        for inv_id, handler in list(self.invocations.items()):
            if isinstance(handler, SCXMLChildHandler):
                if not self.invocations_autoforward.get(inv_id):
                    continue
            elif children_only:
                continue
            # Skip canceled/terminated handlers
            if getattr(handler, 'is_canceled', False):
                continue
            try:
                handler.send(evt.name, evt.data)
            except Exception:
                # ignore forwarding errors
                pass


    def _parse_delay(self, value: Any) -> Optional[Fraction]:
        if value is None:
            return Fraction(0)
        if isinstance(value, (int, float, Fraction)):
            return max(Fraction(0), _seconds(value)) if math.isfinite(value) else None
        text = str(value).strip()
        if not text:
            return Fraction(0)
        # Accept numbers like ".5s", "0.5s", "1s", "100ms"
        match = re.fullmatch(r"((?:[0-9]*\.[0-9]+)|(?:[0-9]+))(ms|s|m|h|d)?", text)
        if not match:
            return None
        magnitude = Fraction(match.group(1))
        unit = match.group(2) or "s"
        multiplier = {"ms": Fraction(1, 1000), "s": 1, "m": 60, "h": 3600, "d": 86400}
        return magnitude * multiplier[unit]

    def _emit_error(self, name: str, front: bool = True, alias_front: bool = False) -> None:
        """Emit an engine error event, plus a generic alias.

        Parameters
        ----------
        name : str
            Fully qualified error name such as ``"error.execution"`` or
            ``"error.communication"``.
        front : bool
            When ``True``, insert the specific error at the front of the queue
            to prioritize its handling ahead of subsequently enqueued normal
            events. When ``False``, append it preserving document order.

        Returns
        -------
        None
            The event is enqueued for later processing.
        """
        evt = InternalEvent(name=name)
        if front and hasattr(self.events, "push_front"):
            self.events.push_front(evt)
        else:
            self.events.push(evt)
        # Also enqueue a generic 'error' for broader compatibility with
        # charts that listen for error.* without the subtype. Limit this to
        # execution errors to avoid interleaving with ordering-sensitive
        # external communication errors. Placement of the alias can be
        # requested via alias_front to satisfy specific ordering semantics
        # (e.g., startup/onentry error before previously enqueued events).
        try:
            if name == "error.execution":
                alias = Event(name="error")
                if alias_front and hasattr(self.events, "push_front"):
                    self.events.push_front(alias)
                else:
                    self.events.push(alias)
        except Exception:
            pass

    def _scope_env(self, act: ActivationRecord) -> Dict[str, Any]:
        env: Dict[str, Any] = {}
        env.update(self.data_model)
        for frame in act.path():
            env.update(frame.local_data)
        env.update(_system_variables(self._session_id))
        env.setdefault("In", self._in_state)
        # Provide _event mapping for expressions
        cur_evt = getattr(self, "_current_event", None)
        if cur_evt is not None:
            payload = self._wrap_event_payload(cur_evt.data) if cur_evt.data is not None else None
            ev_map: Dict[str, Any] = {"name": cur_evt.name, "data": payload}
            invokeid: str | None = None
            if getattr(cur_evt, "invokeid", None):
                try:
                    invokeid = str(cur_evt.invokeid)
                except Exception:
                    invokeid = None
            elif cur_evt.name and cur_evt.name.startswith("done.invoke."):
                parts = cur_evt.name.split(".", 2)
                if len(parts) == 3:
                    invokeid = parts[2]
            elif cur_evt.name == "done.invoke" and getattr(cur_evt, "send_id", None):
                try:
                    invokeid = str(cur_evt.send_id)
                except Exception:
                    invokeid = None
            if invokeid:
                ev_map["invokeid"] = invokeid
            # Propagate origin/origintype when present (SCXML Event I/O metadata)
            if getattr(cur_evt, "origin", None) is not None:
                ev_map["origin"] = cur_evt.origin
            if getattr(cur_evt, "origintype", None) is not None:
                ev_map["origintype"] = cur_evt.origintype
            env["_event"] = _EventDataProxy(ev_map)
        return env

    def _evaluate_expr(
        self, expr: str, env: Mapping[str, Any], *, node: Any = None, kind: str = "expr"
    ) -> Any:
        """Evaluate ``expr`` with the configured sandbox or raw ``eval``.

        When the machine uses ``datamodel="ecmascript"`` (M1P6 D-M1P6-1), the
        expression is first normalized from the admitted ECMAScript subset to
        Python via ``ecmascript_normalizer.normalize`` before evaluation.  Any
        inadmissible form raises ``ECMAScriptNormalizationError`` which is
        re-raised so callers can emit the appropriate ``error.execution`` event.
        """
        if getattr(self, "_ecmascript_mode", False):
            try:
                expr = _normalize_ecmascript(expr)
            except ECMAScriptNormalizationError:
                raise
            expr, env = prepare_array_calls(expr, env)
        if self._payload and node is not None:
            return self._payload.evaluate(
                node, kind, expr, env, self._evaluate_prepared, self._ecmascript_mode
            )
        return self._evaluate_prepared(expr, env)

    def _evaluate_prepared(self, expr: str, env: Mapping[str, Any]) -> Any:
        if self.allow_unsafe_eval:
            return eval(expr, {}, dict(env))
        return self.evaluator.evaluate(expr, env)

    def _in_state(self, state_id: str) -> bool:
        """Return ``True`` when ``state_id`` is currently active."""

        activation = self.activations.get(state_id)
        return (state_id in self.configuration and activation is not None
                and getattr(activation.node, "id", None) == state_id
                and not isinstance(activation.node, History))

    def _do_assign(self, assign: Any, act: ActivationRecord) -> None:
        env = self._scope_env(act)
        value: Any = None
        if assign.expr is not None:
            try:
                value = self._evaluate_expr(assign.expr, env, node=assign)
            except (SafeEvaluationError, Exception):
                raise _ActionError("error.execution")
        elif assign.content:
            value = "".join(str(x) for x in assign.content)
        target = assign.location
        # Assign only to existing locations per spec; otherwise raise error
        # and do not create a new variable here.
        for frame in reversed(act.path()):
            if target in frame.local_data:
                if self._payload and type(value) not in (int, float):
                    for model in getattr(frame.node, "datamodel", []):
                        for field in model.data:
                            if (field.id == target and self._payload.paths[id(field)]
                                    in self._payload.policy.numeric_fields):
                                raise _ActionError("error.execution")
                frame.local_data[target] = value
                return
        if target in self.data_model:
            self.data_model[target] = value
            return
        # Invalid location: emit execution error and ensure the alias 'error'
        # is prioritized before any previously enqueued events from onentry.
        raise _ActionError("error.execution", alias_front=True)

    def _do_log(self, log: Any, act: ActivationRecord) -> None:
        env = self._scope_env(act)
        value = None
        if log.expr is not None:
            try:
                value = self._evaluate_expr(log.expr, env)
            except (SafeEvaluationError, Exception):
                value = log.expr
        entry = f"{log.label or ''}:{value}"
        self.action_log.append(entry)

    def _enter_state(self, act: ActivationRecord) -> None:
        if act.id in self.configuration:
            return
        self.configuration.add(act.id)
        for onentry in getattr(act.node, "onentry", []):
            self._run_actions(onentry, act)
        self._enter_initial_states(act)
        # If we have just entered a <final> state, raise done.state events
        # and mark completion for the containing state/parallel.
        if isinstance(act.node, ScxmlFinalType):
            self._handle_entered_final(act)

    def _handle_entered_final(self, final_act: ActivationRecord) -> None:
        """Handle entry into a ``<final>`` state.

        Generates a ``done.state.<parentId>`` internal event with optional
        donedata payload, marks the containing state as finalized, and emits
        ``done.state.<parallelId>`` for any ancestor parallel whose regions
        have all completed.

        :param final_act: Activation corresponding to the entered ``<final>``.
        :returns: ``None``
        """

        parent = final_act.parent
        if not parent:
            return

        # Build donedata payload (if any) for the parent's done event
        env = self._scope_env(parent)
        payload = self._build_donedata_payload(final_act.node, env, parent)

        # A top-level final completes this session. Its invoker must see any
        # previously emitted child output before this completion notification.
        completion = SessionCompletion if parent is self.root_activation else StateCompletion
        self.events.push(completion(name=f"done.state.{parent.id}", data=payload))

        parent.status = ActivationStatus.FINAL
        cur = parent.parent
        while cur is not None and isinstance(cur.node, ScxmlParallelType) and self._in_final_configuration(cur):
            cur.status = ActivationStatus.FINAL
            self.events.push(StateCompletion(name=f"done.state.{cur.id}", data=None))
            cur = cur.parent

    def _in_final_configuration(self, act: ActivationRecord) -> bool:
        if act.id not in self.configuration:
            return False
        if isinstance(act.node, ScxmlParallelType):
            return all(self._in_final_configuration(child) for child in act.children
                       if not isinstance(child.node, History))
        return any(isinstance(child.node, ScxmlFinalType) and child.id in self.configuration
                   for child in act.children)

    def _build_donedata_payload(self, final_node: ScxmlFinalType, env: Mapping[str, Any], act: ActivationRecord) -> Any:
        """Materialize a ``<donedata>`` payload for a containing state's done event.

        Rules follow SCXML semantics:
        - If ``<donedata><content>`` is present, the event's data is exactly the
          materialized content value (string/object), ignoring ``<param>``.
        - Otherwise, ``<param>`` entries are evaluated and returned as a dict.

        :param final_node: The ``<final>`` element being entered.
        :param env: Current evaluation environment for expressions.
        :param act: Activation in whose lexical scope evaluation occurs.
        :returns: Arbitrary JSON-serializable payload or ``None``.
        """
        try:
            donelist = getattr(final_node, "donedata", []) or []
        except Exception:
            donelist = []

        payload: Any = None

        # The schema allows at most one <donedata>
        done = donelist[0] if donelist else None
        if done is None:
            return None

        # If there is content, it defines the full value of event.data
        content_obj = getattr(done, "content", None)
        if content_obj is not None:
            materialized = self._materialize_content_value(content_obj, env)
            return materialized

        # Otherwise collect named params into a dict
        result: Dict[str, Any] = {}
        for param in getattr(done, "param", []) or []:
            name = getattr(param, "name", None)
            if not name:
                continue
            value: Any = None
            if getattr(param, "expr", None) is not None:
                try:
                    value = self._evaluate_expr(param.expr, env)
                except (SafeEvaluationError, Exception):
                    value = None
            elif getattr(param, "location", None):
                value = self._resolve_variable(param.location, act)
            result[name] = value

        return result or None

    def _exit_state(self, act: ActivationRecord) -> Set[str]:
        """Exit ``act`` and return the set of activation IDs that became inactive."""

        if act.id not in self.configuration:
            return set()

        exited: Set[str] = set()
        active_children = [c.id for c in act.children if c.id in self.configuration]
        if getattr(act.node, "history", []):
            self.history[act.id] = active_children
            # Deep history snapshot: collect active descendant leaves under this state
            try:
                self.history_deep[act.id] = self._active_leaves_under(act)
            except Exception:
                self.history_deep[act.id] = list(active_children)
        # Exit the last active sibling first. Each child finishes before its parent.
        for cid in reversed(active_children):
            child = self.activations[cid]
            exited.update(self._exit_state(child))
        self._cancel_invocations_for_state(act)
        for onexit in getattr(act.node, "onexit", []):
            self._run_actions(onexit, act)
        self.configuration.discard(act.id)
        act.status = ActivationStatus.ACTIVE
        cur = act.parent
        while cur is not None and cur.status is ActivationStatus.FINAL and not self._in_final_configuration(cur):
            cur.status = ActivationStatus.ACTIVE
            cur = cur.parent
        exited.add(act.id)
        return exited

    def _enter_history(self, act: ActivationRecord) -> None:
        parent = act.parent
        if not parent:
            return
        if parent.id not in self.configuration:
            self.configuration.add(parent.id)
            for onentry in getattr(parent.node, "onentry", []):
                self._run_actions(onentry, parent)

        # Decide shallow vs deep restoration
        from .pydantic import HistoryTypeDatatype  # avoid top-level import cycle
        hist_type = getattr(act.node, "type_value", None)

        targets: List[str] | None
        if hist_type == HistoryTypeDatatype.DEEP:
            targets = self.history_deep.get(parent.id)
        else:
            targets = self.history.get(parent.id)

        # Fallback to default transition when no snapshot exists
        default_transition = None
        if not targets:
            transitions = getattr(act.node, "transition", [])
            if isinstance(transitions, list):
                default_transition = transitions[0] if transitions else None
            else:
                default_transition = transitions
            if default_transition is not None:
                targets = list(getattr(default_transition, "target", []))
            else:
                targets = []

        if default_transition is not None:
            self._run_actions(default_transition, parent)
        self._enter_target_paths(parent, targets or [])

    def _enter_target(self, act: ActivationRecord) -> None:
        if isinstance(act.node, History):
            self._enter_history(act)
        else:
            self._enter_state(act)

    def _compute_exit_roots(
        self, source: ActivationRecord, trans: TransitionSpec
    ) -> List[ActivationRecord]:
        """Exit active descendants of the transition domain in reverse document order."""
        targets = [self.activations[tid] for tid in trans.target if tid in self.activations]
        if not targets:
            return []

        ancestors = [{a.id for a in target.path()[:-1]} for target in targets]
        transition_type = getattr(trans.container, "type_value", None)
        is_internal = getattr(transition_type, "value", transition_type) == "internal"
        if (is_internal and isinstance(source.node, State)
                and all(source.id in path for path in ancestors)):
            domain = source
        else:
            # An external transition reenters its source if it targets itself
            # or a descendant. A parallel is not a compound transition domain.
            domain = next((a for a in reversed(source.path()[:-1])
                           if isinstance(a.node, (Scxml, State))
                           and all(a.id in path for path in ancestors)), self.root_activation)
        return [child for child in reversed(domain.children) if child.id in self.configuration]

    def _enter_target_paths(self, parent: ActivationRecord, targets: List[str]) -> None:
        """Enter ancestors and explicit targets before choosing defaults for untargeted regions."""
        selected: dict[str, set[str]] = defaultdict(set)
        for tid in targets:
            target = self.activations.get(tid)
            if target is None:
                continue
            path = target.path()
            for index, ancestor in enumerate(path):
                if ancestor.id == parent.id:
                    for owner, child in zip(path[index:], path[index + 1:]):
                        selected[owner.id].add(child.id)
                    break

        def enter_child(child: ActivationRecord) -> None:
            if child.id not in selected:
                self._enter_target(child)
                return
            newly_active = child.id not in self.configuration
            self._enter_state_exact(child)
            for region in child.children:
                if (region.id in selected[child.id]
                        or (newly_active and isinstance(child.node, ScxmlParallelType)
                            and not isinstance(region.node, History))):
                    enter_child(region)

        for child in parent.children:
            if child.id in selected.get(parent.id, ()):
                enter_child(child)

    def drain_internal(self) -> None:
        """Execute eventless transitions until quiescent."""

        while True:
            result = self._execute_transitions(None)
            if not result:
                break

    @classmethod
    def from_json_file(
        cls,
        path: str | Path,
        *,
        allow_unsafe_eval: bool = False,
        evaluator: SafeExpressionEvaluator | None = None,
        execution_mode: ExecutionMode | str = ExecutionMode.STRICT,
        ordering_mode: str = "tolerant",
        payload_policy: PayloadPolicy | None = None,
        payload_observer: PayloadObserver | None = None,
    ) -> "DocumentContext":
        text = Path(path).read_text(encoding="utf-8")
        data = cls._prepare_raw_data(json.loads(text))
        doc = Scxml.model_validate(data)
        mode = (
            execution_mode
            if isinstance(execution_mode, ExecutionMode)
            else ExecutionMode(str(execution_mode).lower())
        )
        return cls._from_model(
            doc,
            data,
            allow_unsafe_eval=allow_unsafe_eval,
            evaluator=evaluator,
            execution_mode=mode,
            payload_policy=payload_policy,
            payload_observer=payload_observer,
            source_xml=None,
            base_dir=Path(path).resolve().parent,
            ordering_mode=ordering_mode,
        )

    @classmethod
    def from_xml_file(
        cls,
        path: str | Path,
        *,
        allow_unsafe_eval: bool = False,
        evaluator: SafeExpressionEvaluator | None = None,
        execution_mode: ExecutionMode | str = ExecutionMode.STRICT,
        ordering_mode: str = "tolerant",
        payload_policy: PayloadPolicy | None = None,
        payload_observer: PayloadObserver | None = None,
    ) -> "DocumentContext":
        mode = (
            execution_mode
            if isinstance(execution_mode, ExecutionMode)
            else ExecutionMode(str(execution_mode).lower())
        )
        handler = SCXMLDocumentHandler(fail_on_unknown_properties=mode is ExecutionMode.STRICT)
        xml_str = Path(path).read_text(encoding="utf-8")
        json_str = handler.xml_to_json(xml_str)
        data = cls._prepare_raw_data(json.loads(json_str))
        doc = Scxml.model_validate(data)
        ctx = cls._from_model(
            doc,
            data,
            allow_unsafe_eval=allow_unsafe_eval,
            evaluator=evaluator,
            execution_mode=mode,
            payload_policy=payload_policy,
            payload_observer=payload_observer,
            source_xml=xml_str,
            base_dir=Path(path).resolve().parent,
            ordering_mode=ordering_mode,
        )
        return ctx

    @classmethod
    def from_xml_string(
        cls,
        xml_str: str,
        *,
        allow_unsafe_eval: bool = False,
        evaluator: SafeExpressionEvaluator | None = None,
        execution_mode: ExecutionMode | str = ExecutionMode.STRICT,
        ordering_mode: str = "tolerant",
        payload_policy: PayloadPolicy | None = None,
        payload_observer: PayloadObserver | None = None,
    ) -> "DocumentContext":
        """Create a DocumentContext from an XML string.

        Parameters
        ----------
        xml_str: str
            The SCXML document as a string.
        allow_unsafe_eval: bool
            Use Python eval for expressions if True.
        evaluator: SafeExpressionEvaluator | None
            Optional evaluator instance.
        execution_mode: ExecutionMode | str
            Strict or lax parsing.

        Returns
        -------
        DocumentContext
            Initialized runtime context.
        """
        mode = (
            execution_mode
            if isinstance(execution_mode, ExecutionMode)
            else ExecutionMode(str(execution_mode).lower())
        )
        handler = SCXMLDocumentHandler(fail_on_unknown_properties=mode is ExecutionMode.STRICT)
        json_str = handler.xml_to_json(xml_str)
        data = cls._prepare_raw_data(json.loads(json_str))
        doc = Scxml.model_validate(data)
        ctx = cls._from_model(
            doc,
            data,
            allow_unsafe_eval=allow_unsafe_eval,
            evaluator=evaluator,
            execution_mode=mode,
            payload_policy=payload_policy,
            payload_observer=payload_observer,
            source_xml=xml_str,
            base_dir=None,
            ordering_mode=ordering_mode,
        )
        return ctx

    @classmethod
    def _from_model(
        cls,
        doc: Scxml,
        raw_data: Dict[str, Any],
        *,
        allow_unsafe_eval: bool,
        evaluator: SafeExpressionEvaluator | None,
        execution_mode: ExecutionMode,
        source_xml: str | None = None,
        base_dir: Path | None = None,
        defer_initial: bool = False,
        ordering_mode: str = "tolerant",
        payload_policy: PayloadPolicy | None = None,
        payload_observer: PayloadObserver | None = None,
    ) -> "DocumentContext":
        evaluator = evaluator or SafeExpressionEvaluator()
        if payload_observer is not None and payload_policy is None:
            raise ValueError("Payload observation requires a payload policy")
        payload = PayloadRuntime(doc, payload_policy, payload_observer) if payload_policy else None
        lookup, path_map = cls._build_json_lookup(doc, raw_data)
        # Detect ecmascript datamodel before building the activation tree so
        # that data expressions are normalized during construction.
        _em_mode = getattr(doc, "datamodel_attribute", "python") == "ecmascript"
        session_id = uuid4().hex
        root_state = cls._build_activation_tree(
            doc, None, session_id, evaluator, allow_unsafe_eval, ecmascript_mode=_em_mode, payload=payload
        )
        ctx = cls(
            doc=doc,
            root_activation=root_state,
            execution_mode=execution_mode,
            allow_unsafe_eval=allow_unsafe_eval,
            evaluator=evaluator,
            json_lookup=lookup,
            ordering_mode=ordering_mode,
        )
        ctx._payload = payload
        ctx._session_id = session_id
        try:
            ctx._base_dir = base_dir
        except Exception:
            ctx._base_dir = None
        ctx._action_cache = {}
        # Record whether this machine uses the ecmascript datamodel (M1P6 D-M1P6-1).
        ctx._ecmascript_mode = getattr(doc, "datamodel_attribute", "python") == "ecmascript"
        ctx.json_order = cls._build_order_map(raw_data, path_map, source_xml)
        ctx.data_model = root_state.local_data
        # Early root declarations exist before initial entry, including a
        # location whose authored Python expression failed to parse. Scope:
        # every Python chart whose binding is not late, strict or lax (owner
        # answer O2, 2026-12-12); the error keeps 0.4.4's dedicated type, which
        # is an internal event.
        if doc.datamodel_attribute == "python" and getattr(doc.binding, "value", doc.binding) != "late":
            for block in doc.datamodel:
                for declaration in block.data:
                    if declaration.expr is None:
                        continue
                    try:
                        ast.parse(declaration.expr.strip(), mode="eval")
                    except (SyntaxError, ValueError):
                        root_state.local_data[declaration.id] = None
                        ctx.data_model[declaration.id] = None
                        ctx.events.push(InitializationErrorEvent(name="error.execution"))
        ctx._index_activations(root_state)
        if ctx.activations[root_state.id] is not root_state:
            # "__scxml_root__" is a legal authored state ID. Move the
            # synthetic root when that ID belongs to a chart state.
            root_state.id = "$generated-scxml-root"
            ctx.activations.clear()
            ctx.activation_order.clear()
            ctx._index_activations(root_state)
        try:
            ctx._leaf_ids = ctx.leaf_state_ids()
        except Exception:
            ctx._leaf_ids = set()
        ctx.configuration.add(root_state.id)
        if not defer_initial:
            ctx._enter_initial_states(root_state)
            ctx.drain_internal()
            if ctx.ordering_mode == "scion":
                while (completion := ctx.events.pop_state_completion()) is not None:
                    ctx._current_event = completion
                    try:
                        ctx._execute_transitions(completion)
                    finally:
                        ctx._current_event = None
                    ctx.drain_internal()
            # Start invocations for active states after initial macrostep
            try:
                ctx._start_invocations_for_active_states()
            except Exception:
                pass
        return ctx

    @staticmethod
    def _build_json_lookup(model: Any, raw: Any) -> tuple[Dict[int, Any], Dict[int, Tuple[tuple[str, int], ...]]]:
        lookup: Dict[int, Any] = {}
        path_map: Dict[int, Tuple[tuple[str, int], ...]] = {}

        def walk(obj: Any, blob: Any, path: List[tuple[str, int]]) -> None:
            if isinstance(obj, BaseModel):
                lookup[id(obj)] = blob
                path_map[id(obj)] = tuple(path)
                if isinstance(blob, dict):
                    for name in obj.__class__.model_fields:
                        value = getattr(obj, name, None)
                        raw_value = blob.get(name) if isinstance(blob, dict) else None
                        if isinstance(value, list):
                            raw_list = raw_value or []
                            for idx, (sub_obj, sub_blob) in enumerate(zip(value, raw_list)):
                                walk(sub_obj, sub_blob, path + [(name, idx)])
                        elif isinstance(value, BaseModel):
                            walk(value, raw_value, path + [(name, 0)])
                return
            if isinstance(obj, list) and isinstance(blob, list):
                for idx, (sub_obj, sub_blob) in enumerate(zip(obj, blob)):
                    walk(sub_obj, sub_blob, path + [("item", idx)])

        walk(model, raw, [])
        return lookup, path_map

    @staticmethod
    def _prepare_raw_data(data: Any) -> Any:
        def wrap_content_list(items: List[Any]) -> List[Any]:
            new_items: List[Any] = []
            for item in items:
                if isinstance(item, str):
                    new_items.append({"content": [item]})
                elif isinstance(item, dict):
                    content_value = item.get("content")
                    if isinstance(content_value, str):
                        item = {**item, "content": [content_value]}
                    elif isinstance(content_value, list):
                        item = {**item, "content": wrap_content_list(content_value)}
                    new_items.append(item)
                else:
                    new_items.append(walk(item))
            return new_items

        def walk(node: Any, skip_content: bool = False, field_name: str = "") -> Any:
            if isinstance(node, dict):
                updated: Dict[str, Any] = {}
                for key, value in node.items():
                    if key == "content" and field_name in {"send", "invoke", "donedata"}:
                        # These fields hold <content> elements. The elements'
                        # own content is a mixed wildcard, already canonical.
                        def payload_block(block: Any) -> Any:
                            if isinstance(block, str):
                                return {"content": [block]}
                            if isinstance(block, dict) and isinstance(block.get("content"), str):
                                return {**block, "content": [block["content"]]}
                            return block

                        updated[key] = (
                            [payload_block(block) for block in value]
                            if isinstance(value, list) else payload_block(value)
                        )
                        continue
                    if key == "content" and isinstance(value, list) and not skip_content:
                        # Data.content is a mixed wildcard. Its character data
                        # already has the shape expected by the validated model.
                        if field_name == "data" and all(isinstance(part, str) for part in value):
                            updated[key] = value
                            continue
                        processed = wrap_content_list(value)
                        updated[key] = [
                            walk(elem, skip_content=True) if isinstance(elem, (dict, list)) else elem
                            for elem in processed
                        ]
                        continue
                    if key == "assign" and isinstance(value, list):
                        updated[key] = []
                        for item in value:
                            if isinstance(item, dict):
                                other_attrs = item.get("other_attributes")
                                if "location" not in item and isinstance(other_attrs, dict):
                                    location_value = other_attrs.pop("id", None)
                                    if location_value is not None:
                                        item["location"] = location_value
                                updated[key].append(walk(item))
                            else:
                                updated[key].append(walk(item))
                        continue
                    updated[key] = walk(value, field_name=key)
                return updated
            if isinstance(node, list):
                return [walk(item, field_name=field_name) for item in node]
            return node

        return walk(data)

    @staticmethod
    def _build_order_map(
        raw_data: Dict[str, Any],
        path_map: Dict[int, Tuple[tuple[str, int], ...]],
        source_xml: str | None,
    ) -> Dict[int, List[str]]:
        if source_xml is not None:
            xml_candidates = [source_xml]
        else:
            try:
                xml_candidates = [_ACTION_SERIALIZER.json_to_xml(json.dumps(raw_data, default=str))]
            except Exception:
                xml_candidates = []

        tag_to_field = {
            "state": "state",
            "onentry": "onentry",
            "onexit": "onexit",
            "if": "if_value",
            "foreach": "foreach",
            "raise": "raise_value",
            "log": "log",
            "assign": "assign",
            "script": "script",
            "send": "send",
            "cancel": "cancel",
            "transition": "transition",
            "final": "final",
            "parallel": "parallel",
            "history": "history",
            "datamodel": "datamodel",
            "data": "data",
        }

        list_fields = {
            "state",
            "onentry",
            "onexit",
            "if_value",
            "foreach",
            "raise_value",
            "log",
            "assign",
            "script",
            "send",
            "cancel",
            "transition",
            "final",
            "parallel",
            "history",
            "datamodel",
            "data",
        }

        order_by_path: Dict[Tuple[tuple[str, int], ...], List[str]] = {}

        for candidate in xml_candidates:
            try:
                root = ET.fromstring(candidate)
            except ET.ParseError:
                continue

            def traverse(elem: ET.Element, path: List[tuple[str, int]]) -> None:
                local = DocumentContext._local_name(elem.tag)
                field = tag_to_field.get(local, local)
                child_tags = [DocumentContext._local_name(child.tag) for child in list(elem)]
                order_by_path[tuple(path)] = child_tags

                child_counts: Dict[str, int] = defaultdict(int)
                for child in list(elem):
                    child_local = DocumentContext._local_name(child.tag)
                    child_field = tag_to_field.get(child_local, child_local)
                    if child_field in list_fields:
                        idx = child_counts[child_field]
                        child_counts[child_field] += 1
                        traverse(child, path + [(child_field, idx)])
                    else:
                        traverse(child, path + [(child_field, 0)])

            traverse(root, [])

        order_map: Dict[int, List[str]] = {}
        for obj_id, p in path_map.items():
            if p in order_by_path:
                order_map[obj_id] = order_by_path[p]

        return order_map

    def run(self, steps: int | None = None) -> None:
        """Execute microsteps until the queue is empty or ``steps`` is reached.

        :param steps: Maximum number of microsteps to run, or ``None`` for no
            limit.
        :returns: ``None``
        """

        count = 0
        self._release_delayed_events()
        while self.events and (steps is None or count < steps):
            self.microstep()
            count += 1

    # -------------------------------
    # Helpers for deep history
    # -------------------------------
    def _active_leaves_under(self, act: ActivationRecord) -> List[str]:
        """Return IDs of active leaf descendants under ``act``.

        :param act: Activation serving as the subtree root.
        :returns: Sorted list of leaf activation IDs currently active.
        """
        leaves: List[str] = []

        def descend(node: ActivationRecord) -> None:
            active_child_ids = [c.id for c in node.children if c.id in self.configuration]
            if not active_child_ids:
                if node.id in self.configuration and node.id != act.id:
                    leaves.append(node.id)
                return
            for cid in active_child_ids:
                child = self.activations[cid]
                descend(child)

        descend(act)
        return sorted(set(leaves), key=self._activation_order_key)

    def leaf_state_ids(self) -> Set[str]:
        """Return the set of leaf state IDs in the chart.

        A leaf is any activation whose node is a ``<final>`` element or a
        ``<state>``/``<parallel>`` without child ``state`` or ``parallel``.

        Returns
        -------
        set[str]
            Identifiers for leaf states in deterministic activation order.
        """
        leaves: list[str] = []
        for act in self.activations.values():
            node = getattr(act, "node", None)
            # finals are leaves
            if isinstance(node, ScxmlFinalType):
                if act.id:
                    leaves.append(act.id)
                continue
            # states/parallels without state/parallel children are leaves
            has_child_states = bool(getattr(node, "state", [])) or bool(
                getattr(node, "parallel", [])
            ) or bool(getattr(node, "final", []))
            if getattr(act, "id", None) and not has_child_states:
                leaves.append(act.id)
        return set(sorted(set(leaves), key=self._activation_order_key))

    def _enter_state_exact(self, act: ActivationRecord) -> None:
        if act.id in self.configuration:
            return
        self.configuration.add(act.id)
        for onentry in getattr(act.node, "onentry", []):
            self._run_actions(onentry, act)
