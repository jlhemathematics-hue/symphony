"""
Issue tracker clients.

- LinearClient: real Linear GraphQL integration.
- LocalTrackerClient: local/mock tracker for offline development.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

import httpx

from symphony.models import BlockerRef, Issue, normalize_state

logger = logging.getLogger(__name__)


class TrackerClient(Protocol):
    """Common protocol used by the orchestrator."""

    async def __aenter__(self) -> "TrackerClient": ...

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None: ...

    async def fetch_issues_by_states(
        self,
        states: list[str],
        project_slug: str | None = None,
    ) -> list[Issue]: ...

    async def fetch_issues_by_ids(self, ids: list[str]) -> list[Issue]: ...

    async def fetch_terminal_issues(
        self,
        terminal_states: list[str],
        project_slug: str | None = None,
    ) -> list[Issue]: ...


class LinearClient:
    """
    Client for Linear GraphQL API.
    Section 11.
    """

    def __init__(
        self,
        api_key: str,
        endpoint: str = "https://api.linear.app/graphql",
        project_slug: str | None = None,
    ):
        self.api_key = api_key
        self.endpoint = endpoint
        self.project_slug = project_slug
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> "LinearClient":
        self._client = httpx.AsyncClient(
            headers={
                "Authorization": self.api_key,
                "Content-Type": "application/json",
            },
            timeout=30.0,
        )
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

    async def _query(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        """Execute a GraphQL query."""
        if not self._client:
            raise RuntimeError("LinearClient not initialized. Use async context manager.")

        response = await self._client.post(
            self.endpoint,
            json={"query": query, "variables": variables or {}},
        )

        if response.status_code != 200:
            raise httpx.HTTPStatusError(
                f"HTTP {response.status_code}",
                request=response.request,
                response=response,
            )

        data = response.json()
        if "errors" in data:
            errors = data["errors"]
            raise LinearAPIError(errors[0].get("message", str(errors)))

        return data.get("data", {})

    async def fetch_issues_by_states(
        self,
        states: list[str],
        project_slug: str | None = None,
    ) -> list[Issue]:
        """
        Fetch candidate issues in active states.
        Section 11.1.
        """
        if not states:
            return []

        project_slug = project_slug or self.project_slug
        if not project_slug:
            raise ValueError("project_slug is required")

        # Parse project slug (team/project-name or just project-name)
        parts = project_slug.split("/")
        if len(parts) == 2:
            team_key, project_name = parts
        else:
            team_key = None
            project_name = project_slug

        query = """
        query IssuesByStates($filter: IssueFilter) {
            issues(filter: $filter) {
                nodes {
                    id
                    identifier
                    title
                    description
                    priority
                    state { name }
                    branchName
                    url
                    labels { nodes { name } }
                    relations(filter: { type: { eq: blocks } }) {
                        nodes {
                            relatedIssue {
                                id
                                identifier
                                state { name }
                            }
                        }
                    }
                    createdAt
                    updatedAt
                }
            }
        }
        """

        state_filter = {"or": [{"state": {"name": {"eq": state}}} for state in states]}
        variables: dict[str, Any] = {"filter": state_filter}

        if team_key:
            variables["filter"]["project"] = {"slugId": {"eq": f"{team_key}/{project_name}"}}

        try:
            data = await self._query(query, variables)
            nodes = data.get("issues", {}).get("nodes", [])
            return [self._normalize_issue(node) for node in nodes]
        except Exception as e:
            logger.error(f"Failed to fetch issues: {e}")
            raise

    async def fetch_issues_by_ids(self, ids: list[str]) -> list[Issue]:
        """
        Fetch current states for specific issue IDs (reconciliation).
        Section 11.2.
        """
        if not ids:
            return []

        query = """
        query IssuesByIds($ids: [ID!]!) {
            nodes(ids: $ids) {
                ... on Issue {
                    id
                    identifier
                    title
                    description
                    priority
                    state { name }
                    branchName
                    url
                    labels { nodes { name } }
                    relations(filter: { type: { eq: blocks } }) {
                        nodes {
                            relatedIssue {
                                id
                                identifier
                                state { name }
                            }
                        }
                    }
                    createdAt
                    updatedAt
                }
            }
        }
        """

        try:
            data = await self._query(query, {"ids": ids})
            nodes = data.get("nodes", [])
            return [self._normalize_issue(node) for node in nodes if node]
        except Exception as e:
            logger.error(f"Failed to fetch issues by IDs: {e}")
            raise

    async def fetch_terminal_issues(
        self,
        terminal_states: list[str],
        project_slug: str | None = None,
    ) -> list[Issue]:
        """
        Fetch terminal-state issues during startup cleanup.
        Section 11.3.
        """
        if not terminal_states:
            return []

        project_slug = project_slug or self.project_slug
        if not project_slug:
            raise ValueError("project_slug is required")

        query = """
        query TerminalIssues($filter: IssueFilter) {
            issues(filter: $filter, first: 100) {
                nodes {
                    id
                    identifier
                    state { name }
                }
            }
        }
        """

        state_filter = {"or": [{"state": {"name": {"eq": state}}} for state in terminal_states]}
        variables: dict[str, Any] = {"filter": state_filter}

        parts = project_slug.split("/")
        if len(parts) == 2:
            variables["filter"]["project"] = {"slugId": {"eq": project_slug}}

        try:
            data = await self._query(query, variables)
            nodes = data.get("issues", {}).get("nodes", [])
            return [
                Issue(
                    id=node.get("id", ""),
                    identifier=node.get("identifier", ""),
                    title="",
                    state=node.get("state", {}).get("name", ""),
                )
                for node in nodes
            ]
        except Exception as e:
            logger.error(f"Failed to fetch terminal issues: {e}")
            raise

    def _normalize_issue(self, node: dict[str, Any]) -> Issue:
        """Normalize Linear issue payload to stable Issue model."""
        labels = []
        for label_node in node.get("labels", {}).get("nodes", []):
            name = label_node.get("name", "")
            if name:
                labels.append(name.lower())

        blocked_by = []
        for rel in node.get("relations", {}).get("nodes", []):
            related = rel.get("relatedIssue", {})
            if related:
                blocked_by.append(
                    BlockerRef(
                        id=related.get("id"),
                        identifier=related.get("identifier"),
                        state=related.get("state", {}).get("name") if related.get("state") else None,
                    )
                )

        created_at = _parse_datetime(node.get("createdAt"))
        updated_at = _parse_datetime(node.get("updatedAt"))
        state = node.get("state", {}).get("name", "")

        return Issue(
            id=node.get("id", ""),
            identifier=node.get("identifier", ""),
            title=node.get("title", ""),
            description=node.get("description"),
            priority=node.get("priority"),
            state=normalize_state(state) if state else "",
            branch_name=node.get("branchName"),
            url=node.get("url"),
            labels=labels,
            blocked_by=blocked_by,
            created_at=created_at,
            updated_at=updated_at,
        )


class LocalTrackerClient:
    """
    Local/mock tracker for offline development.

    Data sources:
    - tracker.local_issues (inline list in WORKFLOW.md)
    - tracker.local_issues_file (JSON file; list or {"issues": [...]})
    """

    def __init__(
        self,
        issues_file: str | None = None,
        issues: list[dict[str, Any]] | None = None,
    ):
        self.issues_file = issues_file
        self.inline_issues = issues or []
        self._issues_by_id: dict[str, Issue] = {}

    async def __aenter__(self) -> "LocalTrackerClient":
        self._refresh()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        return None

    async def fetch_issues_by_states(
        self,
        states: list[str],
        project_slug: str | None = None,
    ) -> list[Issue]:
        if not states:
            return []
        self._refresh()
        wanted = {normalize_state(state) for state in states}
        return [issue for issue in self._issues_by_id.values() if normalize_state(issue.state) in wanted]

    async def fetch_issues_by_ids(self, ids: list[str]) -> list[Issue]:
        self._refresh()
        return [self._issues_by_id[issue_id] for issue_id in ids if issue_id in self._issues_by_id]

    async def fetch_terminal_issues(
        self,
        terminal_states: list[str],
        project_slug: str | None = None,
    ) -> list[Issue]:
        if not terminal_states:
            return []
        self._refresh()
        terminal = {normalize_state(state) for state in terminal_states}
        return [issue for issue in self._issues_by_id.values() if normalize_state(issue.state) in terminal]

    def _refresh(self) -> None:
        raw_issues = self._load_raw_issues()

        self._issues_by_id = {}
        if not raw_issues:
            default_issue = Issue(
                id="local-1",
                identifier="LOCAL-1",
                title="Local mock issue",
                description="Generated fallback local issue. Provide tracker.local_issues to customize.",
                priority=3,
                state="todo",
                labels=["local", "mock"],
            )
            self._issues_by_id[default_issue.id] = default_issue
            return

        for raw in raw_issues:
            if not isinstance(raw, dict):
                continue
            issue = self._issue_from_mapping(raw)
            self._issues_by_id[issue.id] = issue

    def _load_raw_issues(self) -> list[dict[str, Any]]:
        if self.issues_file:
            path = Path(self.issues_file)
            if not path.exists():
                raise FileNotFoundError(f"Local issues file not found: {self.issues_file}")
            payload = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                issues = payload.get("issues", [])
                return issues if isinstance(issues, list) else []
            if isinstance(payload, list):
                return payload
            return []

        return self.inline_issues

    def _issue_from_mapping(self, data: dict[str, Any]) -> Issue:
        blocked_by: list[BlockerRef] = []
        for blocker in data.get("blocked_by", []) if isinstance(data.get("blocked_by", []), list) else []:
            if isinstance(blocker, dict):
                blocked_by.append(
                    BlockerRef(
                        id=blocker.get("id"),
                        identifier=blocker.get("identifier"),
                        state=blocker.get("state"),
                    )
                )

        labels = data.get("labels", [])
        if not isinstance(labels, list):
            labels = []

        issue_id = str(data.get("id") or data.get("identifier") or "")
        identifier = str(data.get("identifier") or data.get("id") or issue_id or "LOCAL-UNKNOWN")
        if not issue_id:
            issue_id = identifier

        return Issue(
            id=issue_id,
            identifier=identifier,
            title=str(data.get("title", "Untitled local issue")),
            description=data.get("description"),
            priority=_safe_int(data.get("priority")),
            state=normalize_state(str(data.get("state", "todo"))),
            branch_name=data.get("branch_name"),
            url=data.get("url"),
            labels=[str(label) for label in labels],
            blocked_by=blocked_by,
            created_at=_parse_datetime(data.get("created_at")),
            updated_at=_parse_datetime(data.get("updated_at")),
        )


class LinearAPIError(Exception):
    """Error from Linear API."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _safe_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
