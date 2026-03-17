"""
Workflow Loader - reads and parses WORKFLOW.md.

Based on Section 5 of the spec.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

from symphony.models import WorkflowDefinition


class WorkflowError(Exception):
    """Base error for workflow operations."""

    def __init__(self, kind: str, message: str):
        self.kind = kind
        self.message = message
        super().__init__(f"[{kind}] {message}")


class MissingWorkflowFileError(WorkflowError):
    """Raised when workflow file cannot be found."""

    def __init__(self, path: str):
        super().__init__("missing_workflow_file", f"Workflow file not found: {path}")


class WorkflowParseError(WorkflowError):
    """Raised when workflow file cannot be parsed."""

    def __init__(self, message: str):
        super().__init__("workflow_parse_error", message)


class WorkflowFrontMatterError(WorkflowError):
    """Raised when front matter is not a valid map."""

    def __init__(self, message: str):
        super().__init__("workflow_front_matter_not_a_map", message)


def load_workflow(path: str | Path | None = None) -> WorkflowDefinition:
    """
    Load and parse a WORKFLOW.md file.

    Args:
        path: Explicit path to workflow file, or None to use default ./WORKFLOW.md

    Returns:
        WorkflowDefinition with config and prompt_template

    Raises:
        MissingWorkflowFileError: If file cannot be read
        WorkflowParseError: If YAML parsing fails
        WorkflowFrontMatterError: If front matter is not a map
    """
    # Resolve path (Section 5.1)
    if path is None:
        path = Path.cwd() / "WORKFLOW.md"
    else:
        path = Path(path)

    if not path.exists():
        raise MissingWorkflowFileError(str(path))

    content = path.read_text(encoding="utf-8")
    return parse_workflow(content, str(path))


def parse_workflow(content: str, source: str = "<string>") -> WorkflowDefinition:
    """
    Parse workflow content.

    Args:
        content: Raw content of WORKFLOW.md
        source: Source identifier for error messages

    Returns:
        WorkflowDefinition with config and prompt_template
    """
    lines = content.splitlines()

    # Check for front matter (Section 5.2)
    if not lines or not lines[0].strip().startswith("---"):
        # No front matter, entire file is prompt body
        return WorkflowDefinition(config={}, prompt_template=content.strip())

    # Find the closing ---
    front_matter_lines = []
    body_start = 1
    found_close = False

    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            found_close = True
            body_start = i + 1
            break
        front_matter_lines.append(lines[i])

    if not found_close:
        raise WorkflowParseError(f"Unclosed front matter in {source}")

    # Parse YAML front matter
    front_matter_text = "\n".join(front_matter_lines)
    try:
        config = yaml.safe_load(front_matter_text)
    except yaml.YAMLError as e:
        raise WorkflowParseError(f"YAML parse error in {source}: {e}") from e

    # Validate front matter is a map
    if config is None:
        config = {}
    elif not isinstance(config, dict):
        raise WorkflowFrontMatterError(
            f"Front matter must be a map/object, got {type(config).__name__} in {source}"
        )

    # Extract prompt body
    prompt_template = "\n".join(lines[body_start:]).strip()

    return WorkflowDefinition(config=config, prompt_template=prompt_template)


def get_default_workflow_path() -> Path:
    """Get the default workflow path (./WORKFLOW.md in cwd)."""
    return Path.cwd() / "WORKFLOW.md"
