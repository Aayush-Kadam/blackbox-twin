"""Bounded comparison of complete v1 finite hypotheses, not oracle equivalence."""

import math
from collections import deque
from dataclasses import dataclass
from typing import Literal

from .contracts import Action, BehavioralModel, Observation, Transition
from .differential import json_differences


@dataclass(frozen=True)
class VersionComparison:
    status: Literal["distinguishable", "equivalent_tables", "unknown", "incomparable"]
    word: tuple[str, ...] | None
    examined_edges: int
    reason: str
    preprocessed_elements: int = 0


DEFAULT_PREPROCESS_ELEMENTS = 250_000
DEFAULT_PREPROCESS_DEPTH = 64
MAX_PREPROCESS_ELEMENTS = 1_000_000
MAX_PREPROCESS_DEPTH = 128


class _PreprocessLimit(Exception):
    pass


@dataclass
class _PreprocessBudget:
    max_elements: int
    max_depth: int
    used: int = 0

    def ensure(self, count: int):
        if count > self.max_elements - self.used:
            raise _PreprocessLimit("preprocess_element_budget")

    def take(self, count: int, depth: int):
        if not count:
            return
        if depth > self.max_depth:
            raise _PreprocessLimit("preprocess_depth_budget")
        self.ensure(count)
        self.used += count


def _exact_fields(value, cls, names, budget, depth):
    """Read actual model storage without serializer coercion or unbounded key scans."""
    budget.take(1, depth)
    if type(value) is not cls:
        raise ValueError("unexpected model type")
    fields = vars(value)
    if len(fields) != len(names) or any(k not in fields for k in names):
        raise ValueError("unexpected model fields")
    if getattr(value, "__pydantic_extra__", None):
        raise ValueError("unexpected model extras")
    budget.take(len(names), depth + 1)
    budget.ensure(len(names))
    return fields


def _string_map(value):
    if type(value) is not dict:
        raise ValueError("expected exact dictionary")
    return value


def _counted_map(value, budget, depth):
    value = _string_map(value)
    budget.take(1, depth)
    budget.take(len(value), depth + 1)
    budget.ensure(len(value))
    if any(type(k) is not str for k in value):
        raise ValueError("expected dictionary with exact string keys")
    return value


def _strict_json(value, budget, depth, ancestors=None):
    """Copy exact JSON, counting expanded occurrences even for reused DAG nodes."""
    if value is None or type(value) in (str, bool, int):
        budget.take(1, depth)
        return value
    if type(value) is float:
        budget.take(1, depth)
        if not math.isfinite(value):
            raise ValueError("nonfinite JSON number")
        return value
    if type(value) not in (dict, list):
        raise ValueError("non-JSON value")
    if ancestors is None:
        ancestors = set()
    marker = id(value)
    if marker in ancestors:
        raise ValueError("cyclic JSON value")
    ancestors.add(marker)
    try:
        if type(value) is list:
            budget.take(1, depth)
            budget.ensure(len(value))
            return [_strict_json(v, budget, depth + 1, ancestors) for v in value]
        return {
            k: _strict_json(v, budget, depth + 1, ancestors)
            for k, v in _counted_map(value, budget, depth).items()
        }
    finally:
        ancestors.remove(marker)


def _snapshot(model: BehavioralModel, budget: _PreprocessBudget):
    raw = _exact_fields(
        model,
        BehavioralModel,
        ("schema_version", "initial_state", "actions", "transitions", "provenance", "unsupported"),
        budget,
        0,
    )
    budget.take(1, 1)
    if type(raw["schema_version"]) is not int or raw["schema_version"] != 1:
        raise ValueError("invalid schema version")
    actions = {}
    for key, action in _counted_map(raw["actions"], budget, 1).items():
        a = _exact_fields(action, Action, ("operation", "arguments"), budget, 2)
        actions[key] = {
            "operation": _strict_json(a["operation"], budget, 3),
            "arguments": _strict_json(_string_map(a["arguments"]), budget, 3),
        }
    transitions = {}
    for state, row in _counted_map(raw["transitions"], budget, 1).items():
        result = {}
        for key, transition in _counted_map(row, budget, 2).items():
            t = _exact_fields(transition, Transition, ("next_state", "output"), budget, 3)
            o = _exact_fields(t["output"], Observation, ("payload",), budget, 4)
            result[key] = {
                "next_state": _strict_json(t["next_state"], budget, 4),
                "output": {"payload": _strict_json(_string_map(o["payload"]), budget, 5)},
            }
        transitions[state] = result
    return {
        "schema_version": raw["schema_version"],
        "initial_state": _strict_json(raw["initial_state"], budget, 1),
        "actions": actions,
        "transitions": transitions,
        "provenance": _strict_json(_string_map(raw["provenance"]), budget, 1),
        "unsupported": _strict_json(raw["unsupported"], budget, 1),
    }


