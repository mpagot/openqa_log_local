"""Tests for the --redact / --no-redact CLI flag."""

import sys
from unittest.mock import patch

from click.testing import CliRunner

import openqa_log_local.cli  # noqa: F401, ensure submodule is loaded
from openqa_log_local.cli import cli

# __init__.py shadows the submodule with `from .cli import cli`, so
# `import openqa_log_local.cli` resolves to the Click group, not the module.
# Access the real module via sys.modules for patching.
_cli_module = sys.modules["openqa_log_local.cli"]


def test_cli_redact_defaults_to_true():
    """Without the flag, the library instance is created with redact=True."""
    runner = CliRunner()
    with patch.object(_cli_module, "openQA_log_local") as mock_oll:
        mock_oll.return_value.get_details.return_value = {"id": "1"}
        result = runner.invoke(
            cli, ["--host", "example.com", "get-details", "--job-id", "1"]
        )

    assert result.exit_code == 0
    mock_oll.assert_called_once_with(host="example.com", redact=True)


def test_cli_explicit_redact_flag():
    """--redact explicitly keeps redaction enabled."""
    runner = CliRunner()
    with patch.object(_cli_module, "openQA_log_local") as mock_oll:
        mock_oll.return_value.get_details.return_value = {"id": "1"}
        result = runner.invoke(
            cli,
            ["--host", "example.com", "--redact", "get-details", "--job-id", "1"],
        )

    assert result.exit_code == 0
    mock_oll.assert_called_once_with(host="example.com", redact=True)


def test_cli_no_redact_flag_on_get_details():
    """--no-redact disables redaction on get-details."""
    runner = CliRunner()
    with patch.object(_cli_module, "openQA_log_local") as mock_oll:
        mock_oll.return_value.get_details.return_value = {"id": "1"}
        result = runner.invoke(
            cli,
            ["--host", "example.com", "--no-redact", "get-details", "--job-id", "1"],
        )

    assert result.exit_code == 0
    mock_oll.assert_called_once_with(host="example.com", redact=False)


def test_cli_no_redact_flag_on_get_log_filename():
    """--no-redact disables redaction on get-log-filename."""
    runner = CliRunner()
    with patch.object(_cli_module, "openQA_log_local") as mock_oll:
        mock_oll.return_value.get_log_filename.return_value = "/tmp/vars.json"
        result = runner.invoke(
            cli,
            [
                "--host",
                "example.com",
                "--no-redact",
                "get-log-filename",
                "--job-id",
                "1",
                "--filename",
                "vars.json",
            ],
        )

    assert result.exit_code == 0
    mock_oll.assert_called_once_with(host="example.com", redact=False)


def test_cli_no_redact_flag_on_get_log_list():
    """--no-redact disables redaction on get-log-list."""
    runner = CliRunner()
    with patch.object(_cli_module, "openQA_log_local") as mock_oll:
        mock_oll.return_value.get_log_list.return_value = ["vars.json"]
        result = runner.invoke(
            cli,
            ["--host", "example.com", "--no-redact", "get-log-list", "--job-id", "1"],
        )

    assert result.exit_code == 0
    mock_oll.assert_called_once_with(host="example.com", redact=False)
