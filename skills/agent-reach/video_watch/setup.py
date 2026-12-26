#!/usr/bin/env python3
"""Preflight, diagnostics, and configuration for agent-reach video_watch."""
from __future__ import annotations

import argparse
import json
import os
import platform
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).parent.resolve()
sys.path.insert(0, str(SCRIPT_DIR))

from config import (  # noqa: E402
    CONFIG_DIR, CONFIG_FILE, ConfigError, DETAILS, ENGINES, get_config,
    load_api_key, load_gemini_key, read_env_file, resolve_engine, write_settings,
)
from download import REEL_HELPER_COOKIES  # noqa: E402
from local_faster_whisper import cuda_runtime_ready, is_available as faster_whisper_available  # noqa: E402
from runtime import configure_stdio, diagnostic, resolve_binary, run_text  # noqa: E402

REQUIRED_BINARIES = ['ffmpeg', 'ffprobe', 'yt-dlp']
ENV_TEMPLATE = '''# agent-watch configuration (under agent-reach). No shell interpolation; last assignment wins.
# Native captions always come first; faster-whisper (local, offline) is the default fallback.
# WATCH_ENGINE=auto|gemini|local
# WATCH_DETAIL=transcript|efficient|balanced|token-burner
# WATCH_WHISPER_BACKEND=faster-whisper|auto|groq|openai|whisperx|none
# WATCH_FASTER_WHISPER_MODEL=base
# WATCH_FASTER_WHISPER_DEVICE=auto
# WATCH_CONTACT_SHEET=true
# WATCH_GRID=3x3
WATCH_DETAIL="balanced"
WATCH_WHISPER_BACKEND="faster-whisper"
WATCH_FASTER_WHISPER_MODEL="base"
WATCH_CONTACT_SHEET="true"
WATCH_GRID="3x3"
SETUP_COMPLETE="true"
GEMINI_API_KEY=
GROQ_API_KEY=
OPENAI_API_KEY=
'''


def _check_binaries():
    return [name for name in REQUIRED_BINARIES if not resolve_binary(name)]


def is_first_run():
    return read_env_file(CONFIG_FILE).get('SETUP_COMPLETE') != 'true'


def _scaffold_env():
    if CONFIG_FILE.exists():
        read_env_file(CONFIG_FILE)
        return False
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    fd = os.open(CONFIG_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        stream.write(ENV_TEMPLATE)
    return True


def _probe(cmd):
    try:
        result = run_text(cmd, timeout=20)
        output = result.stdout or result.stderr
        return {'ok': result.returncode == 0, 'version_line': output.splitlines()[0] if output else None}
    except SystemExit as exc:
        return {'ok': False, 'output': str(exc)}


def _status(detailed=False):
    missing = _check_binaries()
    cfg = get_config()
    gemini_key = bool(load_gemini_key())
    try:
        engine = resolve_engine(cfg['engine'], gemini_key)
    except ConfigError:
        engine = 'gemini'
    binaries_required = engine == 'local'
    has_cloud_key, detected_cloud = load_api_key()
    chosen = cfg['whisper_backend']
    fw_ready = faster_whisper_available()
    if chosen == 'faster-whisper':
        backend = 'faster-whisper'
        backend_ready = fw_ready
    elif chosen == 'auto':
        backend = 'faster-whisper' if fw_ready else (detected_cloud or 'none')
        backend_ready = fw_ready or bool(has_cloud_key)
    elif chosen in ('groq', 'openai'):
        backend = chosen
        backend_ready = bool(load_api_key(chosen)[1])
    elif chosen == 'none':
        backend = 'none'
        backend_ready = True
    else:
        backend = chosen
        backend_ready = bool(cfg['whisperx_bin'] and Path(cfg['whisperx_bin']).is_file())

    blocked = bool(missing) and binaries_required
    result = {
        'status': 'needs_install' if blocked else 'ready',
        'can_proceed': not blocked,
        'engine': engine,
        'configured_engine': cfg['engine'],
        'gemini_key_present': gemini_key,
        'gemini_model': cfg['gemini_model'],
        'binaries_required': binaries_required,
        'first_run': is_first_run(),
        'setup_complete': not is_first_run(),
        'missing_binaries': missing,
        'whisper_backend': backend,
        'configured_backend': chosen,
        'backend_ready': backend_ready,
        'faster_whisper_ready': fw_ready,
        'faster_whisper_model': cfg['faster_whisper_model'],
        'cuda_runtime_ready': cuda_runtime_ready(),
        'contact_sheet': cfg['contact_sheet'],
        'grid': cfg['grid'],
        'instagram_cookies_present': REEL_HELPER_COOKIES.is_file() and REEL_HELPER_COOKIES.stat().st_size > 0,
        'config_file': str(CONFIG_FILE),
        'watch_detail': cfg['detail'],
        'platform': platform.system(),
        'python': sys.executable,
    }
    if detailed:
        tools = {}
        for name in REQUIRED_BINARIES + ['deno', 'node']:
            path = resolve_binary(name)
            ver_flag = '--version' if name in ('yt-dlp', 'deno', 'node') else '-version'
            tools[name] = {'path': path, **(_probe([path, ver_flag]) if path else {'ok': False})}
        result['tools'] = tools
    return result


def cmd_check():
    status = _status()
    if status['can_proceed']:
        return 0
    print(f"[watch] Missing {', '.join(status['missing_binaries'])}.", file=sys.stderr)
    return 2


def cmd_json():
    print(json.dumps(_status(detailed=True), indent=2))
    return 0


def cmd_configure(backend=None, detail=None, engine=None, grid=None):
    _scaffold_env()
    updates: dict[str, str] = {'SETUP_COMPLETE': 'true'}
    if engine:
        updates['WATCH_ENGINE'] = engine
    if detail:
        updates['WATCH_DETAIL'] = detail
    if backend:
        updates['WATCH_WHISPER_BACKEND'] = backend
    if grid:
        updates['WATCH_GRID'] = grid
    write_settings(updates, CONFIG_FILE)
    if engine == 'gemini' and not load_gemini_key():
        print(f'[setup] Add GEMINI_API_KEY privately to {CONFIG_FILE}, then rerun --engine gemini.', file=sys.stderr)
        return 3
    if backend in ('groq', 'openai') and not load_api_key(backend)[1]:
        print(f'[setup] Add {backend.upper()}_API_KEY privately to {CONFIG_FILE}, then rerun --backend {backend}.', file=sys.stderr)
        return 3
    print(f'[setup] agent-watch is ready. Configuration: {CONFIG_FILE}')
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--json', action='store_true')
    parser.add_argument('--backend', choices=['auto', 'faster-whisper', 'groq', 'openai', 'whisperx', 'none'])
    parser.add_argument('--detail', choices=sorted(DETAILS))
    parser.add_argument('--engine', choices=sorted(ENGINES))
    parser.add_argument('--grid', type=str)
    args = parser.parse_args()
    try:
        if args.check:
            return cmd_check()
        if args.json:
            return cmd_json()
        return cmd_configure(args.backend, args.detail, args.engine, args.grid)
    except (ConfigError, OSError, ValueError) as exc:
        print(f'[setup] {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    configure_stdio()
    raise SystemExit(main())
