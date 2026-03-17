"""Tests for tracker clients."""

import json
import tempfile
from pathlib import Path

import pytest

from symphony.tracker import LocalTrackerClient


@pytest.mark.asyncio
async def test_local_tracker_default_issue():
    client = LocalTrackerClient()
    async with client:
        issues = await client.fetch_issues_by_states(["todo"])
        assert len(issues) == 1
        assert issues[0].identifier == "LOCAL-1"
        assert issues[0].state == "todo"


@pytest.mark.asyncio
async def test_local_tracker_inline_issues():
    issues_payload = [
        {"id": "1", "identifier": "DEMO-1", "title": "First issue", "state": "todo"},
        {"id": "2", "identifier": "DEMO-2", "title": "Second issue", "state": "in-progress"},
        {"id": "3", "identifier": "DEMO-3", "title": "Done issue", "state": "done"},
    ]
    client = LocalTrackerClient(issues=issues_payload)
    async with client:
        active = await client.fetch_issues_by_states(["todo", "in-progress"])
        assert len(active) == 2
        ids = {issue.id for issue in active}
        assert "1" in ids
        assert "2" in ids

        by_ids = await client.fetch_issues_by_ids(["1", "3"])
        assert len(by_ids) == 2
        identifiers = {issue.identifier for issue in by_ids}
        assert "DEMO-1" in identifiers
        assert "DEMO-3" in identifiers


@pytest.mark.asyncio
async def test_local_tracker_from_file():
    payload = {
        "issues": [
            {"id": "a1", "identifier": "FILE-1", "title": "File issue", "state": "todo"},
        ]
    }
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump(payload, f)
        temp_path = f.name

    try:
        client = LocalTrackerClient(issues_file=temp_path)
        async with client:
            issues = await client.fetch_issues_by_states(["todo"])
            assert len(issues) == 1
            assert issues[0].identifier == "FILE-1"
    finally:
        Path(temp_path).unlink()


@pytest.mark.asyncio
async def test_local_tracker_terminal_states():
    issues_payload = [
        {"id": "t1", "identifier": "T-1", "title": "Closed", "state": "closed"},
        {"id": "t2", "identifier": "T-2", "title": "Active", "state": "todo"},
    ]
    client = LocalTrackerClient(issues=issues_payload)
    async with client:
        terminal = await client.fetch_terminal_issues(["closed", "done"])
        assert len(terminal) == 1
        assert terminal[0].id == "t1"


@pytest.mark.asyncio
async def test_local_tracker_missing_file():
    client = LocalTrackerClient(issues_file="/nonexistent/path.json")
    with pytest.raises(FileNotFoundError):
        async with client:
            await client.fetch_issues_by_states(["todo"])
