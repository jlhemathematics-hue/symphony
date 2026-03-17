"""
Agent Runner - launches and communicates with Codex app-server.

Based on Section 12 of the spec.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from typing import Any, AsyncIterator, Callable

from jinja2 import DebugUndefined, Environment, StrictUndefined

from symphony.config import CodexConfig
from symphony.models import Issue, LiveSession, make_session_id

logger = logging.getLogger(__name__)


class TemplateError(Exception):
    """Error during prompt template rendering."""

    def __init__(self, kind: str, message: str):
        self.kind = kind
        self.message = message
        super().__init__(f"[{kind}] {message}")


class AgentRunner:
    """
    Runs a coding agent (Codex app-server) for an issue.
    Section 12.
    """

    def __init__(
        self,
        codex_config: CodexConfig,
        prompt_template: str,
    ):
        self.config = codex_config
        self.prompt_template = prompt_template
        self._process: asyncio.subprocess.Process | None = None
        self._session: LiveSession | None = None
        self._buffer = ""

    def render_prompt(self, issue: Issue, attempt: int | None = None) -> str:
        """
        Render the prompt template for an issue.
        Section 5.4.
        """
        env = Environment(undefined=StrictUndefined)

        try:
            template = env.from_string(self.prompt_template)
        except Exception as e:
            raise TemplateError("template_parse_error", str(e)) from e

        # Prepare template context
        context = {
            "issue": {
                "id": issue.id,
                "identifier": issue.identifier,
                "title": issue.title,
                "description": issue.description,
                "priority": issue.priority,
                "state": issue.state,
                "branch_name": issue.branch_name,
                "url": issue.url,
                "labels": issue.labels,
                "blocked_by": [
                    {
                        "id": b.id,
                        "identifier": b.identifier,
                        "state": b.state,
                    }
                    for b in issue.blocked_by
                ],
                "created_at": issue.created_at.isoformat() if issue.created_at else None,
                "updated_at": issue.updated_at.isoformat() if issue.updated_at else None,
            },
            "attempt": attempt,
        }

        try:
            return template.render(context)
        except Exception as e:
            raise TemplateError("template_render_error", str(e)) from e

    async def start(
        self,
        workspace_path: str,
        issue: Issue,
        attempt: int | None = None,
        event_callback: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """
        Start the Codex app-server and run a turn.

        Yields events as they are received from the agent.

        Section 12.1 - 12.8.
        """
        prompt = self.render_prompt(issue, attempt)

        # Launch the process
        logger.info(
            f"Starting Codex in {workspace_path}",
            extra={"issue_identifier": issue.identifier, "attempt": attempt},
        )

        self._process = await asyncio.create_subprocess_shell(
            self.config.command,
            cwd=workspace_path,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        try:
            # Perform handshake
            await self._send_initialize()

            # Start thread and turn
            thread_id = await self._send_thread_start(issue, attempt)
            turn_id = await self._send_turn_start(prompt)

            # Create session
            session_id = make_session_id(thread_id, turn_id)
            self._session = LiveSession(
                session_id=session_id,
                thread_id=thread_id,
                turn_id=turn_id,
            )
            self._session.codex_app_server_pid = str(self._process.pid)

            # Emit session_started
            yield {
                "type": "session_started",
                "session_id": session_id,
                "thread_id": thread_id,
                "turn_id": turn_id,
            }

            # Read events until turn completes or timeout
            async for event in self._read_events():
                if event_callback:
                    event_callback("codex_event", event)
                yield event

                # Check for completion
                if event.get("type") == "turn_completed":
                    break

        except asyncio.TimeoutError:
            yield {
                "type": "timeout",
                "error": f"Turn timed out after {self.config.turn_timeout_ms}ms",
            }
        finally:
            await self.stop()

    async def stop(self) -> None:
        """Stop the agent process."""
        if self._process:
            try:
                self._process.terminate()
                await asyncio.wait_for(self._process.wait(), timeout=5.0)
            except Exception:
                try:
                    self._process.kill()
                except ProcessLookupError:
                    pass
            self._process = None

    async def _send_initialize(self) -> None:
        """Send initialize request."""
        request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "client": {
                    "name": "symphony",
                    "version": "0.1.0",
                },
                "capabilities": {},
            },
        }
        await self._write_request(request)
        response = await self._read_response()
        logger.debug(f"Initialize response: {response}")

        # Send initialized notification
        notification = {
            "jsonrpc": "2.0",
            "method": "initialized",
        }
        await self._write_request(notification)

    async def _send_thread_start(self, issue: Issue, attempt: int | None) -> str:
        """Send thread/start request. Returns thread_id."""
        request = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "thread/start",
            "params": {
                "metadata": {
                    "issue_id": issue.id,
                    "issue_identifier": issue.identifier,
                    "attempt": attempt,
                },
            },
        }
        await self._write_request(request)
        response = await self._read_response()
        thread_id = response.get("result", {}).get("threadId", "default")
        return thread_id

    async def _send_turn_start(self, prompt: str) -> str:
        """Send turn/start request. Returns turn_id."""
        request = {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "turn/start",
            "params": {
                "prompt": prompt,
            },
        }
        await self._write_request(request)
        response = await self._read_response()
        turn_id = response.get("result", {}).get("turnId", "default")
        return turn_id

    async def _write_request(self, request: dict[str, Any]) -> None:
        """Write a JSON-RPC request to stdin."""
        if not self._process or not self._process.stdin:
            raise RuntimeError("Process not started")

        line = json.dumps(request) + "\n"
        self._process.stdin.write(line.encode("utf-8"))
        await self._process.stdin.drain()

    async def _read_response(self) -> dict[str, Any]:
        """Read a JSON-RPC response from stdout."""
        if not self._process or not self._process.stdout:
            raise RuntimeError("Process not started")

        timeout = self.config.read_timeout_ms / 1000.0
        line = await asyncio.wait_for(self._process.stdout.readline(), timeout=timeout)
        return json.loads(line.decode("utf-8"))

    async def _read_events(self) -> AsyncIterator[dict[str, Any]]:
        """Read events from stdout until process ends or timeout."""
        if not self._process or not self._process.stdout:
            return

        timeout = self.config.turn_timeout_ms / 1000.0

        while True:
            try:
                line = await asyncio.wait_for(
                    self._process.stdout.readline(),
                    timeout=timeout,
                )
            except asyncio.TimeoutError:
                yield {"type": "timeout", "error": f"No response for {timeout}s"}
                return

            if not line:
                # Process ended
                break

            line_str = line.decode("utf-8").strip()
            if not line_str:
                continue

            # Handle partial JSON (buffer until newline)
            self._buffer += line_str
            if not line_str.endswith("}"):
                continue

            try:
                event = json.loads(self._buffer)
                self._buffer = ""

                # Normalize event type
                event_type = event.get("type", event.get("method", "unknown"))
                event["type"] = event_type

                # Update session metadata
                if self._session:
                    self._session.last_codex_event = event_type
                    self._session.last_codex_timestamp = datetime.now()

                    # Extract usage if present
                    usage = event.get("usage", {})
                    if usage:
                        self._session.codex_input_tokens = usage.get("inputTokens", 0)
                        self._session.codex_output_tokens = usage.get("outputTokens", 0)
                        self._session.codex_total_tokens = usage.get("totalTokens", 0)

                yield event

            except json.JSONDecodeError:
                # Keep buffering
                continue
