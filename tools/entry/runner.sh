#!/bin/bash
# SFMH entry runner (Linux side). Equivalent of tools/entry/runner.ps1.
# The hub (VM) puts req-<call_id>.json into the calls folder and runs: runner.sh <call_id>
# Protocol: docs/ENTRY_TRANSPORT.md. No secrets are read or written here.
set -u
# Non-login SSH sessions lack ~/.local/bin (where the claude/codex CLIs live).
export PATH="$HOME/.local/bin:$PATH"
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd "$script_dir/../.." && pwd)"
dataDir="${SFMH_DATA_DIR:-$root/data}"
calls="$dataDir/entry/calls"
python="$root/.venv/bin/python"

callId="${1:-}"
if ! [[ "$callId" =~ ^[A-Za-z0-9_-]{1,64}$ ]]; then
  echo "RUNNER_BAD_ID"
  exit 2
fi
mkdir -p "$calls"
resPath="$calls/res-$callId.json"
errLog="$dataDir/entry/runner.err.log"
mkdir -p "$dataDir/entry"

cd "$root" || exit 1
"$python" -I -m harness.entry.runner --call-id "$callId" --calls-dir "$calls" --data-dir "$dataDir" >>"$errLog" 2>&1
rc=$?

if [ ! -f "$resPath" ]; then
  tmpPath="$resPath.$$.tmp"
  printf '{"protocol": "sfmh-entry/1", "ok": false, "action": null, "error": {"type": "internal", "message": "runner exit %s"}}' "$rc" > "$tmpPath"
  mv -f "$tmpPath" "$resPath"
fi

# housekeeping: per-call files older than 2 days
find "$calls" -maxdepth 1 -type f \( -name 'req-*.json' -o -name 'res-*.json' \) -mtime +2 -delete 2>/dev/null
echo "RUNNER_DONE"
