"""Check staged git changes for secrets, fixture provenance and seed manifest provenance.

Reads only the staged blob for each added, copied, modified or renamed path
(`git show :<path>`). It never reads the working tree outside the repository
and never touches user directories such as ~/.ssh or ~/.aws.

Output names the file, line number and rule only. Matched text is never printed.

Exit codes: 0 clean, 1 findings, 2 git or usage error.
"""

import json
import re
import subprocess
import sys

# Rule id -> compiled pattern. Patterns target well-known credential formats.
SECRET_RULES = {
    "aws-access-key-id": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "google-api-key": re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),
    "private-key-block": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----"),
    "github-token": re.compile(r"\bgh[pousr]_[0-9A-Za-z]{36,}\b"),
    "generic-assignment": re.compile(
        r"(?i)\b(?:api[_-]?key|secret|token|password)\b\s*[:=]\s*[\"']?[0-9A-Za-z_\-]{24,}"
    ),
}

# Paths that must never be committed, checked by name only (content is not read).
FORBIDDEN_NAMES = re.compile(r"(^|/)(\.env(\..+)?|[^/]+\.(pem|key|p12|pfx))$")

FIXTURE_PREFIX = "tests/fixtures/"
SKIP_CONTENT_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf", ".tif", ".tiff", ".zip")


def git(*args, check=True):
    return subprocess.run(["git", *args], capture_output=True, check=check)


def staged_paths():
    out = git("diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR").stdout
    return [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]


def staged_blob(path):
    return git("show", ":" + path).stdout


def scan_content(path, data):
    findings = []
    if path.lower().endswith(SKIP_CONTENT_SUFFIXES) or b"\0" in data[:8000]:
        return findings
    text = data.decode("utf-8", "replace")
    for lineno, line in enumerate(text.splitlines(), start=1):
        for rule, pattern in SECRET_RULES.items():
            if pattern.search(line):
                findings.append(f"{path}:{lineno}: secret rule '{rule}' matched (text not shown)")
    return findings


def check_fixture(path, data):
    """Fixtures under tests/fixtures must be JSON that declares itself synthetic."""
    if not path.startswith(FIXTURE_PREFIX):
        return []
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return [f"{path}: fixture is not JSON, cannot verify synthetic provenance"]
    if not (isinstance(doc, dict) and doc.get("synthetic") is True):
        return [f"{path}: fixture lacks top-level \"synthetic\": true provenance marker"]
    return []


MANIFEST_PATH = "seed/manifest.json"
READING_FIELDS = ("model", "prompt_version", "read_utc")


def _obj(value):
    return value if isinstance(value, dict) else {}


def _present(value):
    """True for a non-blank string or a non-empty object or array."""
    if isinstance(value, str):
        return value.strip() != ""
    return isinstance(value, (dict, list)) and len(value) > 0


def check_manifest(path, data):
    """Reject a staged seed manifest that drops display-critical provenance.

    Required per edition: citation, source_url, crop_sha256, crop.sha256, crop.extent.
    Required per reading, earlier_reading and comparison check: model, prompt_version, read_utc.
    """
    if path != MANIFEST_PATH:
        return []
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return [f"{path}: manifest is not JSON, cannot verify provenance"]

    findings = []

    def require(where, obj, fields):
        for field in fields:
            if not _present(obj.get(field)):
                findings.append(f"{path}: {where}: missing or empty '{field}'")

    locations = _obj(doc).get("locations")
    if not isinstance(locations, list) or not locations:
        return [f"{path}: manifest has no locations array"]

    for loc in locations:
        loc = _obj(loc)
        loc_id = loc.get("id") if _present(loc.get("id")) else "?"
        editions = loc.get("editions")
        if not isinstance(editions, list) or not editions:
            findings.append(f"{path}: location {loc_id}: no editions array")
        for ed in editions if isinstance(editions, list) else []:
            ed = _obj(ed)
            where = f"location {loc_id} edition {ed.get('objectid', '?')}"
            require(where, ed, ("citation", "source_url", "crop_sha256"))
            require(where + " crop", _obj(ed.get("crop")), ("sha256", "extent"))
            if ed.get("reading") is not None:
                require(where + " reading", _obj(ed["reading"]), READING_FIELDS)
        reviews = loc.get("paired_reviews")
        for rev in reviews if isinstance(reviews, list) else []:
            rev = _obj(rev)
            where = f"location {loc_id} review {rev.get('detection_id', '?')}"
            require(where + " earlier_reading", _obj(rev.get("earlier_reading")), READING_FIELDS)
            checks = rev.get("checks")
            for index, check in enumerate(checks if isinstance(checks, list) else [], start=1):
                require(f"{where} check {index}", _obj(check), READING_FIELDS)
    return findings


def main():
    if git("rev-parse", "--is-inside-work-tree", check=False).returncode != 0:
        print("check_staged: not inside a git work tree", file=sys.stderr)
        return 2
    paths = staged_paths()
    if not paths:
        print("check_staged: no staged changes")
        return 0

    findings = []
    for path in paths:
        if FORBIDDEN_NAMES.search(path):
            findings.append(f"{path}: file name matches a forbidden secret pattern (content not read)")
            continue
        data = staged_blob(path)
        findings.extend(scan_content(path, data))
        findings.extend(check_fixture(path, data))
        findings.extend(check_manifest(path, data))

    if findings:
        print("check_staged: BLOCKED")
        for f in findings:
            print("  " + f)
        print(f"{len(findings)} finding(s) in {len(paths)} staged path(s). Unstage the file or remove the value, then retry.")
        return 1
    print(f"check_staged: {len(paths)} staged path(s) clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
