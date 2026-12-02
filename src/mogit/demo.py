"""Build a throwaway repository with branches in every interesting state.

Used by ``mogit --demo`` so the UI can be explored (and branches deleted)
without touching a real project.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HOUR = 3600
DAY = 24 * HOUR

AUTHORS = {
    "maya": ("Maya Okafor", "maya@example.com"),
    "leo": ("Leo Brandt", "leo@example.com"),
    "sana": ("Sana Qureshi", "sana@example.com"),
}


class _Builder:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.now = int(time.time())

    def git(self, *args: str, cwd: Path | None = None, env: dict[str, str] | None = None) -> None:
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        subprocess.run(
            ["git", "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false", *args],
            cwd=cwd or self.root,
            env={**os.environ, **(env or {})},
            check=True,
            capture_output=True,
            creationflags=flags,
        )

    def _identity(self, who: str, ago: int) -> dict[str, str]:
        name, email = AUTHORS[who]
        stamp = f"{self.now - ago} +0000"
        return {
            "GIT_AUTHOR_NAME": name,
            "GIT_AUTHOR_EMAIL": email,
            "GIT_COMMITTER_NAME": name,
            "GIT_COMMITTER_EMAIL": email,
            "GIT_AUTHOR_DATE": stamp,
            "GIT_COMMITTER_DATE": stamp,
        }

    def commit(self, path: str, message: str, who: str, ago: int) -> None:
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        with file.open("a", encoding="utf-8") as handle:
            handle.write(f"{message}\n")
        self.git("add", "--all")
        self.git("commit", "--quiet", "-m", message, env=self._identity(who, ago))

    def merge(self, branch: str, message: str, who: str, ago: int) -> None:
        """Merge with a merge commit, so the graph shows the two lines joining."""
        self.git("merge", "--quiet", "--no-ff", "-m", message, branch, env=self._identity(who, ago))


def build_demo_repo() -> Path:
    base = Path(tempfile.mkdtemp(prefix="mogit-demo-"))
    remote = base / "origin.git"
    root = base / "acme-storefront"
    root.mkdir()
    b = _Builder(root)

    b.git("init", "--quiet", "--bare", "--initial-branch=main", str(remote), cwd=base)
    b.git("init", "--quiet", "--initial-branch=main")
    b.git("config", "user.name", "Maya Okafor")
    b.git("config", "user.email", "maya@example.com")
    b.git("remote", "add", "origin", str(remote))

    b.commit("README.md", "Initial commit", "maya", 90 * DAY)
    b.commit("src/app.py", "Add application skeleton", "maya", 88 * DAY)
    b.commit("src/cart.py", "Add cart module", "leo", 60 * DAY)
    b.git("push", "--quiet", "-u", "origin", "main")

    # released a while ago, in sync, far behind main
    b.git("switch", "--quiet", "-c", "release/1.2")
    b.commit("CHANGELOG.md", "Prepare 1.2 release notes", "sana", 45 * DAY)
    b.git("push", "--quiet", "-u", "origin", "release/1.2")
    b.git("tag", "v1.2")

    # merged into main, remote branch already deleted -> "gone" + merged
    b.git("switch", "--quiet", "-c", "fix/typo-readme", "main")
    b.commit("README.md", "Fix typo in README", "leo", 30 * DAY)
    b.git("push", "--quiet", "-u", "origin", "fix/typo-readme")
    b.git("switch", "--quiet", "main")
    b.git("merge", "--quiet", "--ff-only", "fix/typo-readme")
    b.git("push", "--quiet", "origin", "main")
    b.git("push", "--quiet", "origin", "--delete", "fix/typo-readme")

    # a finished feature: merged with a merge commit, its branch already tidied away
    b.git("switch", "--quiet", "-c", "feature/wishlist", "main~1")
    b.commit("src/wishlist.py", "Add wishlist model", "sana", 29 * DAY)
    b.commit("src/wishlist.py", "Add wishlist endpoints", "sana", 27 * DAY)
    b.git("switch", "--quiet", "main")
    b.merge("feature/wishlist", "Merge feature/wishlist: saved items", "leo", 25 * DAY)
    b.git("push", "--quiet", "origin", "main")
    b.git("branch", "--quiet", "-D", "feature/wishlist")

    # merged, never pushed
    b.git("switch", "--quiet", "-c", "chore/bump-deps", "main")
    b.commit("requirements.txt", "Bump dependencies", "maya", 21 * DAY)
    b.git("switch", "--quiet", "main")
    b.git("merge", "--quiet", "--ff-only", "chore/bump-deps")

    # behind its upstream
    b.git("switch", "--quiet", "-c", "feature/payments", "main")
    b.commit("src/payments.py", "Add payment provider interface", "sana", 12 * DAY)
    b.commit("src/payments.py", "Add Stripe adapter", "sana", 11 * DAY)
    b.commit("src/payments.py", "Handle declined cards", "sana", 9 * DAY)
    b.git("push", "--quiet", "-u", "origin", "feature/payments")
    b.git("reset", "--quiet", "--hard", "HEAD~2")

    # diverged from its upstream
    b.git("switch", "--quiet", "-c", "feature/search", "main")
    b.commit("src/search.py", "Add search index", "leo", 8 * DAY)
    b.commit("src/search.py", "Rank results by relevance", "leo", 7 * DAY)
    b.git("push", "--quiet", "-u", "origin", "feature/search")
    b.git("reset", "--quiet", "--hard", "HEAD~1")
    b.commit("src/search.py", "Rank results by recency", "maya", 6 * DAY)
    b.commit("tests/test_search.py", "Add search tests", "maya", 5 * DAY)

    # remote-only branches
    b.git("switch", "--quiet", "-c", "feature/dark-mode", "main")
    b.commit("src/theme.py", "Add dark colour tokens", "sana", 4 * DAY)
    b.commit("src/theme.py", "Persist theme preference", "sana", 3 * DAY)
    b.git("push", "--quiet", "origin", "feature/dark-mode")
    b.git("switch", "--quiet", "-c", "hotfix/checkout-crash", "main")
    b.commit("src/cart.py", "Guard against empty cart on checkout", "leo", 2 * DAY)
    b.git("push", "--quiet", "origin", "hotfix/checkout-crash")
    b.git("switch", "--quiet", "main")
    b.git("branch", "--quiet", "-D", "feature/dark-mode", "hotfix/checkout-crash")

    # main moves on
    b.commit("src/app.py", "Add request logging", "leo", 36 * HOUR)
    b.commit("src/app.py", "Tighten session cookie settings", "sana", 20 * HOUR)
    b.git("push", "--quiet", "origin", "main")

    # local only, never pushed
    b.git("switch", "--quiet", "-c", "experiment/new-parser", "main~1")
    b.commit("src/parser.py", "Sketch recursive descent parser", "maya", 16 * HOUR)
    b.commit("src/parser.py", "Parse nested expressions", "maya", 15 * HOUR)
    b.commit("src/parser.py", "Add error recovery", "maya", 9 * HOUR)

    # in sync with upstream
    b.git("switch", "--quiet", "-c", "docs/api-guide", "main")
    b.commit("docs/api.md", "Draft API guide", "sana", 6 * HOUR)
    b.git("push", "--quiet", "-u", "origin", "docs/api-guide")

    # current branch: ahead of upstream, with a dirty working tree
    b.git("switch", "--quiet", "-c", "feature/login-flow", "main")
    b.commit("src/auth.py", "Add login form", "maya", 5 * HOUR)
    b.commit("src/auth.py", "Validate credentials server-side", "maya", 4 * HOUR)
    b.git("push", "--quiet", "-u", "origin", "feature/login-flow")
    b.commit("src/auth.py", "Add remember-me checkbox", "maya", 2 * HOUR)
    b.commit("tests/test_auth.py", "Cover token refresh", "maya", 25 * 60)

    b.git("remote", "set-head", "origin", "main")

    (root / "src" / "auth.py").open("a", encoding="utf-8").write("# TODO: rate limiting\n")
    (root / "notes.txt").write_text("scratch notes\n", encoding="utf-8")
    (root / "src" / "session.py").write_text("SESSION_TTL = 3600\n", encoding="utf-8")
    b.git("add", "src/session.py")
    return root
