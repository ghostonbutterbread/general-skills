# General Skills

Reusable local OpenClaw/Codex skills that are not tied to one bug bounty harness or one target.

## Skills

- `agent-outreach` - Cross-harness human handoff and urgent-signal notifications through configured private webhook destinations.
- `atme` - `/atme` invokes the @me briefing: a compact, grounded current-work summary.
- `my-computer` - Best-effort current-device inference, verified in an isolated Herdr trial and confirmed in actual use; requires a compatible client and server, otherwise ask when unknown or unavailable.
- `safe-fetch` - Default external web-content ingestion through quarantine and sanitization unless explicitly bypassed.
- `faq` - Problem-oriented solved fixes, script lookup, and central/program FAQ routing before agents re-solve recurring issues.
- `coordination` - Parent/child task splitting protocol for broad runs, focused subagents, and interactable child-run metadata.
- `skill-seeds` - Lightweight shared proposal format for new or changed skills, with Ghost as the only promotion point.
- `tmux` - Long-running session protocol for attachable recon, fuzzing, Arjun, scanner, and interactive CLI jobs; Hoster workloads defer to `hoster-ssh`.
- `hoster-ssh` - Bounded Hoster SSH dispatch and lifecycle protocol: durable workloads run in named user-systemd services, not `ssh.service`.
- `hoster-tmux-child-reaper` - Short-lived Hoster-entry cleanup sidecar: it reports or safely reaps only ownership-proven empty tmux scopes while the main worker begins its task; never timer-driven or a general pane cleaner.
- `script-manager` - Reusable script promotion, storage, indexing, and handoff rules so repeated agent workflows become durable helpers.
- `refresh-mega-sync` - Safely refresh Ghost and Hoster MEGA Shared-folder sync.
- `resilio-sync` - Resilio Sync handoff rules for `/srv/resilio` and large local file-set sharing.
- `daddy` - Relative model-up/down routing for CLI agents, with benchmark guardrails for cost and quality tradeoffs.
- `bitwarden` - Bitwarden CLI workflow for storing and referencing test-account credentials without exposing secrets.
- `brainstorm` - Evidence-grounded creative divergence for any domain, with optional seed-assisted lens rotation and fresh-context critique.
- `account-tui-colors` - Terminal color guidance for account-oriented workflows.
- `mail` - General authorized inbox reading/searching through Composio CLI, with on-demand setup guidance and secure connection handoff.
- `nightly-learning` - Report-only AppSec learning intake from a curated source registry, with safe-fetch provenance and manual promotion only.
- `i-have-adhd` - ADHD-friendly output mode: lead with the next action, show state, suppress tangents, and cap lists at 15 items.
- `dotfile-management` - GNU Stow dotfile migration using actual application configuration paths and `ln_dotfiles.sh`.

All skills use the flat `skills/<skill>/SKILL.md` layout. This repository owns
general shared skills; capability-specific skills belong in their dedicated
repositories (for example, `coding-skills` and `job-search-skills`).

`bounty-storage`, `huge-ingest`, and BBH's canonical `security-reporting` are
owned by BBH; report-writing guidance is no longer maintained in General Skills.

## Script Discovery

Load the relevant skill and follow its script-reference pointer; see
[Script Manager](skills/script-manager/SKILL.md). `SCRIPT_INDEX.md` is retained
as a historical catalog, not a required discovery or maintenance step.

## Tests

Run tests from the checkout root. The stdlib runner needs no pytest and no
third-party package, so it works with Hoster's system `python3`, which has no
pytest:

```bash
python3 -m unittest discover -s tests -p 'test_[!e]*.py'   # all but the egress fixtures
python3 -m unittest discover -s skills/papercuts/tests
python3 -m unittest tests.test_safe_fetch_paths            # one module
```

- The egress fixtures (`tests/test_egress_*.py`) need an owner-private
  `TMPDIR` and run under their seccomp network-denial runner, which takes a few
  minutes: `TMPDIR="<private-scratch>" /usr/bin/python3 tests/egress_offline_runner.py`
  (see `skills/script-manager/scripts/egress_snapshot.md`). Under plain
  `discover` they fail with `KeyError: 'TMPDIR'` or
  `refusing to inject without inherited socket denial`.
- `skills/nightly-learning/scripts/test_nightly_learning.py` needs PyYAML. For
  it, or to use pytest, take an ephemeral uv environment rather than installing
  into a shared venv:
  `uv run --no-project --with pytest --with pyyaml python -m pytest -q skills/nightly-learning/scripts skills/papercuts/tests`
  (`uv` is `~/.local/bin/uv` on Hoster; add `--offline` to use only cached
  packages).
