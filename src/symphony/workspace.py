"""
Workspace Manager - maps issues to directories and manages lifecycle.

Based on Section 9 of the spec.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

from symphony.config import HooksConfig, WorkspaceConfig
from symphony.models import Issue, Workspace, sanitize_workspace_key

logger = logging.getLogger(__name__)


class WorkspaceManager:
    """
    Manages per-issue workspaces.
    Section 9.
    """

    def __init__(self, config: WorkspaceConfig, hooks: HooksConfig):
        self.config = config
        self.hooks = hooks
        self._root: Path | None = None

    @property
    def root(self) -> Path:
        """Get the workspace root directory, creating it if necessary."""
        if self._root is None:
            self._root = Path(self.config.root).expanduser().resolve()
            self._root.mkdir(parents=True, exist_ok=True)
        return self._root

    def get_workspace_path(self, issue: Issue) -> str:
        """
        Get the absolute path for an issue's workspace.
        Section 9.1.
        """
        workspace_key = sanitize_workspace_key(issue.identifier)
        return str(self.root / workspace_key)

    async def prepare_workspace(self, issue: Issue) -> Workspace:
        """
        Create or return existing workspace for an issue.
        Returns Workspace with created_now flag set appropriately.
        Section 9.2 and 9.3.
        """
        workspace_path = self.get_workspace_path(issue)
        workspace_key = sanitize_workspace_key(issue.identifier)
        path = Path(workspace_path)

        created_now = False
        if not path.exists():
            created_now = True
            path.mkdir(parents=True, exist_ok=True)
            logger.info(f"Created workspace: {workspace_path}", extra={"issue_identifier": issue.identifier})

            # Run after_create hook if this is a new workspace
            if self.hooks.after_create:
                await self._run_hook(
                    self.hooks.after_create,
                    workspace_path,
                    issue,
                    "after_create",
                )

        return Workspace(path=workspace_path, workspace_key=workspace_key, created_now=created_now)

    async def run_before_run_hook(self, workspace: Workspace, issue: Issue) -> bool:
        """
        Run before_run hook before each agent attempt.
        Returns True if successful, False if hook failed.
        Section 9.3.
        """
        if not self.hooks.before_run:
            return True

        try:
            await self._run_hook(self.hooks.before_run, workspace.path, issue, "before_run")
            return True
        except Exception as e:
            logger.error(
                f"before_run hook failed: {e}",
                extra={"issue_identifier": issue.identifier, "workspace_path": workspace.path},
            )
            return False

    async def run_after_run_hook(self, workspace: Workspace, issue: Issue) -> None:
        """
        Run after_run hook after each agent attempt.
        Failure is logged but ignored.
        Section 9.3.
        """
        if not self.hooks.after_run:
            return

        try:
            await self._run_hook(self.hooks.after_run, workspace.path, issue, "after_run")
        except Exception as e:
            logger.warning(
                f"after_run hook failed (ignored): {e}",
                extra={"issue_identifier": issue.identifier, "workspace_path": workspace.path},
            )

    async def remove_workspace(self, issue: Issue) -> None:
        """
        Remove workspace for an issue.
        Runs before_remove hook if configured.
        Section 9.4 and 9.5.
        """
        workspace_path = self.get_workspace_path(issue)
        path = Path(workspace_path)

        if not path.exists():
            return

        # Run before_remove hook
        if self.hooks.before_remove:
            try:
                await self._run_hook(self.hooks.before_remove, workspace_path, issue, "before_remove")
            except Exception as e:
                logger.warning(
                    f"before_remove hook failed (cleanup proceeds): {e}",
                    extra={"issue_identifier": issue.identifier, "workspace_path": workspace_path},
                )

        # Remove the directory
        try:
            shutil.rmtree(path)
            logger.info(
                f"Removed workspace: {workspace_path}",
                extra={"issue_identifier": issue.identifier},
            )
        except Exception as e:
            logger.error(
                f"Failed to remove workspace: {e}",
                extra={"issue_identifier": issue.identifier, "workspace_path": workspace_path},
            )

    async def _run_hook(
        self,
        script: str,
        workspace_path: str,
        issue: Issue,
        hook_name: str,
    ) -> None:
        """
        Run a workspace hook script.
        Section 9.6.
        """
        timeout_ms = self.hooks.timeout_ms
        timeout_seconds = timeout_ms / 1000.0

        # Prepare environment
        env = os.environ.copy()
        env.update(
            {
                "SYMPHONY_WORKSPACE_PATH": workspace_path,
                "SYMPHONY_ISSUE_ID": issue.id,
                "SYMPHONY_ISSUE_IDENTIFIER": issue.identifier,
                "SYMPHONY_ISSUE_TITLE": issue.title,
                "SYMPHONY_HOOK_NAME": hook_name,
            }
        )

        logger.debug(
            f"Running {hook_name} hook in {workspace_path}",
            extra={"issue_identifier": issue.identifier, "hook_name": hook_name},
        )

        try:
            process = await asyncio.create_subprocess_shell(
                script,
                cwd=workspace_path,
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            stdout, stderr = await asyncio.wait_for(
                process.communicate(),
                timeout=timeout_seconds,
            )

            if process.returncode != 0:
                error_msg = stderr.decode("utf-8", errors="replace").strip() or f"exit code {process.returncode}"
                raise RuntimeError(f"Hook failed: {error_msg}")

            logger.debug(
                f"Hook {hook_name} completed successfully",
                extra={"issue_identifier": issue.identifier, "hook_name": hook_name},
            )

        except asyncio.TimeoutError:
            raise RuntimeError(f"Hook {hook_name} timed out after {timeout_ms}ms") from None

    def list_workspaces(self) -> list[str]:
        """List all workspace directories."""
        if not self.root.exists():
            return []
        return [str(p) for p in self.root.iterdir() if p.is_dir()]

    async def cleanup_terminal_workspaces(self, terminal_issues: list[Issue]) -> None:
        """
        Clean up workspaces for terminal-state issues.
        Section 9.5 (startup cleanup).
        """
        for issue in terminal_issues:
            await self.remove_workspace(issue)
