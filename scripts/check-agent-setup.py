"""Check a project's committed guidance offline. Run from the project root."""
import argparse
from pathlib import Path
import subprocess
import sys


def git(directory, *args):
    result = subprocess.run(["git", "-C", directory, *args], text=True, capture_output=True)
    if result.returncode:
        sys.exit(f"Cannot run git {args[0]} in {directory}. Check the checkout and local refs.")
    return result.stdout.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", metavar="LOCAL_REF", help="compare with a local Moopa ref")
    args = parser.parse_args()
    moopa = Path("code/moopa")
    if not (moopa / ".git").exists() or moopa.is_symlink():
        sys.exit("Missing submodule. Run git submodule update --init code/moopa at the project root.")
    pin = git(".", "rev-parse", "--verify", "HEAD:code/moopa")
    if git(moopa, "rev-parse", "HEAD") != pin:
        sys.exit(f"Moopa checkout differs from project HEAD ({pin}). Inspect local work first.")
    paths = ["AGENTS.md", "docs", ".agents/skills", "scripts"]
    if git(moopa, "status", "--porcelain", "--", *paths):
        sys.exit("Moopa guidance or tools have local changes. Inspect before using them.")
    for name in ("AGENTS.md", "code/moopa/docs/project-rules.md", "code/moopa/docs/conventions.md"):
        if not Path(name).is_file():
            sys.exit(f"Missing {name}. Check the project entry and pinned revision.")
    if not any(Path(p).is_file() for p in ("OPERATOR-RULES.md", "STARTER-RULES.md")):
        sys.exit("Missing project operator rules or starter rules.")
    claude = Path("CLAUDE.md")
    if not claude.is_symlink() or claude.resolve() != Path("AGENTS.md").resolve():
        sys.exit("Link CLAUDE.md to AGENTS.md so the entries agree.")
    for check in ([sys.executable, moopa / "scripts/assert-moopa-commit.py"],
                  ["bash", moopa / "scripts/link-skills.sh", "--check"]):
        if subprocess.run(check).returncode:
            return 1
    print(f"Agent setup matches Moopa {pin}")
    if args.upstream:
        ref = git(moopa, "rev-parse", "--verify", "--end-of-options", args.upstream + "^{commit}")
        print(f"Guidance and tooling commits in {args.upstream} ({ref}) absent from the pin:")
        print(git(moopa, "log", "--oneline", f"{pin}..{ref}", "--", *paths) or "None")
    return 0


if __name__ == "__main__":
    sys.exit(main())
