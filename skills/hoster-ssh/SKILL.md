---
name: hoster-ssh
description: "Use when dispatching, supervising, or diagnosing work on Hoster over SSH via user-systemd."
---

# Hoster SSH

## Overview

SSH is Hoster's **control plane**, never its process supervisor. A browser,
agent CLI, proxy, `tmux` session, or background command started directly from
an SSH login inherits `ssh.service`; detaching with `nohup`, `setsid`, or bare
`tmux` does not change that cgroup. Such descendants can make new SSH
handshakes stall during resource pressure or an unclean service restart.

Use this skill whenever the target is `hoster` / `10.0.0.10`, including a
browser or agent launched indirectly by another skill. It owns remote workload
lifecycle. Use normal one-shot SSH only for bounded inspection and dispatch.

## Connection

- Host: `hoster` (`10.0.0.10`)
- User: `ryushe`
- Key: General Skills config `hoster.identity_file` (default: `~/.ssh/hoster`). Override it persistently in the generated config, for one run with `HOSTER_SSH_KEY`, or explicitly with `--identity-file`.
- Required Hoster prerequisite: `loginctl show-user ryushe -p Linger` reports
  `Linger=yes`.
- **Fallback route:** if the LAN alias times out (Ghost off the LAN, or
  `10.0.0.10` unreachable) while the private overlay network is up, use the
  fallback destination from General Skills config `hoster.fallback_host`
  (empty by default; override per run with `HOSTER_FALLBACK_HOST`). The dispatch
  helper uses it with `--fallback`, and `--print-fallback-host` prints it for
  manual SSH. Keep the same non-interactive flags and no `RemoteCommand`:
  ```bash
  FALLBACK="$(python3 "$HOME/.hermes/synced-skills/hoster-ssh/scripts/hoster_user_unit.py" --print-fallback-host)"
  ssh -i "${HOSTER_SSH_KEY:-$HOME/.ssh/hoster}" -o BatchMode=yes -o ConnectTimeout=10 \
    -o ControlMaster=no -T "$FALLBACK" 'hostname'
  ```
  If none is configured, report the LAN timeout as a blocker; do not guess an
  address.

Bounded inspection:

```bash
ssh -i "${HOSTER_SSH_KEY:-$HOME/.ssh/hoster}" \
  -o BatchMode=yes -o ConnectTimeout=10 -o ControlMaster=no -T \
  ryushe@hoster 'timeout -k 5 30 bash -s' <<'REMOTE'
hostname; uptime
journalctl --user -u hoster-agent-<run-id> -n 50 --no-pager
REMOTE
```

`ConnectTimeout` bounds only the handshake. A local `timeout` or Ctrl-C kills
the ssh client, not the remote pipeline, so give the remote side its own
`timeout -k`. Bound logs with `journalctl -n` or `--since`, never `-f`.

## Remote Command Shape

A remote command passes through your local shell, then Hoster's shell. Nested
quotes, `$`, backticks, and newlines break or expand on the wrong side.

- **One short command:** single-quote it whole:
  `ssh ... ryushe@hoster 'systemctl --user is-active hoster-agent-<run-id>'`.
- **Multi-line or quoted scripts:** send the script on stdin with a quoted
  heredoc (`<<'REMOTE'`), so nothing expands locally. Pick a delimiter that
  never appears as a line inside the script. Pass values as arguments:
  `ssh ... ryushe@hoster 'timeout -k 5 60 bash -s -- hoster-agent-<run-id>' <<'REMOTE'`,
  then `unit="$1"` in the script.
- **Generated or long scripts:** write a local file, `scp` or `rsync` it to a
  task-owned remote path, run it by path, then delete it.
- **Never nest `ssh` inside an `ssh` command string.** Put the second hop in a
  script file on Hoster.
- **Remote PATH:** a non-interactive `ssh hoster '<cmd>'` gets a minimal PATH
  without `~/.local/bin`. Hoster's `~/.bashrc` returns early for non-interactive
  shells, and `~/.profile` runs only for login shells. `bw`, `uv`, `claude`,
  `codex`, and `omp` live there, so call them by absolute path
  (`"$HOME/.local/bin/uv"`) or inside `bash -lc`, as the dispatch helper does.
  Do not edit `~/.bashrc` to change this.

## Hoster-Entry Cleanup Sidecar

