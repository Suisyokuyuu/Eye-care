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
    def test_combined_build_publishes_matching_packages_and_reminds_about_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp).resolve() / "dist"
            output = io.StringIO()
            version = "1.4.2"
            source_name = f"EyE-Care-{version}-source.zip"
            windows_name = f"EyE-Care-{version}-Windows-x64.zip"
            checksum_name = windows_name + ".sha256"
            manifest = {"files": {"main.py": "same-app-file"}}

            def source_build(requested_version, *, output_dir):
                self.assertEqual(requested_version, version)
                output_dir.mkdir(parents=True)
                path = output_dir / source_name
                with zipfile.ZipFile(path, "w") as bundle:
                    bundle.writestr("source-manifest.json", json.dumps(manifest))
                return path

            def windows_build(requested_version, *, output_dir):
                self.assertEqual(requested_version, version)
                path = output_dir / windows_name
                with zipfile.ZipFile(path, "w") as bundle:
                    bundle.writestr(f"EyE Care/versions/{version}/source-manifest.json", json.dumps(manifest))
                (output_dir / checksum_name).write_text("fixture", encoding="ascii")
                return path

            with (
                patch.object(portable_release, "DIST", dist),
                patch.object(portable_release, "build_source", side_effect=source_build),
                patch.object(portable_release, "build_windows", side_effect=windows_build),
                redirect_stdout(output),
            ):
                path = portable_release.build_release(version)
            self.assertEqual(path, dist / f"v{version}")
            self.assertEqual({file.name for file in path.iterdir()}, {source_name, windows_name, checksum_name})
            self.assertEqual(list(dist.iterdir()), [path])
            self.assertIn(f"标签使用 v{version}", output.getvalue())
            self.assertIn("同一个 GitHub Release", output.getvalue())

    def test_windows_build_outputs_zip_and_checksum_with_or_without_runtime_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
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
                patch.object(portable_release, "fingerprint", return_value=runtime),
                patch.object(portable_release, "collect_source", side_effect=collect),
                patch.object(portable_release, "_install_runtime", side_effect=install) as install_runtime,
                patch.object(portable_release.subprocess, "run", side_effect=compile_launcher),
                patch.object(portable_release, "verify_startup") as verify_startup,
                patch.dict(os.environ, {"WINDIR": str(root / "Windows")}),
                redirect_stdout(io.StringIO()),
            ):
                result = build_windows("1.4.1")
                checksum = result.with_name(result.name + ".sha256")
                self.assertEqual(set(dist.iterdir()), {result, checksum})
                with zipfile.ZipFile(result) as bundle:
                    self.assertEqual(bundle.read(f"EyE Care/runtime/{runtime}/pythonw.exe"), b"assembled runtime")
                runtime_archives.mkdir()
                archive = runtime_archives / portable_release.runtime_name(runtime)
                with zipfile.ZipFile(archive, "w") as bundle:
                    bundle.writestr("pythonw.exe", b"cached runtime")
                self.assertEqual(build_windows("1.4.1"), result)

            self.assertEqual(result, dist / "EyE-Care-1.4.1-Windows-x64.zip")
            self.assertEqual(set(dist.iterdir()), {result, checksum, runtime_archives})
            self.assertEqual(set(dist.rglob("*.zip")), {archive, result})
            with zipfile.ZipFile(result) as bundle:
                self.assertIn("EyE Care/EyE Care.exe", bundle.namelist())
                self.assertIn("EyE Care/update-manifest.json", bundle.namelist())
                self.assertEqual(bundle.read(f"EyE Care/runtime/{runtime}/pythonw.exe"), b"cached runtime")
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
