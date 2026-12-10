#!/usr/bin/env bash
set -euo pipefail

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  printf 'Source this script so BW_SESSION is exported in your current shell:\n' >&2
  printf '  source %s\n' "$0" >&2
  printf 'Default password file: ~/.config/.bw.txt (override with BW_PASSWORD_FILE=<path>)\n' >&2
  exit 2
fi

# Only the environment selects the file: a sourced script sees the caller's positional
# arguments when given none of its own, so "$1" could be a wrapper's forwarded command.
password_file="${BW_PASSWORD_FILE:-$HOME/.config/.bw.txt}"

if [[ ! -f "$password_file" ]]; then
  printf 'Bitwarden password file not found: %s\n' "$password_file" >&2
  return 1
fi

mode="$(stat -c '%a' "$password_file")"
owner="$(stat -c '%U' "$password_file")"
if [[ "$owner" != "$USER" ]]; then
  printf 'Refusing password file owned by %s. Expected owner: %s.\n' "$owner" "$USER" >&2
  return 1
fi

case "$mode" in
  600|400) ;;
  *)
    printf 'Refusing password file with permissions %s. Use chmod 600 or chmod 400.\n' "$mode" >&2
    return 1
    ;;
esac

# Non-interactive shells often lack the directory bw is installed in (~/.local/bin on Hoster,
# linuxbrew on Ghost), so check the known install locations before giving up.
if [[ -z "${BW_BIN:-}" ]]; then
  BW_BIN="$(command -v bw || true)"
  for candidate in "$HOME/.local/bin/bw" /home/linuxbrew/.linuxbrew/bin/bw; do
    if [[ -z "$BW_BIN" && -x "$candidate" ]]; then
      BW_BIN="$candidate"
    fi
  done
fi
if [[ -z "$BW_BIN" || ! -x "$BW_BIN" ]]; then
  printf 'Bitwarden CLI not found on PATH, at ~/.local/bin/bw, or at /home/linuxbrew/.linuxbrew/bin/bw; set BW_BIN.\n' >&2
  return 1
fi
export BW_BIN
case ":$PATH:" in
  *":${BW_BIN%/*}:"*) ;;
  *) export PATH="$PATH:${BW_BIN%/*}" ;;  # appended, so later bare `bw` calls in this shell resolve
esac

version="$("$BW_BIN" --version)"
if [[ "$version" == "2026.4.0" ]]; then
  printf 'Refusing Bitwarden CLI version 2026.4.0.\n' >&2
  return 1
fi

BW_SESSION="$("$BW_BIN" unlock --raw --passwordfile "$password_file")"
export BW_SESSION
"$BW_BIN" sync --quiet --session "$BW_SESSION" >/dev/null
printf 'Bitwarden session unlocked for this shell.\n' >&2
