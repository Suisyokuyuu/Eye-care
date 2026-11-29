# 开发与发布

在 Windows x64 上安装 Python 3.14，运行 `scripts\dev\install_deps.bat` 安装依赖，然后用 `python main.py` 运行源码。可用 `--data-dir` 指定独立数据目录。

## 本地打包

1. 运行 `menu.bat`，选 **1 制作 Windows ZIP**，输入版本号。ZIP 和 SHA-256 会写到 `dist/`。

   打包窗口会显示每个阶段以及依赖下载的字节进度。PyPI 依赖优先从阿里云镜像下载，失败后尝试官方地址，下载完成后按锁定的 SHA-256 校验。

也可以直接运行 `menu.bat package 1.4.1`。手动制作源码更新包时，运行 `menu.bat source 1.4.1`，将源码 ZIP 写到 `dist/source-releases/`。

## 一键发布源码更新

先提交并推送要发布的代码。运行 `menu.bat`，选 **2 一键发布源码更新到 GitHub**，输入要发布的源码版本。菜单会把对应提交交给 GitHub Actions，后台会构建并验证源码更新包，再发布到 `v版本号` 的稳定版 Release。终端会显示该次任务的链接和进度。

首次使用要将 `.github/workflows/source-release.yml` 推送到 GitHub 仓库，并在发布用的终端登录 GitHub CLI。命令行入口是 `menu.bat publish 1.4.1`。

## 手动发布

在 GitHub Releases 手动创建 `v版本号` 的稳定版并上传源码 ZIP。需要提供完整安装包时，可在同一个 Release 上传 Windows ZIP 和校验文件。

更新 Python 或依赖时，在 `scripts/release/runtime-lock.json` 同步官方文件地址、版本和 SHA-256。运行库目录结构变化时递增 `layout`。一键发布会按需要发布匹配的便携运行库。手动发布也可运行 `python -m scripts.release.portable_release runtime` 制作运行库 ZIP，再上传到标签为 `runtime-运行库编号` 的预发布。

## 从旧版转移数据

1. 在旧版导出数据 ZIP，并从系统托盘退出。
2. 将新的完整 Windows 包解压到独立目录，双击里面的 `EyE Care.exe`，再从工具栏导入数据。若要一并保留原设置，可在首次启动前把旧目录的完整 `user_data` 复制到新目录。换 Windows 用户或电脑时，Notion 密钥需要重新填写。

仍在使用旧版更新服务时，可按原有方式把完整 ZIP 和对应校验文件放到固定的 `latest` Release。已经安装固定入口的用户，可以通过“检查更新”安装发布的源码更新。

## 安装与生成目录

- 完整包里的 `docs/`、`README.md` 和 `EyE Care.exe` 在同一层，图片在 `docs/picture/`。
- `EyE Care.exe` 读取 `current.txt`，使用 `runtime/<编号>/pythonw.exe` 运行 `versions/<版本>/main.py`。使用数据保存在安装根目录的 `user_data`。
- 应用内重启升级时，新版初始化成功后才切换当前版本。启动失败会重新启动原版本。
- `dist/` 存放 Windows ZIP、SHA-256、源码更新包和构建暂存文件。`build/startup-checks/` 存放本机启动验收记录。若用菜单清理旧的 `dist/EyE Care/` 且其内有使用数据，可在 `dev_data/user-data-backups/` 找到备份。
- 旧版 PyInstaller 配置和版本资源位于 `scripts/release/legacy/`。完整 Windows 包由固定入口、便携运行库和源码组成。只复制 `EyE Care.exe` 无法运行，需要一起保留旁边的 `runtime` 和 `versions`。
