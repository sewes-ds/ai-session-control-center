# Standalone Telegram peer bridge

The peer bridge is an optional, separately deployed communication adapter. It
is not part of the CUS backend process, AI Agent Runtime, or Telegram Agent.
It does not launch, restart, configure, or select an AI provider.

One bridge process owns one dedicated bot token and one ordinary Telegram
group. It validates exact numeric identities, maintains a private SQLite queue,
and routes an accepted request into one explicitly configured, already-running
tmux TUI. The agent remains the only writer in its project root.

The bridge is a transport boundary, not a semantic task dispatcher. After the
configured chat, numeric sender, bot address, `task`, `request`, freshness,
deduplication, rate, and queue checks pass, the complete request body is
forwarded to the existing agent without action-name or task-scope filtering.
The agent decides how to handle the message under its current ROLE,
`AGENTS.md`, state, ADRs, and project policy. A message does not grant new
authority merely because it arrived through the bridge. Legacy `task_scopes`
keys in a schema-v1 deployment file are ignored and must not be interpreted as
transport allowlists.

Wire format for Mark and other explicitly configured peers:

```text
/ask@<bot_username> task=<task> request=<unique_request_id> <complete message>
```

`status`, `status: details`, `status details`, and other message bodies are
transported identically. An empty or malformed envelope, an expired request, a
rate-limited request, or a full queue receives at most one correlated
`BLOCKED ... code=<reason>` from an allowed peer. Unknown chats, senders,
anonymous senders, unrelated text, and ordinary terminal replies remain
silent. Rejection records retain routing IDs and outcome but never the rejected
message body.

The bridge fails closed when the live pane, cwd, provider process, profile root,
session id, owned tmux socket, or rollout cannot be proven. The tmux socket is an
explicit configuration value; the service never relies on an inherited `TMUX`
environment variable. It never falls back to cwd-only routing.
For `TEST-TG ping`, the bridge returns a synthetic transport result without
touching tmux or invoking a model.

Telegram delivery attempts use a durable reservation. A process crash or an
unknown network outcome is not automatically resent, preventing duplicate ACK
or terminal messages. Updates and `(sender_id, task, request)` keys are durably
deduplicated.

Deployment uses a dedicated systemd user unit, state directory, lock file,
credential file, and immutable CUS release. Stopping or rolling back this unit
does not restart Runtime, Telegram Agent, CUS backend, or the agent session.
The unit deliberately avoids systemd options that create a mount namespace
(`ProtectSystem`, `ProtectKernelTunables`, and `ProtectControlGroups`): on the
target user-systemd that namespace denies same-user `/proc/<pid>` reads and would
prevent exact Codex process attestation. `NoNewPrivileges`, SUID/SGID and namespace
restrictions, locked personality, native syscall architecture, private state
permissions, and fail-closed route checks remain enabled.
