import hashlib, io, json, os, subprocess, sys, tarfile, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from termax import backup as backup_mod
from termax.browser import TransferError, transfer

ROOT = Path(__file__).resolve().parents[1]

def make_archive(path, files, manifest_extra=None, manifest_bytes=None):
    entries = []
    with tarfile.open(path, "w:gz") as tf:
        for rel, data in files.items():
            info = tarfile.TarInfo("payload/" + rel); info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
            entries.append({"path": rel, "sha256": hashlib.sha256(data).hexdigest(),
                            "size": len(data), "mode": 0o600})
        raw = manifest_bytes if manifest_bytes is not None else json.dumps(
            {"schema": 1, "files": entries, **(manifest_extra or {})}).encode()
        info = tarfile.TarInfo("manifest.json"); info.size = len(raw)
        tf.addfile(info, io.BytesIO(raw))

class ArchiveLimitTests(unittest.TestCase):
    def test_oversized_manifest_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            arc = Path(d) / "a.tar.gz"
            make_archive(arc, {".zshrc": b"x"}, manifest_bytes=b" " * (backup_mod.MAX_MANIFEST_BYTES + 1))
            with self.assertRaises(ValueError):
                backup_mod.load(arc)

    def test_aggregate_limit_rejected_before_extraction(self):
        with tempfile.TemporaryDirectory() as d:
            arc = Path(d) / "a.tar.gz"
            make_archive(arc, {".zshrc": b"x" * 100, ".p10k.zsh": b"y" * 100})
            with mock.patch.object(backup_mod, "MAX_TOTAL_BYTES", 150):
                with self.assertRaises(ValueError):
                    backup_mod.load(arc)

    def test_traversal_and_unlisted_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            arc = Path(d) / "a.tar.gz"
            make_archive(arc, {"../evil": b"x"})
            with self.assertRaises(ValueError):
                backup_mod.load(arc)

    def test_rollback_snapshot_restores_via_normal_load(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            (home / ".zshrc").write_text("old\n")
            arc = home / "new.tar.gz"
            make_archive(arc, {".zshrc": b"new\n"})
            args = SimpleNamespace(archive=str(arc), apply=True, confirmed=True)
            with mock.patch.object(Path, "home", return_value=home):
                self.assertEqual(backup_mod.restore(args), 0)
            self.assertEqual((home / ".zshrc").read_text(), "new\n")
            snapshots = list(home.glob(".termax-rollback-*.tar.gz"))
            self.assertEqual(len(snapshots), 1)
            payload = backup_mod.load(snapshots[0])  # normal restore path
            self.assertEqual(payload[".zshrc"][0], b"old\n")

class TransferTests(unittest.TestCase):
    def test_partial_transfer_reports_completed_failed_remaining(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d) / "src", Path(d) / "dst"
            src.mkdir(); dst.mkdir()
            (src / "a.txt").write_text("a"); (src / "c.txt").write_text("c")
            with self.assertRaises(TransferError) as ctx:
                transfer([src / "a.txt", src / "missing.txt", src / "c.txt"], dst)
            err = ctx.exception
            self.assertEqual(len(err.completed), 1)
            self.assertEqual(len(err.remaining), 1)
            self.assertIn("1 completed", str(err))
            self.assertTrue((dst / "a.txt").exists())
            self.assertFalse((dst / "c.txt").exists())

class InstallerRollbackTests(unittest.TestCase):
    def test_launcher_failure_restores_previous_install(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            app = home / ".local/share/termax"; app.mkdir(parents=True)
            (app / "VERSION").write_text("0.1.0\n")
            bin_dir = home / ".local/bin"; bin_dir.mkdir(parents=True)
            (bin_dir / "termax").write_text("old launcher\n")
            (bin_dir / "tx").mkdir()  # os.replace onto a directory fails
            (bin_dir / "tx" / "keep").write_text("x")
            env = os.environ.copy(); env["HOME"] = str(home)
            r = subprocess.run([sys.executable, str(ROOT / "install.py"), "--apply"],
                               cwd=ROOT, env=env, text=True, capture_output=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertEqual((app / "VERSION").read_text(), "0.1.0\n")
            self.assertEqual((bin_dir / "termax").read_text(), "old launcher\n")

if __name__ == "__main__":
    unittest.main()
