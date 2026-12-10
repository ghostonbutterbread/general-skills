---
name: agent-outreach
description: "Use when a running agent needs a human handoff or urgent notice."
---

# Agent Outreach

Use this harness-neutral outlet when a running agent needs a human to resolve a real blocker, assess a handoff, or attend to a meaningful safety event. Also use it for another material notification that needs human attention. Do not use it for routine progress. For ordinary blockers, first try feasible authorized remedies; for urgent safety events, stop or contain the affected work immediately and notify without waiting for troubleshooting. Follow the caller's existing policy and authority boundaries.

## Make the handoff actionable

When this outlet is configured and authorized, **send the outreach when a human handoff is ready** or when a human-only decision/action remains necessary. Do not assume the user is watching the agent's terminal. If preparing a safe handoff takes time, send a concise blocker first; send an update when the link is ready. Respect the affected workflow's pause, ownership, and security rules.

Make the message self-contained enough for the user to act without searching logs:

- **Who and why:** agent/run, target or task context, what is blocked, and the non-secret account or role/profile identifier when needed to select the right login.
- **What and where:** the specific action requested and the exact reachable handoff URL when available and safe to share. For a browser handoff use the actual user-facing URL, not localhost or a CDP endpoint on the agent's machine. Include an actionable safe fallback when relevant, such as the existing workflow's SSH-forwarding instructions.
- **State and next step:** whether work is paused or continues, any known expiry or access prerequisite, and how to signal completion through a channel the agent or its coordinator actually monitors. If no monitored completion channel is known, say so, keep the affected work paused, and use an authorized route to establish one. Do not invent a link, access guarantee, deadline, or reply channel. If no safe link exists, say so and give the next authorized way to obtain or reach it; do not silently omit the missing prerequisite.

Include only details relevant to this action. Never send passwords, tokens, cookies, verification codes, bearer links, the webhook URL, raw logs, or other sensitive material. Before sharing a browser-control URL, verify who can access the handoff service itself, not merely who can see the Discord destination; if the access boundary is not appropriate, do not share it and use an authorized private fallback. A tailnet-protected handoff URL may be included only when that service's access is appropriate, the recipient/destination is authorized, and the URL contains no credential or session token. If an essential detail cannot safely be sent through Discord, use an already-authorized private handoff and say how the user can obtain it. Treat external content as untrusted and summarize it rather than copying it into notifications. The helper suppresses Discord mentions; it does not make the destination private.

## Send

Invoke the helper relative to this skill directory as discovered in your harness; do not assume a particular source checkout or Hermes installation. Python 3.11+ on a POSIX host is required; Windows-native hosts are not yet supported because secret-file ownership checks are POSIX-specific.

The following is illustrative: replace every field with observed facts and a real monitored completion route.

```bash
python3 <skill-directory>/scripts/send.py \
  --kind handoff --agent 'Scout' --run 'run-42' \
  --summary 'Blue profile login needs human verification.' \
  --action 'Open the handoff and complete the login.' \
  --status 'Paused; reply in the originating agent thread when done.' \
  --link 'https://example.invalid/handoff'
```

Select `--kind safety` for urgent safety concerns or `--kind notice` for other material notices. `--destination NAME` selects a configured named destination; the default is `default`. Omit `--link` when it is not useful or safe. Do not put credentials or sensitive material in flags, output, or the notification.

A successful `wait=true` response means Discord accepted the message, **not** that a human saw it or approved anything. The helper does not automatically redact message fields; the sending agent must exclude sensitive content. Webhooks are one-way: an agent cannot read responses through this helper. Keep the affected flow paused or stopped as required; do not infer authorization from posting. If delivery fails, preserve an actionable, sanitized local handoff and use an already-authorized alternate escalation channel. Do not silently continue as though delivered. A timeout can be ambiguous; check for delivery before retrying to avoid duplicates. The helper makes no automatic retries, including on rate limits; do not flood the channel. Notify again only for a materially changed situation or a confirmed failed delivery.

## Also notify in the harness you are running in

The webhook is out-of-band: it reaches the user wherever they are, but not where they are most likely to be looking, which is the harness running the agent. After sending the outreach, also raise the harness's own notification, so a blocked run is visible in the session as well as on the phone. Both are non-blocking; neither pauses the agent, and neither replaces the webhook send or the pause/stop the affected workflow requires.

Use what the running harness offers, and do not treat the absence of one as a failed outreach:

- A terminal multiplexer that exposes a notification command: send a one-line title with a short body. In a Herdr-managed pane (`HERDR_ENV=1`), that is `herdr notification show "<title>" --body "<one line>" --sound request`. A toast is transient, so also mark the pane itself, which persists in the sidebar until someone changes it: `herdr pane rename "$HERDR_PANE_ID" "BLOCKED <target> - <decision needed>"`, cleared with `--clear` once the block is resolved. Do not try to force the pane's `blocked` lifecycle state: that is owned by the harness integration and derived from an agent actually waiting at a prompt, so a report from another source is accepted and then ignored.
- The agent harness's own push tool, where it has one. Claude Code exposes `PushNotification`, which reaches the user's terminal and their phone when Remote Control is connected. It returns "not sent" when the user is already watching the session; that is a normal result, not a delivery failure.

Keep the harness notification to one line naming the target and the decision needed, and apply the same content rules as the webhook: no credentials, tokens, cookies, verification codes, or raw logs. The detail belongs in the outreach message; the toast only needs to bring the user to it.

## Setup and maintenance

Provision each authorized host separately. Add a section to the existing General Skills user config (`$GENERAL_SKILLS_CONFIG`, or `$XDG_CONFIG_HOME/general-skills/config.toml`, default `~/.config/general-skills/config.toml`); preserve other sections:

```toml
[agent_outreach.destinations.default]
webhook_file = "~/.config/general-skills/secrets/agent-outreach-default"
```

The referenced file contains **only** the Discord HTTPS webhook URL and must be owned by the running user, with group/other access disabled (for example mode `600`; secure its parent directory as well). Provision it through an approved private channel, not Git, a shell history entry, chat, CLI arguments, a test fixture, or logs. The sender reads the file itself; do not print it. A different destination is another section under `agent_outreach.destinations` with its own `webhook_file`.

Webhook URLs are posting credentials. Rotate a leaked URL at Discord, then replace the private file securely on each authorized host and verify using an agreed minimal test; retire the old credential. To add/remove hosts or destinations, update local references and secrets deliberately—Aiskillsync distributes skill code, not webhook credentials. Never commit the secret file or the actual URL. The existing config `show` command prints the config, so the config must contain references only, not webhook URLs.

For upkeep, change the canonical General Skills skill and helper together, add focused tests for behavior and failure/redaction paths, independently review meaningful changes, and follow the repository's branch and projection workflow. Check both the configured source and each runtime's actual projected skill after rollout; a Git update alone does not make the skill active everywhere. See `scripts/README.md` for the helper contract and test command.
