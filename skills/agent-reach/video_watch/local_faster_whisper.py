"""Native local faster-whisper backend (shared with agent-reach reel_helper .venv).

Automatically uses CUDA float16 when cuBLAS 12 is available, otherwise goes
directly to fast CPU int8 with Silero VAD filtering and accurate language detection.
"""
from __future__ import annotations

import ctypes
import sys
from pathlib import Path

from config import ConfigError, get_config
from transcribe import Segments


MODELS = {
    'tiny', 'base', 'small', 'medium', 'large', 'large-v1', 'large-v2', 'large-v3',
    'large-v3-turbo', 'turbo', 'distil-large-v3', 'tiny.en', 'base.en', 'small.en', 'medium.en',
}


def is_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except ImportError:
        return False


def cuda_runtime_ready() -> bool:
    """Return True only when both a CUDA device and cublas64_12 are usable."""
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() < 1:
            return False
    except Exception:
        return False
    for lib in ('cublas64_12.dll', 'libcublas.so.12'):
        try:
            ctypes.CDLL(lib)
            return True
        except OSError:
            continue
    return False


def _resolve_device(cfg: dict) -> tuple[str, str]:
    device = cfg.get('faster_whisper_device', 'auto').lower()
    compute = cfg.get('faster_whisper_compute_type', 'auto').lower()
    if device not in ('auto', 'cuda', 'cpu'):
        raise ConfigError('WATCH_FASTER_WHISPER_DEVICE must be auto, cuda, or cpu.')
    if compute not in ('auto', 'default', 'int8', 'int8_float16', 'float16', 'float32'):
        raise ConfigError('WATCH_FASTER_WHISPER_COMPUTE_TYPE must be auto, default, int8, int8_float16, float16, or float32.')

    if device == 'auto':
        device = 'cuda' if cuda_runtime_ready() else 'cpu'
    if compute == 'auto':
        compute = 'float16' if device == 'cuda' else 'int8'
    return device, compute


def _run_model(audio: Path, model_name: str, device: str, compute_type: str, language: str | None) -> Segments:
    from faster_whisper import WhisperModel

    model = WhisperModel(model_name, device=device, compute_type=compute_type)
    raw_segments, info = model.transcribe(
        str(audio),
        language=language or None,
        beam_size=5,
        vad_filter=True,
        vad_parameters={'min_silence_duration_ms': 500},
    )
    out = Segments(language=getattr(info, 'language', None) or 'unknown')
    for seg in raw_segments:
        text = (seg.text or '').strip()
        if text:
            out.append({
                'start': round(float(seg.start), 3),
                'end': round(float(seg.end), 3),
                'text': text,
            })
    out.no_speech = not out
    return out


def transcribe_audio(audio: Path, cfg: dict | None = None) -> tuple[Segments, str]:
    """Transcribe an extracted audio file locally. Returns (segments, label)."""
    if not is_available():
        raise SystemExit(
            'faster-whisper is not installed in this Python environment. '
            'Run via agent-watch (or reel_helper\\.venv\\Scripts\\python.exe).'
        )
    cfg = dict(get_config(backend_override='faster-whisper') if cfg is None else cfg)
    model_name = cfg.get('faster_whisper_model', 'base')
    if model_name not in MODELS:
        raise ConfigError(f'WATCH_FASTER_WHISPER_MODEL "{model_name}" is not a recognized Whisper model.')
    language = cfg.get('faster_whisper_language') or None
    device, compute_type = _resolve_device(cfg)

    print(
        f'[watch] transcribing locally via faster-whisper ({model_name}, {device}/{compute_type})…',
        file=sys.stderr,
        flush=True,
    )
    try:
        segments = _run_model(audio, model_name, device, compute_type, language)
        used = f'faster-whisper {model_name} ({device}/{compute_type}, language {segments.language})'
        return segments, used
    except RuntimeError as exc:
        if device == 'cuda' and cfg.get('faster_whisper_device', 'auto').lower() == 'auto':
            print(
                f'[watch] CUDA faster-whisper unavailable ({exc}); falling back to cpu/int8…',
                file=sys.stderr,
                flush=True,
            )
            segments = _run_model(audio, model_name, 'cpu', 'int8', language)
            used = f'faster-whisper {model_name} (cpu/int8, language {segments.language})'
            return segments, used
        raise SystemExit(f'faster-whisper failed ({device}/{compute_type}): {exc}') from None
    except Exception as exc:
        raise SystemExit(f'faster-whisper transcription failed: {exc}') from None
