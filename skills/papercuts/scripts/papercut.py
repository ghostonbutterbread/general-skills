#!/usr/bin/env python3
"""Capture, prioritize, and review sanitized agent papercuts in a Markdown record."""

from __future__ import annotations

import argparse
import fcntl
import glob
import os
import re
import socket
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

HEADER = "# Papercuts\n\n"
OPEN_HEADER = "## Open\n\n"
CLOSED_HEADER = "## Closed\n\n"
CATEGORIES = ("tool", "docs", "workflow", "environment", "integration", "other")
SEVERITIES = ("low", "medium", "high", "critical")
# Reject secret-shaped values, not security vocabulary: a papercut about "authorization checks"
# or a "password reset flow" must stay writable in its own words. Each pattern's `keep` group is
# the non-secret part named in the error; the value after it is never echoed.
_VALUE_END = r"(?=[\s\"',;&]|$)"
# Only a whole-token placeholder is safe: "$ecretP4ss", "*hunter2" and "<x>hunter2real" are values.
_PLACEHOLDER = (r"(?:\[[^\]\s]*\]|<[^>\s]*>|(?-i:\$\{?[A-Z_][A-Z0-9_]*\}?)|\*+"
                r"|(?:redacted|none|null|empty|unset|missing|true|false|yes|no|on|off"
                r"|bearer|basic|digest|negotiate))")
_NOT_PLACEHOLDER = rf"(?!(?:[\w.-]+=)?{_PLACEHOLDER}{_VALUE_END})"
_VALUE = _NOT_PLACEHOLDER + r"[^\s\"',;&]+"
# Credential names. Short ones must end the name, so "bypass", "compass" and "consider" stay prose.
_LONG_NAME = r"(?:token|secret|passw(?:or)?d|api[ _-]?key|session[_-]?id|sessid|credential|cookie|authorization)"
_SHORT_NAME = r"(?:pass|pwd|sid)"
_NAME = rf"(?<![A-Za-z0-9])(?:[\w-]*{_LONG_NAME}[\w-]*|(?:[\w-]*[_-])?{_SHORT_NAME})"
_NAME_ENDING = rf"(?<![A-Za-z0-9])(?:[\w-]*{_LONG_NAME}|(?:[\w-]*[_-])?{_SHORT_NAME})"
_ENTROPY_NAME = r"(?<![A-Za-z0-9])[\w-]*(?:key|secret|token|sig|auth|session|sid|hmac|pass|pwd|cred)[\w-]*"
# 20+ characters with a digit, either unbroken base64/hex-like or mixed-case; dashes end a run, so
# run IDs and slugs such as "bunny-xss-20261126T004037Z" stay prose.
_HIGH_ENTROPY = (r"(?-i:(?=[A-Za-z0-9+/=]*\d)[A-Za-z0-9+/=]{20,}"
                 r"|(?=[\w+/=.]*\d)(?=[\w+/=.]*[A-Z])(?=[\w+/=.]*[a-z])[\w+/=.]{20,})")
