# 必剪 MCP · Bcut MCP

在 Windows 上用自然语言整理素材、生成可继续编辑的必剪草稿，并用 FFmpeg 渲染参考样片。版本 **1.0.0**，面向必剪桌面版 **3.11.25.100**。这是独立社区项目，与哔哩哔哩及必剪官方无隶属关系。

> 用 bcut 把两段本地视频各取前 3 秒，拼成 6 秒横屏短片。第一段字幕写“海边清晨”，第二段写“山谷午后”。先校验，再生成预览。等我确认后，另存为新草稿。

## 适用范围

| 场景 | 可以做什么 |
| --- | --- |
| 整理素材 | 搜索草稿、检查时间线、读取本地视频、图片和音频信息 |
| 剪辑 | 按毫秒裁切、拼接、变速、加独立字幕和音轨、导入 SRT、使用本机已有转场 |
| 交付 | 生成新草稿、提取基础剪辑方案、渲染 MP4 样片 |

服务提供 10 个 stdio 工具。它直接读写本地工程文件，无需网页服务。语音识别、智能选镜头、控制必剪界面和自动投稿不在当前版本范围内。效果与字幕样式请在必剪中确认，正式成片从必剪导出。

## 快速开始

准备好 64 位 Windows、Python 3.14、必剪桌面版和支持本地 MCP 的客户端。首次使用必剪时，先在软件中手动建立一个测试草稿，保存后完全退出。建议备份重要工程，在较短、可写的目录解压源码或克隆仓库。

### 1. 安装和测试

在项目根目录打开 PowerShell，执行以下命令。

```powershell
python -I -m venv .venv
$py = (Resolve-Path -LiteralPath '.\.venv\Scripts\python.exe').Path
$server = (Resolve-Path -LiteralPath '.\src\server.py').Path
& $py -I -m pip install --only-binary=:all: -r .\requirements.lock
& $py -I -X utf8 -B .\tests\test_mcp.py
```

测试在临时目录中合成视频、静态图片和静音音轨，通过真实 MCP 客户端检查草稿写入与回读、同名保护、SRT 和横竖屏预览。看到 `Tests passed.` 表示隔离测试通过。该测试不会打开必剪或写入真实草稿箱。若系统提示路径过长，请缩短项目目录。

### 2. 接入 Codex

在同一 PowerShell 窗口执行 `codex mcp list`。若没有同名服务，再执行以下命令。

```powershell
codex mcp add bcut -- $py -I -X utf8 -B $server
codex mcp get bcut
```

新开对话，输入“用 bcut 的 status 检查编辑器版本、草稿箱和字体，再列出最近三个草稿”。其他客户端请把上面的 Python 绝对路径设置为命令，依次传入 `-I`、`-X`、`utf8`、`-B` 和服务脚本绝对路径。

### 3. 自定义目录

通常不需要设置路径。服务先查 Windows 卸载信息，再尝试 Program Files 下的 BcutBilibili 目录。若使用自定义路径，在 MCP 客户端的服务环境变量中指定以下选项，重启服务后运行 `status` 核对。

| 环境变量 | 指向 |
| --- | --- |
| `BCUT_HOME` | 包含 BCUT.exe 和 Font 子目录的安装目录 |
| `BCUT_DRAFT_ROOT` | 含 draftInfo.json 的本地草稿目录，默认在用户文档下的 Bcut Drafts |
| `BCUT_RES_DIR` | 本机必剪的 local_res 资源目录 |

## 数据保护和兼容性

- 新建前先退出必剪。服务会备份索引并为每个项目分配新 ID，同名项目自动编号。索引备份不能替代素材与工程备份。
- 默认引用素材原路径。需要自包含的素材副本时传入 `copy_media=true`。服务目录下的 `state/` 存放预览和索引备份，请勿公开。
- MCP 客户端能接收所查询的素材路径、项目名和字幕。仅连接可信客户端，并确认它的数据处理设置。
- 必剪的文件格式可能随版本变化。更新后先用非重要素材创建短片，验证打开、修改及保存。复杂多轨、关键帧和调色可能无法完整提取。

[阅读使用指南与工具清单](./必剪MCP使用指南.md) · [上游来源和许可](./src/NOTICE.txt) · [MIT 许可证](./LICENSE)

本项目沿用并适配了 [dsh-bcut-edit](https://github.com/LQH-A-A-O/dsh-bcut-edit/tree/8cbd464976aa8babe2c88312eb915e4a15e3680a) 的工程模板及时间线实现，保留上游作者涟崎桦的版权声明。仓库不含必剪程序、字体、转场资源或第三方运行库。依赖项按各自许可证分发。
