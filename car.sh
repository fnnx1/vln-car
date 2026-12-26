#!/bin/sh
set -eu
cd "$(dirname "$0")"
hosts=${VLN_HOSTS:-"$HOME/Documents/Codex/2026-12-20/vivado-pynq/work/hosts"}
board() {
  ssh -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$hosts" \
    -o HostKeyAlias=192.168.2.99 "$1" xilinx@192.168.12.99 "$2"
}
case ${1:-} in
  deploy)
    cargo board
    board -T 'set -eu
        mkdir -p "$HOME/vln"
        cd "$HOME/vln"
        tmp=$(mktemp ./car.XXXXXXXX)
        cat > "$tmp"
        chmod 700 "$tmp"
        "$tmp" </dev/null
        mv -f "$tmp" vln-car
        uname -m
        ls -l /dev/ttyUSB0' < target/armv7-unknown-linux-musleabihf/release/vln-car
    ;;
  preview) board -t 'exec "$HOME/vln/vln-car"' ;;
  drive) test -t 0 && board -t 'exec "$HOME/vln/vln-car" --port /dev/ttyUSB0' ;;
  *)
    echo 'usage: ./car.sh deploy|preview|drive' >&2
    exit 2
    ;;
esac
