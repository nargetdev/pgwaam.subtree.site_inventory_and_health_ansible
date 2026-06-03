#!/usr/bin/env bash
# Run the full pgwaam reachability sweep and capture a GREEN/RED report.
#
#   1. ICMP + TCP port probe for EVERY device       (playbooks/reachability.yml)
#   2. ansible -m ping for SSH-capable hosts         (playbooks/ssh_ping.yml)
#
# Honest by design: hosts will be UNREACHABLE when run off the shop LAN. The
# script always prints the report; it only exits non-zero when REQUIRED hosts
# are RED *and* you pass --gate.
#
# Usage:
#   scripts/check_reachability.sh [--gate] [-- <extra ansible args>]
set -euo pipefail

cd "$(dirname "$0")/.."

GATE_ARGS=()
if [[ "${1:-}" == "--gate" ]]; then
  GATE_ARGS=(-e fail_on_required=true)
  shift
fi

echo "########################################################################"
echo "# 1/2  ICMP + TCP reachability probe (all devices)"
echo "########################################################################"
ansible-playbook playbooks/reachability.yml "${GATE_ARGS[@]}" "$@"

echo
echo "########################################################################"
echo "# 2/2  SSH ping (ssh_hosts) — expected to be unreachable off the LAN"
echo "########################################################################"
# Don't let SSH failures abort the script; the per-host status is the signal.
ansible-playbook playbooks/ssh_ping.yml "$@" || true
