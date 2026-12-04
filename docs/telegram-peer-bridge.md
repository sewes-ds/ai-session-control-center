# Standalone Telegram peer bridge

The peer bridge is an optional, separately deployed communication adapter. It
is not part of the CUS backend process, AI Agent Runtime, or Telegram Agent.
It does not launch, restart, configure, or select an AI provider.

One bridge process owns one dedicated bot token and one ordinary Telegram
group. It validates exact numeric identities, maintains a private SQLite queue,
and routes an accepted request into one explicitly configured, already-running
tmux TUI. The agent remains the only writer in its project root.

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