For meaningful Hoster work, start a short-lived native cleanup sidecar from
`hoster-tmux-child-reaper` as the main worker begins its task. The sidecar
reconciles only the helper's ownership-proven empty `tmux-spawn` scopes and
returns a compact `cleanup: success | needs-attention | failed` receipt. It is
not a tmux pane or a durable workload, and the main task should not wait for a
routine receipt before starting.

The sidecar must inspect first, may apply only the helper's eligible results,
and must not manually kill, restart, or remediate protected/ambiguous scopes.
Use its receipt as task context; `needs-attention` is not permission to disrupt
running work. Do not use a timer, cron, or background loop.

## Durable Launch Contract

1. **Check for a reusable healthy run first.** Inspect the task's recorded
   systemd unit, CDP port, tmux session, or run manifest before launching a
   replacement. Attach to a healthy matching run; clean up only a prior run
   proven to belong to this task. Completion: the selected run identity and
   owner are recorded.
2. **Dispatch durable work with the helper below.** It creates a named bounded
   `systemd --user` **service** beneath the user manager, rather than beneath
   `ssh.service`. The dispatched command must remain foreground for the workload
   lifetime (or run a task-owned supervisor that does); this lets systemd retain
   its cgroup, budgets, and cleanup authority.
3. **Close SSH after dispatch.** Do not leave an interactive shell or transport
   open just to keep work running. Completion: no task-owned `ssh ... hoster`
   client remains, except a deliberately recorded temporary tunnel.
4. **Verify ownership before proceeding.** The unit ControlGroup must be below
   `/user.slice/...`, never `/system.slice/ssh.service`.
5. **Stop the unit—not SSH—when the task ends.** Remove task-owned profiles,
   ports, tunnels, and manifests after confirming they belong to that run.

## Dispatch Helper

The canonical helper is colocated with this skill:

```bash
HELPER="$HOME/.hermes/synced-skills/hoster-ssh/scripts/hoster_user_unit.py"
# The helper generates $XDG_CONFIG_HOME/general-skills/config.toml (or
# ~/.config/general-skills/config.toml) on first use. Edit [hoster]
# identity_file there for a persistent override; HOSTER_SSH_KEY wins per run.

run_id="$(date -u +%Y%m%dT%H%M%SZ)"
python3 "$HELPER" \
  --unit="hoster-agent-$run_id" \
  --memory-high=2G --memory-max=3G --cpu-weight=100 \
  -- /bin/bash -lc 'cd <remote-project-dir> && exec <agent-command>'
```

The helper uses one-shot SSH and runs this shape remotely:

```text
systemd-run --user --unit=<run-id>
  MemoryHigh=<budget> MemoryMax=<budget> CPUWeight=<weight> -- <foreground-command>
```

It sets `XDG_RUNTIME_DIR` and `DBUS_SESSION_BUS_ADDRESS`, verifies the user
manager is running, validates unit names, and preserves command argv. Do not
replace it with bare `tmux`, `nohup`, `setsid`, or `&` from SSH. For incident
diagnosis and resource-change safety, see
[`references/systemd-cgroup-isolation.md`](references/systemd-cgroup-isolation.md).

For an interactive CLI that Ryushe must attach to, start the named tmux session
**inside** the dispatched service and keep that service foreground with its
owned supervisor:

```bash
python3 "$HELPER" --unit="hoster-claude-$run_id" -- \
  /bin/bash -lc 'tmux new-session -d -s hoster-claude-'"$run_id"' "exec claude"; exec sleep infinity'
```

**Budget caveat:** Hoster's tmux 3.4 is linked against libsystemd, which moves
each new pane into its own `tmux-spawn-*.scope`. The pane's CLI then runs
outside the unit's cgroup, so the unit's `MemoryMax`/`CPUWeight` do not bound
it. It is still under the user manager, not `ssh.service`. Check where the pane
landed before relying on the budget:

```bash
pane_pid="$(tmux display-message -p -t hoster-claude-<run-id> '#{pane_pid}')"
cat "/proc/$pane_pid/cgroup"
systemctl --user show hoster-claude-<run-id> -p ControlGroup
```

When the budget matters, run the CLI as the unit's foreground command without
tmux (`-- /bin/bash -lc 'cd <dir> && exec <cli>'`) and read its output with
`journalctl --user -u <unit>`.

## Workspace Attach and Recovery

