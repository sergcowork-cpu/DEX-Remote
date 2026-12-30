"""Assemble the user download and verify the actual Actions ZIP."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import zipfile

from dex_build_plan import COMPONENTS

PACKAGES = {
    "windows": ("Windows", "DEX_Remote.exe"),
    "server": ("Ubuntu", "DEX-Server-Ubuntu24.04-amd64.tar.gz"),
}
GUIDE = "Ubuntu/ИНСТРУКЦИЯ-УСТАНОВКИ.txt"
HANDOFF = "DEX_REMOTE_HANDOFF.txt"


def verify(read):
    for folder, package in PACKAGES.values():
        manifest = read(f"{folder}/SHA256SUMS.txt").decode("utf-8").split()
        payload = read(f"{folder}/{package}")
        if (not payload or len(manifest) != 2 or manifest[1] not in (package, "*" + package)
                or manifest[0] != hashlib.sha256(payload).hexdigest()):
            raise ValueError(f"Bad SHA256SUMS.txt for {package}")
    for path in (GUIDE, HANDOFF, "Windows/README-WINDOWS.txt"):
        if not read(path).decode("utf-8").strip():
            raise ValueError(f"Empty {path}")
    guide = read(GUIDE).decode("utf-8")
    if PACKAGES["server"][1] not in guide or "sha256sum -c" not in guide:
        raise ValueError("Invalid installation instructions")


def assemble(plan, current_run, root):
    version = plan["version"]
    notes = [f"DEX Remote {version} | Windows x64 и Ubuntu 24.04 amd64",
             "Экспериментальная сборка. Проверяйте SHA-256 перед запуском."]
    for name, (folder, package) in PACKAGES.items():
        item = plan["components"][name]
        source = plan if item["changed"] else item["previous"]
        run = current_run if item["changed"] else source["run_id"]
        subprocess.run(["gh", "run", "download", str(run), "--name",
                        COMPONENTS[name]["artifact"], "--dir", str(root / folder)], check=True)
        notes.append(f"{folder} {source.get('version') or '1.2'} | {source['source_commit']} | Actions {run}")
        expected = {package, "SHA256SUMS.txt"}
        if name == "windows":
            expected.add("README-WINDOWS.txt")
        if {p.name for p in (root / folder).iterdir()} != expected:
            raise ValueError(f"Unexpected {folder} files")
    notes.extend(["Windows/README-WINDOWS.txt", GUIDE,
                  "Для проверки используйте два ПК и отдельный тестовый сервер.",
                  "Проверьте ручной вход, доверие, PIN, UAC, трей и полный выход."])
    (root / HANDOFF).write_text("\n".join(notes) + "\n", encoding="utf-8")
    guide = Path("ci/dex_install_ru.txt").read_text(encoding="utf-8")
    (root / GUIDE).write_text(guide.replace("@VERSION@", version).replace(
        "@PACKAGE@", PACKAGES["server"][1]), encoding="utf-8")
    verify(lambda path: (root / path).read_bytes())


if __name__ == "__main__":
    if sys.argv[1] == "verify":
        with zipfile.ZipFile(sys.argv[2]) as archive:
            verify(archive.read)
    else:
        assemble(json.loads(Path(sys.argv[1]).read_text()), sys.argv[2], Path("delivery"))
