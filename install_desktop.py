"""Install a per-user LinuxZPL launcher pointing at this copy of the app."""

import os
import shutil
import sys
from pathlib import Path


def quote_arg(value):
    """Escape an Exec argument for both layers of desktop entry quoting."""
    value = str(value).replace('%', '%%')
    for char in ('\\', '"', '$', '`'):
        value = value.replace(char, '\\' + char)
    return '"' + value.replace('\\', '\\\\') + '"'


def main():
    root = Path(__file__).resolve().parent
    data = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share')
    for icon in (root / 'zplcore/icons').glob('linuxzpl*.*'):
        size = icon.stem.split('-')[-1]
        folder = 'scalable' if icon.suffix == '.svg' else f'{size}x{size}'
        dest = data / 'icons/hicolor' / folder / 'apps' / ('linuxzpl' + icon.suffix)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(icon, dest)

    launcher = data / 'applications/linuxzpl.desktop'
    launcher.parent.mkdir(parents=True, exist_ok=True)
    launcher.write_text(f"""[Desktop Entry]
Type=Application
Name=LinuxZPL
Comment=Design and print ZPL labels
Exec={quote_arg(sys.executable)} {quote_arg(root / 'linuxzpl.py')}
Icon=linuxzpl
StartupWMClass=LinuxZPL
Terminal=false
Categories=Graphics;2DGraphics;
""", encoding='utf-8')
    print(f'Installed {launcher}')


if __name__ == '__main__':
    main()
