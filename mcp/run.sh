#!/usr/bin/env bash
# Starts the FeedVault MCP server on stdio. The first run makes mcp/venv and
# installs mcp/requirements.txt into it (the backend's venv is not touched).
# FEEDVAULT_URL: FeedVault's address, http on a loopback host only
# (default http://127.0.0.1:3380).
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
venv="$here/venv"
stamp="$venv/.requirements"
if [ ! -x "$venv/bin/python" ] || ! cmp -s "$here/requirements.txt" "$stamp"; then
  # stdout is the MCP channel: setup output goes to stderr.
  python3 -m venv "$venv" >&2
  "$venv/bin/pip" install --quiet --disable-pip-version-check -r "$here/requirements.txt" >&2
  cp "$here/requirements.txt" "$stamp"
fi
exec "$venv/bin/python" "$here/server.py" "$@"