For the persistent `hoster-ghost-workspace.service`, use the remote `hoster-workspace` wrapper rather than a direct service restart. A normal attach starts an inactive service, waits briefly for its named tmux socket, snapshots non-secret topology, and attaches. It never restarts an active service.

```bash
ssh hoster-workspace
```

Before adding an interactive Claude or Codex pane, record non-secret resume metadata: label, agent kind, session ID, cwd, and intended tmux position. Do not record credentials, bearer URLs, terminal scrollback, or prompts.

```bash
STATE="$HOME/.local/lib/hoster-workspace/hoster_workspace_state.py"
python3 "$STATE" --record --label research-1 --agent claude --resume-id <session-id> \
  --cwd /absolute/project/path --session workspace --window claude-pair-1 --pane 0
python3 "$STATE" --snapshot
```

Snapshots write `~/.local/state/hoster-workspace/latest.json` and a dated copy.
If the socket or named session is absent while the service is active, normal
attach fails closed. **Do not run `hoster-workspace --repair-empty`**: the
installed wrapper can restart an active service when its session probe fails or
errors, or when other sessions exist, killing live workspace panes. A failed
probe or missing named session is not proof that the server has no live work.
Never make recovery or service restarts automatic.

Preserve the service and coordinate recovery with the workspace owner. Inspect
non-secret service and tmux topology read-only, including other sessions and
probe errors; identify affected workload owners and capture available non-secret
resume metadata. If state or ownership is ambiguous, stop and escalate rather
than guessing. Agree on a recovery and resume plan with the owner before any
disruptive action; do not stop, restart, or kill the service or its panes without
explicit informed owner approval.

## Inspect, Attach, and Stop

Use the same user-systemd environment for all remote lifecycle operations:

```bash
ssh -i "${HOSTER_SSH_KEY:-$HOME/.ssh/hoster}" -o BatchMode=yes -o ConnectTimeout=10 -o ControlMaster=no -T \
  ryushe@hoster '
    export XDG_RUNTIME_DIR="/run/user/$(id -u)"
    export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
    systemctl --user show hoster-agent-<run-id> \
      -p ActiveState -p ControlGroup -p MemoryCurrent -p MemoryHigh -p MemoryMax
  '
```

Attach only after proving the tmux session belongs to the named unit:

```bash
# Run from a Hoster console or through a temporary, recorded SSH session.
tmux attach -t hoster-claude-<run-id>
```

Stop only the task-owned unit:

```bash
ssh -i "${HOSTER_SSH_KEY:-$HOME/.ssh/hoster}" -o BatchMode=yes -o ConnectTimeout=10 -o ControlMaster=no -T \
  ryushe@hoster '
    export XDG_RUNTIME_DIR="/run/user/$(id -u)"
    export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
    systemctl --user stop hoster-agent-<run-id>
    systemctl --user reset-failed hoster-agent-<run-id>
  '
```

Never restart `ssh.service` as ordinary cleanup. It can disrupt access and
will not safely classify which descendants belong to which task.

## Common Pitfalls

1. **`Linger=yes` alone is not isolation.** It enables the user manager; only
   a `systemd-run --user` launch moves work under it.
2. **`start_new_session=True`, `setsid`, `nohup`, and detached tmux are not
   cgroup migration.** They may survive shell exit but still belong to
   `ssh.service`.
3. **Do not attach to a process merely because it is old.** Match the run ID,
   artifact/profile path, unit, and task intent first.
4. **Do not increase `MaxStartups` without evidence.** A TCP/22 connection
   that never receives a banner is commonly host/service starvation, not an
   admission-limit problem.
5. **Do not leave permanent SSH tunnels.** Record a temporary tunnel's local
   PID and close it as soon as the CDP/interactive step completes.

## Verification Checklist

- [ ] `loginctl show-user ryushe -p Linger` says `Linger=yes` on Hoster.
- [ ] Each durable launch has a unique `hoster-<kind>-<run-id>` unit name.
- [ ] `systemctl --user show` reports a ControlGroup below the user manager,
      not `ssh.service`.
- [ ] Every run has a known owner, status/attach path, and stop command.
- [ ] Task-owned SSH clients are closed after dispatch; any temporary tunnel is
      recorded and removed.
- [ ] No bare remote `tmux`, `nohup`, `setsid`, or background launch remains in
      a Hoster-targeting skill or wrapper.
