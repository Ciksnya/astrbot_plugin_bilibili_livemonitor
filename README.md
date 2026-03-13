# AstrBot Bilibili 直播监控插件 (v4.20 深度适配版)

[![AstrBot](https://img.shields.io/badge/AstrBot-v4.20.0+-blue.svg)](https://github.com/Soulter/AstrBot)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

针对 **AstrBot v4.20.0** 核心架构深度优化的 B 站直播监控插件。修复了旧版插件在 Windows 环境下的路径兼容性问题，并解决了新版事件拦截机制导致的推送失效痛点。

## 🌟 核心特性

- **🚀 架构全适配**：采用 `EventMessageType.ALL` 全消息监听，确保在 v4.20.0 复杂插件环境下依然能精准捕获推送路径。
- **🛠️ Windows 深度优化**：标准化 `os.path` 处理逻辑，彻底告别 Windows 环境下封面下载失败及路径解析报错。
- **🛡️ 稳定推送**：内置 `/testnotify` 激活机制。只要你在群内发消息，插件即可自动“自愈”并重连推送通道。
- **🎨 丰富模板**：保留原版 `base.html` 并内置 `astrbot_powershell.html` 赛博朋克风终端模板，支持精美的 Markdown 渲染。
- **✨ 指令增强**：在原版基础上完善了管理员权限校验，支持动态增删监控名单。

## 📂 插件结构

```text
.
├── main.py              # 核心逻辑 (v1.2.0)
├── metadata.yaml        # 插件元数据
├── _conf_schema.json    # 配置界面定义
├── base.html            # 标准渲染模板
├── astrbot_powershell.html # 终端风格模板
├── logo.png             # 插件图标
└── README.md            # 你正在看的这份文档
