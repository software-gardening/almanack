"""
Tests CLI functionality.
"""

import json

import pandas as pd
import pytest
import yaml

from almanack import cli
from almanack.metrics.data import METRICS_TABLE
from almanack.metrics.remote import REMOTE_DATA_FAILURES
from tests.data.almanack.repo_setup.create_repo import repo_setup

from .utils import run_cli_command


def test_cli_util():
    """
    Test the run_cli_command for successful output
    """

    _, _, returncode = run_cli_command(["echo", "'hello world'"])

    assert returncode == 0


def test_cli_almanack_table(tmp_path):
    """
    Tests running `almanack table` as a CLI
    """

    # create a repo with a single file and commit
    repo = repo_setup(repo_path=tmp_path, files=[{"files": {"example.txt": "example"}}])

    # gather output and return code from running a CLI command
    stdout, _, returncode = run_cli_command(command=["almanack", "table", repo.path])

    # make sure we return 0 on success
    assert returncode == 0

    # gather result of CLI as json
    results = json.loads(stdout)

    # make sure we have a list of output
    assert isinstance(results, list)

    # open the metrics table
    with open(METRICS_TABLE, "r") as f:
        metrics_table = yaml.safe_load(f)

    # check that all keys exist in the output from metrics table to cli str
    assert all(
        x == y
        for x, y in zip(
            sorted([result["name"] for result in results]),
            sorted([metric["name"] for metric in metrics_table["metrics"]]),
        )
    )

    # gather output and return code from running a CLI command
    # and ignore one metric
    stdout, _, returncode = run_cli_command(
        command=["almanack", "table", repo.path, "--ignore", "'SGA-GL-0002'"]
    )
    assert "SGA-GL-0002" not in stdout

    # gather file-based data
    stdout, _, returncode = run_cli_command(
        command=["almanack", "table", repo.path, str(tmp_path / "example.json")]
    )

    with open(str(tmp_path / "example.json"), "r") as f:
        results2 = json.load(f)

    # remove datetime focused results
    results2 = [val for val in results2 if val["name"] != "almanack-table-datetime"]
    results = [val for val in results if val["name"] != "almanack-table-datetime"]

    # remove metrics which depend on live external API calls (OpenAlex) so
    # transient network or API failures don't cause the two table runs to
    # disagree even though the CLI behaved identically.
    live_api_metrics = ["repo-software-mentions-count", "repo-software-mentions"]
    results2 = [val for val in results2 if val["name"] not in live_api_metrics]
    results = [val for val in results if val["name"] not in live_api_metrics]

    assert results == results2


def test_cli_almanack_check(tmp_path):
    """
    Tests running `almanack check` as a CLI
    """

    almanack_failed_check_exit_code = 2

    # create a repo with a single file and commit
    repo = repo_setup(repo_path=tmp_path, files=[{"files": {"example.txt": "example"}}])

    # gather output and return code from running a CLI command
    stdout, _, returncode = run_cli_command(command=["almanack", "check", repo.path])

    # make sure we return 1 on failures
    # (the example repo likely has many failures)
    assert returncode == almanack_failed_check_exit_code

    # check that we see the following strings within the output
    assert all(
        check_str in stdout
        # We check for generalized strings within the output below.
        # Note: actual text may vary - the text here is mostly about
        # ensuring the output was roughly provided without
        # so much precision that we have to adjust these strings
        # with each minor change.
        for check_str in [
            "Running Software Gardening Almanack checks.",
            "Datetime:",
            "Almanack version:",
            "Target repository path:",
            "The following Software Gardening Almanack metrics",
            "Software Gardening Almanack summary:",
        ]
    )

    # gather output and return code from running a CLI command
    stdout, _, returncode = run_cli_command(
        command=[
            "almanack",
            "check",
            repo.path,
            "--ignore",
            "'SGA-GL-0002','SGA-GL-0026'",
        ]
    )

    # make sure we return 1 on failures
    # (the example repo likely has many failures)
    assert returncode == almanack_failed_check_exit_code

    # check that we don't see the following id's within the output
    # (we ignored them)
    assert all(item not in stdout for item in ["SGA-GL-0002", "SGA-GL-0026"])

    # check that the CLI functions when the terminal
    # colwidth is very small.
    stdout, _, returncode = run_cli_command(
        command=["env", "COLUMNS=1", "almanack", "check", repo.path]
    )

    # we assert that the return code is still 2
    # (return code of 1 would mean exception)
    assert returncode == almanack_failed_check_exit_code


def test_cli_almanack_batch(tmp_path):
    """
    Tests running `almanack batch` as a CLI
    """

    repo = repo_setup(
        repo_path=tmp_path / "repo", files=[{"files": {"example.txt": "example"}}]
    )

    output_path = tmp_path / "results.parquet"
    repo_arg = repo.path

    _, stderr, returncode = run_cli_command(
        command=[
            "almanack",
            "batch",
            str(output_path),
            "--repo_urls",
            repo_arg,
            "--batch_size",
            "1",
            "--max_workers",
            "1",
            "--show_repo_progress",
            "False",
            "--executor",
            "thread",
        ]
    )

    assert returncode == 0, stderr
    assert output_path.exists()

    df = pd.read_parquet(output_path)
    assert len(df) == 1
    assert "Repository URL" in df.columns


def test_cli_check_skips_unknown_results_when_remote_unavailable(monkeypatch, capsys):
    """
    `almanack check` must not fail on checks whose remote data could not be
    fetched (rate limiting or outage), but must still fail on real failures.
    """

    score = {
        "name": "repo-almanack-score",
        "result": {
            "almanack-score": 0.5,
            "almanack-score-numerator": 1,
            "almanack-score-denominator": 2,
        },
    }
    unknown = {
        "name": "repo-uses-issues",
        "id": "SGA-GL-0015",
        "correction_guidance": "Use issues.",
        "result": None,
    }
    real_failure = {
        "name": "repo-has-readme",
        "id": "SGA-GL-0001",
        "correction_guidance": "Add a README.",
        "result": False,
    }

    def run_check(metrics, remote_down):
        def fake_gather(**_):
            if remote_down:
                REMOTE_DATA_FAILURES.append("https://repos.ecosyste.ms/lookup")
            return metrics

        monkeypatch.setattr(cli, "gather_failed_almanack_metric_checks", fake_gather)
        with pytest.raises(SystemExit) as exc:
            cli.AlmanackCLI().check(repo_path=".")
        return exc.value.code, capsys.readouterr().out

    # remote down: unknown result is skipped, so no failure
    code, out = run_check([score, unknown], remote_down=True)
    assert code == 0
    assert "temporarily unavailable" in out
    assert "SGA-GL-0015" not in out

    # remote down: a definite failure still fails
    code, out = run_check([score, unknown, real_failure], remote_down=True)
    assert code == 2
    assert "SGA-GL-0001" in out
    assert "SGA-GL-0015" not in out

    # remote fine: unknown result still counts as a failure (unchanged)
    code, out = run_check([score, unknown], remote_down=False)
    assert code == 2
    assert "SGA-GL-0015" in out
