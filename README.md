# Lumora 实时播放状态悬浮窗

Windows 桌面悬浮窗 + 系统托盘，实时显示拾光 Lumora（Emby 协议兼容媒体服务器）的播放状态：谁在看、看什么、进度、暂停/转码标记。每 5 秒刷新。

## 下载

在 GitHub 仓库的 **Actions** 页面打开最新一次 `Build Windows exe` 运行，下载 Artifact 里的 `LumoraWidget.exe`，双击运行即可（单文件，无需安装）。

## 首次使用

1. 在 Lumora **管理控制台 → 系统 → API 密钥** 创建一个 API 密钥并复制（只完整显示一次）。
2. 双击运行 `LumoraWidget.exe`，首次会弹出设置：
   - 服务器地址：如 `http://192.168.1.10:18096`（局域网地址即可，不用内网穿透）
   - API 密钥：粘贴刚创建的密钥
3. 保存后悬浮窗出现在屏幕右上角，可拖动到任意位置；右键悬浮窗或托盘图标可改设置、隐藏、退出。

配置保存在 `%APPDATA%\LumoraWidget\config.json`。

## 开机自启

按 `Win + R` 输入 `shell:startup` 打开启动文件夹，把 `LumoraWidget.exe` 的快捷方式放进去即可。

## 说明

- 无人播放时显示「无人播放」小条；连接失败显示「连接失败，重试中」，恢复后自动继续。
- 托盘图标悬停显示当前播放人数，双击托盘图标显示/隐藏悬浮窗。
- 本地开发运行：`pip install -r requirements.txt && python main.py`
