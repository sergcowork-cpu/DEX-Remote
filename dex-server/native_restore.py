"""Verify a trusted local native backup before touching the installation."""
import hashlib
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tarfile
import tempfile

BASE = Path("/opt/dex-remote")
PARTS = ("bin", "data", "access_manager.py", "server.env")
UNITS = ("dex-remote-access", "dex-remote-hbbs", "dex-remote-hbbr")


def unpack(path, destination=None):
    expected = Path(str(path) + ".sha256").read_text().split()[0]
    with open(path, "rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != expected:
            raise ValueError("Checksum mismatch")
        source.seek(0)
        required = {"bin/hbbs", "bin/hbbr", "access_manager.py", "server.env",
                    "data/id_ed25519", "data/id_ed25519.pub", "data/dex-access.sqlite3"}
        seen = set()
        with tarfile.open(fileobj=source, mode="r:gz") as archive:
            for entry in archive:
                name = PurePosixPath(entry.name)
                if (not name.parts or name.parts[0] not in PARTS or ".." in name.parts
                        or name in seen or not (entry.isfile() or entry.isdir())):
                    raise ValueError("Unsafe archive entry")
                seen.add(name)
                if entry.isfile() and entry.size:
                    required.discard(str(name))
            if required:
                raise ValueError("Incomplete backup")
            if destination:
                archive.extractall(destination, filter="data")


def services(action):
    subprocess.run(["systemctl", action, *UNITS], check=True)


def restore(path):
    with tempfile.TemporaryDirectory(dir=BASE) as folder:
        stage = Path(folder)
        unpack(path, stage)
        os.chmod(stage / "bin", 0o755)
        for binary in ("hbbs", "hbbr"):
            os.chmod(stage / "bin" / binary, 0o755)
        os.chmod(stage / "server.env", 0o600)
        os.chmod(stage / "access_manager.py", 0o644)
        os.chmod(stage / "data", 0o700)
        for item in [stage / "data", *(stage / "data").rglob("*")]:
            shutil.chown(item, "dex-remote", "dex-remote")
        previous = Path(tempfile.mkdtemp(prefix="before-restore-", dir=BASE / "backups"))
        print("Previous installation:", previous, flush=True)
        try:
            services("stop")
            for part in PARTS:
                (BASE / part).rename(previous / part)
                (stage / part).rename(BASE / part)
            services("start")
            subprocess.run(["bash", str(Path(__file__).with_name("native-ops.sh")), "status"], check=True)
        except BaseException:
            services("stop")
            for part in PARTS:
                if (previous / part).exists():
                    if (BASE / part).exists():
                        (BASE / part).rename(stage / part)
                    (previous / part).rename(BASE / part)
            services("start")
            raise


if __name__ == "__main__":
    action, archive_path = sys.argv[1:]
    if action == "verify":
        unpack(archive_path)
    elif action == "restore":
        restore(archive_path)
    else:
        sys.exit("Unknown action")
    print("OK")
