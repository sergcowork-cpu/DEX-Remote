import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import dex_bundle as bundle


class DeliveryTests(unittest.TestCase):
    def test_partial_builds(self):
        for changed in ("windows", "server"):
            with self.subTest(changed=changed), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "delivery"
                runs = {}

                def download(args, check):
                    folder = Path(args[-1])
                    folder.mkdir(parents=True)
                    runs[folder.name] = args[3]
                    name = next(p for d, p in bundle.PACKAGES.values() if d == folder.name)
                    data = name.encode()
                    (folder / name).write_bytes(data)
                    (folder / "SHA256SUMS.txt").write_text(hashlib.sha256(data).hexdigest() + "  " + name)
                    if folder.name == "Windows":
                        (folder / "README-WINDOWS.txt").write_text("Windows")

                previous = dict(source_commit="old", version="1.3", run_id="17")
                items = {k: dict(changed=k == changed, previous=previous) for k in bundle.PACKAGES}
                plan = dict(components=items, version="1.3.1", source_commit="new")
                with patch("dex_bundle.subprocess.run", side_effect=download):
                    bundle.assemble(plan, "18", root)
                self.assertEqual(runs, {d: "18" if k == changed else "17"
                                        for k, (d, _) in bundle.PACKAGES.items()})
                archive = root.parent / "release.zip"
                with ZipFile(archive, "w") as z:
                    for path in root.rglob("*"):
                        if path.is_file():
                            z.write(path, path.relative_to(root))
                with ZipFile(archive) as z:
                    bundle.verify(z.read)
                (root / "Windows/DEX_Remote.exe").write_bytes(b"corrupt")
                with self.assertRaises(ValueError):
                    bundle.verify(lambda p: (root / p).read_bytes())


if __name__ == "__main__":
    unittest.main()
