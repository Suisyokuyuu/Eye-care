# 开发与发布

在 Windows x64 上安装 Python 3.14，运行 `scripts\dev\install_deps.bat` 安装依赖。双击 `menu.bat` 选择 **1 直接启动 EyE Care（源码）**，也可以运行 `menu.bat start`。手动执行 `python main.py` 时，可用 `--data-dir` 指定独立数据目录。

## 本地打包

运行 `menu.bat`，选 **2 打包（Windows ZIP 和自动更新源码包）**。输入一次版本号，完整 Windows ZIP、它的 SHA-256 校验文件和自动更新源码 ZIP 会生成在同一个 `dist/v版本号/` 目录。重复打同一版本会创建带数字后缀的目录。

打包窗口会显示每个阶段以及依赖下载的字节进度。PyPI 依赖优先从阿里云镜像下载，失败后尝试官方地址，下载完成后按锁定的 SHA-256 校验。

也可以直接运行 `menu.bat package 1.4.2`。需要单独制作自动更新源码包时，运行 `menu.bat source 1.4.2`，将源码 ZIP 写到 `dist/source-releases/`。

## 手动发布

在 GitHub Releases 手动创建并公开 `v版本号` 的稳定版，设为最新版本，把打包目录中的三个文件上传到同一个 Release 的 Assets。应用按标签版本查找 `EyE-Care-版本号-source.zip`；完整 Windows ZIP 供首次安装或手动升级使用。

更新 Python 或依赖时，在 `scripts/release/runtime-lock.json` 同步官方文件地址、版本和 SHA-256。运行库目录结构变化时递增 `layout`。运行 `python -m scripts.release.portable_release runtime` 制作运行库 ZIP，再上传到标签为 `runtime-运行库编号` 的预发布。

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
