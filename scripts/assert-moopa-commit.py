#!/usr/bin/env python3
"""Fail unless the project's code/moopa-commit.txt names the commit code/moopa is at.

    python3 code/moopa/scripts/assert-moopa-commit.py [code]   # in a project

A running app has no git, so it learns which Moopa it runs from code/moopa-commit.txt, which the project's
`npm run moopa -- sync` writes from code/moopa. System -> App Summary and /sysadmin/build/ show it (docs/build.md).
A project that moves code/moopa without syncing would report the wrong Moopa; the project's moopa-checks run this, so
such a change can't merge.

scripts/test_assert_moopa_commit.sh covers it.
"""
import pathlib
import subprocess
import sys

FIX = 'Run `npm run moopa -- sync` and commit code/moopa-commit.txt.'


def main():
    code = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else 'code')
    moopa = code / 'moopa'
    recorded = code / 'moopa-commit.txt'

    # An empty code/moopa (the submodule not checked out) isn't a repository, and git would walk up to the project's
    # own: only a checkout whose top is code/moopa itself names Moopa's commit.
    top = subprocess.run(['git', '-C', str(moopa), 'rev-parse', '--show-toplevel'], capture_output=True, text=True)
    ran = subprocess.run(['git', '-C', str(moopa), 'rev-parse', 'HEAD'], capture_output=True, text=True)
    if (not moopa.is_dir() or top.returncode != 0 or ran.returncode != 0
            or pathlib.Path(top.stdout.strip()).resolve() != moopa.resolve()):
        print(f'{moopa} is not a git checkout (git submodule update --init).', file=sys.stderr)
        return 1
    commit = ran.stdout.strip()

    if not recorded.is_file():
        print(f'{recorded} is missing. {FIX}', file=sys.stderr)
        return 1
    written = recorded.read_text().strip()
    if written != commit:
        print(f'{recorded} says {written or "nothing"}, but code/moopa is at {commit}. {FIX}', file=sys.stderr)
        return 1

    print(f'{recorded} matches code/moopa ({commit[:7]}).')
    return 0


if __name__ == '__main__':
    sys.exit(main())