def compare_versions(
    left: BehavioralModel,
    right: BehavioralModel,
    *,
    max_edges: int = 100_000,
    max_preprocess_elements: int = DEFAULT_PREPROCESS_ELEMENTS,
    max_preprocess_depth: int = DEFAULT_PREPROCESS_DEPTH,
) -> VersionComparison:
    """Return the shortest comparable distinguishing input or an explicit bounded result."""
    if type(max_edges) is not int or max_edges < 0:
        raise ValueError("max_edges must be a nonnegative integer")
    if (
        type(max_preprocess_elements) is not int
        or not 0 <= max_preprocess_elements <= MAX_PREPROCESS_ELEMENTS
    ):
        raise ValueError(
            f"max_preprocess_elements must be an integer from 0 to {MAX_PREPROCESS_ELEMENTS}"
        )
    if (
        type(max_preprocess_depth) is not int
        or not 0 <= max_preprocess_depth <= MAX_PREPROCESS_DEPTH
    ):
        raise ValueError(
            f"max_preprocess_depth must be an integer from 0 to {MAX_PREPROCESS_DEPTH}"
        )
    if type(left) is not BehavioralModel or type(right) is not BehavioralModel:
        return VersionComparison("incomparable", None, 0, "v1_complete_models_required")
    budget = _PreprocessBudget(max_preprocess_elements, max_preprocess_depth)
    try:
        snapshots = [_snapshot(x, budget) for x in (left, right)]
        # Already strict JSON. Do not reserialize: scalar aliases could amplify bytes.
        left, right = (BehavioralModel.model_validate(x) for x in snapshots)
    except _PreprocessLimit as exc:
        return VersionComparison("unknown", None, 0, str(exc), budget.used)
    except (ValueError, TypeError, AttributeError, RecursionError):
        return VersionComparison("incomparable", None, 0, "invalid_model", budget.used)
    actions = sorted(left.actions)
    if actions != sorted(right.actions) or any(
        json_differences(left.actions[a].model_dump(), right.actions[a].model_dump())[0]
        for a in actions
    ):
        return VersionComparison("incomparable", None, 0, "action_contract_mismatch", budget.used)

    start = (left.initial_state, right.initial_state)
    parents: dict[tuple[str, str], tuple[tuple[str, str], str] | None] = {start: None}
    todo = deque([start])
    examined = 0
    while todo:
        pair = todo.popleft()
        for a in actions:
            if examined == max_edges:
                return VersionComparison("unknown", None, examined, "edge_budget", budget.used)
            examined += 1
            x = left.transitions[pair[0]][a]
            y = right.transitions[pair[1]][a]
            if (
                x.output.payload.get("bbt_unsupported") is True
                or y.output.payload.get("bbt_unsupported") is True
            ):
                return VersionComparison(
                    "unknown", None, examined, "unsupported_reachable_transition", budget.used
                )
            if json_differences(x.output.payload, y.output.payload)[0]:
                word = [a]
                cursor = pair
                while parents[cursor] is not None:
                    previous, previous_action = parents[cursor]
                    word.append(previous_action)
                    cursor = previous
                return VersionComparison(
                    "distinguishable",
                    tuple(reversed(word)),
                    examined,
                    "table_output_difference",
                    budget.used,
                )
            nxt = (x.next_state, y.next_state)
            if nxt not in parents:
                parents[nxt] = (pair, a)
                todo.append(nxt)
    return VersionComparison(
        "equivalent_tables", None, examined, "reachable_product_exhausted", budget.used
    )
