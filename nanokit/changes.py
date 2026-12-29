"""The project's changes for the web app's Changes pane: what git sees changed, file by file, as hunks of lines.

From the last commit (HEAD) by default, new files that aren't ignored included; or from where this branch left
another (`base`, e.g. main: what a pull request would show)."""
import os
import re
import subprocess

MAX_FILE_LINES = 4000        # a bigger diff of one file is cut (it says so)
MAX_FILES = 300
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")


class ChangesError(Exception):
    pass


def git(*args, timeout=20):
    try:
        done = subprocess.run(["git", *args], capture_output=True, text=True, timeout=timeout, cwd=os.getcwd(),
                              encoding="utf-8", errors="replace")
    except FileNotFoundError:
        raise ChangesError("git isn't installed") from None
    except subprocess.TimeoutExpired:
        raise ChangesError(f"git {args[0]} took too long") from None
    return done


def repo_root():
    done = git("rev-parse", "--show-toplevel")
    if done.returncode != 0:
        raise ChangesError("this folder isn't a git repository: the Changes pane shows what git sees changed")
    return done.stdout.strip()


def branches():
    done = git("for-each-ref", "--format=%(refname:short)", "refs/heads", "refs/remotes")
    return [b for b in done.stdout.split() if not b.endswith("/HEAD")][:200] if done.returncode == 0 else []


def parse(diff):
    """`git diff` output as files: [{path, old_path, status, additions, deletions, binary, hunks: [{header,
    lines: [{t: ' '|'+'|'-', old, new, text}]}], cut}]."""
    files, cur, hunk, old_no, new_no = [], None, None, 0, 0
    for line in diff.split("\n"):
        if line.startswith("diff --git "):
            cur = {"path": "", "old_path": None, "status": "modified", "additions": 0, "deletions": 0,
                   "binary": False, "hunks": [], "cut": False, "_lines": 0}
            m = re.match(r'diff --git "?a/(.+?)"? "?b/(.+?)"?$', line)
            if m:
                cur["old_path"], cur["path"] = m.group(1), m.group(2)
            files.append(cur)
            hunk = None
            continue
        if cur is None:
            continue
        if line.startswith("new file mode"):
            cur["status"] = "added"
        elif line.startswith("deleted file mode"):
            cur["status"] = "deleted"
        elif line.startswith("rename from "):
            cur["status"], cur["old_path"] = "renamed", line[12:]
        elif line.startswith("rename to "):
            cur["path"] = line[10:]
        elif line.startswith("Binary files ") or line.startswith("GIT binary patch"):
            cur["binary"] = True
        elif line.startswith("+++ ") or line.startswith("--- "):
            if line.startswith("+++ b/"):
                cur["path"] = line[6:]
        elif line.startswith("@@"):
            m = HUNK_RE.match(line)
            if not m:
                continue
            old_no, new_no = int(m.group(1)), int(m.group(3))
            hunk = {"header": line, "old_start": old_no, "new_start": new_no, "lines": []}
            cur["hunks"].append(hunk)
        elif hunk is not None and line[:1] in (" ", "+", "-"):
            t = line[0]
            if t == "+":
                cur["additions"] += 1
            elif t == "-":
                cur["deletions"] += 1
            cur["_lines"] += 1
            if cur["_lines"] > MAX_FILE_LINES:
                cur["cut"] = True
                if t == " ":
                    old_no += 1
                    new_no += 1
                elif t == "+":
                    new_no += 1
                else:
                    old_no += 1
                continue
            hunk["lines"].append({"t": t, "old": old_no if t != "+" else None, "new": new_no if t != "-" else None,
                                  "text": line[1:]})
            if t != "+":
                old_no += 1
            if t != "-":
                new_no += 1
    for f in files:
        f.pop("_lines", None)
        if f["old_path"] == f["path"]:
            f["old_path"] = None
    return files


def changes(base=None):
    """{root, base, branch, files, branches}: the working tree against HEAD (untracked files as added), or against
    where it left `base`."""
    root = repo_root()
    branch = git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    has_head = git("rev-parse", "--verify", "-q", "HEAD").returncode == 0
    against = "HEAD" if has_head else None
    if base:
        if base.startswith("-") or not re.match(r"^[\w./@^~-]{1,200}$", base):
            raise ChangesError("that isn't a branch or commit name")
        merge_base = git("merge-base", base, "HEAD")
        if merge_base.returncode != 0:
            raise ChangesError(f"no branch or commit {base!r} shares history with this one")
        against = merge_base.stdout.strip()
    args = ["diff", "--no-color", "--no-ext-diff", "-M", "--unified=3"]
    only = ["--", ".", ":(exclude).nanocode"]            # nanocode's own files aren't the project's changes
    diff = git(*args, against, *only) if against else git(*args, "--cached", *only)
    if diff.returncode != 0:
        raise ChangesError(diff.stderr.strip()[:300] or "git diff failed")
    files = parse(diff.stdout)
    untracked = git("ls-files", "--others", "--exclude-standard", "-z").stdout.split("\0")
    for path in [p for p in untracked if p and not p.startswith(".nanocode/")][:MAX_FILES]:
        full = os.path.join(root, path)
        try:
            with open(full, "rb") as fh:
                raw = fh.read(2_000_000)
        except OSError:
            continue
        entry = {"path": path, "old_path": None, "status": "added", "additions": 0, "deletions": 0,
                 "binary": b"\0" in raw[:8000], "hunks": [], "cut": False, "untracked": True}
        if not entry["binary"]:
            lines = raw.decode("utf-8", "replace").split("\n")
            if lines and lines[-1] == "":
                lines.pop()
            entry["additions"] = len(lines)
            entry["cut"] = len(lines) > MAX_FILE_LINES
            entry["hunks"] = [{"header": f"@@ -0,0 +1,{len(lines)} @@", "old_start": 0, "new_start": 1,
                               "lines": [{"t": "+", "old": None, "new": i + 1, "text": t}
                                         for i, t in enumerate(lines[:MAX_FILE_LINES])]}] if lines else []
        files.append(entry)
    return {"root": root, "base": base or None, "against": against, "branch": branch, "files": files[:MAX_FILES],
            "more_files": max(0, len(files) - MAX_FILES), "branches": branches(),
            "additions": sum(f["additions"] for f in files), "deletions": sum(f["deletions"] for f in files)}

