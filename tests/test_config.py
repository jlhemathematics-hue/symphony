"""Tests for configuration."""

import os

import pytest

from symphony.config import ServiceConfig


def test_config_defaults():
    """Test default configuration values."""
    config = ServiceConfig({})

    assert config.tracker.kind == "linear"
    assert config.tracker.endpoint == "https://api.linear.app/graphql"
    assert config.polling.interval_ms == 30000
    assert config.agent.max_concurrent_agents == 10
    assert config.codex.command == "codex app-server"


def test_config_from_workflow():
    """Test configuration from workflow front matter."""
    raw = {
        "tracker": {
            "kind": "linear",
            "api_key": "test-key",
            "project_slug": "my-team/my-project",
        },
        "polling": {"interval_ms": 60000},
        "agent": {"max_concurrent_agents": 5},
    }

    config = ServiceConfig(raw)

    assert config.tracker.api_key == "test-key"
    assert config.tracker.project_slug == "my-team/my-project"
    assert config.polling.interval_ms == 60000
    assert config.agent.max_concurrent_agents == 5


def test_config_env_resolution():
    """Test environment variable resolution."""
    os.environ["TEST_API_KEY"] = "env-key-123"

    raw = {
        "tracker": {
            "api_key": "$TEST_API_KEY",
        }
    }

    config = ServiceConfig(raw)
    assert config.tracker.api_key == "env-key-123"

    del os.environ["TEST_API_KEY"]


def test_config_validation():
    """Linear mode falls back to local mode when API key is missing."""
    config = ServiceConfig({})
    errors = config.validate()

    assert len(errors) == 0


def test_config_linear_requires_project_slug_when_api_key_present():
    """Linear tracker requires project_slug only when api_key is configured."""
    raw = {
        "tracker": {
            "kind": "linear",
            "api_key": "test-key",
        }
    }

    config = ServiceConfig(raw)
    errors = config.validate()

    assert len(errors) == 1
    assert "project_slug" in errors[0]


def test_config_validation_with_values():
    """Test validation passes with required values."""
    raw = {
        "tracker": {
            "kind": "linear",
            "api_key": "test-key",
            "project_slug": "my-team/my-project",
        }
    }

    config = ServiceConfig(raw)
    errors = config.validate()

    assert len(errors) == 0


def test_config_local_tracker_validation():
    """Local tracker does not require api_key or project_slug."""
    raw = {
        "tracker": {
            "kind": "local",
            "local_issues": [
                {"id": "1", "identifier": "LOCAL-1", "title": "Test", "state": "todo"}
            ],
        }
    }

    config = ServiceConfig(raw)
    errors = config.validate()

    assert len(errors) == 0


def test_config_local_tracker_missing_file():
    """Local tracker validates issues file path when provided."""
    raw = {
        "tracker": {
            "kind": "local",
            "local_issues_file": "/nonexistent/issues.json",
        }
    }

    config = ServiceConfig(raw)
    errors = config.validate()

    assert len(errors) >= 1
    assert any("local_issues_file" in e.lower() for e in errors)


def test_config_workspace_root_expansion():
    """Test workspace root path expansion."""
    raw = {"workspace": {"root": "~/test_workspaces"}}
    config = ServiceConfig(raw)

    assert "~" not in config.workspace.root
    assert "test_workspaces" in config.workspace.root


def test_config_hooks_timeout_validation():
    """Test hooks timeout validation."""
    # Invalid (non-positive) should fall back to default
    raw = {"hooks": {"timeout_ms": -100}}
    config = ServiceConfig(raw)
    assert config.hooks.timeout_ms == 60000

    raw = {"hooks": {"timeout_ms": 0}}
    config = ServiceConfig(raw)
    assert config.hooks.timeout_ms == 60000

    # Valid value
    raw = {"hooks": {"timeout_ms": 30000}}
    config = ServiceConfig(raw)
    assert config.hooks.timeout_ms == 30000


def test_config_local_issues_file_expansion():
    """Local issues file path is expanded."""
    raw = {
        "tracker": {
            "kind": "local",
            "local_issues_file": "~/local_issues.json",
        }
    }
    config = ServiceConfig(raw)

    assert "~" not in config.tracker.local_issues_file
    assert config.tracker.local_issues_file.endswith("local_issues.json")
