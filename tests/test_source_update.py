from pathlib import Path
import tempfile
import unittest
from urllib.error import HTTPError
from unittest.mock import patch

from eye_care.source_update import WEB, SourceUpdateService, UpdateError, github_asset, source_name


class SourceReleaseTests(unittest.TestCase):
    def release(self, version):
        tag = "v" + version
        name = source_name(version)
        return {"tag_name": tag, "draft": False, "prerelease": False, "assets": [{
            "name": name, "state": "uploaded", "size": 123, "digest": "sha256:" + "a"*64,
            "browser_download_url": f"{WEB}/download/{tag}/{name}"}]}

    def test_official_tag_and_digest_are_bound_to_the_download(self):
        meta = self.release("1.4.1")
        name = source_name("1.4.1")
        self.assertEqual(github_asset(meta, "v1.4.1", name)["asset_sha256"], "a"*64)
        for field, value in (("digest", ""), ("browser_download_url", f"{WEB}/download/v9.0.0/{name}")):
            bad = self.release("1.4.1")
            bad["assets"][0][field] = value
            with self.assertRaises(UpdateError):
                github_asset(bad, "v1.4.1", name)

    def test_stable_version_works_before_and_after_legacy_bridge(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = SourceUpdateService(install_dir=Path(tmp), data_dir=Path(tmp), current_version="1.4.0")
            for response, ok, downloadable in (
                ({"tag_name": "latest"}, False, False),
                (self.release("1.4.0"), True, False),
                (self.release("1.4.1"), True, True),
            ):
                with patch.object(service, "_request_json", return_value=response):
                    result = service.check_update(force=True)
                self.assertEqual(result["ok"], ok)
                self.assertEqual(result["downloadable"], downloadable)
                if not ok:
                    self.assertIn("latest 标签", result["error"])

    def test_missing_public_release_is_not_reported_as_current(self):
        service = SourceUpdateService(install_dir=Path("."), data_dir=Path("."), current_version="1.4.1")
        with patch.object(service, "_request_json", side_effect=HTTPError(WEB, 404, "Not Found", None, None)):
            result = service.check_update(force=True)
        self.assertFalse(result["ok"])
        self.assertIn("尚未公开稳定版", result["error"])

    def test_update_selects_source_asset_from_release_with_both_packages(self):
        service = SourceUpdateService(install_dir=Path("."), data_dir=Path("."), current_version="1.4.1")
        release = self.release("1.4.2")
        for name in ("EyE-Care-1.4.2-Windows-x64.zip.sha256", "EyE-Care-1.4.2-Windows-x64.zip"):
            release["assets"].insert(0, {
                "name": name, "state": "uploaded", "size": 123, "digest": "sha256:" + "b" * 64,
                "browser_download_url": f"{WEB}/download/v1.4.2/{name}",
            })
        with patch.object(service, "_request_json", return_value=release):
            result = service.check_update(force=True)
        self.assertTrue(result["downloadable"])
        self.assertEqual(result["latest"], "1.4.2")
        self.assertEqual(result["asset_name"], "EyE-Care-1.4.2-source.zip")
        self.assertEqual(result["asset_sha256"], "a" * 64)