SENSITIVE_PATTERNS = (
    ("credential assignment", re.compile(
        rf"(?P<keep>{_NAME}(?:\s*=\s*|\s*:\s+|[\"']\s*[:=]\s*)[\"']?"
        rf"|{_NAME_ENDING}:(?=[^\s\"',;&]*\d|[^\s\"',;&]{{8}})){_VALUE}", re.I)),
    ("credential flag", re.compile(
        r"(?P<keep>(?<!\S)--?(?:[\w-]*[_-])?(?:password|passwd|pwd|pass|token|secret|api[_-]?key)\s+)"
        rf"(?!-){_VALUE}", re.I)),
    ("authorization header value", re.compile(
        r"(?P<keep>\bauthorization(?:\s+header)?\s*[:=]\s*(?:bearer|basic|digest|negotiate|token)\s+)"
        rf"{_NOT_PLACEHOLDER}\S{{8,}}", re.I)),
    ("bearer token", re.compile(
        r"(?P<keep>\bbearer\s+)(?:(?=[\w.~+/-]*\d)[\w.~+/=-]{12,}|[A-Za-z0-9._~+/=]{20,})", re.I)),
    ("JSON web token", re.compile(r"(?P<keep>\beyJ)[\w-]{8,}\.[\w-]{8,}\.[\w-]*")),
    ("known token prefix", re.compile(
        r"(?P<keep>\b(?:AKIA|ASIA)|\bgh[pousr]_|\bgithub_pat_|\bglpat-|\bxox[abprs]-|(?<![\w-])sk-"
        r"|\b[rs]k_(?:live|test)_|\bnpm_|\bAIza)[A-Za-z0-9_-]{16,}")),
    ("credentials in a URL", re.compile(r"(?P<keep>\b[a-z][a-z0-9+.-]*://)[^\s/@:]+:[^\s/@]+@", re.I)),
    # Last, so a more specific pattern names the match when both apply.
    ("high-entropy value after a credential name", re.compile(
        rf"(?P<keep>{_ENTROPY_NAME}[\"']?(?:\s*[:=]\s*|\s+)[\"']?){_HIGH_ENTROPY}", re.I)),
)
ENTRY = re.compile(r"(?ms)^- \[ \] \*\*(PC-[^*]+)\*\*.*?(?=^- |\Z)")
INCIDENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}\Z")
ENTRY_KEY = re.compile(r"- (?:\[[ xX]\] )?(?:\*\*)?(PC-[A-Za-z0-9-]+)")
ITEM_NAME = re.compile(r"  - ([^:\n]+): ")
OCCURRENCE = re.compile(r"  - Occurrence: (\S+) @ ")
OCCURRENCE_MINUTES = re.compile(r"\(\+(\d+) min\)")
SEVERITY_FIELD = re.compile(r"(low|medium|high|critical) \(agent: (low|medium|high|critical)\)")
# Fields that merge recomputes from occurrences and ratings instead of keeping line by line.
RECOMPUTED_FIELDS = ("Severity", "Breaking", "Occurrences", "Time lost", "Escalation")
OTHER_SUMMARY = "Summary (other copy)"
OTHER_REASON = "Severity reason (other copy)"


def fail(message: str) -> None:
    print(f"papercut: error: {message}", file=sys.stderr)
    raise SystemExit(2)


def record_path(raw_path: str | None) -> Path:
    if raw_path:
        return Path(raw_path).expanduser().resolve()
    configured = os.environ.get("PAPERCUTS_FILE")
    if configured:
        return Path(configured).expanduser().resolve()
    return Path.home() / "Shared" / "PAPERCUTS.md"


def validate_safe(value: str, label: str) -> str:
    normalized = " ".join(value.strip().split())
    if not normalized:
        fail(f"--{label} cannot be empty")
    for kind, pattern in SENSITIVE_PATTERNS:
        match = pattern.search(normalized)
        if match:
            fail(f"--{label} contains a secret-shaped value ({kind}) at character {match.start() + 1}, "
                 f"after {match.group('keep').strip()!r}; replace the value with [REDACTED] before recording")
    return normalized


def incident_key(value: str) -> str:
    if not INCIDENT.fullmatch(value):
        fail("--incident must be a non-sensitive task/run ID (letters, numbers, . _ : -)")
    validate_safe(value, "incident")
    return value


def source_name(args: argparse.Namespace) -> str:
    return validate_safe(args.source or os.environ.get("PAPERCUTS_SOURCE") or socket.gethostname(), "source")


def load_or_initialize(path: Path) -> str:
    if not path.exists():
        return HEADER + OPEN_HEADER + CLOSED_HEADER
    content = path.read_text(encoding="utf-8").rstrip() + "\n\n"
    if not content.startswith(HEADER) or OPEN_HEADER not in content or CLOSED_HEADER not in content:
        fail(f"{path} must contain '# Papercuts', '## Open', and '## Closed' headings")
    return content


def open_span(content: str) -> tuple[int, int]:
    start = content.index(OPEN_HEADER) + len(OPEN_HEADER)
    return start, content.index(CLOSED_HEADER, start)


def entries(content: str) -> list[re.Match[str]]:
    start, end = open_span(content)
    return list(ENTRY.finditer(content, start, end))


def field(entry: str, name: str) -> str | None:
    match = re.search(rf"(?m)^  - {re.escape(name)}: (.*)$", entry)
    return match.group(1) if match else None


