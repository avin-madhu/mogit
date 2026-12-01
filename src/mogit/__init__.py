"""mogit: a branch-first git TUI."""

from __future__ import annotations

import argparse
import sys

__version__ = "0.1.0"


def main() -> None:
    parser = argparse.ArgumentParser(prog="mogit", description="A branch-first git TUI.")
    parser.add_argument("path", nargs="?", default=".", help="repository to open (default: current directory)")
    parser.add_argument("--demo", action="store_true", help="open a throwaway demo repository")
    parser.add_argument("--version", action="version", version=f"mogit {__version__}")
    args = parser.parse_args()

    from .git import GitError, Repo

    path = args.path
    if args.demo:
        from .demo import build_demo_repo

        print("Building a demo repository (a few seconds)…", flush=True)
        path = str(build_demo_repo())

    try:
        repo = Repo.open(path)
    except GitError as error:
        print(f"mogit: {error}", file=sys.stderr)
        raise SystemExit(1) from None

    from .app import MogitApp

    MogitApp(repo).run()
    if args.demo:
        print(f"Demo repository left at {repo.root.parent}")
