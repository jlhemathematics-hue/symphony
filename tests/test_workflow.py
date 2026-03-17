"""Tests for workflow loader."""

import pytest

from symphony.workflow import (
    MissingWorkflowFileError,
    WorkflowFrontMatterError,
    WorkflowParseError,
    parse_workflow,
)


def test_parse_workflow_no_front_matter():
    """Test parsing a workflow without front matter."""
    content = """# Simple Prompt

This is a simple prompt without any front matter.
"""
    result = parse_workflow(content)
    assert result.config == {}
    assert "Simple Prompt" in result.prompt_template
    assert "simple prompt without any front matter" in result.prompt_template


def test_parse_workflow_with_front_matter():
    """Test parsing a workflow with YAML front matter."""
    content = """---
tracker:
  kind: linear
  project_slug: my-team/my-project
polling:
  interval_ms: 60000
---

# AI Agent Prompt

Please work on this issue: {{ issue.title }}
"""
    result = parse_workflow(content)
    assert result.config["tracker"]["kind"] == "linear"
    assert result.config["tracker"]["project_slug"] == "my-team/my-project"
    assert result.config["polling"]["interval_ms"] == 60000
    assert "AI Agent Prompt" in result.prompt_template
    assert "{{ issue.title }}" in result.prompt_template


def test_parse_workflow_empty_front_matter():
    """Test parsing a workflow with empty front matter."""
    content = """---
---

Just a prompt with empty front matter.
"""
    result = parse_workflow(content)
    assert result.config == {}
    assert "Just a prompt with empty front matter" in result.prompt_template


def test_parse_workflow_invalid_yaml():
    """Test that invalid YAML raises an error."""
    content = """---
invalid: yaml: content:
---

Prompt
"""
    with pytest.raises(WorkflowParseError):
        parse_workflow(content)


def test_parse_workflow_front_matter_not_map():
    """Test that non-map front matter raises an error."""
    content = """---
- item1
- item2
---

Prompt
"""
    with pytest.raises(WorkflowFrontMatterError):
        parse_workflow(content)


def test_parse_workflow_unclosed_front_matter():
    """Test that unclosed front matter raises an error."""
    content = """---
tracker:
  kind: linear

No closing dashes
"""
    with pytest.raises(WorkflowParseError, match="Unclosed"):
        parse_workflow(content)
