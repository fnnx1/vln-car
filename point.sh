#!/bin/sh
set -eu
cd "$(dirname "$0")"
board() {
  ssh -o ExitOnForwardFailure=yes -o StrictHostKeyChecking=yes \
    -o UserKnownHostsFile="${VLN_HOSTS:-$HOME/Documents/Codex/2026-12-20/vivado-pynq/work/hosts}" \
    -o HostKeyAlias=192.168.2.99 "$@"
}
case ${1:-preview} in
  deploy)
    cargo board
    tar cf - -C point ground.py survey.py server.py index.html ipad-35cm.json -C ../vision camera.c -C ../target/armv7-unknown-linux-musleabihf/release vln-car \
      | board -T xilinx@192.168.12.99 'set -e; mkdir -p vln/point; cd vln/point; tar xmf -; mv vln-car motor; gcc -O3 -shared -fPIC camera.c -ljpeg -o new.so; mv new.so camera.so'
    ;;
  preview | live | floor)
    flag=''
    if [ "${1:-preview}" = live ]; then flag=--live; fi
    if [ "${1:-preview}" = floor ]; then flag=--floor; fi
    board -tt -L 127.0.0.1:8765:127.0.0.1:8765 xilinx@192.168.12.99 "cd vln/point && exec sudo -g video /usr/local/share/pynq-venv/bin/python3 -u server.py $flag"
    ;;
  *) exit 2 ;;
esac
