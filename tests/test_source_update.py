import io
from pathlib import Path
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from urllib.error import HTTPError
from unittest.mock import patch

from eye_care.source_update import WEB, SourceUpdateService, UpdateError, github_asset, source_name
from scripts.release import publish_source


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


class PublishProgressTests(unittest.TestCase):
    def test_watch_disconnect_reconnects_to_same_run_without_dispatching_again(self):
        commit = "a" * 40
        url = f"https://github.com/{publish_source.REPO}/actions/runs/42"
        output = io.StringIO()
        with (
            patch.object(publish_source, "git", side_effect=["", "main", commit, commit + "\trefs/heads/main"]),
            patch.object(publish_source, "gh",
                         side_effect=[None, url, '{"status":"in_progress"}']) as github,
            patch.object(publish_source.time, "sleep"),
            patch.object(publish_source.subprocess, "run",
                         side_effect=[subprocess.CalledProcessError(1, "gh"), None]) as watch,
            redirect_stdout(output),
        ):
            publish_source.publish("1.4.2")
        self.assertEqual([command.args[0][3] for command in watch.call_args_list], ["42", "42"])
        self.assertEqual([command.args[0] for command in github.call_args_list], ["api", "workflow", "api"])
        self.assertIn("v1.4.2 已发布", output.getvalue())

    def test_existing_release_is_rejected_before_dispatch(self):
        commit = "a" * 40
        with (
            patch.object(publish_source, "git", side_effect=["", "main", commit, commit + "\trefs/heads/main"]),
            patch.object(publish_source, "gh", return_value='{"tag_name":"v1.4.1"}') as github,
            redirect_stdout(io.StringIO()),
        ):
            with self.assertRaisesRegex(ValueError, "v1.4.1 已发布"):
                publish_source.publish("1.4.1")
        github.assert_called_once()
