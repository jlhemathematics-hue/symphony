# Symphony

Symphony is a long-running automation service that continuously reads work from an issue tracker (Linear), creates an isolated workspace for each issue, and runs a coding agent session for that issue inside the workspace.

## Quick Start

```bash
# Install
pip install -e .

# Run with a WORKFLOW.md
symphony run --workflow ./WORKFLOW.md

# Or just (uses ./WORKFLOW.md by default)
symphony run
```

## Architecture

- **Workflow Loader**: Reads `WORKFLOW.md`, parses YAML front matter and prompt body.
- **Config Layer**: Typed getters for workflow config values with defaults and env resolution.
- **Issue Tracker Client**: Fetches candidate issues from Linear, normalizes to stable model.
- **Orchestrator**: Polls tracker, dispatches work, manages retries, reconciles state.
- **Workspace Manager**: Maps issues to isolated directories, runs lifecycle hooks.
- **Agent Runner**: Launches coding agent app-server, streams events back to orchestrator.
- **Logging**: Structured logs with issue/session context.

## WORKFLOW.md Example

```yaml
---
tracker:
  kind: linear
  api_key: $LINEAR_API_KEY
  project_slug: my-team/my-project
  active_states: [Todo, "In Progress"]
  terminal_states: [Closed, Cancelled, Done]

polling:
  interval_ms: 30000

workspace:
  root: ~/symphony_workspaces

agent:
  max_concurrent_agents: 5

codex:
  command: codex app-server
  turn_timeout_ms: 3600000
---

You are an AI coding assistant. Please work on the following issue:

**Title**: {{ issue.title }}
**Priority**: {{ issue.priority }}
**Labels**: {{ issue.labels | join(', ') }}

{{ issue.description }}

{% if attempt %}
Note: This is retry attempt #{{ attempt }}.
{% endif %}
```

## License

MIT
