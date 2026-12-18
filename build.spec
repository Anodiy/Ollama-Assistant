# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：Ollama 快捷助手（单文件 exe，体积优先）。

用法（在项目根目录）：
    .venv\\Scripts\\python.exe -m PyInstaller --clean --noconfirm build.spec

体积优化要点：
  1. 只 import 了 QtCore/QtGui/QtWidgets，下面把 PySide6 里用不到的大模块全部排除
     （WebEngine/Pdf/Quick/Qml/Multimedia/3D/Sql 等），否则会被 PyInstaller 的
     PySide6 hook 一并收进包里，多出上百 MB。
  2. optimize=2 去掉 docstring；不打包任何数据文件（图标是代码自绘、配置运行时生成）。
  3. 若 tools/upx.exe 存在则自动启用 UPX 再压一道，可再省 20%-40%。
"""
import os

# ---- UPX 可选：放在 tools/upx.exe 即自动启用 ----
_upx_dir = os.path.join(os.getcwd(), "tools")
_use_upx = os.path.isfile(os.path.join(_upx_dir, "upx.exe")) or \
           os.path.isfile(os.path.join(_upx_dir, "upx"))

# ---- 排除用不到的模块（体积优化的核心）----
_excludes = [
    # PySide6 未使用的大模块
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngine",
    "PySide6.QtWebChannel", "PySide6.QtWebSockets",
    "PySide6.QtPdf", "PySide6.QtPdfWidgets",
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuick3D", "PySide6.QtQuickWidgets",
    "PySide6.Qt3DCore", "PySide6.Qt3DGui", "PySide6.Qt3DRender", "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic", "PySide6.Qt3DAnimation",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtGraphs",
    "PySide6.QtGraphsWidgets",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
    "PySide6.QtSpatialAudio", "PySide6.QtTextToSpeech",
    "PySide6.QtNetworkAuth", "PySide6.QtBluetooth", "PySide6.QtNfc",
    "PySide6.QtPositioning", "PySide6.QtSensors", "PySide6.QtSerialPort",
    "PySide6.QtRemoteObjects", "PySide6.QtScxml", "PySide6.QtStateMachine",
    "PySide6.QtHttpServer",
    "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtDesigner", "PySide6.QtHelp",
    "PySide6.QtUiTools", "PySide6.QtXml", "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets",
    # 无关的重型第三方库（项目根本没装/没用，显式排除以防被间接拉入）
    "numpy", "pandas", "matplotlib", "PIL", "scipy", "tkinter",
    "IPython", "jupyter", "notebook",
]

a = Analysis(
    ["main.py"],
    pathex=[os.getcwd()],
    binaries=[],
    datas=[],            # 无外部资源：图标代码自绘，config/history 运行时生成
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=_excludes,
    noarchive=False,
    optimize=2,          # 去掉 docstring 与 assert，略减体积
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="OllamaQuickAssistant",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,         # Windows 下 DLL 已是 strip 过的，strip 意义不大
    upx=_use_upx,
    upx_dir=_upx_dir if _use_upx else None,
    upx_exclude=["python313.dll"],   # Python 核心 DLL 不压，避免兼容性问题
    runtime_tmpdir=None,
    console=False,       # GUI 程序：不弹黑色控制台窗口
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
