"""Local CLI integration tests for finite-table comparison; no oracle launch."""

import hashlib
import json

import pytest

from blackbox_twin import cli


def fixture(value=0, operation="a"):
    return {
        "schema_version": 1,
        "initial_state": "0",
        "actions": {"a": {"operation": operation}},
        "transitions": {"0": {"a": {"next_state": "0", "output": {"payload": {"x": value}}}}},
    }


def invoke(tmp_path, monkeypatch, capsys, left, right, extra=()):
    lp, rp = tmp_path / "left.json", tmp_path / "right.json"
    lp.write_text(left if isinstance(left, str) else json.dumps(left), encoding="utf-8")
    rp.write_text(right if isinstance(right, str) else json.dumps(right), encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["bbt", "compare-models", str(lp), str(rp), *extra])
    code = cli.main()
    out = capsys.readouterr()
    return code, out, lp, rp


@pytest.mark.parametrize(
    "right,extra,expected_status,expected_code,word,edges",
    [
        (fixture(1.0), (), "equivalent_tables", 0, None, 1),
        (fixture(2), (), "distinguishable", 3, ["a"], 1),
        (fixture(True), (), "distinguishable", 3, ["a"], 1),
        (fixture(1), ("--max-edges", "0"), "unknown", 2, None, 0),
        (fixture(1, "other"), (), "incomparable", 1, None, 0),
    ],
)
def test_comparison_contract(
    tmp_path, monkeypatch, capsys, right, extra, expected_status, expected_code, word, edges
):
    code, out, lp, rp = invoke(tmp_path, monkeypatch, capsys, fixture(1), right, extra)
    result = json.loads(out.out)
    assert code == expected_code and result["status"] == expected_status
    assert result["word"] == word and result["examined_edges"] == edges
    assert result["scope"] == "finite_reachable_table_comparison"
    assert result["oracle_equivalence_proven"] is False
    assert result["left_model_sha256"] == hashlib.sha256(lp.read_bytes()).hexdigest()
    assert result["right_model_sha256"] == hashlib.sha256(rp.read_bytes()).hexdigest()
    assert not out.err


@pytest.mark.parametrize(
    "bad",
    [
        "[]",
        "{",
        json.dumps(fixture()).replace('"x": 0', '"x": 1, "x": 0'),
        json.dumps(fixture()).replace('"x": 0', '"x": NaN'),
        json.dumps(fixture()).replace('"x": 0', '"x": Infinity'),
        json.dumps(fixture()).replace('"x": 0', '"x": 1e999'),
        json.dumps(fixture()).replace('"schema_version": 1', '"schema_version": true'),
        json.dumps(fixture()).replace('"next_state": "0"', '"next_state": "missing"'),
    ],
)
def test_invalid_model_fails_closed(tmp_path, monkeypatch, capsys, bad):
    code, out, _, _ = invoke(tmp_path, monkeypatch, capsys, bad, fixture())
    assert code == 1 and not out.out and out.err.startswith("bbt:")


def test_negative_budget(tmp_path, monkeypatch, capsys):
    code, out, _, _ = invoke(
        tmp_path, monkeypatch, capsys, fixture(), fixture(), ("--max-edges", "-1")
    )
    assert code == 1 and not out.out and "nonnegative integer" in out.err


def test_bounded_bytes(tmp_path, monkeypatch, capsys):
    code, out, _, _ = invoke(tmp_path, monkeypatch, capsys, " " * (16 * 1024 * 1024 + 1), fixture())
    assert code == 1 and not out.out and "16 MiB" in out.err
