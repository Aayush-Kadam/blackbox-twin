"""Bounded synthetic resource regression; no large amplification probe."""

import json

import pytest

from blackbox_twin import cli
from blackbox_twin.contracts import Action, BehavioralModel, Observation, Transition
from blackbox_twin.version_compare import compare_versions


def tiny(value=0):
    return BehavioralModel(
        initial_state="0",
        actions={"a": Action(operation="a")},
        transitions={
            "0": {"a": Transition(next_state="0", output=Observation(payload={"x": value}))}
        },
    )


def mutated(value):
    model = tiny()
    model.transitions["0"]["a"].output.payload["x"] = value
    return model


def count_json(value):
    if isinstance(value, dict):
        return 1 + len(value) + sum(count_json(v) for v in value.values())
    if isinstance(value, list):
        return 1 + sum(count_json(v) for v in value)
    return 1


def test_cumulative_exact_element_boundary():
    a, b = tiny(), tiny()
    expected = count_json(a.model_dump(mode="python")) + count_json(b.model_dump(mode="python"))
    r = compare_versions(a, b, max_preprocess_elements=expected)
    assert r.status == "equivalent_tables" and r.preprocessed_elements == expected
    limited = compare_versions(a, b, max_preprocess_elements=expected - 1)
    assert limited.status == "unknown" and limited.reason == "preprocess_element_budget"
    assert limited.examined_edges == 0 and limited.preprocessed_elements <= expected - 1


def test_zero_element_budget_even_zero_edges(monkeypatch):
    a, b = tiny(), tiny()

    def forbidden(*args, **kwargs):
        raise AssertionError(
            "Pydantic copy/revalidation must not begin after exhausted preprocessing"
        )

    monkeypatch.setattr(BehavioralModel, "model_validate", forbidden)
    r = compare_versions(a, b, max_edges=0, max_preprocess_elements=0)
    assert (r.status, r.reason, r.examined_edges, r.preprocessed_elements) == (
        "unknown",
        "preprocess_element_budget",
        0,
        0,
    )


def test_small_alias_dag_counted_per_expanded_occurrence():
    value = {"flag": True}
    for _ in range(5):  # intentionally small, at most 32 leaf occurrences
        value = [value, value]
    a = mutated(value)
    b = mutated(value)
    r = compare_versions(a, b, max_preprocess_elements=80)
    assert r.status == "unknown" and r.reason == "preprocess_element_budget"
    assert r.examined_edges == 0 and r.preprocessed_elements <= 80
    enough = compare_versions(a, b, max_preprocess_elements=1000)
    assert enough.status == "equivalent_tables"
    expected = count_json(a.model_dump(mode="python")) * 2
    assert enough.preprocessed_elements == expected


def test_depth_limited_before_revalidation():
    value = 0
    for _ in range(12):
        value = [value]
    a = mutated(value)
    r = compare_versions(a, a, max_preprocess_elements=1000, max_preprocess_depth=10)
    assert r.status == "unknown" and r.reason == "preprocess_depth_budget"
    assert r.examined_edges == 0
    assert compare_versions(a, a, max_preprocess_depth=32).status == "equivalent_tables"


def test_key_precheck_and_no_child_validation(monkeypatch):
    # Small collection; absolute budget less than its required keys/values.
    a = tiny()
    a.transitions["0"]["a"].output.payload["x"] = {str(i): object() for i in range(20)}
    r = compare_versions(a, tiny(), max_preprocess_elements=35)
    assert r.status == "unknown" and r.reason == "preprocess_element_budget"
    assert r.examined_edges == 0


def test_cycle_still_invalid():
    value = []
    value.append(value)
    a = mutated(value)
    r = compare_versions(a, tiny(), max_preprocess_elements=1000)
    assert r.status == "incomparable" and r.reason == "invalid_model"


def test_numeric_and_nonfinite_unchanged():
    assert compare_versions(tiny(True), tiny(1)).status == "distinguishable"
    assert compare_versions(tiny(1), tiny(1.0)).status == "equivalent_tables"
    r = compare_versions(mutated(float("inf")), tiny())
    assert r.status == "incomparable" and r.reason == "invalid_model"


@pytest.mark.parametrize(
    "name,value",
    [
        ("max_preprocess_elements", -1),
        ("max_preprocess_elements", True),
        ("max_preprocess_elements", 1.0),
        ("max_preprocess_elements", 1_000_001),
        ("max_preprocess_depth", -1),
        ("max_preprocess_depth", True),
        ("max_preprocess_depth", 1.0),
        ("max_preprocess_depth", 129),
    ],
)
def test_invalid_budget(name, value):
    with pytest.raises(ValueError):
        compare_versions(tiny(), tiny(), **{name: value})


def test_empty_alphabet_preprocess_not_exempt():
    a = BehavioralModel(initial_state="0", actions={}, transitions={"0": {}})
    assert compare_versions(a, a, max_edges=0).status == "equivalent_tables"
    assert compare_versions(a, a, max_edges=0, max_preprocess_elements=0).status == "unknown"


@pytest.mark.parametrize(
    "option,reason",
    [
        ("--max-preprocess-elements", "preprocess_element_budget"),
        ("--max-preprocess-depth", "preprocess_depth_budget"),
    ],
)
def test_cli_reports_preprocess_unknown(tmp_path, monkeypatch, capsys, option, reason):
    path = tmp_path / "a.json"
    path.write_text(tiny().model_dump_json(), encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["bbt", "compare-models", str(path), str(path), option, "0"])
    assert cli.main() == 2
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "unknown" and result["reason"] == reason
    assert result["examined_edges"] == 0 and result["oracle_equivalence_proven"] is False
    assert result["max_preprocess_elements"] == (0 if option.endswith("elements") else 250_000)
    assert result["max_preprocess_depth"] == (0 if option.endswith("depth") else 64)
