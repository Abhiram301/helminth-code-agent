# -*- mode: python ; coding: utf-8 -*-
# helminth.spec — PyInstaller spec for the Helminth frozen executable.
#
# Build with:
#   pyinstaller helminth.spec --clean --noconfirm
#
# Output: dist/helminth.exe  (standalone, no Python required on target machine)

import sys
from pathlib import Path

block_cipher = None

a = Analysis(
    # Top-level wrapper — imports helminth as a package so relative imports work.
    # Do NOT point at helminth/cli.py directly: that breaks "from . import ..." imports.
    ['helminth_main.py'],
    pathex=['.'],
    binaries=[],
    datas=[
        # Bundled workflow markdown files — required for /workflow list
        # PyInstaller won't discover these automatically.
        ('helminth/bundled_workflows/*.md', 'helminth/bundled_workflows'),
    ],
    hiddenimports=[
        'helminth.ui',
        # questionary + prompt_toolkit internals that PyInstaller misses
        'questionary',
        'questionary.prompts',
        'questionary.prompts.checkbox',
        'questionary.prompts.confirm',
        'questionary.prompts.select',
        'questionary.prompts.text',
        'prompt_toolkit',
        'prompt_toolkit.styles',
        'prompt_toolkit.styles.defaults',
        'prompt_toolkit.completion',
        'prompt_toolkit.completion.base',
        'prompt_toolkit.history',
        'prompt_toolkit.auto_suggest',
        'prompt_toolkit.key_binding',
        'prompt_toolkit.key_binding.bindings',
        'prompt_toolkit.key_binding.bindings.emacs',
        'prompt_toolkit.key_binding.bindings.vi',
        'prompt_toolkit.application',
        'prompt_toolkit.lexers',
        'prompt_toolkit.filters',
        'prompt_toolkit.output',
        'prompt_toolkit.output.win32',
        'prompt_toolkit.output.windows10',
        'prompt_toolkit.input',
        'prompt_toolkit.input.win32',
        'prompt_toolkit.input.win32_pipe',
        # rich internals
        'rich',
        'rich.console',
        'rich.markdown',
        'rich.panel',
        'rich.spinner',
        'rich.table',
        'rich.text',
        'rich.live',
        'rich.prompt',
        'rich.syntax',
        # yaml
        'yaml',
        '_yaml',
        # requests + ssl
        'requests',
        'requests.adapters',
        'charset_normalizer',
        'idna',
        'urllib3',
        'certifi',
        # Windows-only std-lib module (imported conditionally in cli.py)
        'msvcrt',
        # json / pathlib always present but explicit for safety
        'json',
        'pathlib',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Exclude heavy modules we don't use to keep exe smaller
        'tkinter',
        'matplotlib',
        'numpy',
        'pandas',
        'scipy',
        'PIL',
        'wx',
        'gtk',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='helminth',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,          # UPX can trigger AV false-positives; disabled
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,       # This is a terminal app — keep the console
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='assets/helminth.ico',
    onefile=True,
)
