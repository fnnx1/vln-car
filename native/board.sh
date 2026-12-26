#!/bin/bash
# Run from a staged, versioned directory on Z1 through sudo. No Python.
# "verify" or "score" never opens the serial port or camera. Restore base on exit.
set -euo pipefail
cd "$(dirname "$0")"
case "${1:-}" in verify | floor | score | floor-score) ;; *) exit 2 ;; esac
test "$(id -u)" = 0
test -n "${SUDO_UID:-}" && test "$SUDO_UID" != 0 || exit 1
exec 9> /run/vln-corners.lock
flock -n 9
if pgrep -x motor > /dev/null || ss -Hltn 'sport = :8765' | grep -q .; then
  echo 'Stop existing floor session first' >&2
  exit 1
fi
mgr=/sys/class/fpga_manager/fpga0
test -f /lib/firmware/base.bin
test "$(cat "$mgr/state")" = operating
# Design is timed for the base overlay clock. Do not modify PLLs.
awk '$1=="fclk0" && $2>0 && $5>0 && $5<=100000000 {ok=1} END {exit !ok}' /sys/kernel/debug/clk/clk_summary
sha256sum --check SHA256SUMS
test -f 915.jpg && test -f 960.jpg
image=corners.bin
if [[ "$1" = *score ]]; then
  image=score.bin
fi
if [[ "$1" = floor* ]]; then
  test -x ./floor && test -x ./motor || exit 1
fi
test -x ./replay
./replay [0-9]*.jpg
load() {
  echo 0 > "$mgr/flags"
  echo "$1" > "$mgr/firmware"
  test "$(cat "$mgr/state")" = operating
}
fw=$(mktemp /lib/firmware/vln-corners.XXXXXXXX)
trap 'load base.bin && unlink "$fw"' EXIT
cat "$image" > "$fw"
cmp "$image" "$fw"
load "${fw##*/}"
export VLN_PL_SESSION=9
PL=check ./replay [0-9]*.jpg
PL=bench ./replay [0-9]*.jpg
if [[ "$1" != floor* ]]; then
  ./corners [0-9]*.jpg
fi
if [[ "$1" = floor* ]]; then
  ./floor --floor-pl
fi
