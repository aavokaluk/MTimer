import sys
import subprocess
from pathlib import Path

def build():
    root_dir = Path(__file__).resolve().parent
    spec_file = root_dir / 'MTimer.spec'

    print(f'[MTimer Build] Building MTimer executable from {spec_file.name}...')

    cmd = [
        sys.executable,
        '-m',
        'PyInstaller',
        str(spec_file),
        '--noconfirm',
        '--clean',
    ]

    result = subprocess.run(cmd, cwd=root_dir)
    if result.returncode == 0:
        dist_exe = root_dir / 'dist' / 'MTimer.exe'
        print(f'\n[MTimer Build] SUCCESS! Output binary: {dist_exe}')
    else:
        print(f'\n[MTimer Build] FAILED with return code {result.returncode}')
        sys.exit(result.returncode)

if __name__ == '__main__':
    build()
