# 从源码启动

只用文字对话，完成第一节即可。语音、角色视频、Dot 转发和数字人都不是启动条件。Windows 整合包使用另一套运行环境，见[整合包安装指南](INSTALL.md)。

## 1. 文字对话

安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)，在仓库根目录执行：

```sh
uv sync --locked
uv run --locked python run.py --check
uv run --locked python run.py
```

1. 等待终端显示 `Ready`。启动器会打开[文字页](http://127.0.0.1:7860/text.html)。
2. 在[主界面](http://127.0.0.1:7860/)的「设置 → 语言模型」填写兼容 Chat Completions 的服务地址、模型名称和所需密钥。使用本地 Ollama 时，地址可填 `http://127.0.0.1:11434/v1`，模型名须与已安装的模型一致。仅对无需鉴权的服务关闭密钥要求。
3. 保存后回到文字页发一条消息。依赖检查不会调用模型；界面的连接测试会向已保存的服务发出真实请求。
4. 在启动终端按 Ctrl+C 停止。端口 7860 或 8790 已占用时，启动器会退出，不会替你关闭其他程序。

源码版默认使用 native 记忆后端，已完成的会话保存在 `app/dsh-bridge/native-home/`。旧版 DSH 的运行组件不在核心依赖中；单独备齐后可用 `uv run --locked python run.py --backend dsh --check` 检查。

## 2. Windows 本地语音（可选）

以下配置面向 Windows、Python 3.11 和支持 CUDA 13.0 的 NVIDIA 环境。识别和合成使用不同版本的依赖，分别安装。先退出文字启动器，再在 PowerShell 中执行：

```powershell
uv venv runtime/voice-env --python .venv/Scripts/python.exe
uv venv runtime/tts-env --python .venv/Scripts/python.exe
uv pip sync --python runtime/voice-env/Scripts/python.exe requirements/voice-win-cu130.lock --index-strategy unsafe-best-match
uv pip sync --python runtime/tts-env/Scripts/python.exe requirements/tts-win-cu130.lock --index-strategy unsafe-best-match
runtime/voice-env/Scripts/python.exe tools/download-models.py
```

下载脚本需要 Git，准备 Whisper、Silero VAD、OmniVoice 和 E5，不下载语言模型或数字人镜像。资源位置与许可见[模型说明](MODELS.md)。

在主界面上传有权使用的参考音色，或在装有 Microsoft Huihui Desktop 的机器上运行 `powershell.exe -NoProfile -File tools/create-test-voice.ps1` 生成合成测试音色。然后检查并启动：

```powershell
uv run --locked python run.py --voice --check
uv run --locked python run.py --voice
```

**日常启停**：也可先关闭前台启动器，安装 Ollama 后双击 `Start.cmd`，在[本机控制台](http://127.0.0.1:7861/)查看状态。用面板或 `Stop.cmd` 停止本次启动的服务，不会关闭已有的外部 Ollama。停止后面板仍可用于再次启动。

## 3. 导入自己的角色视频（可选）

把无声 MP4 或 WebM 和 UTF-8 编码的 `role.json` 放在同一文件夹。例如：

```json
{
  "version": 1,
  "name": "我的角色",
  "clips": {"idle": "idle.mp4", "listen": "listen.webm", "speak": "speak.mp4"}
}
```

只需待机视频时，删去 `listen` 和 `speak` 两项。将文件夹拖到 Windows 的 `ImportRole.cmd` 上，或运行 `uv run --locked python tools/build-role-pack.py --pack "角色文件夹路径"`。

- 本地试映：打开 `runtime/role-pack/index.html`。导入会更新该目录中的角色包，不移动源文件。
- 对话舞台：服务启动后打开 [/?role=1](http://127.0.0.1:7860/?role=1)。页面切换预制动作，不生成逐字口型。返回普通地址即退出角色模式。

## 4. 可选的手动转发

默认关闭。需要用浏览器桥接时，先运行 `uv run --locked python tools/setup-dot-browser-bridge.py`，再在 Chrome 扩展管理页加载已解压的 `tools/dot-browser-extension/`。导入本机生成的 `runtime/dot-browser-pairing.json`，启用扩展并打开已登录的 Your dot 页面。重启源码服务后，在项目页面手动开启转发。

开启后，输入的任务文本会发往配对目标。不要分享配对文件或任务记录。详见[本地数据与网络边界](../SECURITY.md)。

尚未接入的功能见[实验项目清单](EXPERIMENTS.md)。
