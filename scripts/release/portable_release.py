"""Build Windows packages, source updates and the reusable portable runtime."""
import argparse
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from eye_care.portable import VERSION
from eye_care.source_update import REPO, runtime_name, source_name, source_file, tree_manifest
from eye_care.version import APP_VERSION
from scripts.release.package_release import create_archive
from scripts.release.verify_release import verify_archive
from scripts.release.check_packaged_startup import verify_startup
from scripts.release.sync_version import replace_app_version

DIST = ROOT / "dist"
OUT = DIST / "source-releases"
LOCK = Path(__file__).with_name("runtime-lock.json")
PYPI_FILES = "https://files.pythonhosted.org/packages/"
ALIYUN_PYPI_FILES = "https://mirrors.aliyun.com/pypi/packages/"


def fingerprint():
    canonical = json.dumps(json.loads(LOCK.read_text("utf-8")), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def zip_tree(folder, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False, suffix=".tmp") as f:
        tmp = Path(f.name)
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as z:
            for path in sorted(folder.rglob("*")):
                rel = path.relative_to(folder).as_posix()
                if path.is_file():
                    # Rebuilding a release from the same commit yields the same source asset.
                    info = zipfile.ZipInfo(rel, (2020, 1, 1, 0, 0, 0))
                    info.compress_type = zipfile.ZIP_DEFLATED
                    with path.open("rb") as src, z.open(info, "w") as out:
                        shutil.copyfileobj(src, out, length=1024*1024)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def collect_source(folder, version, *, public_root=None):
    if not VERSION.fullmatch(version):
        raise ValueError("版本格式应为 1.4.0")
    folder.mkdir(parents=True, exist_ok=True)
    names = subprocess.check_output(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                                    cwd=ROOT).decode("utf-8").split("\0")
    # Older installed launchers and updaters still expect these source ZIP paths.
    archive_paths = {
        "docs/Notion配置指南.html": "Notion配置指南.html",
        **{f"docs/picture/{name}": f"picture/{name}" for name in ("icon.ico", "icon.png", "screenshot.png")},
    } if public_root is None else {}
    for name in names:
        source = ROOT / name
        target = archive_paths.get(name, name)
        if (not name or not source_file(target) or not source.is_file() or source.is_symlink()
                or (public_root is None and name == "docs/development.md")):
            continue
        is_public = name.startswith("docs/") or name in {"README.md", "LICENSE"}
        dest = (public_root if public_root is not None and is_public else folder) / target
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
    # The fixed launcher in already-installed builds resolves this path.
    shutil.copyfile(folder / "eye_care/updater_main.py", folder / "updater_main.py")
    if public_root is None:
        readme = folder / "README.md"
        text = readme.read_text("utf-8")
        for original, target in archive_paths.items():
            text = text.replace(f"({original})", f"({target})")
        text = text.replace("(docs/development.md)", f"(https://github.com/{REPO}/blob/main/docs/development.md)")
        readme.write_text(text, encoding="utf-8", newline="\n")
    py = folder / "eye_care/version.py"
    py.write_text(replace_app_version(py.read_text("utf-8"), version), encoding="utf-8", newline="\n")
    runtime = fingerprint()
    (folder / "runtime-id.txt").write_text(runtime, encoding="ascii")
    files = {p.relative_to(folder).as_posix():sha(p) for p in sorted(folder.rglob("*")) if p.is_file()}
    info = {"version":version, "runtime":runtime, "files":files}
    (folder / "source-manifest.json").write_text(json.dumps(info, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    tree_manifest(folder, version)


def build_source(version, *, output_dir=None):
    output = OUT if output_dir is None else Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        print(f"收集 {version} 的源码和资源…", flush=True)
        collect_source(Path(tmp), version)
        target = output / source_name(version)
        print(f"压缩源码更新包：{target.name}", flush=True)
        zip_tree(Path(tmp), target)
    return target


def _download_file(url, target):
    with urlopen(url, timeout=30) as response, target.open("wb") as stream:
        length = response.headers.get("Content-Length", "")
        total = int(length) if length.isdecimal() else 0
        received = 0
        next_report = 0.0

        def report():
            progress = f"{received / 2**20:.1f} MiB"
            if total:
                progress += f" / {total / 2**20:.1f} MiB（{received / total:.0%}）"
            print(f"  已收到 {progress}", flush=True)

        while chunk := response.read1(256 * 1024):
            stream.write(chunk)
            received += len(chunk)
            now = time.monotonic()
            if now >= next_report and received != total:
                report()
                next_report = now + 2
        report()


def downloaded(item):
    cache = ROOT / "build/portable-downloads"
    cache.mkdir(parents=True, exist_ok=True)
    dest = cache / item["file"]
    if dest.is_file() and sha(dest) == item["sha256"]:
        print(f"使用已校验的缓存：{dest.name}", flush=True)
        return dest
    upstream = item["url"]
    sources = [("官方源", upstream)]
    if upstream.startswith(PYPI_FILES):
        sources.insert(0, ("阿里云 PyPI", ALIYUN_PYPI_FILES + upstream.removeprefix(PYPI_FILES)))
    with tempfile.NamedTemporaryFile(dir=cache, delete=False, suffix=".download") as f:
        tmp = Path(f.name)
    try:
        for label, url in sources:
            print(f"连接{label}，下载 {dest.name}…", flush=True)
            try:
                _download_file(url, tmp)
                print(f"校验 SHA-256：{dest.name}", flush=True)
                if sha(tmp) != item["sha256"]:
                    raise ValueError("SHA-256 与项目锁定值不符")
            except (OSError, HTTPException, ValueError) as exc:
                if url == upstream:
                    raise RuntimeError(f"{dest.name} 下载或校验失败（{label}）：{exc}") from exc
                print(f"{label}下载或校验失败：{exc}。改用官方源。", flush=True)
            else:
                break
        os.replace(tmp, dest)
        print(f"下载完成：{dest.name}", flush=True)
        return dest
    finally:
        tmp.unlink(missing_ok=True)


def _install_runtime(root, runtime):
    lock = json.loads(LOCK.read_text("utf-8"))
    if os.name != "nt" or sys.version_info[:2] != tuple(map(int, lock["python"].split(".")[:2])) or sys.maxsize < 2**32:
        raise RuntimeError("制作运行库需要 Windows x64 和匹配的 Python 3.14")
    root.mkdir(parents=True, exist_ok=True)
    print("准备便携 Python…", flush=True)
    with zipfile.ZipFile(downloaded(lock["embed"])) as z:
        z.extractall(root)
    libs = root / "Lib/site-packages"
    wheels = []
    wheel_count = len(lock["wheels"])
    for index, item in enumerate(lock["wheels"], 1):
        print(f"准备依赖 {index}/{wheel_count}：{item['file']}", flush=True)
        wheels.append(downloaded(item))
    print("安装已校验的依赖…", flush=True)
    with tempfile.TemporaryDirectory(dir=root.parent) as settings:
        requirements = Path(settings) / "requirements.txt"
        lines = []
        for wheel, item in zip(wheels, lock["wheels"]):
            package, version, _ = wheel.name.split("-", 2)
            lines.append(f"{package}=={version} --hash=sha256:{item['sha256']}")
        requirements.write_text("\n".join(lines), encoding="ascii")
        subprocess.run([sys.executable, "-m", "pip", "--isolated", "install", "--disable-pip-version-check",
                        "--no-index", "--no-deps", "--no-compile", "--require-hashes", "--find-links",
                        str(wheels[0].parent), "--target", str(libs), "-r", str(requirements)], check=True)
    for name in ("bin", "Scripts"):
        commands = libs / name
        if commands.is_dir():
            if commands.resolve() != libs.resolve() / name:
                raise RuntimeError(f"便携运行库的命令目录指向其他位置：{commands}")
            shutil.rmtree(commands)
    for dll in (libs / "pywin32_system32").glob("*.dll"):
        shutil.copy2(dll, root / dll.name)
    pth = next(root.glob("python*._pth"))
    pth.write_text(pth.name.replace("._pth", ".zip") + "\n.\nLib/site-packages\nLib/site-packages/win32\n"
                   "Lib/site-packages/win32/lib\nLib/site-packages/Pythonwin\nimport site\n", encoding="ascii")
    (root / "runtime-id.txt").write_text(runtime, encoding="ascii")
    print("检查便携运行库能否加载依赖…", flush=True)
    subprocess.run([str(root/"python.exe"), "-I", "-B", "-c",
                    "from PySide6 import QtQuick, QtQuickControls2; import yaml,psutil,win32crypt,comtypes.client; from PIL import Image"],
                   cwd=root, check=True)


def build_runtime():
    OUT.mkdir(parents=True, exist_ok=True)
    runtime = fingerprint()
    target = OUT / runtime_name(runtime)
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        root = Path(tmp)
        _install_runtime(root, runtime)
        print(f"压缩便携运行库：{target.name}", flush=True)
        zip_tree(root, target)
    return target


def build_windows(version, *, output_dir=None):
    if not VERSION.fullmatch(version):
        raise ValueError("版本号请使用三段数字，例如 1.4.1")
    DIST.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".windows-", dir=DIST) as tmp:
        work = Path(tmp)
        folder = work / "EyE Care"
        app = folder / "versions" / version
        runtime = fingerprint()
        libs = folder / "runtime" / runtime
        print(f"[1/6] 收集 {version} 的源码和资源…", flush=True)
        collect_source(app, version, public_root=folder)
        runtime_zip = OUT / runtime_name(runtime)
        print("[2/6] 准备便携运行库…", flush=True)
        if runtime_zip.is_file():
            print(f"解压本地运行库：{runtime_zip.name}", flush=True)
            with zipfile.ZipFile(runtime_zip) as z:
                z.extractall(libs)
        else:
            _install_runtime(libs, runtime)
        (folder / "current.txt").write_text(version, encoding="ascii")
        csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        exe = folder / "EyE Care.exe"
        print("[3/6] 编译 Windows 启动器…", flush=True)
        subprocess.run([str(csc), "/nologo", "/target:winexe", "/platform:x64", "/optimize+",
                        "/reference:System.Windows.Forms.dll", "/utf8output", "/codepage:65001",
                        "/win32icon:"+str(folder/"docs/picture/icon.ico"), "/out:"+str(exe),
                        str(Path(__file__).with_name("Launcher.cs"))], check=True)
        shutil.copy2(exe, folder / "EyE Care Updater.exe")
        print("[4/6] 生成完整 Windows ZIP 和校验文件…", flush=True)
        archive, checksum = create_archive(folder, work, version)
        print("[5/6] 验证程序能否启动…", flush=True)
        verify_archive(archive)
        verify_startup(folder)
        print("[6/6] 保存 ZIP 和校验文件…", flush=True)
        output = DIST if output_dir is None else Path(output_dir)
        output.mkdir(parents=True, exist_ok=True)
        os.replace(archive, output / archive.name)
        os.replace(checksum, output / checksum.name)
    if output_dir is None:
        print(f"Windows ZIP：{output / archive.name}", flush=True)
        print(f"SHA-256：{output / checksum.name}", flush=True)
    return output / archive.name


def _app_file_hashes(archive, manifest_path):
    with zipfile.ZipFile(archive) as bundle:
        manifest = json.loads(bundle.read(manifest_path))
    return {
        name: digest for name, digest in manifest["files"].items()
        if name.startswith("eye_care/") or name in {"main.py", "updater_main.py", "runtime-id.txt"}
    }


def build_release(version):
    """Create the Windows and source ZIPs together before returning a release folder."""
    if not VERSION.fullmatch(version):
        raise ValueError("版本号请使用三段数字，例如 1.4.2")
    if DIST.resolve() != DIST:
        raise ValueError("dist 必须是项目内的本地目录。")
    DIST.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".release-", dir=DIST) as tmp:
        staged = Path(tmp) / "files"
        source = build_source(version, output_dir=staged)
        windows = build_windows(version, output_dir=staged)
        if _app_file_hashes(source, "source-manifest.json") != _app_file_hashes(
            windows, f"EyE Care/versions/{version}/source-manifest.json",
        ):
            raise RuntimeError("打包期间应用文件发生变化，请保存修改后重新制作两个包。")

        index = 1
        while True:
            target = DIST / (f"v{version}" if index == 1 else f"v{version}-{index}")
            if not os.path.lexists(target):
                try:
                    staged.rename(target)
                except FileExistsError:
                    pass
                else:
                    break
            index += 1

    print(f"打包完成：{target}", flush=True)
    print(f"请手动将以下三个文件上传到同一个 GitHub Release 的 Assets，标签使用 v{version}，并设为最新稳定版。")
    for name in (windows.name, windows.name + ".sha256", source.name):
        print(f"  {name}")
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("source", "runtime", "runtime-id", "package", "bridge"))
    parser.add_argument("--version", default=APP_VERSION)
    args = parser.parse_args()
    if args.action == "runtime-id":
        print(fingerprint())
    elif args.action == "runtime":
        print(build_runtime())
    elif args.action == "source":
        print(build_source(args.version))
    else:
        build_windows(args.version)


if __name__ == "__main__":
    main()
