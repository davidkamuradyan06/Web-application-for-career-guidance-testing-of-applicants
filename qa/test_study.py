"""Checks for the research protocol. All times here are artificial test inputs."""

import csv

import pytest

from qa.study import CASES, FIELDS, isolated_postgres, report, schedule


def make_rows(mode="paired", rounds=3):
    rows = []
    for number, case, method in schedule(mode, rounds):
        # Paired median difference is 3. Difference of medians would be 4.
        action = {"manual": [4, 6, 12], "auto": [1, 5, 2], "practice": [1, 1, 1]}[method]
        rows.append(dict(series="fixture", commit="test-only", mode=mode, rounds=rounds, round=number,
                         case=case, method=method, status="passed", setup_s=100, intro_s=30,
                         action_s=action[number - 1], check_s=0.125))
    return rows


def save(tmp_path, rows):
    path = tmp_path / "observations.csv"
    with path.open("x", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return path


def test_methods_alternate_and_every_case_has_a_match():
    sessions = list(schedule("paired", 3))
    assert len(sessions) == 24
    for first, second in zip(sessions[::2], sessions[1::2], strict=True):
        assert first[:2] == second[:2]
        assert {first[2], second[2]} == {"auto", "manual"}
    for case in CASES:
        first_methods = [method for _, task, method in sessions[::2] if task == case]
        assert first_methods[0] == first_methods[2] != first_methods[1]
    assert sum(method == "manual" for _, _, method in sessions[::2]) == 6


def test_matched_difference_and_exclusion_of_setup(tmp_path):
    lines = report(save(tmp_path, make_rows()))
    for line in lines[-4:]:
        assert "Playwright 2.125 с" in line
        assert "человек 6.125 с" in line
        assert "разница +3.000 с" in line


@pytest.mark.parametrize("mode", ["auto", "practice"])
def test_no_generated_human_times(tmp_path, mode):
    result = " ".join(report(save(tmp_path, make_rows(mode, 1))))
    assert "разница" not in result
    assert "человек" not in result
    repeated = tmp_path / "three"
    repeated.mkdir()
    assert "разностей" not in " ".join(report(save(repeated, make_rows(mode, 3))))
    if mode == "practice":
        assert "Playwright" not in result


@pytest.mark.parametrize("key,value", [
    ("series", "other"), ("commit", "different"), ("status", "disagreed"),
    ("status", "failed"), ("action_s", "nan"), ("check_s", "-1"),
    ("method", "practice"), ("round", "4"),
])
def test_reject_mixed_or_invalid_observations(tmp_path, key, value):
    rows = make_rows()
    rows[-1][key] = value
    with pytest.raises(ValueError):
        report(save(tmp_path, rows))


def test_reject_missing_pair_or_duplicate(tmp_path):
    rows = make_rows()
    for index, data in enumerate((rows[:-1], rows[:-1] + rows[:1])):
        folder = tmp_path / str(index)
        folder.mkdir()
        with pytest.raises(ValueError):
            report(save(folder, data))


def test_temporary_cluster_stopped_when_trial_is_interrupted(tmp_path, monkeypatch):
    calls = []
    (tmp_path / "initdb.exe").touch()
    monkeypatch.setenv("PG_BIN", str(tmp_path))
    monkeypatch.setattr("qa.study.subprocess.run", lambda command, **kw: calls.append(command))
    with pytest.raises(KeyboardInterrupt):
        with isolated_postgres() as env:
            assert env["POSTGRES_HOST"] == "127.0.0.1"
            assert env["POSTGRES_DB"] != env["POSTGRES_TEST_DB"]
            assert env["PYTHON_DOTENV_DISABLED"] == "1"
            assert env["SMS_BACKEND"] == "disabled"
            raise KeyboardInterrupt
    assert calls[1][-1] == "start"
    assert calls[2][-1] == "stop"
    assert calls[1][1:3] == calls[2][1:3] == ["-D", "data"]
