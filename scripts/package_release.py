"""Package the public source allowlist, including root .kiro and source evidence."""
import hashlib
import json
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIRECTORIES = ("src", "server", "seed", "tests", "scripts", "docs", "public", ".kiro", ".github")
FILES = ("README.md", "LICENSE", "Dockerfile", "render.yaml", "package.json", "package-lock.json",
         "index.html", "tsconfig.json", "vite.config.ts", ".gitignore", ".dockerignore")
SECRET = re.compile(rb"AIza[0-9A-Za-z_-]{30,}|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}")


def main():
    paths = [ROOT / name for name in FILES]
    for directory in DIRECTORIES:
        paths.extend(p for p in (ROOT / directory).rglob("*") if p.is_file()
                     and "__pycache__" not in p.parts and p.suffix not in (".pyc", ".log"))
    paths = sorted(set(paths))
    for path in paths:
        if path.is_symlink():
            raise SystemExit("Refusing symlink: " + str(path.relative_to(ROOT)))
        if path.suffix not in (".png", ".pdf") and SECRET.search(path.read_bytes()):
            raise SystemExit("Potential secret in " + str(path.relative_to(ROOT)))
    out = ROOT / "release"
    out.mkdir(exist_ok=True)
    destination = out / "revenant-source.zip"
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in paths:
            archive.write(path, "revenant/" + path.relative_to(ROOT).as_posix())
    sha = hashlib.sha256(destination.read_bytes()).hexdigest()
    manifest = {"file": destination.name, "sha256": sha, "files": len(paths),
                "bytes": destination.stat().st_size, "includes_kiro": True,
                "excluded": ["internal", "submission", "release", ".cache", "credentials", "node_modules", "dist", "local hook logs"]}
    (out / "source-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest))


if __name__ == "__main__":
    main()
