"""Tests for agent runner."""

import pytest

from symphony.agent_runner import AgentRunner, TemplateError
from symphony.config import CodexConfig
from symphony.models import BlockerRef, Issue


@pytest.fixture
def sample_issue():
    """Create a sample issue."""
    return Issue(
        id="abc123",
        identifier="ENG-456",
        title="Test Issue",
        state="Todo",
        description="This is a test issue description.",
        priority=1,
        labels=["bug", "high-priority"],
        blocked_by=[
            BlockerRef(id="def456", identifier="ENG-123", state="In Progress")
        ],
    )


def test_render_simple_prompt(sample_issue):
    """Test rendering a simple prompt."""
    template = """# Issue: {{ issue.title }}

Description: {{ issue.description }}
"""

    runner = AgentRunner(CodexConfig(), template)
    prompt = runner.render_prompt(sample_issue)

    assert "# Issue: Test Issue" in prompt
    assert "Description: This is a test issue description." in prompt


def test_render_with_attempt(sample_issue):
    """Test rendering with attempt number."""
    template = """{% if attempt %}This is retry #{{ attempt }}.{% endif %}"""

    runner = AgentRunner(CodexConfig(), template)

    # No attempt
    prompt1 = runner.render_prompt(sample_issue, None)
    assert "retry" not in prompt1.lower()

    # With attempt
    prompt2 = runner.render_prompt(sample_issue, 2)
    assert "This is retry #2" in prompt2


def test_render_with_labels(sample_issue):
    """Test rendering labels."""
    template = """Labels: {{ issue.labels | join(', ') }}"""

    runner = AgentRunner(CodexConfig(), template)
    prompt = runner.render_prompt(sample_issue)

    assert "Labels: bug, high-priority" in prompt


def test_render_with_blockers(sample_issue):
    """Test rendering blockers."""
    template = """{% for blocker in issue.blocked_by %}
- {{ blocker.identifier }} ({{ blocker.state }})
{% endfor %}"""

    runner = AgentRunner(CodexConfig(), template)
    prompt = runner.render_prompt(sample_issue)

    assert "ENG-123" in prompt
    assert "In Progress" in prompt


def test_render_unknown_variable_error(sample_issue):
    """Test that unknown variables raise an error."""
    template = """{{ unknown_variable }}"""

    runner = AgentRunner(CodexConfig(), template)

    with pytest.raises(TemplateError) as exc_info:
        runner.render_prompt(sample_issue)

    assert exc_info.value.kind == "template_render_error"


def test_render_invalid_syntax_error(sample_issue):
    """Test that invalid template syntax raises an error."""
    template = """{{ issue.title }{% invalid %}"""

    runner = AgentRunner(CodexConfig(), template)

    with pytest.raises(TemplateError) as exc_info:
        runner.render_prompt(sample_issue)

    assert exc_info.value.kind == "template_parse_error"


def test_render_issue_fields(sample_issue):
    """Test that all issue fields are available in template."""
    template = """
id: {{ issue.id }}
identifier: {{ issue.identifier }}
title: {{ issue.title }}
description: {{ issue.description }}
priority: {{ issue.priority }}
state: {{ issue.state }}
url: {{ issue.url }}
labels: {{ issue.labels | tojson }}
"""

    runner = AgentRunner(CodexConfig(), template)
    prompt = runner.render_prompt(sample_issue)

    assert "id: abc123" in prompt
    assert "identifier: ENG-456" in prompt
    assert "priority: 1" in prompt
    assert '["bug", "high-priority"]' in prompt
