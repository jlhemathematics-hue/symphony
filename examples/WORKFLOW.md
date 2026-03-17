---
tracker:
  kind: linear
  api_key: $LINEAR_API_KEY
  project_slug: my-team/my-project
  active_states:
    - Todo
    - In Progress
  terminal_states:
    - Closed
    - Cancelled
    - Done

polling:
  interval_ms: 30000

workspace:
  root: ~/symphony_workspaces

hooks:
  after_create: |
    echo "Workspace created for $SYMPHONY_ISSUE_IDENTIFIER"
    git clone git@github.com:my-team/my-project.git .
  before_run: |
    git pull --rebase
  after_run: |
    echo "Run completed with status: $?"

agent:
  max_concurrent_agents: 5
  max_retry_backoff_ms: 300000

codex:
  command: codex app-server
  turn_timeout_ms: 3600000

---

# AI Coding Agent

You are an AI coding assistant. Please work on the following issue from Linear.

## Issue Details

**Identifier**: {{ issue.identifier }}
**Title**: {{ issue.title }}
**Priority**: {{ issue.priority | default("None") }}
**Labels**: {{ issue.labels | join(", ") | default("None") }}
**URL**: {{ issue.url }}

## Description

{{ issue.description | default("No description provided.") }}

{% if issue.blocked_by %}
## Blockers

This issue is blocked by:
{% for blocker in issue.blocked_by %}
- {{ blocker.identifier }} (state: {{ blocker.state | default("unknown") }})
{% endfor %}
{% endif %}

{% if attempt %}
## Retry Attempt

This is **attempt #{{ attempt }}**. Previous attempts may have failed. Please review the workspace state and continue appropriately.
{% endif %}

## Instructions

1. Analyze the issue requirements
2. Make necessary code changes in the workspace
3. Run tests to verify your changes
4. Create a pull request if appropriate
5. Update the Linear issue with your progress

Please proceed with the implementation.
