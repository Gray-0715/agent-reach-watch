"""Cross-platform process, binary resolution, and stream helpers for agent-reach video_watch."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path


def user_home() -> Path:
    """Resolve the true Windows user profile even when OrCAD/etc. overrides HOME."""
    if os.name == 'nt':
        profile = os.environ.get('USERPROFILE')
        if profile:
            return Path(profile)
    return Path.home()


def configure_stdio() -> None:
    """Reconfigure stdout/stderr to UTF-8 at script entry (Windows cp1252 safe)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, 'reconfigure', None)
        if reconfigure is not None:
            try:
                reconfigure(encoding='utf-8', errors='backslashreplace')
            except (OSError, ValueError):
                pass


def diagnostic(value, limit: int = 3000) -> str:
    if isinstance(value, bytes):
        value = value.decode('utf-8', errors='replace')
    return str(value or '').strip()[-limit:]


@lru_cache(maxsize=32)
def resolve_binary(name: str) -> str | None:
    """Locate a CLI binary on PATH or in known Windows/agent-reach locations."""
    found = shutil.which(name)
    if found:
        return found

    home = user_home()
    ext = '.exe' if os.name == 'nt' else ''
    exe = name if name.endswith(ext) else f'{name}{ext}'

    candidates: list[Path] = [
        home / '.local' / 'bin' / exe,
        home / '.agent-reach' / 'tools' / 'ffmpeg' / 'bin' / exe,
    ]
    # Also check HOME / $HOME fallback where agent-reach may keep tools
    env_home = os.environ.get('HOME')
    if env_home:
        candidates.append(Path(env_home) / '.agent-reach' / 'tools' / 'ffmpeg' / 'bin' / exe)

    if os.name == 'nt':
        local_app = Path(os.environ.get('LOCALAPPDATA') or (home / 'AppData' / 'Local'))
        candidates.append(local_app / 'Microsoft' / 'WinGet' / 'Links' / exe)
        winget_pkgs = local_app / 'Microsoft' / 'WinGet' / 'Packages'
        if winget_pkgs.is_dir():
            patterns = {
                'ffmpeg': 'Gyan.FFmpeg*/**/bin/ffmpeg.exe',
                'ffprobe': 'Gyan.FFmpeg*/**/bin/ffprobe.exe',
                'yt-dlp': 'yt-dlp.yt-dlp*/**/yt-dlp.exe',
                'deno': 'DenoLand.Deno*/**/deno.exe',
            }
            pat = patterns.get(name)
            if pat:
                matches = sorted(winget_pkgs.glob(pat))
                if matches:
                    candidates.append(matches[-1])

    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def tool_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Build subprocess environment with ffmpeg/yt-dlp/deno directories on PATH."""
    env = dict(os.environ if base_env is None else base_env)
    extra_dirs: list[str] = []
    for bin_name in ('ffmpeg', 'yt-dlp', 'deno'):
        resolved = resolve_binary(bin_name)
        if resolved:
            parent = str(Path(resolved).parent)
            if parent not in extra_dirs:
                extra_dirs.append(parent)
    if extra_dirs:
        current = env.get('PATH', '')
        env['PATH'] = os.pathsep.join(extra_dirs) + (os.pathsep + current if current else '')
    env.setdefault('PYTHONIOENCODING', 'utf-8')
    return env


def run_text(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    """Run a subprocess with resolved executable, UTF-8 capture, and clean errors."""
    resolved_cmd = list(cmd)
    if resolved_cmd and not Path(resolved_cmd[0]).is_file():
        found = resolve_binary(resolved_cmd[0])
        if found:
            resolved_cmd[0] = found
    env = tool_env(kwargs.pop('env', None))
    try:
        return subprocess.run(
            resolved_cmd,
            capture_output=True,
            encoding='utf-8',
            errors='replace',
            env=env,
            **kwargs,
        )
    except subprocess.TimeoutExpired as exc:
        raise SystemExit(f'{cmd[0]} timed out: {diagnostic(exc.stderr)}') from None
    except OSError as exc:
        raise SystemExit(
            f'Cannot run {cmd[0]} ({type(exc).__name__}). Check that the executable is installed '
            'and permitted by your operating system, then retry.'
        ) from None
