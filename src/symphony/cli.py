"""
CLI entry point for Symphony.

Based on Section 13 of the spec.
"""

from __future__ import annotations

import asyncio
import signal
import sys
from pathlib import Path
from typing import Any

import click
from rich.console import Console
from rich.table import Table

from symphony import __version__
from symphony.config import ServiceConfig
from symphony.logging_setup import LogContext, setup_logging
from symphony.orchestrator import Orchestrator, RunResult
from symphony.workflow import load_workflow

console = Console()


@click.group()
@click.version_option(version=__version__)
@click.option("--log-level", default="INFO", help="Log level (DEBUG, INFO, WARNING, ERROR)")
@click.option("--json-logs", is_flag=True, help="Output logs in JSON format")
@click.pass_context
def main(ctx: click.Context, log_level: str, json_logs: bool) -> None:
    """Symphony - orchestrate coding agents to get project work done."""
    setup_logging(level=log_level, json_output=json_logs)
    ctx.ensure_object(dict)


@main.command()
@click.option(
    "--workflow",
    "-w",
    "workflow_path",
    type=click.Path(exists=True, path_type=Path),
    default=None,
    help="Path to WORKFLOW.md (default: ./WORKFLOW.md)",
)
@click.option("--dry-run", is_flag=True, help="Validate configuration without starting")
@click.option("--port", type=int, default=None, help="HTTP server port (optional)")
@click.pass_context
def run(ctx: click.Context, workflow_path: Path | None, dry_run: bool, port: int | None) -> None:
    """Run the Symphony orchestrator."""
    import logging

    logger = logging.getLogger(__name__)

    try:
        # Load workflow
        workflow = load_workflow(workflow_path)
        logger.info(f"Loaded workflow from {workflow_path or './WORKFLOW.md'}")

        # Create config
        config = ServiceConfig(workflow.config)

        # Override port if provided via CLI
        if port:
            config.server.port = port

        # Validate
        errors = config.validate()
        if errors:
            for error in errors:
                console.print(f"[red]Error:[/red] {error}")
            sys.exit(1)

        # Dry run - just validate
        if dry_run:
            console.print("[green]Configuration is valid![/green]")
            _print_config_summary(config)
            return

        # Start orchestrator
        console.print(f"[bold]Starting Symphony...[/bold]")
        _print_config_summary(config)

        orchestrator = Orchestrator(config, workflow.prompt_template)

        # Handle shutdown signals
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        def handle_shutdown(signum: int, frame: Any) -> None:
            console.print("\n[yellow]Shutting down...[/yellow]")
            loop.call_soon_threadsafe(loop.stop)

        signal.signal(signal.SIGINT, handle_shutdown)
        signal.signal(signal.SIGTERM, handle_shutdown)

        def on_run_complete(result: RunResult) -> None:
            status_color = "green" if result.status == "completed" else "red"
            console.print(
                f"[{status_color}]Run {result.issue_identifier}: {result.status}[/{status_color}]"
            )
            if result.error:
                console.print(f"  [dim]{result.error}[/dim]")

        orchestrator.on_run_complete = on_run_complete

        try:
            loop.run_until_complete(orchestrator.start())

            # Keep running until stopped
            while loop.is_running():
                loop.run_until_complete(asyncio.sleep(1))

        except KeyboardInterrupt:
            pass
        finally:
            loop.run_until_complete(orchestrator.stop())
            loop.close()

    except Exception as e:
        console.print(f"[red]Error:[/red] {e}")
        logger.exception("Failed to start Symphony")
        sys.exit(1)


@main.command("status")
@click.option("--workflow", "-w", "workflow_path", type=click.Path(exists=True, path_type=Path))
def status_cmd(workflow_path: Path | None) -> None:
    """Show current orchestrator status (if running)."""
    # TODO: Implement status query via HTTP API or shared state
    console.print("[yellow]Status command not yet implemented[/yellow]")
    console.print("Use the HTTP API at http://localhost:<port>/status when available")


@main.command("validate")
@click.option(
    "--workflow",
    "-w",
    "workflow_path",
    type=click.Path(exists=True, path_type=Path),
    default=None,
    help="Path to WORKFLOW.md",
)
def validate_cmd(workflow_path: Path | None) -> None:
    """Validate a WORKFLOW.md file."""
    try:
        workflow = load_workflow(workflow_path)
        config = ServiceConfig(workflow.config)

        errors = config.validate()
        if errors:
            console.print("[red]Validation failed:[/red]")
            for error in errors:
                console.print(f"  • {error}")
            sys.exit(1)

        console.print("[green]✓ Workflow is valid[/green]")
        _print_config_summary(config)

        # Show prompt template preview
        if workflow.prompt_template:
            preview = workflow.prompt_template[:200]
            if len(workflow.prompt_template) > 200:
                preview += "..."
            console.print(f"\n[bold]Prompt template preview:[/bold]")
            console.print(f"[dim]{preview}[/dim]")

    except Exception as e:
        console.print(f"[red]Error:[/red] {e}")
        sys.exit(1)


def _print_config_summary(config: ServiceConfig) -> None:
    """Print a summary of the configuration."""
    table = Table(title="Configuration")
    table.add_column("Setting", style="cyan")
    table.add_column("Value", style="green")

    table.add_row("Tracker", config.tracker.kind)
    table.add_row("Project", config.tracker.project_slug or "(not set)")
    table.add_row("Poll Interval", f"{config.polling.interval_ms}ms")
    table.add_row("Max Concurrent", str(config.agent.max_concurrent_agents))
    table.add_row("Workspace Root", config.workspace.root)
    table.add_row("Codex Command", config.codex.command)

    if config.server.port:
        table.add_row("HTTP Port", str(config.server.port))

    console.print(table)


if __name__ == "__main__":
    main()
