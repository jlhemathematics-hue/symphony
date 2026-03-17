"""Tests for domain models."""

from datetime import datetime

from symphony.models import (
    BlockerRef,
    Issue,
    LiveSession,
    OrchestratorState,
    RetryEntry,
    RunAttempt,
    Workspace,
    WorkflowDefinition,
    make_session_id,
    normalize_state,
    sanitize_workspace_key,
)


def test_issue_creation():
    """Test Issue model creation."""
    issue = Issue(
        id="abc123",
        identifier="ENG-456",
        title="Test Issue",
        state="Todo",
        description="Test description",
        priority=1,
        labels=["Bug", "High Priority"],
        blocked_by=[BlockerRef(id="def456", identifier="ENG-123", state="In Progress")],
    )

    assert issue.id == "abc123"
    assert issue.identifier == "ENG-456"
    assert issue.title == "Test Issue"
    assert issue.priority == 1
    assert issue.labels == ["bug", "high priority"]  # Normalized to lowercase
    assert len(issue.blocked_by) == 1
    assert issue.blocked_by[0].identifier == "ENG-123"


def test_labels_normalized_to_lowercase():
    """Test that labels are normalized to lowercase."""
    issue = Issue(
        id="1",
        identifier="T-1",
        title="Test",
        state="Todo",
        labels=["Feature", "BACKEND", "API"],
    )

    assert issue.labels == ["feature", "backend", "api"]


def test_sanitize_workspace_key():
    """Test workspace key sanitization."""
    assert sanitize_workspace_key("ENG-123") == "ENG-123"
    assert sanitize_workspace_key("issue/with/slashes") == "issue_with_slashes"
    assert sanitize_workspace_key("issue with spaces") == "issue_with_spaces"
    assert sanitize_workspace_key("issue@#$%^&*()") == "issue_________"


def test_normalize_state():
    """Test state normalization."""
    assert normalize_state("Todo") == "todo"
    assert normalize_state("In Progress") == "in progress"
    assert normalize_state("DONE") == "done"


def test_make_session_id():
    """Test session ID composition."""
    assert make_session_id("thread-1", "turn-1") == "thread-1-turn-1"


def test_workflow_definition():
    """Test WorkflowDefinition model."""
    wf = WorkflowDefinition(
        config={"tracker": {"kind": "linear"}},
        prompt_template="Test prompt",
    )

    assert wf.config["tracker"]["kind"] == "linear"
    assert wf.prompt_template == "Test prompt"


def test_workspace():
    """Test Workspace model."""
    ws = Workspace(
        path="/tmp/workspaces/ENG-123",
        workspace_key="ENG-123",
        created_now=True,
    )

    assert ws.path == "/tmp/workspaces/ENG-123"
    assert ws.workspace_key == "ENG-123"
    assert ws.created_now is True


def test_run_attempt():
    """Test RunAttempt model."""
    now = datetime.now()
    attempt = RunAttempt(
        issue_id="abc123",
        issue_identifier="ENG-123",
        workspace_path="/tmp/ws",
        started_at=now,
        status="running",
        attempt=1,
    )

    assert attempt.issue_id == "abc123"
    assert attempt.attempt == 1
    assert attempt.status == "running"


def test_live_session():
    """Test LiveSession model."""
    session = LiveSession(
        session_id="thread-1-turn-1",
        thread_id="thread-1",
        turn_id="turn-1",
    )

    assert session.session_id == "thread-1-turn-1"
    assert session.turn_count == 0
    assert session.codex_input_tokens == 0


def test_retry_entry():
    """Test RetryEntry model."""
    entry = RetryEntry(
        issue_id="abc123",
        identifier="ENG-123",
        attempt=2,
        due_at_ms=10000.0,
        error="Timeout",
    )

    assert entry.issue_id == "abc123"
    assert entry.attempt == 2
    assert entry.error == "Timeout"


def test_orchestrator_state():
    """Test OrchestratorState model."""
    state = OrchestratorState(
        poll_interval_ms=60000,
        max_concurrent_agents=5,
    )

    assert state.poll_interval_ms == 60000
    assert state.max_concurrent_agents == 5
    assert len(state.running) == 0
    assert len(state.claimed) == 0
    assert state.codex_totals["input_tokens"] == 0
