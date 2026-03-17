"""
Core domain models for Symphony.

Based on Section 4 of the spec.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class Issue:
    """
    Normalized issue record used by orchestration, prompt rendering, and observability.
    Section 4.1.1
    """

    def __init__(
        self,
        id: str,
        identifier: str,
        title: str,
        state: str,
        description: str | None = None,
        priority: int | None = None,
        branch_name: str | None = None,
        url: str | None = None,
        labels: list[str] | None = None,
        blocked_by: list[BlockerRef] | None = None,
        created_at: datetime | None = None,
        updated_at: datetime | None = None,
    ):
        self.id = id
        self.identifier = identifier
        self.title = title
        self.description = description
        self.priority = priority
        self.state = state
        self.branch_name = branch_name
        self.url = url
        self.labels = [l.lower() for l in (labels or [])]
        self.blocked_by = blocked_by or []
        self.created_at = created_at
        self.updated_at = updated_at

    def __repr__(self) -> str:
        return f"Issue({self.identifier}, state={self.state}, priority={self.priority})"


@dataclass
class BlockerRef:
    """Reference to a blocking issue."""

    id: str | None = None
    identifier: str | None = None
    state: str | None = None


@dataclass
class WorkflowDefinition:
    """
    Parsed WORKFLOW.md payload.
    Section 4.1.2
    """

    config: dict[str, Any]
    prompt_template: str


@dataclass
class Workspace:
    """
    Filesystem workspace assigned to one issue identifier.
    Section 4.1.4
    """

    path: str
    workspace_key: str
    created_now: bool = False


@dataclass
class RunAttempt:
    """
    One execution attempt for one issue.
    Section 4.1.5
    """

    issue_id: str
    issue_identifier: str
    workspace_path: str
    started_at: datetime
    status: str  # pending, running, completed, failed, cancelled, timeout
    attempt: int | None = None
    error: str | None = None


class LiveSession:
    """
    State tracked while a coding-agent subprocess is running.
    Section 4.1.6
    """

    def __init__(
        self,
        session_id: str,
        thread_id: str,
        turn_id: str,
    ):
        self.session_id = session_id
        self.thread_id = thread_id
        self.turn_id = turn_id
        self.codex_app_server_pid: str | None = None
        self.last_codex_event: str | None = None
        self.last_codex_timestamp: datetime | None = None
        self.last_codex_message: dict[str, Any] | None = None
        self.codex_input_tokens: int = 0
        self.codex_output_tokens: int = 0
        self.codex_total_tokens: int = 0
        self.last_reported_input_tokens: int = 0
        self.last_reported_output_tokens: int = 0
        self.last_reported_total_tokens: int = 0
        self.turn_count: int = 0


@dataclass
class RetryEntry:
    """
    Scheduled retry state for an issue.
    Section 4.1.7
    """

    issue_id: str
    identifier: str
    attempt: int
    due_at_ms: float
    error: str | None = None
    timer_handle: Any = None  # runtime-specific timer reference


class OrchestratorState:
    """
    Single authoritative in-memory state owned by the orchestrator.
    Section 4.1.8
    """

    def __init__(
        self,
        poll_interval_ms: int = 30000,
        max_concurrent_agents: int = 10,
    ):
        self.poll_interval_ms = poll_interval_ms
        self.max_concurrent_agents = max_concurrent_agents
        self.running: dict[str, RunningEntry] = {}
        self.claimed: set[str] = set()
        self.retry_attempts: dict[str, RetryEntry] = {}
        self.completed: set[str] = set()
        self.codex_totals: dict[str, int] = {
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "runtime_seconds": 0,
        }
        self.codex_rate_limits: dict[str, Any] = {}


@dataclass
class RunningEntry:
    """Entry for a currently running issue."""

    issue_id: str
    issue_identifier: str
    workspace_path: str
    started_at: datetime
    session: LiveSession | None = None
    attempt: int | None = None


# --- Normalization helpers (Section 4.2) ---

WORKSPACE_KEY_PATTERN = re.compile(r"[^A-Za-z0-9._-]")


def sanitize_workspace_key(identifier: str) -> str:
    """
    Derive workspace key from issue.identifier.
    Replace any character not in [A-Za-z0-9._-] with _.
    """
    return WORKSPACE_KEY_PATTERN.sub("_", identifier)


def normalize_state(state: str) -> str:
    """Normalize issue state for comparison."""
    return state.lower()


def make_session_id(thread_id: str, turn_id: str) -> str:
    """Compose session ID from thread_id and turn_id."""
    return f"{thread_id}-{turn_id}"


# --- Environment variable expansion ---

def expand_env(value: str) -> str:
    """
    Expand environment variables in a string.
    Supports $VAR_NAME and ${VAR_NAME} syntax.
    """
    if not value or not value.startswith("$"):
        return value

    # Handle ${VAR} syntax
    if value.startswith("${") and value.endswith("}"):
        var_name = value[2:-1]
        return os.environ.get(var_name, "")

    # Handle $VAR syntax
    var_name = value[1:]
    return os.environ.get(var_name, "")


def expand_path(path: str) -> str:
    """
    Expand ~ and environment variables in a path.
    """
    if not path:
        return path

    # Expand ~ first
    if path.startswith("~"):
        path = os.path.expanduser(path)

    # Expand $VAR
    if "$" in path:
        # Simple expansion for paths containing $VAR
        parts = []
        i = 0
        while i < len(path):
            if path[i] == "$":
                # Find the variable name
                j = i + 1
                if j < len(path) and path[j] == "{":
                    # ${VAR} syntax
                    k = path.find("}", j)
                    if k != -1:
                        var_name = path[j + 1 : k]
                        parts.append(os.environ.get(var_name, ""))
                        i = k + 1
                        continue
                else:
                    # $VAR syntax
                    while j < len(path) and (path[j].isalnum() or path[j] == "_"):
                        j += 1
                    var_name = path[i + 1 : j]
                    parts.append(os.environ.get(var_name, ""))
                    i = j
                    continue
            parts.append(path[i])
            i += 1
        path = "".join(parts)

    return path
