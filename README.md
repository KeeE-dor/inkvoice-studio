# 墨声工坊 (InkVoice Studio)

把中文长篇小说（EPUB / TXT）做成多角色有声书的本地工作台。  
由大语言模型通读全书、整理角色表并拆分逐句台词，再交给 **Drama 3 Studio**（主力本地引擎）、**IndexTTS-2.5** 或 **Gemini TTS** 合成语音，最后拼装导出带封面和同步字幕的成品音频。

## 主要功能

1. **多文件导入与章节识别**
   - 支持一次导入多本或分卷 `.epub` / `.txt`，自动识别 `UTF-8`、`GB18030`、`Big5` 编码与常见中文章回标题，并提取 EPUB 封面、作者与目录。
2. **剧情分析与角色音色管理**
   - 分章提炼剧情梗概与情绪基调，合并同一角色的不同称呼（如 `叶凡 / 凡哥 / 叶师兄`），并区分旁白、主角、常驻配角和龙套池。
   - 支持 **AI 智能分配音色**（按性别、年龄段和性格匹配音色库），也支持在 Drama 3 Studio 或 Gemini 原生模式下用自然语言描述生成定制音色并即时试听。
3. **剧本编排与逐句精修**
   - 结合上下文把对话与动作旁白拆开，填入英文读法提示与表演标签（如 `<short pause>`、`<sigh>`、`<laugh>`）。
   - 支持二轮审校、原文字符覆盖率检查、逐句改词/改停顿、连续同角色合并、批量勾选删除（支持 `Shift` 连续多选与 `Ctrl` 多选）以及单句重录。
4. **一键生成、断点续跑与母带导出**
   - 顶部支持 **「一键生成全书」**，按顺序跑完分析、配音色、编排、合成与导出；也支持分步手动控制，已完成的章节和台词会自动跳过。
   - 合成阶段自动检测静音、语速过快或拖音并补录；内置 `imageio-ffmpeg` 导出分章 `.mp3`、整书 `.m4b`（含章节目录与封面）以及 `.lrc` / `.srt` 同步字幕，支持 EBU R128 响度归一化。

## 快速启动

### Windows 一键启动

双击根目录的 [`start.bat`](start.bat)，脚本会按当前配置的 TTS 引擎自动拉起对应的本地服务（Drama 3 Studio `8879` 端口或 IndexTTS-2.5 `7861` 端口），并默认以**独立桌面软件窗口**启动墨声工坊。  
如需改用浏览器打开，可运行 `start.bat --browser` 或 `uv run python -m inkvoice.launcher --browser`。

### 命令行手动运行

```bash
# 1. 安装后端依赖
uv sync --extra dev

# 2. 构建前端页面
cd frontend && npm install && npm run build && cd ..

# 3. 启动桌面端（默认从 18765 端口起自动顺延）
uv run python -m inkvoice.launcher
# 改为浏览器打开
uv run python -m inkvoice.launcher --browser
# 仅启动后台服务，不打开界面
uv run python -m inkvoice.launcher --port 18765 --no-browser
```

打开网页后点右上角 **「接口配置」**，填好两部分即可开始：
1. **大模型**：OpenAI 兼容接口的 Base URL、API Key 与模型名（支持英文逗号分隔多个备选模型，失败自动顺延）。
2. **TTS 配音引擎**：默认使用本地 **Drama 3 Studio**，也可切换为本地 **IndexTTS-2.5** 或 **Gemini** 云端接口。

## 运行测试

```bash
uv run pytest -v
```
