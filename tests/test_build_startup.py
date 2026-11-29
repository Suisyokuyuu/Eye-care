from __future__ import annotations
import hashlib
import io
import json
import os
import subprocess
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts.release import portable_release
from scripts.release.portable_release import build_windows
from scripts.release.check_packaged_startup import verify_startup


class DownloadResponse(io.BytesIO):
    def __init__(self, data: bytes):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}


class BuildDownloadTests(unittest.TestCase):
    data = b"x" * (512 * 1024)
    file = "dependency-1.0-py3-none-any.whl"

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cache = self.root / "build" / "portable-downloads"
        self.item = {
            "file": self.file,
            "url": portable_release.PYPI_FILES + "ab/cd/" + self.file,
            "sha256": hashlib.sha256(self.data).hexdigest(),
        }
        root_patch = patch.object(portable_release, "ROOT", self.root)
        root_patch.start()
        self.addCleanup(root_patch.stop)

    def test_mirror_download_reports_bytes_and_reuses_verified_cache(self):
        output = io.StringIO()
        with (
            patch.object(portable_release, "urlopen", return_value=DownloadResponse(self.data)) as open_url,
            redirect_stdout(output),
        ):
            self.assertEqual(portable_release.downloaded(self.item).read_bytes(), self.data)
            self.assertEqual(portable_release.downloaded(self.item).read_bytes(), self.data)
        open_url.assert_called_once_with(portable_release.ALIYUN_PYPI_FILES + "ab/cd/" + self.file, timeout=30)
        for status in ("阿里云", "（50%）", "（100%）", "校验 SHA-256", "使用已校验的缓存"):
            self.assertIn(status, output.getvalue())

    def test_mirror_timeout_or_checksum_error_falls_back_to_official_source(self):
        for failure in (TimeoutError("timeout"), DownloadResponse(b"wrong data")):
            with self.subTest(failure=type(failure).__name__):
                output = io.StringIO()
                with (
                    patch.object(portable_release, "urlopen",
                                 side_effect=[failure, DownloadResponse(self.data)]) as open_url,
                    redirect_stdout(output),
                ):
                    path = portable_release.downloaded(self.item)
                self.assertEqual(path.read_bytes(), self.data)
                self.assertEqual(open_url.call_args.args[0], self.item["url"])
                self.assertIn("改用官方源", output.getvalue())
                self.assertEqual(list(self.cache.glob("*.download")), [])
                path.unlink()

    def test_python_embed_uses_its_locked_address(self):
        item = dict(self.item, file="python-embed.zip", url="https://www.python.org/ftp/python/python-embed.zip")
        with (
            patch.object(portable_release, "urlopen", return_value=DownloadResponse(self.data)) as open_url,
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(portable_release.downloaded(item).read_bytes(), self.data)
        open_url.assert_called_once_with(item["url"], timeout=30)


class BuildStartupTests(unittest.TestCase):
    def test_windows_build_only_outputs_versioned_application_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / "outputs"
            dist = root / "dist"
            runtime_archives = dist / "source-releases"
            runtime = "a" * 16

            def collect(app, version, *, public_root):
                app.mkdir(parents=True)
                (app / "main.py").write_text("# fixture", encoding="utf-8")

            def install(libs, runtime_id):
                libs.mkdir(parents=True)
                (libs / "pythonw.exe").write_bytes(b"assembled runtime")

            def compile_launcher(args, *, check):
                output_arg = next(arg for arg in args if arg.startswith("/out:"))
                Path(output_arg.removeprefix("/out:")).write_bytes(b"launcher")

            with (
                patch.object(portable_release, "DIST", dist),
                patch.object(portable_release, "OUT", runtime_archives),
                patch.object(portable_release, "WINDOWS_OUTPUT", output),
                patch.object(portable_release, "fingerprint", return_value=runtime),
                patch.object(portable_release, "collect_source", side_effect=collect),
                patch.object(portable_release, "_install_runtime", side_effect=install) as install_runtime,
                patch.object(portable_release.subprocess, "run", side_effect=compile_launcher),
                patch.object(portable_release, "verify_startup") as verify_startup,
                patch.dict(os.environ, {"WINDIR": str(root / "Windows")}),
                redirect_stdout(io.StringIO()),
            ):
                first = build_windows("1.4.1")
                self.assertEqual(list(dist.iterdir()), [])
                runtime_archives.mkdir()
                archive = runtime_archives / portable_release.runtime_name(runtime)
                with zipfile.ZipFile(archive, "w") as bundle:
                    bundle.writestr("pythonw.exe", b"cached runtime")
                second = build_windows("1.4.1")

            self.assertEqual(first, output / "EyE-Care-1.4.1-Windows-x64")
            self.assertEqual(second, output / "EyE-Care-1.4.1-Windows-x64-2")
            self.assertEqual(set(output.iterdir()), {first, second})
            self.assertEqual(list(dist.rglob("*.zip")), [archive])
            self.assertEqual(list(root.rglob("*.sha256")), [])
            for folder in (first, second):
                self.assertTrue((folder / "EyE Care.exe").is_file())
                self.assertTrue((folder / "update-manifest.json").is_file())
            self.assertEqual((first / "runtime" / runtime / "pythonw.exe").read_bytes(), b"assembled runtime")
            self.assertEqual((second / "runtime" / runtime / "pythonw.exe").read_bytes(), b"cached runtime")
            install_runtime.assert_called_once()
            self.assertEqual(verify_startup.call_count, 2)

    def test_failed_windows_build_leaves_previous_package_and_live_data_intact(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "dist/EyE Care/user_data"
            data.mkdir(parents=True)
            history = data / "record.json"
            history.write_text('{"seconds":42}')
            previous = root / "dist/EyE-Care-1.4.0-Windows-x64.zip"
            previous.write_bytes(b"last good package")
            with patch("scripts.release.portable_release.DIST", root / "dist"), patch(
                    "scripts.release.portable_release.collect_source", side_effect=RuntimeError("simulated failure")):
                with self.assertRaises(RuntimeError):
                    build_windows("1.4.0")
            self.assertEqual(previous.read_bytes(), b"last good package")
            self.assertEqual(json.loads(history.read_text()), {"seconds":42})

    def test_source_or_wrong_executable_report_cannot_pass_release_gate(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root / "package"
            package.mkdir()
            (package / "EyE Care.exe").write_bytes(b"fixture")
            for index, frozen in enumerate((False, True)):
                report_dir = root / f"report-{index}"
                def launch(*args, **kwargs):
                    (report_dir / "startup_check.json").write_text(json.dumps({
                        "ok": True, "frozen": frozen, "executable": "wrong.exe",
                        "main_window": True, "notion_panel": True,
                    }), encoding="utf-8")
                    return SimpleNamespace(wait=lambda timeout: 0)
                with patch("scripts.release.check_packaged_startup.subprocess.Popen", side_effect=launch):
                    with self.assertRaises(RuntimeError):
                        verify_startup(package, report_dir)


if __name__ == "__main__":
    unittest.main()
