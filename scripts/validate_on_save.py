import datetime
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.join(ROOT, ".kiro", "hooks", "validate.log")


def find_path(obj):
    if isinstance(obj, dict):
        for key in ("file_path", "filePath", "path", "file"):
            if isinstance(obj.get(key), str):
                return obj[key]
        for v in obj.values():
            found = find_path(v)
            if found:
                return found
    return None


def check(path):
    rel = os.path.relpath(path, ROOT) if os.path.isabs(path) else path
    if rel.startswith(".."):
        return "skipped (outside project)"
    full = os.path.join(ROOT, rel)
    if rel.endswith(".py"):
        with open(full, encoding="utf-8") as fh:
            compile(fh.read(), full, "exec")
        return "python syntax ok"
    if rel.endswith(".json"):
        with open(full, encoding="utf-8") as fh:
            json.load(fh)
        return "json parses"
    if rel.endswith((".ts", ".tsx")):
        r = subprocess.run(["npx", "tsc", "--noEmit"], cwd=ROOT, capture_output=True, text=True, timeout=120)
        if r.returncode:
            raise RuntimeError("tsc failed: " + r.stdout[-400:])
        return "tsc --noEmit ok"
    return "no check for this file type"


def main():
    try:
        event = json.load(sys.stdin)
    except ValueError:
        event = {}
    path = find_path(event)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not path:
        line = "%s no file path in event (keys: %s)" % (stamp, sorted(event) if isinstance(event, dict) else "n/a")
        code = 0
    else:
        try:
            line = "%s %s: %s" % (stamp, path, check(path))
            code = 0
        except Exception as e:
            line = "%s %s: FAILED %s" % (stamp, path, str(e)[:400])
            code = 1
    with open(LOG, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())
