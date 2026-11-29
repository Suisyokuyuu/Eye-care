"""Maintainer BAT and GitHub Actions share the same release packaging commands."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import zipfile

from .portable_release import (ROOT, OUT, VERSION, build_runtime, build_source,
                               fingerprint, runtime_name, sha)
from eye_care.source_update import BOOT, REPO, github_asset, tree_manifest


WORKFLOW = "source-release.yml"
WORKFLOW_URL = f"https://github.com/{REPO}/actions/workflows/{WORKFLOW}"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True, encoding="utf-8", timeout=60).strip()


def gh(*args, optional=False, timeout=60):
    cmd = ["gh", *args]
    result = subprocess.run(cmd, cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace",
                            timeout=timeout)
    if result.returncode:
        message = result.stderr.strip()
        if optional and ("HTTP 404" in message or "release not found" in message.lower()):
            return None
        raise RuntimeError(message or "GitHub 命令失败")
    return result.stdout.strip()


def check_version(version):
    if not VERSION.fullmatch(version):
        raise ValueError("版本号请使用三段数字，例如 1.4.1")


def suggested_version(current):
    latest = gh("api", f"repos/{REPO}/releases/latest", optional=True, timeout=60)
    version = str(json.loads(latest)["tag_name"]).removeprefix("v") if latest else ""
    if VERSION.fullmatch(version):
        major, minor, patch = map(int, version.split("."))
        return ".".join(map(str, max((major, minor, patch + 1), tuple(map(int, current.split("."))))))
    return current


def _watch_run(run_id):
    deadline = time.monotonic() + 1800
    for attempt in range(3):
        remaining = max(0, round(deadline - time.monotonic()))
        if not remaining:
            break
        try:
            subprocess.run(["gh", "run", "watch", run_id, "--repo", REPO, "--exit-status", "--interval", "5"],
                           cwd=ROOT, check=True, timeout=remaining)
            return "success"
        except subprocess.CalledProcessError:
            try:
                result = json.loads(gh("api", f"repos/{REPO}/actions/runs/{run_id}", timeout=15))
                if result.get("status") == "completed":
                    return result.get("conclusion")
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                pass
            if attempt < 2:
                print("终端读取进度中断，5 秒后重连同一个后台任务…", flush=True)
                time.sleep(5)
        except (OSError, subprocess.TimeoutExpired):
            break
    return None


def publish(version):
    check_version(version)
    print("检查本地待发布的提交…", flush=True)
    if git("status", "--porcelain"):
        raise ValueError("请先提交并推送要发布的修改，然后重新选择发布。")
    branch = git("branch", "--show-current")
    commit = git("rev-parse", "HEAD")
    print(f"核对 GitHub 分支 {branch} 的提交 {commit[:12]}…", flush=True)
    ref = git("ls-remote", "--heads", f"https://github.com/{REPO}.git", "refs/heads/"+branch)
    if not branch or not ref or ref.split()[0] != commit:
        raise ValueError("这个提交尚未推到 GitHub 对应分支，请先推送。")
    if gh("api", f"repos/{REPO}/releases/tags/v{version}", optional=True) is not None:
        raise ValueError(f"v{version} 已发布，请输入更高的版本号。")
    print(f"向 GitHub Actions 提交 v{version} 发布任务…", flush=True)
    out = gh("workflow", "run", WORKFLOW, "--repo", REPO, "--ref", branch,
             "-f", "version="+version, "-f", "commit="+commit, timeout=60)
    match = re.search(rf"https://github\.com/{re.escape(REPO)}/actions/runs/(\d+)", out, re.IGNORECASE)
    if not match:
        print(out or "已提交发布任务。", flush=True)
        print(f"发布任务列表及日志：{WORKFLOW_URL}", flush=True)
        return
    run_url = match[0]
    print(f"本次后台任务及完整日志：{run_url}", flush=True)
    print("正在跟随 GitHub Actions 的任务进度…", flush=True)
    conclusion = _watch_run(match[1])
    if conclusion == "success":
        print(f"v{version} 已发布：https://github.com/{REPO}/releases/tag/v{version}", flush=True)
    elif conclusion:
        raise RuntimeError(f"GitHub 返回后台结果 {conclusion}。完整日志：{run_url}")
    else:
        print(f"任务已提交，请在 GitHub 查看最终状态：{run_url}", flush=True)


def check_candidate(source, runtime_zip, version):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        app = root / "versions" / version
        libs = root / "runtime" / fingerprint()
        with zipfile.ZipFile(source) as z:
            z.extractall(app)
        tree_manifest(app, version)
        with zipfile.ZipFile(runtime_zip) as z:
            z.extractall(libs)
        data = root / "sample-data"
        data.mkdir()
        (data/"config.json").write_text('{"show_onboarding":false,"notion_sync_daily":false,"notion_sync_on_startup":false}')
        probe = subprocess.run([str(libs/"pythonw.exe"), "-I", "-B", "-c", BOOT, str(app/"main.py"),
                                "--startup-check", "--data-dir", str(data)], cwd=root, timeout=60,
                               env={**os.environ, "QT_QPA_PLATFORM":"offscreen", "QT_QUICK_BACKEND":"software"})
        report = json.loads((data / "startup_check.json").read_text("utf-8"))
        if (probe.returncode or not report.get("ok") or report.get("app_version") != version or
                Path(report["source_root"]).resolve() != app.resolve() or
                Path(report["executable"]).resolve() != (libs/"pythonw.exe").resolve()):
            raise ValueError("新版源码和便携运行库启动检查失败")


def ci_release(version, commit):
    check_version(version)
    if not re.fullmatch("[0-9a-f]{40}", commit) or git("rev-parse","HEAD") != commit:
        raise ValueError("发布提交与所选源码不一致")
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("GITHUB_REPOSITORY", "").lower() != REPO.lower():
        raise ValueError("正式发布由本项目的 GitHub Actions 执行")
    tag = "v" + version
    print(f"检查版本和标签：{tag}，提交 {commit[:12]}…", flush=True)
    if gh("api", f"repos/{REPO}/releases/tags/{tag}", optional=True) is not None:
        raise ValueError("这个正式版本已经发布")
    latest = gh("api", f"repos/{REPO}/releases/latest", optional=True)
    if latest:
        latest_tag = json.loads(latest)["tag_name"].removeprefix("v")
        if VERSION.fullmatch(latest_tag) and tuple(map(int,version.split("."))) <= tuple(map(int,latest_tag.split("."))):
            raise ValueError("正式版本号必须高于当前稳定版")
    existing = git("ls-remote", "--tags", "origin", "refs/tags/"+tag, "refs/tags/"+tag+"^{}")
    if existing and existing.splitlines()[-1].split()[0] != commit:
        raise ValueError("GitHub 上的同名标签已经指向其他提交")
    source = build_source(version)
    key = fingerprint()
    rtag = "runtime-" + key
    runtime = OUT / runtime_name(key)
    print(f"查找便携运行库：{key}…", flush=True)
    rmeta = gh("api", f"repos/{REPO}/releases/tags/{rtag}", optional=True)
    if rmeta:
        expected = github_asset(json.loads(rmeta), rtag, runtime.name)["asset_sha256"]
        if not runtime.is_file() or sha(runtime) != expected:
            print("从 GitHub 下载已发布的便携运行库…", flush=True)
            gh("release", "download", rtag, "--repo", REPO, "--pattern", runtime.name, "--dir", str(OUT),
               "--clobber", timeout=900)
        if sha(runtime) != expected:
            raise ValueError("已发布的运行库校验失败")
    else:
        print("制作新版便携运行库…", flush=True)
        build_runtime()
    print("验证源码包与便携运行库能否一起启动…", flush=True)
    check_candidate(source, runtime, version)
    if not rmeta:
        print("上传便携运行库…", flush=True)
        gh("release", "create", rtag, str(runtime), "--repo", REPO, "--target", commit, "--prerelease",
           "--latest=false", "--title", "Windows 运行库 "+key, "--notes", "由 EyE Care 在需要时自动下载。",
           timeout=900)
    print(f"上传源码更新包并发布 {tag}…", flush=True)
    gh("release", "create", tag, str(source), "--repo", REPO, "--target", commit, "--latest",
       "--title", "EyE Care "+tag, "--generate-notes", timeout=120)
    print(f"https://github.com/{REPO}/releases/tag/{tag}")


def main():
    parser = argparse.ArgumentParser(description="在 GitHub Actions 中构建和发布 EyE Care 稳定版")
    parser.add_argument("version")
    parser.add_argument("commit")
    args = parser.parse_args()
    ci_release(args.version, args.commit)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print("发布未完成：", exc, file=sys.stderr)
        raise SystemExit(1)
