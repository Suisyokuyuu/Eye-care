from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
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
            for response, expected in (({"tag_name":"latest"}, False), (self.release("1.4.0"), False),
                                       (self.release("1.4.1"), True)):
                with patch.object(service, "_request_json", return_value=response):
                    self.assertEqual(service.check_update(force=True)["downloadable"], expected)


class PublishProgressTests(unittest.TestCase):
    def test_follows_the_run_returned_by_github_cli(self):
        commit = "a" * 40
        run_url = f"https://github.com/{publish_source.REPO}/actions/runs/42"
        output = io.StringIO()
        with (
            patch.object(publish_source, "git", side_effect=["", "main", commit, commit + "\trefs/heads/main"]),
            patch.object(publish_source, "gh", return_value=run_url) as dispatch,
            patch.object(publish_source.subprocess, "run") as watch,
            redirect_stdout(output),
        ):
            publish_source.publish("1.4.1")
        dispatch.assert_called_once()
        watch.assert_called_once_with(
            ["gh", "run", "watch", "42", "--repo", publish_source.REPO, "--exit-status", "--interval", "5"],
            cwd=publish_source.ROOT, check=True, timeout=1800,
        )
        self.assertIn(run_url, output.getvalue())
        self.assertIn("v1.4.1 已发布", output.getvalue())

    def test_prints_workflow_link_when_cli_does_not_return_a_run_url(self):
        commit = "a" * 40
        output = io.StringIO()
        with (
            patch.object(publish_source, "git", side_effect=["", "main", commit, commit + "\trefs/heads/main"]),
            patch.object(publish_source, "gh", return_value=""),
            patch.object(publish_source.subprocess, "run") as watch,
            redirect_stdout(output),
        ):
            publish_source.publish("1.4.1")
        watch.assert_not_called()
        self.assertIn(publish_source.WORKFLOW_URL, output.getvalue())
        self.assertNotIn("v1.4.1 已发布", output.getvalue())
