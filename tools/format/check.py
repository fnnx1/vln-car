"""Run from the repository root via make fmt or make fmt-check."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

BIN = Path("runs/format/venv/bin")
NODE = Path("runs/format/node_modules")
VISION = Path("native/pl/vision.v")


def tracked(*patterns):
    paths = subprocess.check_output(["git", "ls-files", "-z", "--", *patterns])
    files = map(Path, os.fsdecode(paths).split("\0"))
    return [path for path in files if path.is_file() and not path.is_symlink()]


def format_files(command, *patterns):
    files = tracked(*patterns)
    if files:
        subprocess.run([*command, *files], check=True)


def verilog(path, check):
    if path == VISION:
        # FUSED_SCORE splits begin/end blocks. Keep Vivado interface attributes intact.
        lines = path.read_bytes().splitlines()
        end = next(
            i for i, line in enumerate(lines, 1) if line.rstrip().endswith(b");")
        )
        command = [BIN / "clang-format", f"--lines={end + 1}:{len(lines)}"]
    else:
        command = ["verible-verilog-format", "--failsafe_success=false"]
    formatted = subprocess.check_output([*command, path])
    if formatted != path.read_bytes():
        if check:
            sys.exit(f"Would reformat {path}")
        path.write_bytes(formatted)


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    check = parser.parse_args().check
    flags = ["--check"] if check else []
    for manifest in tracked("Cargo.toml", "*/Cargo.toml"):
        subprocess.run(
            ["cargo", "fmt", "--manifest-path", manifest, *flags], check=True
        )

    format_files([BIN / "ruff", "format", "--no-cache", *flags], "*.py")
    prettier = NODE / ".bin/prettier"
    action = "--check" if check else "--write"
    format_files([prettier, action], "*.js", "*.cjs", "*.html")
    plugin = NODE / "prettier-plugin-sh/lib/index.js"
    format_files([prettier, action, "--plugin", f"./{plugin}"], "*.sh")

    clang_flags = ["--dry-run", "--Werror"] if check else ["-i"]
    format_files([BIN / "clang-format", *clang_flags], "*.c", "*.cpp", "*.h", "*.hpp")
    for path in tracked("*.v", "*.sv"):
        verilog(path, check)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
    except FileNotFoundError as error:
        sys.exit(f"Missing {error.filename}. Run make fmt-install and check PATH.")