def replace_field(entry: str, name: str, value: str) -> str:
    pattern = rf"(?m)^  - {re.escape(name)}: .*$"
    if re.search(pattern, entry):
        return re.sub(pattern, lambda _: f"  - {name}: {value}", entry, count=1)
    return entry.rstrip() + f"\n  - {name}: {value}\n\n"


def occurrence_line(key: str, minutes: int) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return f"  - Occurrence: {key} @ {stamp} (+{minutes} min)"


def priority(agent: str, breaking: bool, count: int, minutes: int) -> tuple[str, str | None]:
    rank = SEVERITIES.index(agent)
    floor = 1 if count >= 3 else 0
    if count >= 5 and (breaking or minutes >= 60):
        floor = 2
    effective = SEVERITIES[max(rank, floor)]
    reason = None
    if floor > rank:
        reason = "3 distinct incidents" if floor == 1 else (
            "5 distinct incidents with a blocked workflow" if breaking else
            "5 distinct incidents and at least 60 minutes lost"
        )
    return effective, reason


@contextmanager
def locked_record(path: Path):
    """Serialize helper updates to one record across cooperating processes on this host.

    The kernel releases the flock when its holder exits, so a leftover 0-byte .lock file is
    normal and never blocks a writer. It does not fence another host; see `merge`.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(path.name + ".lock").open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def validate_rating(severity: str, breaking: str, reason: str) -> str:
    rationale = validate_safe(reason, "reason")
    if severity == "critical" and breaking != "yes":
        fail("critical requires a blocked essential workflow (--breaking yes) and an impact reason")
    return rationale


def command_add(args: argparse.Namespace) -> None:
    path = record_path(args.file)
    summary = validate_safe(args.summary, "summary")
    context = validate_safe(args.context, "context")
    impact = validate_safe(args.impact, "impact") if args.impact else None
    evidence = validate_safe(args.evidence, "evidence") if args.evidence else None
    source = source_name(args)
    key = incident_key(args.incident)
    rationale = validate_rating(args.severity, args.breaking, args.reason)
    stamp = datetime.now(timezone.utc)
    identifier = f"{stamp.strftime('PC-%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"
    lines = [
        f"- [ ] **{identifier}** [{args.category}] {summary}",
        f"  - Context: {context}",
        f"  - Source: {source}",
        f"  - Severity: {args.severity} (agent: {args.severity})",
        f"  - Breaking: {args.breaking}",
        f"  - Severity reason: {rationale}",
        "  - Occurrences: 1",
        f"  - Time lost: {args.minutes_lost} min (observed)",
        occurrence_line(key, args.minutes_lost),
    ]
    if impact:
        lines.append(f"  - Impact: {impact}")
    if evidence:
        lines.append(f"  - Evidence/workaround: {evidence}")
    with locked_record(path):
        content = load_or_initialize(path)
        content = content.replace(CLOSED_HEADER, "\n".join(lines) + "\n\n" + CLOSED_HEADER, 1)
        path.write_text(content, encoding="utf-8")
    print(f"added {identifier} to {path} (severity {args.severity})")


def command_observe(args: argparse.Namespace) -> None:
    path = record_path(args.file)
    if not path.exists():
        fail(f"no papercuts record at {path}")
    key = incident_key(args.incident)
    with locked_record(path):
        content = load_or_initialize(path)
        match = next((item for item in entries(content) if item.group(1) == args.identifier), None)
        if match is None:
            fail(f"open entry {args.identifier!r} was not found")
        assert match is not None
        entry = match.group()
        if re.search(rf"(?m)^  - Occurrence: {re.escape(key)} @ ", entry):
            print(f"incident {key} already recorded on {args.identifier}; unchanged")
            return
        rating = field(entry, "Severity")
        if rating is None:
            if not (args.severity and args.breaking and args.reason):
                fail("legacy entry is unrated; provide --severity, --breaking, and --reason")
            agent = args.severity
            breaking = args.breaking
            entry = replace_field(entry, "Breaking", breaking)
            entry = replace_field(entry, "Severity reason", validate_rating(agent, breaking, args.reason))
            count = 0  # Historical occurrences are unknown, not inferred.
            minutes = 0
        else:
            parsed = re.fullmatch(r"(low|medium|high|critical) \(agent: (low|medium|high|critical)\)", rating)
            if not parsed:
                fail(f"entry {args.identifier} has an unsupported severity field")
            assert parsed is not None
            agent = parsed.group(2)
            breaking = field(entry, "Breaking")
            count_field = field(entry, "Occurrences")
            minutes_field = field(entry, "Time lost")
            if breaking not in ("yes", "no") or not count_field or not minutes_field:
                fail(f"entry {args.identifier} is missing scoring fields")
            assert count_field is not None and minutes_field is not None
            count = int(count_field)
            minutes = int(minutes_field.split(" min", 1)[0])
            if args.severity and SEVERITIES.index(args.severity) > SEVERITIES.index(agent):
                agent = args.severity
                entry = replace_field(entry, "Severity reason", validate_rating(agent, args.breaking or breaking, args.reason or ""))
            if args.breaking == "yes":
                breaking = "yes"
                entry = replace_field(entry, "Breaking", breaking)
        if agent == "critical" and breaking != "yes":
            fail("critical requires --breaking yes")
        count += 1
        minutes += args.minutes_lost
        effective, escalation = priority(agent, breaking == "yes", count, minutes)
        entry = replace_field(entry, "Severity", f"{effective} (agent: {agent})")
        entry = replace_field(entry, "Occurrences", str(count))
        entry = replace_field(entry, "Time lost", f"{minutes} min (observed)")
        if escalation:
            entry = replace_field(entry, "Escalation", escalation)
        else:
            entry = re.sub(r"(?m)^  - Escalation: .*\n", "", entry)
        entry = entry.rstrip() + "\n" + occurrence_line(key, args.minutes_lost) + "\n\n"
        content = content[:match.start()] + entry + content[match.end():]
        path.write_text(content, encoding="utf-8")
    print(f"observed {args.identifier}: {count} incidents, {minutes} min, severity {effective}")


def command_list(args: argparse.Namespace) -> None:
    path = record_path(args.file)
    if not path.exists():
        print(f"no papercuts record at {path}")
        return
    content = load_or_initialize(path)
    items = entries(content)
    if not items:
        print(f"no open papercuts in {path}")
        return
    def rank(match: re.Match[str]) -> int:
        value = field(match.group(), "Severity")
        return SEVERITIES.index(value.split(" ", 1)[0]) if value and value.split(" ", 1)[0] in SEVERITIES else -1
    print("\n\n".join(item.group().strip() for item in sorted(items, key=rank, reverse=True)))


def command_close(args: argparse.Namespace) -> None:
    path = record_path(args.file)
    if not path.exists():
        fail(f"no papercuts record at {path}")
    resolution = validate_safe(args.resolution, "resolution")
    with locked_record(path):
        content = load_or_initialize(path)
        start, end = open_span(content)
        open_body = content[start:end]
        closed_body = content[end + len(CLOSED_HEADER):]
        match = next((item for item in ENTRY.finditer(open_body) if item.group(1) == args.identifier), None)
        if not match:
            fail(f"open entry {args.identifier!r} was not found")
        assert match is not None
        entry = match.group().rstrip().replace("- [ ]", "- [x]", 1)
        entry += f"\n  - Resolution: {resolution}"
        remaining = (open_body[:match.start()] + open_body[match.end():]).strip()
        content = content[:start] + (remaining + "\n\n" if remaining else "") + CLOSED_HEADER
        content += (closed_body.strip() + "\n\n" if closed_body.strip() else "") + entry + "\n"
        path.write_text(content, encoding="utf-8")
    print(f"closed {args.identifier} in {path}")


def conflict_copies(path: Path) -> list[Path]:
    """Syncthing keeps a losing concurrent version as `<stem>.sync-conflict-<stamp>-<device><ext>`."""
    pattern = f"{glob.escape(path.stem)}.sync-conflict-*{glob.escape(path.suffix)}"
    return sorted(path.parent.glob(pattern))


def keyed_entries(body: str, seen: dict[str, int]) -> tuple[str, list[tuple[str, str]]]:
    """Split one section into its leading text and (key, entry) pairs in file order."""
    starts = [match.start() for match in re.finditer(r"(?m)^- ", body)]
    preamble = body[:starts[0] if starts else len(body)].strip()
    keyed = []
    for begin, end in zip(starts, starts[1:] + [len(body)]):
        text = body[begin:end].rstrip()
        match = ENTRY_KEY.match(text)
        key = match.group(1) if match else text.split("\n", 1)[0]
        seen[key] = seen.get(key, 0) + 1
        keyed.append((key if seen[key] == 1 else f"{key}#{seen[key]}", text))
    return preamble, keyed


def parse_record(content: str) -> tuple[str, str, list[tuple[str, str]], str, list[tuple[str, str]]]:
    start, end = open_span(content)
    seen: dict[str, int] = {}
    open_pre, opened = keyed_entries(content[start:end], seen)
    closed_pre, closed = keyed_entries(content[end + len(CLOSED_HEADER):], seen)
    return content[:start], open_pre, opened, closed_pre, closed


def render_record(top: str, open_pre: str, opened: dict[str, str], closed_pre: str, closed: dict[str, str]) -> str:
    def section(preamble: str, items: dict[str, str], tail: str) -> str:
        parts = ([preamble] if preamble else []) + list(items.values())
        return "\n\n".join(parts) + tail if parts else ""
    return top + section(open_pre, opened, "\n\n") + CLOSED_HEADER + section(closed_pre, closed, "\n")


def is_closed(entry: str) -> bool:
    return entry.startswith(("- [x]", "- [X]"))


def entry_items(entry: str) -> list[str]:
    """The header line, then each `  - ` field with any continuation lines it owns."""
    items: list[str] = []
    for line in entry.split("\n"):
        if line.startswith("  - ") or not items:
            items.append(line)
        else:
            items[-1] += "\n" + line
    return items


def item_name(item: str) -> str:
    match = ITEM_NAME.match(item)
    return match.group(1) if match else item  # an unnamed note is identified by its whole text


def occurrence_key(item: str) -> str | None:
    match = OCCURRENCE.match(item)
    return match.group(1) if match else None


def leading_int(value: str | None) -> int | None:
    match = re.match(r"\d+", value or "")
    return int(match.group()) if match else None


def summary_text(header: str) -> str:
    """The header line without its checkbox and ID, so open and closed copies compare equal."""
    return re.sub(r"^- (?:\[[ xX]\] )?(?:\*\*PC-[^*]+\*\* )?", "", header.split("\n", 1)[0], count=1)


def kept_as(item: str, header: bool = False) -> str:
    """The line under which a differing summary or severity reason from the other copy is kept."""
    if header:
        return f"  - {OTHER_SUMMARY}: {summary_text(item)}"
    return item.replace("  - Severity reason: ", f"  - {OTHER_REASON}: ", 1)


def unmerged(merged: str, source: str) -> list[str]:
    """Names of `source` lines that `merged` does not carry; recomputed scoring fields excepted."""
    items, have = entry_items(merged), set(entry_items(merged))
    keys = {occurrence_key(item) for item in items}
    lost = []
    if summary_text(source) != summary_text(merged) and kept_as(source, header=True) not in have:
        lost.append("summary")
    for item in entry_items(source)[1:]:
        name = item_name(item)
        if item in have or name in RECOMPUTED_FIELDS or occurrence_key(item) in keys - {None}:
            continue
        if name == "Severity reason" and kept_as(item) in have:
            continue
        lost.append("a note" if name == item else name)
    return lost


def fold_entry(winner: str, other: str) -> tuple[str, list[str]]:
    """Fold `other` into `winner` without losing a line.

    Occurrences are unioned by incident key and the scoring fields recomputed. Every other line
    `other` has and `winner` lacks is appended, so two differing Triage, Progress or Resolution
    lines are both kept. A differing summary or severity reason is kept under its own name.
    """
    if winner == other:
        return winner, []
    items, extra, notes = entry_items(winner), entry_items(other), []
    present, names = set(items), {item_name(item) for item in items[1:]}
    keys = {occurrence_key(item) for item in items} - {None}
    other_keys = {occurrence_key(item) for item in extra} - {None}

    def keep(line: str, note: str) -> None:
        if line not in present:
            items.append(line)
            present.add(line)
            notes.append(note)

    if summary_text(extra[0]) != summary_text(items[0]):
        keep(kept_as(extra[0], header=True), "kept the other copy's summary")
    added: list[str] = []
    for item in extra[1:]:
        key, name = occurrence_key(item), item_name(item)
        if item in present:
            continue
        if key:
            if key not in keys:
                keys.add(key)
                added.append(item)
        elif name in RECOMPUTED_FIELDS:
            if name not in names:  # e.g. an unrated record entry rated on the other host
                keep(item, f"kept {name} from the other copy")
        elif name == "Severity reason" and name in names:
            keep(kept_as(item), "kept the other copy's severity reason")
        else:
            label = "a note" if name == item else name
            keep(item, f"kept both {label} lines" if name in names else f"kept {label} from the other copy")
    if added:
        notes.append(f"+{len(added)} occurrence(s)")
    text = "\n".join(items + added)
    # Count the occurrences that the copy owning the Occurrences field had not already counted.
    if field(winner, "Occurrences") is not None:
        fresh = added
    elif field(other, "Occurrences") is not None:
        fresh = [item for item in entry_items(winner) if occurrence_key(item) not in other_keys | {None}]
    else:
        fresh = []
    count, minutes = leading_int(field(text, "Occurrences")), leading_int(field(text, "Time lost"))
    if fresh and count is not None:
        count += len(fresh)
        text = replace_field(text, "Occurrences", str(count))
        if minutes is not None:
            minutes += sum(leading_int(m.group(1)) or 0 for item in fresh if (m := OCCURRENCE_MINUTES.search(item)))
            text = replace_field(text, "Time lost", re.sub(r"^\d+", str(minutes), field(text, "Time lost") or ""))
    rating = SEVERITY_FIELD.fullmatch(field(text, "Severity") or "")
    other_rating = SEVERITY_FIELD.fullmatch(field(other, "Severity") or "")
    if rating and count is not None and minutes is not None:
        agent, breaking = rating.group(2), field(text, "Breaking")
        raised = bool(other_rating) and SEVERITIES.index(other_rating.group(2)) > SEVERITIES.index(agent)
        if raised:
            agent = other_rating.group(2)
            notes.append("kept the higher agent rating")
        newly_breaking = breaking == "no" and field(other, "Breaking") == "yes"
        breaking = "yes" if newly_breaking else breaking
        if breaking in ("yes", "no") and (fresh or raised or newly_breaking):
            effective, escalation = priority(agent, breaking == "yes", count, minutes)
            text = replace_field(text, "Breaking", breaking)
            text = replace_field(text, "Severity", f"{effective} (agent: {agent})")
            if escalation:
                text = replace_field(text, "Escalation", escalation)
            else:
                text = re.sub(r"(?m)^  - Escalation: .*(?:\n|\Z)", "", text)
    return text.rstrip(), notes


def merge_copy(opened: dict[str, str], closed: dict[str, str], copy: str) -> list[str]:
    """Fold one conflict copy into the record state; never drop an entry or a line."""
    _, _, copy_open, _, copy_closed = parse_record(copy)
    changes = []
    for state, items in (("open", copy_open), ("closed", copy_closed)):
        for key, text in items:
            if key not in opened and key not in closed:
                (opened if state == "open" else closed)[key] = text
                changes.append(f"  + {key}: {state} entry found only in the copy")
                continue
            target = closed if key in closed else opened
            if (state == "closed" or is_closed(text)) and target is opened and not is_closed(opened[key]):
                merged, notes = fold_entry(text, opened.pop(key))
                closed[key] = merged  # a closed entry beats its open copy; the record's lines are kept
                changes.append(f"  x {key}: closed in the copy" + "".join(f"; {note}" for note in notes))
                continue
            merged, notes = fold_entry(target[key], text)
            if merged != target[key]:
                target[key] = merged
                changes.append(f"  ~ {key}: {'; '.join(notes)}")
    return changes


def command_merge(args: argparse.Namespace) -> None:
    path = record_path(args.file)
    if not path.exists():
        fail(f"no papercuts record at {path}")
    copies = [Path(raw).expanduser().resolve() for raw in args.copies] or conflict_copies(path)
    copies = [copy for copy in copies if copy != path]
    if not copies:
        print(f"no sync-conflict copies of {path.name} in {path.parent}")
        return
    with locked_record(path):
        content = load_or_initialize(path)
        top, open_pre, open_items, closed_pre, closed_items = parse_record(content)
        opened, closed = dict(open_items), dict(closed_items)
        sources = [("the record", open_items + closed_items)]
        total = 0
        for copy in copies:
            if not copy.is_file():
                fail(f"conflict copy {copy} does not exist")
            copy_content = load_or_initialize(copy)
            _, _, copy_open, _, copy_closed = parse_record(copy_content)
            sources.append((copy.name, copy_open + copy_closed))
            changes = merge_copy(opened, closed, copy_content)
            total += len(changes)
            print(f"{copy.name}: {len(changes)} change(s)")
            if changes:
                print("\n".join(changes))
        merged = render_record(top, open_pre, opened, closed_pre, closed)
        _, _, check_open, _, check_closed = parse_record(merged)
        result = dict(check_open + check_closed)
        problems = []
        for label, items in sources:
            for key, text in items:
                if key not in result:
                    problems.append(f"  ! {key}: entry from {label} is missing")
                    continue
                problems.extend(f"  ! {key}: {name} from {label} is missing" for name in unmerged(result[key], text))
        if problems:
            print("\n".join(problems))
            fail(f"merge would lose {len(problems)} entr(ies) or line(s); nothing written, keep every copy")
        if not total:
            print(f"nothing to merge: {path.name} already holds every entry and line in these copies; "
                  "they can be deleted")
            return
        if not args.apply:
            print(f"dry run: {total} change(s); re-run with --apply to write {path}")
            return
        path.write_text(merged, encoding="utf-8")
    print(f"merged {total} change(s) into {path}; the conflict copies were not modified. "
          "Re-run merge and delete the copies only when it reports nothing to merge.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", help="record path (default: $PAPERCUTS_FILE or ~/Shared/PAPERCUTS.md)")
    subparsers = parser.add_subparsers(dest="command", required=True)
    add = subparsers.add_parser("add", help="append one sanitized, severity-rated papercut")
    add.add_argument("--category", choices=CATEGORIES, required=True)
    add.add_argument("--summary", required=True)
    add.add_argument("--context", required=True)
    add.add_argument("--source", help="writer identity (default: $PAPERCUTS_SOURCE or hostname)")
    add.add_argument("--impact", help="optional short reason this is worth revisiting")
    add.add_argument("--evidence", help="sanitized error fragment or workaround")
    add.add_argument("--severity", choices=SEVERITIES, required=True)
    add.add_argument("--breaking", choices=("yes", "no"), required=True)
    add.add_argument("--reason", required=True, help="impact justification for agent-assigned severity")
    add.add_argument("--incident", required=True, help="non-sensitive unique task/run incident ID")
    add.add_argument("--minutes-lost", type=nonnegative_minutes, required=True)
    add.set_defaults(handler=command_add)

    observe = subparsers.add_parser("observe", help="record one distinct incident on an open entry")
    observe.add_argument("--id", dest="identifier", required=True)
    observe.add_argument("--incident", required=True)
    observe.add_argument("--minutes-lost", type=nonnegative_minutes, required=True)
    observe.add_argument("--severity", choices=SEVERITIES, help="first rating of legacy entry, or increased agent impact rating")
    observe.add_argument("--breaking", choices=("yes", "no"))
    observe.add_argument("--reason", help="required for first rating or a higher agent rating")
    observe.set_defaults(handler=command_observe)

    listing = subparsers.add_parser("list", help="show unresolved papercuts, highest severity first")
    listing.set_defaults(handler=command_list)
    close = subparsers.add_parser("close", help="close an entry and retain its history")
    close.add_argument("--id", dest="identifier", required=True)
    close.add_argument("--resolution", required=True)
    close.set_defaults(handler=command_close)
    merge = subparsers.add_parser(
        "merge", help="fold Syncthing conflict copies into the record entry by entry (dry run by default)")
    merge.add_argument("copies", nargs="*",
                       help="conflict copies to fold in (default: every <stem>.sync-conflict-*<ext> beside the record)")
    merge.add_argument("--apply", action="store_true", help="write the merged record; without it nothing changes")
    merge.set_defaults(handler=command_merge)
    return parser


def nonnegative_minutes(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("minutes must be a nonnegative integer") from None
    if number < 0:
        raise argparse.ArgumentTypeError("minutes must be a nonnegative integer")
    return number


def main() -> None:
    args = build_parser().parse_args()
    args.handler(args)


if __name__ == "__main__":
    main()
