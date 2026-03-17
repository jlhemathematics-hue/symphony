"""Tests for workspace manager."""

import os
import tempfile
from pathlib import Path

import pytest

from symphony.config import HooksConfig, WorkspaceConfig
from symphony.models import Issue
from symphony.workspace import WorkspaceManager


@pytest.fixture
def temp_workspace():
    """Create a temporary workspace root."""
    with tempfile.TemporaryDirectory() as tmpdir:
        yield tmpdir


@pytest.fixture
def workspace_manager(temp_workspace):
    """Create a WorkspaceManager with temp directory."""
    config = WorkspaceConfig(root=temp_workspace)
    hooks = HooksConfig()
    return WorkspaceManager(config, hooks)


@pytest.fixture
def sample_issue():
    """Create a sample issue."""
    return Issue(
        id="abc123",
        identifier="ENG-456",
        title="Test Issue",
        state="Todo",
    )


@pytest.mark.asyncio
async def test_prepare_workspace_creates_directory(workspace_manager, sample_issue):
    """Test that prepare_workspace creates a directory."""
    workspace = await workspace_manager.prepare_workspace(sample_issue)

    assert workspace.created_now is True
    assert Path(workspace.path).exists()
    assert workspace.workspace_key == "ENG-456"


@pytest.mark.asyncio
async def test_prepare_workspace_existing(workspace_manager, sample_issue):
    """Test that prepare_workspace detects existing directory."""
    # Create workspace first time
    workspace1 = await workspace_manager.prepare_workspace(sample_issue)
    assert workspace1.created_now is True

    # Prepare again
    workspace2 = await workspace_manager.prepare_workspace(sample_issue)
    assert workspace2.created_now is False
    assert workspace1.path == workspace2.path


@pytest.mark.asyncio
async def test_get_workspace_path(workspace_manager, sample_issue):
    """Test workspace path generation."""
    path = workspace_manager.get_workspace_path(sample_issue)

    assert path.endswith("ENG-456")
    assert workspace_manager.config.root in path


def test_sanitize_special_characters(workspace_manager):
    """Test workspace key sanitization for special characters."""
    issue = Issue(
        id="1",
        identifier="ENG-123/feature",
        title="Test",
        state="Todo",
    )

    path = workspace_manager.get_workspace_path(issue)
    assert "ENG-123_feature" in path


@pytest.mark.asyncio
async def test_remove_workspace(workspace_manager, sample_issue):
    """Test workspace removal."""
    # Create workspace
    workspace = await workspace_manager.prepare_workspace(sample_issue)
    assert Path(workspace.path).exists()

    # Remove it
    await workspace_manager.remove_workspace(sample_issue)
    assert not Path(workspace.path).exists()


@pytest.mark.asyncio
async def test_hook_execution(temp_workspace, sample_issue):
    """Test that after_create hook is executed."""
    hook_script = 'echo "hook executed" > "$SYMPHONY_WORKSPACE_PATH/hook_test.txt"'

    config = WorkspaceConfig(root=temp_workspace)
    hooks = HooksConfig(after_create=hook_script, timeout_ms=5000)
    manager = WorkspaceManager(config, hooks)

    workspace = await manager.prepare_workspace(sample_issue)

    # Check that hook created the file
    hook_file = Path(workspace.path) / "hook_test.txt"
    assert hook_file.exists()
    assert "hook executed" in hook_file.read_text()


@pytest.mark.asyncio
async def test_hook_timeout(temp_workspace, sample_issue):
    """Test that hooks timeout correctly."""
    hook_script = "sleep 10"  # Will timeout

    config = WorkspaceConfig(root=temp_workspace)
    hooks = HooksConfig(after_create=hook_script, timeout_ms=100)  # 100ms timeout
    manager = WorkspaceManager(config, hooks)

    with pytest.raises(RuntimeError, match="timed out"):
        await manager.prepare_workspace(sample_issue)
