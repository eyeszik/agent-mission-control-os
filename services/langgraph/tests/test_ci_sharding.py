""".github/scripts/shard_tests.py: deterministic, balanced, and provably complete shards."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("shard_tests", ROOT / ".github/scripts/shard_tests.py")
shard = importlib.util.module_from_spec(_spec)
sys.modules["shard_tests"] = shard
_spec.loader.exec_module(shard)


def test_real_suite_partitions_exactly_and_deterministically():
    files = shard.discover(shard.TESTS)
    w = shard.weights(files, shard.load_timings(shard.TIMINGS))
    first, second = shard.partition(w, 2), shard.partition(dict(reversed(list(w.items()))), 2)
    shard.prove(files, first)
    assert first == second, "input order must not change the shards"
    assert sorted(f for s in first for f in s) == files


def test_lpt_is_deterministic_and_within_grahams_bound():
    """LPT is not optimal ([16, 18] is), but its max load is at most (4/3 - 1/3m) * OPT."""
    w = {"a": 10.0, "b": 9.0, "c": 6.0, "d": 5.0, "e": 4.0}
    loads = sorted(sum(w[f] for f in s) for s in shard.partition(w, 2))
    assert loads == [15.0, 19.0]
    assert max(loads) <= (4 / 3 - 1 / 6) * 18.0


@pytest.mark.parametrize("shards", [[["a"], ["b"]], [["a", "b"], ["b"]], [["a", "b"], []], [["a", "b", "z"]]])
def test_proof_rejects_drop_duplicate_empty_and_unknown(shards):
    files = ["a", "b"] if shards != [["a"], ["b"]] else ["a", "b", "c"]
    with pytest.raises(SystemExit) as exc:
        shard.prove(files, shards)
    assert exc.value.code == 2


def test_untimed_file_is_estimated_not_free():
    files = [f for f in shard.discover(shard.TESTS)][:3]
    timed = {files[0]: 30.0}
    w = shard.weights(files, timed)
    assert w[files[0]] == 30.0
    assert all(w[f] > shard.MIN_WEIGHT for f in files[1:])


def test_junit_times_sum_per_file(tmp_path):
    xml = tmp_path / "j.xml"
    xml.write_text(
        '<testsuites><testsuite>'
        '<testcase classname="services.langgraph.tests.test_ci_sharding" name="x" time="1.5"/>'
        '<testcase classname="services.langgraph.tests.test_ci_sharding.Cls" name="y" time="2.0"/>'
        '<testcase file="services/langgraph/tests/test_core.py" classname="z" name="w" time="0.25"/>'
        '<testcase classname="no.such.module" name="v" time="9"/>'
        '</testsuite></testsuites>')
    got = shard.junit_seconds([xml])
    assert got == {"services/langgraph/tests/test_ci_sharding.py": 3.5,
                   "services/langgraph/tests/test_core.py": 0.25}


def test_cli_index_output_covers_suite(capsys):
    lines = []
    for i in (1, 2):
        assert shard.main(["--shards", "2", "--index", str(i)]) == 0
        lines += capsys.readouterr().out.split()
    assert sorted(lines) == shard.discover(shard.TESTS)


def _ci_jobs() -> dict:
    import yaml

    return yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))["jobs"]


def test_shard_aggregator_is_neutral_only_when_the_run_itself_is_cancelled():
    """Skip (grey) on a run-level cancel; still run, and fail closed, on any shard outcome.

    ``!cancelled()`` contains a status function, so GitHub drops the implicit ``success()``:
    the aggregator runs after a failed or individually cancelled shard and its test is red.
    ``always()`` would paint superseded runs red; a bare ``success()`` would hide failures.
    """
    job = _ci_jobs()["backend-postgres-result"]
    assert job["needs"] == "backend-postgres"
    assert job["if"].replace(" ", "") == "${{!cancelled()}}"
    step = next(s for s in job["steps"] if s["name"] == "Require every PostgreSQL shard to succeed")
    assert step["env"]["SHARDS_RESULT"] == "${{ needs.backend-postgres.result }}"
    assert 'test "$SHARDS_RESULT" = "success"' in step["run"]
