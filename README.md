# Lumora 实时播放状态悬浮窗

Windows 桌面悬浮窗 + 系统托盘，实时显示拾光 Lumora（Emby 协议兼容媒体服务器）的播放状态：谁在看、看什么、进度、暂停/转码标记。每 5 秒刷新。

圆角半透明悬浮窗，可拖动；拖到屏幕左/右/上边缘会自动贴边收起成小边条，鼠标悬停滑出、移开 1 秒收回（可在设置里关闭）。

## 下载

在 GitHub 仓库的 **Actions** 页面打开最新一次 `Build Windows exe` 运行，下载 Artifact 里的 `LumoraWidget.exe`，双击运行即可（单文件，无需安装）。打 `v*` 标签时还会发布到 **Releases**，供在线更新。

## 首次使用

1. 在 Lumora **管理控制台 → 系统 → API 密钥** 创建一个 API 密钥并复制（只完整显示一次）。
2. 双击运行 `LumoraWidget.exe`，首次会弹出设置：
   - 服务器地址：如 `http://192.168.1.10:18096`（局域网地址即可，不用内网穿透）
   - API 密钥：粘贴刚创建的密钥
   - 可先点「测试连接」确认能连上，再保存。
3. 保存后悬浮窗出现在屏幕右上角，可拖动到任意位置；右键悬浮窗或托盘图标可改设置、检查更新、隐藏、退出。

配置保存在 `%APPDATA%\LumoraWidget\config.json`。

## 在线更新

程序启动时和每 6 小时自动检查 GitHub Releases 最新版，发现新版弹窗确认后自动下载、替换自身并重启；也可以在托盘菜单里手动「检查更新」。

**注意：本仓库是私有的**，不填 GitHub Token 时查不到 Release，自动检查会静默跳过。要用在线更新，在设置里填一个 GitHub Token：

- GitHub → Settings → Developer settings → Personal access tokens，创建一个只读 token 即可（classic token 勾 `repo` 只读范围；fine-grained token 只授权本仓库的 Contents 只读）。
- Token 只保存在本机 `%APPDATA%\LumoraWidget\config.json`，只用于查询 Release 和下载 exe。

发版流程（维护者）：先把 `main.py` 里的 `VERSION` 改成新版本号，提交后打同名标签推送，如 `git tag v1.1.0 && git push origin v1.1.0`，Actions 会构建 exe 并发布 Release。

## 开机自启

按 `Win + R` 输入 `shell:startup` 打开启动文件夹，把 `LumoraWidget.exe` 的快捷方式放进去即可。

## 说明

- 无人播放时显示「无人播放」小条；连接失败显示「连接失败，重试中」，恢复后自动继续。
- 托盘图标悬停显示当前播放人数，双击托盘图标显示/隐藏悬浮窗。
- 贴边隐藏按主显示器边缘计算；多显示器时请贴主屏的边。
- 本地开发运行：`pip install -r requirements.txt && python main.py`（源码模式不能在线自更新，会弹窗提示）。
