# 独立 exe 打包说明

本项目可打包成**单文件 Windows exe**（`dist/OllamaQuickAssistant.exe`），用户机器**不需要安装 Python / PySide6**，双击即用，只依赖一个能连通的 Ollama 服务（默认 `http://127.0.0.1:11434`）。

## 成品

| 项目 | 说明 |
|---|---|
| 产物 | `dist/OllamaQuickAssistant.exe` |
| 体积 | 约 **49 MB**（含 Python 运行时 + 完整 PySide6 GUI + 全部业务代码） |
| 运行要求 | Windows 10/11 x64；Ollama 服务可达（地址在 exe 旁 config.json 里改） |
| 控制台 | 无（GUI 程序，后台托盘常驻） |

## 一键构建

双击 `build.bat`，或手动执行：

```bat
cd /d <项目目录>
.venv\Scripts\python.exe -m PyInstaller --clean --noconfirm build.spec
```

若还没有 `.venv`，先准备环境：

```
python -m venv .venv
.venv\Scripts\pip install PySide6 pynput requests pyinstaller
```

打包约 1–2 分钟，产物在 `dist/`。

## 体积是怎么压到 49MB 的

1. **单文件 onefile**：所有依赖塞进一个 exe（不便之处是冷启动要解压，见 FAQ）。
2. **精确排除未用模块**：`build.spec` 的 `excludes` 把 PySide6 里本项目根本没 import 的大块全部排除——
   WebEngine / Pdf / Quick / Qml / Multimedia / 3D / Charts / Sql / NetworkAuth / Xml 等。
   这些若被 PyInstaller 的 PySide6 hook 收进来，会多出**上百 MB**。
3. **零数据文件**：图标是 `QPainter` 代码自绘（无需 .ico/.png）；`config.json`、`history.json` 运行时生成，不烤进包里。
4. `optimize=2` 去掉 docstring 与 assert；`console=False` 不弹黑窗。
5. **可选 UPX 二次压缩**：把 `upx.exe` 放到项目 `tools/` 目录后重新打包，`build.spec` 会自动检测并启用，体积可再降 20%–40%。
   - **注意 UPX 版本**：PyInstaller 会跳过太老的 UPX（实测 3.94 被判定不兼容、几乎无压缩效果）。请使用 **UPX 4.x / 5.x** 官方版（https://upx.github.io/ ）放到 `tools/`，才会真正生效。
   - 本次成品 49MB 为**未 UPX** 版本。UPX 压缩版偶发被杀软误报，若遇误报可删掉 `tools/upx.exe` 重新打包。

## 配置与数据放在哪（重要）

打包后程序把以下文件写在 **exe 所在目录**，而不是临时解压目录：

| 文件 | 内容 |
|---|---|
| `config.json` | Ollama 地址、模型、快捷键、角色、自定义 chips、HTTP 接口等 |
| `history.json` | 会话历史 |
| `error.log` | 运行日志（正常启动信息也记在这里，非全是错误） |

实现见 `config.py` / `history.py` / `main.py` 的 `APP_DIR`：
`sys.frozen` 为真时用 `sys.executable` 所在目录，否则用源码目录。这样 onefile 每次解压到 `%TEMP%` 也不会丢配置。

**注意：**
- 请把 exe 放在**可写目录**（桌面、D 盘工具目录等），不要放 `C:\Program Files` 等需管理员权限的位置，否则配置无法保存。
- 开发目录现有的 `config.json` **不会**被打进 exe，避免把个人配置（含自定义地址/角色）带给别人。
- 想预置配置给用户：把写好的 `config.json` 和 exe 放同一目录即可。

## 常见问题

**Q：杀毒软件报毒？**
A：PyInstaller onefile 的自解压行为偶发误报。可加白名单；或改用 onedir（把 build.spec 末尾的 `EXE(... a.binaries, a.datas ...)` 改成 `COLLECT` 方式），体积变成一个约 100MB 的文件夹但误报更少。

**Q：启动比源码慢？**
A：onefile 每次启动要解压约 50MB 到 `%TEMP%`，冷启动约 2–5 秒。程序常驻托盘，通常只启动一次。追求秒开可改 onedir。

**Q：为什么不能借用 Ollama 的 Python 环境？**
A：Ollama 是 Go 静态二进制，自带运行时，内部没有 Python 也没有 Node。能复用的只有它的 HTTP API（`:11434`），而这正是本程序在用的方式。

**Q：换模型、换 Ollama 地址要重新打包吗？**
A：不需要。都在 exe 旁的 `config.json` 里，或在程序设置界面改后保存。

## 验证记录

在干净目录实测（脱离 `.venv`）：放入自定义 `config.json`（`http_enabled=true`、端口 `18765`），运行 exe 后 `GET http://127.0.0.1:18765/health` 返回 `{"ok": true, "service": "ollama-translator"}`——证明 exe 正确读取了 exe 旁配置、可完全独立运行；进程稳定存活，日志无异常。
