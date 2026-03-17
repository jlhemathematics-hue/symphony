"""
Config Layer - typed getters for workflow config values.

Based on Section 5.3 and Section 6 of the spec.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from symphony.models import expand_env, expand_path


@dataclass
class TrackerConfig:
    """Configuration for the issue tracker (Section 5.3.1)."""

    kind: str = "linear"
    endpoint: str = "https://api.linear.app/graphql"
    api_key: str | None = None
    project_slug: str | None = None
    active_states: list[str] = field(default_factory=lambda: ["Todo", "In Progress"])
    terminal_states: list[str] = field(
        default_factory=lambda: ["Closed", "Cancelled", "Canceled", "Duplicate", "Done"]
    )
    # Local/mock tracker extensions
    local_issues_file: str | None = None
    local_issues: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class PollingConfig:
    """Configuration for polling (Section 5.3.2)."""

    interval_ms: int = 30000


@dataclass
class WorkspaceConfig:
    """Configuration for workspaces (Section 5.3.3)."""

    root: str = ""  # Will be set to system temp / symphony_workspaces

    def __post_init__(self):
        if not self.root:
            self.root = str(Path(tempfile.gettempdir()) / "symphony_workspaces")


@dataclass
class HooksConfig:
    """Configuration for workspace hooks (Section 5.3.4)."""

    after_create: str | None = None
    before_run: str | None = None
    after_run: str | None = None
    before_remove: str | None = None
    timeout_ms: int = 60000


@dataclass
class AgentConfig:
    """Configuration for agent behavior (Section 5.3.5)."""

    max_concurrent_agents: int = 10
    max_retry_backoff_ms: int = 300000  # 5 minutes
    max_concurrent_agents_by_state: dict[str, int] = field(default_factory=dict)


@dataclass
class CodexConfig:
    """Configuration for Codex app-server (Section 5.3.6)."""

    command: str = "codex app-server"
    approval_policy: str | None = None
    thread_sandbox: str | None = None
    turn_sandbox_policy: str | None = None
    turn_timeout_ms: int = 3600000  # 1 hour
    read_timeout_ms: int = 5000
    stall_timeout_ms: int = 300000  # 5 minutes


@dataclass
class ServerConfig:
    """Optional HTTP server configuration (Section 13.7 extension)."""

    port: int | None = None


class ServiceConfig:
    """
    Typed runtime values derived from WorkflowDefinition.config.
    Section 4.1.3 and Section 6.
    """

    def __init__(self, raw_config: dict[str, Any]):
        self._raw = raw_config
        self.tracker = self._parse_tracker()
        self.polling = self._parse_polling()
        self.workspace = self._parse_workspace()
        self.hooks = self._parse_hooks()
        self.agent = self._parse_agent()
        self.codex = self._parse_codex()
        self.server = self._parse_server()

    def _parse_tracker(self) -> TrackerConfig:
        raw = self._raw.get("tracker", {})
        if isinstance(raw, dict):
            kind = str(raw.get("kind", "linear")).lower()
            local_issues_file = raw.get("local_issues_file")
            if isinstance(local_issues_file, str) and local_issues_file:
                local_issues_file = expand_path(local_issues_file)
            else:
                local_issues_file = None

            local_issues = raw.get("local_issues", [])
            if not isinstance(local_issues, list):
                local_issues = []

            return TrackerConfig(
                kind=kind,
                endpoint=raw.get("endpoint", "https://api.linear.app/graphql"),
                api_key=self._resolve_env(raw.get("api_key")),
                project_slug=raw.get("project_slug"),
                active_states=raw.get("active_states", ["Todo", "In Progress"]),
                terminal_states=raw.get(
                    "terminal_states",
                    ["Closed", "Cancelled", "Canceled", "Duplicate", "Done"],
                ),
                local_issues_file=local_issues_file,
                local_issues=local_issues,
            )
        return TrackerConfig()

    def _parse_polling(self) -> PollingConfig:
        raw = self._raw.get("polling", {})
        if isinstance(raw, dict):
            interval = raw.get("interval_ms", 30000)
            return PollingConfig(interval_ms=int(interval) if interval else 30000)
        return PollingConfig()

    def _parse_workspace(self) -> WorkspaceConfig:
        raw = self._raw.get("workspace", {})
        if isinstance(raw, dict):
            root = raw.get("root", "")
            if root:
                root = expand_path(root)
            return WorkspaceConfig(root=root)
        return WorkspaceConfig()

    def _parse_hooks(self) -> HooksConfig:
        raw = self._raw.get("hooks", {})
        if isinstance(raw, dict):
            timeout = raw.get("timeout_ms", 60000)
            if not isinstance(timeout, int) or timeout <= 0:
                timeout = 60000
            return HooksConfig(
                after_create=raw.get("after_create"),
                before_run=raw.get("before_run"),
                after_run=raw.get("after_run"),
                before_remove=raw.get("before_remove"),
                timeout_ms=timeout,
            )
        return HooksConfig()

    def _parse_agent(self) -> AgentConfig:
        raw = self._raw.get("agent", {})
        if isinstance(raw, dict):
            max_concurrent = raw.get("max_concurrent_agents", 10)
            max_backoff = raw.get("max_retry_backoff_ms", 300000)
            by_state = raw.get("max_concurrent_agents_by_state", {})

            # Validate by_state entries
            valid_by_state = {}
            if isinstance(by_state, dict):
                for state, limit in by_state.items():
                    if isinstance(limit, int) and limit > 0:
                        valid_by_state[state.lower()] = limit

            return AgentConfig(
                max_concurrent_agents=int(max_concurrent) if max_concurrent else 10,
                max_retry_backoff_ms=int(max_backoff) if max_backoff else 300000,
                max_concurrent_agents_by_state=valid_by_state,
            )
        return AgentConfig()

    def _parse_codex(self) -> CodexConfig:
        raw = self._raw.get("codex", {})
        if isinstance(raw, dict):
            return CodexConfig(
                command=raw.get("command", "codex app-server"),
                approval_policy=raw.get("approval_policy"),
                thread_sandbox=raw.get("thread_sandbox"),
                turn_sandbox_policy=raw.get("turn_sandbox_policy"),
                turn_timeout_ms=int(raw.get("turn_timeout_ms", 3600000)),
                read_timeout_ms=int(raw.get("read_timeout_ms", 5000)),
                stall_timeout_ms=int(raw.get("stall_timeout_ms", 300000)),
            )
        return CodexConfig()

    def _parse_server(self) -> ServerConfig:
        raw = self._raw.get("server", {})
        if isinstance(raw, dict):
            port = raw.get("port")
            return ServerConfig(port=int(port) if port else None)
        return ServerConfig()

    def _resolve_env(self, value: str | None) -> str | None:
        """Resolve environment variable reference in a value."""
        if value is None:
            return None
        if isinstance(value, str) and value.startswith("$"):
            result = expand_env(value)
            return result if result else None
        return value

    def validate(self) -> list[str]:
        """
        Validate configuration for dispatch readiness.

        Returns a list of error messages, empty if valid.
        """
        errors: list[str] = []

        # Tracker validation
        if self.tracker.kind == "linear":
            # If Linear API key is missing, automatically fall back to local mock mode.
            if self.tracker.api_key:
                if not self.tracker.project_slug:
                    errors.append("tracker.project_slug is required for Linear")
            elif self.tracker.local_issues_file and not Path(self.tracker.local_issues_file).exists():
                errors.append(f"tracker.local_issues_file not found: {self.tracker.local_issues_file}")
        elif self.tracker.kind in {"local", "mock"}:
            if self.tracker.local_issues_file and not Path(self.tracker.local_issues_file).exists():
                errors.append(f"tracker.local_issues_file not found: {self.tracker.local_issues_file}")
        else:
            errors.append(f"Unsupported tracker kind: {self.tracker.kind}")

        # Workspace validation
        if not self.workspace.root:
            errors.append("workspace.root is required")

        return errors

    def is_valid_for_dispatch(self) -> bool:
        """Check if configuration is valid for dispatch."""
        return len(self.validate()) == 0

    @classmethod
    def from_dict(cls, config: dict[str, Any]) -> "ServiceConfig":
        """Create ServiceConfig from a raw dictionary."""
        return cls(config)
