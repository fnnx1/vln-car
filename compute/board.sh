#!/bin/bash
# Dedicated compute overlay only. Run with sudo after checking that base
# is loaded, no other PL client is active and HP0 is configured for 64 bits.
set -euo pipefail
cd "$(dirname "$0")"
test "$(id -u)" = 0
test -n "${SUDO_UID:-}" && test "$SUDO_UID" != 0 || exit 1
exec 9>/run/vln-corners.lock
flock -n 9
command -v ss >/dev/null
listeners=$(ss -Hltn 'sport = :8765')
if pgrep -x motor >/dev/null || [[ -n "$listeners" ]]; then
 echo 'Active motor or floor service' >&2
 exit 1
fi
mgr=/sys/class/fpga_manager/fpga0
test -f /lib/firmware/base.bin
test "$(cat "$mgr/state")" = operating
awk '$1=="fclk0" && $2>0 && $5>0 && $5<=100000000 {print;ok=1} END {exit !ok}' /sys/kernel/debug/clk/clk_summary
sha256sum --check SHA256SUMS
load(){
 echo 0 >"$mgr/flags"
 echo "$1" >"$mgr/firmware"
 test "$(cat "$mgr/state")" = operating
}
fw=$(mktemp /lib/firmware/vln-compute.XXXXXXXX)
trap 'load base.bin && unlink "$fw"' EXIT
cat compute.bin >"$fw"
cmp compute.bin "$fw"
load "${fw##*/}"
VLN_PL_SESSION=9 ./verify
