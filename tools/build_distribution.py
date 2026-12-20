#!/usr/bin/env python3
"""Build the complete, reproducible W4VE runtime using the standard library."""
import argparse
import ast
import gzip
import hashlib
import io
import json
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULES = ("terminalui.py", "w4ve.py", "runtime.py", "package.py", "piecesettings.py",
           "discover.py", "worker.py", "api.py", "rcon.py", "pluginhost.py", "identity.py", "pairing.py", "gameevents.py", "serviceprep.py", "sourceprep.py", "httpprobe.py", "community.py", "fixes.py", "report.py")
TREES = ("mcdr", "compat", "sdk", "docs")


def build(source, output, *, bridge=None, fabric_api=None):
    source, output = Path(source), Path(output)
    tree = ast.parse((source / "w4ve.py").read_text(encoding="utf-8"))
    version = next(ast.literal_eval(node.value) for node in tree.body
                   if isinstance(node, ast.Assign)
                   and any(isinstance(t, ast.Name) and t.id == "VERSION"
                           for t in node.targets))
    paths = [source / name for name in MODULES + ("install.py", "README.md", "LICENSE")]
    for name in TREES:
        paths.extend(p for p in (source / name).rglob("*") if p.is_file()
                     and not any(part in ("__pycache__", ".venv", ".git")
                                 for part in p.relative_to(source).parts)
                     and p.suffix not in (".pyc", ".pyo"))
    payload = {}
    for path in sorted(paths):
        if path.is_symlink():
            raise ValueError("distribution may not contain symlinks: %s" % path)
        relative = path.relative_to(source).as_posix()
        content = path.read_bytes()
        if path.suffix in (".py", ".sh", ".md"):
            content = content.replace(b"\r\n", b"\n")
        payload[relative] = content
    for name, supplied in (('w4ve-fabric-source.jar', bridge), ('fabric-api.jar', fabric_api)):
        if supplied is not None:
            supplied = Path(supplied)
            if not supplied.is_file() or supplied.is_symlink() or supplied.stat().st_size > 48 * 1024 * 1024:
                raise ValueError('invalid bundled source artifact')
            payload['lib/' + name] = supplied.read_bytes()
    manifest = {"schema": 1, "version": version,
                "files": {name: hashlib.sha256(data).hexdigest()
                          for name, data in payload.items()}}
    payload["distribution.json"] = (json.dumps(manifest, sort_keys=True, indent=2)
                                     + "\n").encode()
    output.mkdir(parents=True, exist_ok=True)
    target = output / ("w4ve-%s.tar.gz" % version)
    with target.open("wb") as raw:
        with gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode="w") as archive:
                for name, data in sorted(payload.items()):
                    item = tarfile.TarInfo("w4ve-%s/%s" % (version, name))
                    item.size = len(data)
                    item.mode = 0o755 if name.endswith(".sh") else 0o644
                    archive.addfile(item, io.BytesIO(data))
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    # Bytes, not text: on Windows write_text turns the newline into CRLF and
    # `sha256sum -c` on Linux then looks for a file whose name ends in \r.
    target.with_name(target.name + ".sha256").write_bytes(
        ("%s  %s\n" % (digest, target.name)).encode("utf-8"))
    # The downloaded installer can render bootstrap progress before the
    # archive arrives. Its UI is generated from the same canonical module.
    installer = payload['install.py'].decode('utf-8')
    installer = installer.replace('EMBEDDED_UI = None',
                                  'EMBEDDED_UI = ' + repr(payload['terminalui.py'].decode('utf-8')), 1)
    (output / 'install.py').write_text(installer, encoding='utf-8', newline='\n')
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "build" / "distribution")
    parser.add_argument('--bridge', type=Path, help='bundle a reviewed Fabric source jar')
    parser.add_argument('--fabric-api', type=Path, help='bundle a reviewed Fabric API jar')
    args = parser.parse_args()
    print(build(ROOT, args.out, bridge=args.bridge, fabric_api=args.fabric_api))
