"""
Orchestrator - polls tracker, dispatches work, manages retries.

Based on Section 7 and Section 8 of the spec.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

from symphony.agent_runner import AgentRunner, TemplateError
from symphony.config import ServiceConfig
from symphony.models import (
    Issue,
    LiveSession,
    OrchestratorState,
    RetryEntry,
    RunningEntry,
    normalize_state,
)
from symphony.tracker import LinearClient, LocalTrackerClient, TrackerClient
from symphony.workspace import WorkspaceManager

logger = logging.getLogger(__name__)


@dataclass
class RunResult:
    """Result of a run attempt."""

    issue_id: str
    issue_identifier: str
    status: str  # completed, failed, timeout, cancelled
    error: str | None = None
    tokens: dict[str, int] | None = None


class Orchestrator:
    """
    Main orchestrator for Symphony.
    Section 7 and Section 8.
    """

    def __init__(
        self,
        config: ServiceConfig,
        prompt_template: str,
        on_run_complete: Callable[[RunResult], None] | None = None,
    ):
        self.config = config
        self.prompt_template = prompt_template
        self.on_run_complete = on_run_complete

        self.state = OrchestratorState(
            poll_interval_ms=config.polling.interval_ms,
            max_concurrent_agents=config.agent.max_concurrent_agents,
        )

        self.workspace_manager = WorkspaceManager(
            config.workspace,
            config.hooks,
        )

        self._running = False
        self._poll_task: asyncio.Task | None = None
        self._client: TrackerClient | None = None

    async def start(self) -> None:
        """Start the orchestrator."""
        if self._running:
            return

        # Validate config
        errors = self.config.validate()
        if errors:
            raise ValueError(f"Configuration errors: {'; '.join(errors)}")

        self._running = True

        # Initialize tracker client based on configured kind
        if self.config.tracker.kind == "linear":
            if self.config.tracker.api_key:
                self._client = LinearClient(
                    api_key=self.config.tracker.api_key,
                    endpoint=self.config.tracker.endpoint,
                    project_slug=self.config.tracker.project_slug,
                )
            else:
                logger.warning(
                    "LINEAR_API_KEY is not set; falling back to local mock tracker mode",
                )
                self._client = LocalTrackerClient(
                    issues_file=self.config.tracker.local_issues_file,
                    issues=self.config.tracker.local_issues,
                )
        elif self.config.tracker.kind in {"local", "mock"}:
            self._client = LocalTrackerClient(
                issues_file=self.config.tracker.local_issues_file,
                issues=self.config.tracker.local_issues,
            )
        else:
            raise ValueError(f"Unsupported tracker kind: {self.config.tracker.kind}")

        # Startup cleanup: remove workspaces for terminal issues
        await self._startup_cleanup()

        # Start poll loop
        self._poll_task = asyncio.create_task(self._poll_loop())

        logger.info(
            "Orchestrator started",
            extra={
                "poll_interval_ms": self.state.poll_interval_ms,
                "max_concurrent": self.state.max_concurrent_agents,
            },
        )

    async def stop(self) -> None:
        """Stop the orchestrator."""
        self._running = False

        if self._poll_task:
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
            self._poll_task = None

        # Stop all running agents
        for issue_id, entry in list(self.state.running.items()):
            logger.info(f"Stopping running agent for {entry.issue_identifier}")
            # The AgentRunner handles process cleanup in its stop method

        self.state.running.clear()
        self.state.claimed.clear()

        if self._client:
            await self._client.__aexit__(None, None, None)
            self._client = None

        logger.info("Orchestrator stopped")

    async def _startup_cleanup(self) -> None:
        """Clean up workspaces for terminal-state issues at startup."""
        if not self._client:
            return

        try:
            async with self._client:
                terminal_issues = await self._client.fetch_terminal_issues(
                    self.config.tracker.terminal_states,
                )
                await self.workspace_manager.cleanup_terminal_workspaces(terminal_issues)
        except Exception as e:
            logger.warning(f"Startup cleanup failed: {e}")

    async def _poll_loop(self) -> None:
        """Main polling loop. Section 8.1."""
        while self._running:
            try:
                await self._poll_tick()
            except Exception as e:
                logger.error(f"Poll tick error: {e}", exc_info=True)

            # Wait for next poll
            await asyncio.sleep(self.state.poll_interval_ms / 1000.0)

    async def _poll_tick(self) -> None:
        """One iteration of the poll loop."""
        # Reconcile running issues
        await self._reconcile()

        # Process retry queue
        await self._process_retries()

        # Fetch candidate issues
        if not self._client:
            return

        async with self._client:
            issues = await self._client.fetch_issues_by_states(
                self.config.tracker.active_states,
            )

        # Dispatch eligible issues
        await self._dispatch_issues(issues)

    async def _reconcile(self) -> None:
        """
        Reconcile running issues with tracker state.
        Section 8.5.
        """
        if not self.state.running:
            return

        if not self._client:
            return

        running_ids = list(self.state.running.keys())
        async with self._client:
            current_issues = await self._client.fetch_issues_by_ids(running_ids)

        current_by_id = {issue.id: issue for issue in current_issues}

        for issue_id, entry in list(self.state.running.items()):
            current = current_by_id.get(issue_id)

            if not current:
                # Issue was deleted, stop running
                logger.warning(f"Issue {entry.issue_identifier} not found, stopping")
                await self._stop_run(issue_id, "cancelled", "Issue not found")
                continue

            state = normalize_state(current.state)
            active_states = [normalize_state(s) for s in self.config.tracker.active_states]
            terminal_states = [normalize_state(s) for s in self.config.tracker.terminal_states]

            if state in terminal_states:
                # Issue is now terminal, stop and clean up
                logger.info(f"Issue {entry.issue_identifier} is terminal, stopping and cleaning")
                await self._stop_run(issue_id, "cancelled", "Issue in terminal state")
                await self.workspace_manager.remove_workspace(current)
            elif state not in active_states:
                # Issue is not active, stop but don't clean
                logger.info(f"Issue {entry.issue_identifier} is not active, stopping")
                await self._stop_run(issue_id, "cancelled", "Issue not in active state")

    async def _process_retries(self) -> None:
        """Process scheduled retries. Section 8.4."""
        now = time.monotonic() * 1000

        for issue_id, entry in list(self.state.retry_attempts.items()):
            if entry.due_at_ms <= now:
                # Retry is due
                del self.state.retry_attempts[issue_id]

                # Re-dispatch
                # For simplicity, we'll refetch the issue on next poll
                logger.info(
                    f"Retry due for {entry.identifier} (attempt {entry.attempt})",
                    extra={"issue_id": issue_id, "attempt": entry.attempt},
                )

                # Clear from claimed so it can be dispatched
                self.state.claimed.discard(issue_id)

    async def _dispatch_issues(self, issues: list[Issue]) -> None:
        """
        Dispatch eligible issues.
        Section 8.2 and Section 8.3.
        """
        # Sort by priority then creation time
        issues = self._sort_issues(issues)

        for issue in issues:
            # Check concurrency limit
            if len(self.state.running) >= self.state.max_concurrent_agents:
                break

            # Check if already claimed
            if issue.id in self.state.claimed:
                continue

            # Check blockers
            if not self._is_eligible(issue):
                continue

            # Dispatch
            await self._dispatch_issue(issue)

    def _sort_issues(self, issues: list[Issue]) -> list[Issue]:
        """Sort issues by priority (lower = higher) then creation time."""
        return sorted(
            issues,
            key=lambda i: (
                i.priority if i.priority is not None else 999999,
                i.created_at or datetime.max,
            ),
        )

    def _is_eligible(self, issue: Issue) -> bool:
        """
        Check if an issue is eligible for dispatch.
        Section 8.2.
        """
        # Check blockers
        terminal_states = [normalize_state(s) for s in self.config.tracker.terminal_states]

        for blocker in issue.blocked_by:
            if blocker.state:
                blocker_state = normalize_state(blocker.state)
                if blocker_state not in terminal_states:
                    # Blocker is not terminal
                    return False

        return True

    async def _dispatch_issue(self, issue: Issue) -> None:
        """Dispatch an issue to an agent."""
        # Mark as claimed
        self.state.claimed.add(issue.id)

        # Prepare workspace
        workspace = await self.workspace_manager.prepare_workspace(issue)

        # Run before_run hook
        if not await self.workspace_manager.run_before_run_hook(workspace, issue):
            self.state.claimed.discard(issue.id)
            logger.error(f"before_run hook failed for {issue.identifier}")
            return

        # Determine attempt number
        attempt = len([e for e in self.state.completed if e == issue.id]) + 1

        # Create running entry
        entry = RunningEntry(
            issue_id=issue.id,
            issue_identifier=issue.identifier,
            workspace_path=workspace.path,
            started_at=datetime.now(),
            attempt=attempt,
        )
        self.state.running[issue.id] = entry

        # Start agent in background
        asyncio.create_task(self._run_agent(issue, workspace, attempt))

        logger.info(
            f"Dispatched {issue.identifier}",
            extra={"issue_id": issue.id, "attempt": attempt},
        )

    async def _run_agent(self, issue: Issue, workspace: Any, attempt: int) -> None:
        """Run an agent for an issue."""
        runner = AgentRunner(self.config.codex, self.prompt_template)
        status = "failed"
        error = None

        try:
            async for event in runner.start(workspace.path, issue, attempt):
                # Update session in running entry
                if self.state.running.get(issue.id):
                    session = LiveSession(
                        session_id=event.get("session_id", ""),
                        thread_id=event.get("thread_id", ""),
                        turn_id=event.get("turn_id", ""),
                    )
                    self.state.running[issue.id].session = session

                # Check for completion
                if event.get("type") == "turn_completed":
                    status = "completed"
                elif event.get("type") == "timeout":
                    status = "timeout"
                    error = event.get("error")

                # Update token totals
                usage = event.get("usage", {})
                if usage:
                    self.state.codex_totals["input_tokens"] += usage.get("inputTokens", 0)
                    self.state.codex_totals["output_tokens"] += usage.get("outputTokens", 0)
                    self.state.codex_totals["total_tokens"] += usage.get("totalTokens", 0)

        except TemplateError as e:
            error = f"Template error: {e.message}"
            status = "failed"
        except Exception as e:
            error = str(e)
            status = "failed"
        finally:
            await runner.stop()

        # Run after_run hook
        await self.workspace_manager.run_after_run_hook(workspace, issue)

        # Schedule retry on failure
        if status != "completed":
            await self._schedule_retry(issue, attempt, error)

        # Stop the run
        await self._stop_run(issue.id, status, error)

        # Notify callback
        if self.on_run_complete:
            result = RunResult(
                issue_id=issue.id,
                issue_identifier=issue.identifier,
                status=status,
                error=error,
            )
            self.on_run_complete(result)

    async def _schedule_retry(self, issue: Issue, attempt: int, error: str | None) -> None:
        """Schedule a retry for a failed issue. Section 8.4."""
        # Exponential backoff: 10s * 2^attempt, capped at max
        base_ms = 10000
        backoff_ms = min(
            base_ms * (2 ** attempt),
            self.config.agent.max_retry_backoff_ms,
        )

        due_at_ms = time.monotonic() * 1000 + backoff_ms

        entry = RetryEntry(
            issue_id=issue.id,
            identifier=issue.identifier,
            attempt=attempt + 1,
            due_at_ms=due_at_ms,
            error=error,
        )

        self.state.retry_attempts[issue.id] = entry

        logger.info(
            f"Scheduled retry for {issue.identifier} in {backoff_ms}ms",
            extra={"issue_id": issue.id, "attempt": attempt + 1},
        )

    async def _stop_run(self, issue_id: str, status: str, error: str | None) -> None:
        """Stop a running issue."""
        if issue_id in self.state.running:
            del self.state.running[issue_id]

        if status == "completed":
            self.state.completed.add(issue_id)

        self.state.claimed.discard(issue_id)

        logger.info(
            f"Stopped run for {issue_id}",
            extra={"status": status, "error": error},
        )

    def get_status(self) -> dict[str, Any]:
        """Get current orchestrator status."""
        return {
            "running": len(self.state.running),
            "claimed": len(self.state.claimed),
            "retry_queue": len(self.state.retry_attempts),
            "completed": len(self.state.completed),
            "tokens": self.state.codex_totals,
            "max_concurrent": self.state.max_concurrent_agents,
            "poll_interval_ms": self.state.poll_interval_ms,
        }
