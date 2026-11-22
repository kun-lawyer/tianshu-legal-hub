# 来源与改动说明

本技能来自 op7418 的两个 MIT 许可项目，原许可文本见本目录 `LICENSE` 与 `vendor/Claude-to-IM/LICENSE`。感谢原作者的开放分享。

| 部分 | 来源 | 本仓库位置 |
|---|---|---|
| skill（SKILL.md、守护脚本、启动入口） | [op7418/Claude-to-IM-skill](https://github.com/op7418/Claude-to-IM-skill) 主分支 | 本目录 |
| 桥接核心库 | [op7418/Claude-to-IM](https://github.com/op7418/Claude-to-IM) 提交 d93a8b4 | `vendor/Claude-to-IM/` |

用途：把本机的 Claude Code（或 Codex）会话接到飞书、微信、QQ、Telegram、Discord，在手机上直接和 Agent 对话、发文件和语音。天枢中台的规则引擎负责定时与事件派活、推卡片待本人拍板；本技能负责随时对话，二者互补，用的是两个不同的飞书机器人应用也可以。

## 本仓库的改动

- **依赖位置**：上游 skill 的 `package.json` 写 `"claude-to-im": "file:../Claude-to-IM"`，要求核心库放在 skill 的同级目录。这里改为随附在 `vendor/Claude-to-IM`，依赖写 `file:./vendor/Claude-to-IM`，不再要求另外 clone；未附带 `package-lock.json`，安装时按 `package.json` 解析。
- **核心库的飞书改进**（`vendor/Claude-to-IM/src/lib/bridge/` 下）：
  - `adapters/feishu-adapter.ts`：按文件内容和原文件名识别附件的真实类型与扩展名（新增 `adapters/feishu-file-info.ts`），不再一律存成 `.png`、`.bin`；超过 20 MiB 的附件回中文提示；「正在输入」表情按其所在消息删除，修复飞书报 231010；当前 `@larksuiteoapi/node-sdk` 1.59 只有 cardkit v1，暂时关闭依赖 v2 的流式卡片，回复整段发出。
  - `conversation-engine.ts`：附件存到本地后把路径写进提示，图片以外的 PDF、Word 等也交给模型按路径读取；历史消息里的附件注释改写成可读提示；飞书的音频、视频、非常见图片先交本机预处理（新增 `feishu-media.ts`，调用下述 `识别飞书媒体.py`）；本机有 `~/.claude-to-im/tools/发送文件到飞书.py` 时，告诉模型可用它把文件发回当前会话（本仓库未附带该脚本，没有时不启用这项）。
  - `bridge-manager.ts`：无文字的附件消息按媒体类型给出中文默认提示（录音先转写、视频说明内容、文件读取说明）。
- **新增 `tools/识别飞书媒体.py`**：视频均匀抽帧、音视频经本机 FunASR 转写（需 ffmpeg、ffprobe）。安装向导把它复制到 `~/.claude-to-im/tools/`。FunASR 服务脚本按环境变量 `CTI_FUNASR_SERVER`、本仓库 `skills/funasr-transcribe`、各 Agent 的 skill 目录依次查找。
- **新增 `scripts/start-bridge.ps1`**：部分 Windows 电脑上上游的 `daemon.sh`、`supervisor-windows.ps1` 起不来，用它直接拉起 node（导入 `config.env`、飞书域名直连不走本机代理）。macOS 照上游用 `scripts/daemon.sh`。

`SKILL.md`、守护脚本等其余文件与上游一致。用户数据和密钥（`~/.claude-to-im/config.env`）只在本机，不在仓库里。
