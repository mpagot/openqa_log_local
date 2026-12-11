"""CLI interface for openqa_log_local."""

import click
import logging
import json
import functools
from .main import openQA_log_local
from .client import openQAClientError
from importlib.metadata import version


def _handle_errors(func):
    """Decorator that catches library exceptions and shows user-friendly messages."""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except (openQAClientError, ValueError) as e:
            click.echo(f"Error: {e}", err=True)
            raise SystemExit(1)

    return wrapper


@click.group()
@click.version_option(version=version("openqa-log-local"))
@click.option(
    "--host",
    required=True,
    help="The openQA host (e.g. openqa.example.com or http://openqa.example.com).",
)
@click.option(
    "--log-level",
    default="ERROR",
    type=click.Choice(["DEBUG", "INFO", "WARNING", "ERROR"], case_sensitive=False),
    help="Set the logging level.",
)
@click.option(
    "--redact/--no-redact",
    default=True,
    show_default=True,
    help="Redact secrets from downloaded logs and job details. Use "
    "--no-redact to keep raw content (it will persist in the cache "
    "until a redacting run touches the entry).",
)
@click.pass_context
def cli(ctx, host, log_level, redact):
    """A CLI to locally collect and inspect logs from openQA.

    Files will be locally cached on disk, downloaded and read transparently.
    """
    ctx.ensure_object(dict)
    ctx.obj["HOST"] = host
    ctx.obj["REDACT"] = redact

    # Convert string log level to logging module's constant
    numeric_level = getattr(logging, log_level.upper(), None)
    if not isinstance(numeric_level, int):
        raise ValueError(f"Invalid log level: {log_level}")
    logging.basicConfig(
        level=numeric_level,
        format="%(asctime)s %(levelname)s:%(name)s:%(message)s",
    )


@cli.command()
@click.option("--job-id", required=True, type=int, help="The job ID.")
@click.pass_context
@_handle_errors
def get_details(ctx, job_id):
    """Get job details for a specific openQA job."""
    oll = openQA_log_local(host=ctx.obj["HOST"], redact=ctx.obj["REDACT"])
    details = oll.get_details(str(job_id))
    if details is None:
        click.echo(f"Job {job_id} not found.", err=True)
        ctx.exit(1)
    click.echo(json.dumps(details, indent=4))


@cli.command()
@click.option("--job-id", required=True, type=int, help="The job ID.")
@click.option("--name-pattern", help="A regex pattern to filter log files.")
@click.pass_context
@_handle_errors
def get_log_list(ctx, job_id, name_pattern):
    """Get a list of log files associated to an openQA job.

    This command does not download any log file.

    Side effects: on cache miss, job details are also fetched and cached.
    """
    oll = openQA_log_local(host=ctx.obj["HOST"], redact=ctx.obj["REDACT"])
    log_list = oll.get_log_list(str(job_id), name_pattern)
    for log in log_list:
        click.echo(log)


@cli.command()
@click.option("--job-id", required=True, type=int, help="The job ID.")
@click.option("--filename", required=True, help="The name of the log file.")
@click.pass_context
@_handle_errors
def get_log_filename(ctx, job_id, filename):
    """Get absolute path with filename of a single log file from the cache.

    The file is downloaded to the cache if not already available locally.

    Side effects: on cache miss, job details and the log list are also fetched and cached.
    """
    oll = openQA_log_local(host=ctx.obj["HOST"], redact=ctx.obj["REDACT"])
    log_filename = oll.get_log_filename(str(job_id), filename)
    if log_filename is None:
        click.echo(
            f"Error: Log file '{filename}' not found for job {job_id}.", err=True
        )
        click.echo(
            "Hint: Use the 'get-log-list' command to see available log files.",
            err=True,
        )
        ctx.exit(1)
    click.echo(log_filename)


if __name__ == "__main__":
    cli(obj={})
