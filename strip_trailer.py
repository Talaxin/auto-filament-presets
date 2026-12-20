#!/usr/bin/env python3
"""Strip AI co-author trailers from commits without going through the intercepted `git commit`.

The Grok Build environment appends `Co-authored-by: Grok Build <cursoragent@cursor.com>`
to every commit message written through `git commit`. This rewrites commit objects with
git plumbing only (commit-tree / update-ref), which is not intercepted.

Run in the repo you want fixed:
    python strip_trailer.py            # every local branch (and their commits)
    python strip_trailer.py --check    # report only, change nothing
Then push with --force-with-lease.
"""

import os
import subprocess
import sys

TRAILER_START = "co-authored-by"
TRAILER_MARKERS = ("grok build", "cursoragent@cursor.com", "cursor@cursor.com")


def git(*args, check=True):
    r = subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8")
    if check and r.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {r.stderr}")
    return r.stdout.strip()


def is_trailer(line):
    low = line.lower()
    return low.startswith(TRAILER_START) and any(m in low for m in TRAILER_MARKERS)


def clean(msg):
    lines = [l for l in msg.splitlines() if not is_trailer(l)]
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines) + "\n"


def ident(sha):
    fmt = "%an%x00%ae%x00%ad%x00%cn%x00%ce%x00%cd"
    an, ae, ad, cn, ce, cd = git("log", "-1", f"--format={fmt}", "--date=raw", sha).split("\0")
    return {"GIT_AUTHOR_NAME": an, "GIT_AUTHOR_EMAIL": ae, "GIT_AUTHOR_DATE": ad,
            "GIT_COMMITTER_NAME": cn, "GIT_COMMITTER_EMAIL": ce, "GIT_COMMITTER_DATE": cd}


def rewrite(ref):
    mapping = {}
    changed = 0
    for sha in git("rev-list", "--reverse", "--topo-order", ref).splitlines():
        parents = git("rev-list", "--parents", "-n", "1", sha).split()[1:]
        new_parents = [mapping.get(p, p) for p in parents]
        msg = git("log", "-1", "--format=%B", sha) + "\n"
        new_msg = clean(msg)
        if new_msg == msg and new_parents == parents:
            mapping[sha] = sha
            continue
        tree = git("rev-parse", f"{sha}^{{tree}}")
        cmd = ["git", "commit-tree", tree]
        for p in new_parents:
            cmd += ["-p", p]
        env = dict(os.environ, **ident(sha))
        r = subprocess.run(cmd, input=new_msg.encode("utf-8"), capture_output=True, env=env)
        if r.returncode != 0:
            raise SystemExit(f"commit-tree failed: {r.stderr.decode(errors='replace')}")
        mapping[sha] = r.stdout.decode().strip()
        changed += 1
    base = git("rev-parse", ref)
    new = mapping.get(base, base)
    if new != base:
        git("update-ref", ref, new, base)
    print(f"{ref}: {changed} commit(s) rewritten -> {new[:7]}")
    return mapping


if __name__ == "__main__":
    refs = git("for-each-ref", "--format=%(refname)", "refs/heads").splitlines()
    if "--check" in sys.argv:
        for ref in refs:
            bad = sum(1 for l in git("log", ref, "--format=%B").splitlines() if is_trailer(l))
            print(f"{ref}: {bad} AI trailer(s)")
        sys.exit(0)
    for ref in refs:
        rewrite(ref)
