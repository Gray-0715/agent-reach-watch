#!/usr/bin/env python3
"""agent-watch entry point (under agent-reach): download video, build labeled contact sheets + frames,
and pull captions or fast local faster-whisper transcripts.

Optimized to work across EVERY agent and model in T3 Code (Antigravity Gemini, Codex GPT-6,
Claude, OpenCode DeepSeek / Muse Glimmer 1.5, and DSH).
"""
from __future__ import annotations

import argparse
import math
import shutil
import sys
import tempfile
from pathlib import Path


SCRIPT_DIR = Path(__file__).parent.resolve()
sys.path.insert(0, str(SCRIPT_DIR))

from config import ConfigError, frame_cap, get_config, load_gemini_key, parse_grid, resolve_engine  # noqa: E402
import gemini  # noqa: E402
from download import auth_args, download, fetch_captions, is_url  # noqa: E402
from frames import (  # noqa: E402
    MAX_FPS, auto_fps, auto_fps_focus, build_contact_sheets, extract_at_timestamps,
    extract_keyframes, extract_scene_or_uniform, format_time, get_metadata,
    merge_frames, parse_time, parse_timestamps, validate_controls,
)
from local_faster_whisper import is_available as faster_whisper_available  # noqa: E402
from runtime import configure_stdio  # noqa: E402
from transcribe import filter_range, format_transcript, parse_vtt  # noqa: E402
from whisper import load_api_key, transcribe_video  # noqa: E402


LOCAL_ONLY_FLAGS = (
    ('--detail', 'detail'), ('--fps', 'fps'), ('--max-frames', 'max_frames'),
    ('--timestamps', 'timestamps'), ('--whisper', 'whisper'), ('--sub-lang', 'sub_lang'),
    ('--grid', 'grid'),
)
COMPACT_TRANSCRIPT_LIMIT = 4000


def run_gemini(args, config, key, start_sec, end_sec, auth) -> int:
    """Google watches the video directly via Gemini API. No silent local fallback."""
    ignored = [flag for flag, name in LOCAL_ONLY_FLAGS if getattr(args, name) is not None]
    ignored += [flag for flag, on in (('--no-whisper', args.no_whisper), ('--no-dedup', args.no_dedup)) if on]
    clip = (start_sec, end_sec) if start_sec is not None or end_sec is not None else None
    uploaded, warning, result, error, sent, work = None, None, None, None, 'URL sent to Google', None
    try:
        if gemini.is_youtube(args.source):
            video = {'uri': args.source}
        else:
            parent = Path(args.out_dir).expanduser().resolve() if args.out_dir else None
            if parent:
                parent.mkdir(parents=True, exist_ok=True)
            sent = 'not sent to Google'
            work = Path(tempfile.mkdtemp(prefix='watch-', dir=parent))
            print('[watch] downloading media…' if is_url(args.source) else '[watch] using local file…', file=sys.stderr)
            media = download(args.source, work / 'download', **(auth if is_url(args.source) else {}))
            sent = 'upload to Google failed'
            print('[watch] uploading to the Gemini Files API…', file=sys.stderr)
            uploaded = gemini.upload_file(Path(media['video_path']), key)
            video = {'uri': uploaded['uri'], 'mime_type': uploaded['mime_type']}
            sent = 'video uploaded to Google, deleted after the answer'
        print(f"[watch] asking {config['gemini_model']}…", file=sys.stderr)
        result = gemini.ask(video, args.question, model=config['gemini_model'], key=key,
                            clip=clip, timeout=config['gemini_timeout'])
    except SystemExit as exc:
        error = str(exc)
    finally:
        if uploaded:
            warning = gemini.delete_file(uploaded['name'], key)
        if work:
            shutil.rmtree(work, ignore_errors=True)

    print()
    print('# agent-watch: video report')
    print()
    print(f'- **Source:** {args.source} ({sent})')
    print(f"- **Engine:** {config['gemini_model']} ({result['processing'] if result else 'failed'})")
    if clip:
        print(f"- **Focus range:** {format_time(start_sec or 0)} -> {format_time(end_sec) if end_sec is not None else 'end'}")
    if ignored:
        print(f"- **Ignored local options:** {', '.join(ignored)} (these only apply with --engine local)")
    if result and result['total_tokens'] is not None:
        print(f"- **Gemini tokens:** {result['total_tokens']}")
    if warning:
        print(f'- **Cleanup warning:** {warning}')
    print()
    if error:
        print('## Unavailable evidence')
        print()
        print(f'- {error}')
        return 1
    print('## Answer (from Gemini)')
    print()
    print("_These are Gemini's observations of the video, not frames you viewed yourself. "
          'Relay them as such; rerun with `--engine local` to inspect frames directly._')
    print()
    print(result['text'])
    return 0


def _resolve_whisper_backend(backend_choice: str) -> tuple[str | None, str | None]:
    if backend_choice == 'none':
        return None, None
    if backend_choice == 'faster-whisper':
        return ('faster-whisper', None) if faster_whisper_available() else (None, None)
    if backend_choice == 'whisperx':
        return 'whisperx', None
    if backend_choice == 'auto':
        if faster_whisper_available():
            return 'faster-whisper', None
        return load_api_key(None)
    return load_api_key(backend_choice)


def main() -> int:
    ap = argparse.ArgumentParser(
        prog='agent-watch',
        description='Watch any video (URL or local file): contact sheets, deduplicated frames, captions & local transcription.',
    )
    ap.add_argument('source', help='Video URL or local file path')
    ap.add_argument('--max-frames', type=int, default=None, help='Override frame cap')
    ap.add_argument('--resolution', type=int, default=512, help='Individual frame width in pixels (default 512)')
    ap.add_argument('--fps', type=float, default=None, help='Override auto-fps')
    ap.add_argument(
        '--detail',
        choices=['transcript', 'efficient', 'balanced', 'token-burner'],
        default=None,
        help='Fidelity dial: transcript (no frames), efficient (keyframes, cap 36), '
             'balanced (scene, cap 72), token-burner (scene, uncapped).',
    )
    ap.add_argument(
        '--timestamps', type=str, default=None,
        help='Comma-separated timestamps (SS, MM:SS, HH:MM:SS) to pin cue frames.',
    )
    ap.add_argument('--start', type=str, default=None, help='Range start (SS, MM:SS, or HH:MM:SS)')
    ap.add_argument('--end', type=str, default=None, help='Range end (SS, MM:SS, or HH:MM:SS)')
    ap.add_argument('--out-dir', type=str, default=None, help='Parent working directory (default: system temp)')
    ap.add_argument('--no-whisper', action='store_true', help='Disable speech transcription fallback; captions still work.')
    ap.add_argument(
        '--whisper', choices=['faster-whisper', 'groq', 'openai', 'whisperx'], default=None,
        help='Select fallback speech backend (default: faster-whisper).',
    )
    ap.add_argument('--no-dedup', action='store_true', help='Disable near-duplicate frame removal.')
    ap.add_argument('--sub-lang', default=None, help='Exact caption language preference (default: auto/native)')
    sheets_grp = ap.add_mutually_exclusive_group()
    sheets_grp.add_argument('--contact-sheet', dest='contact_sheet', action='store_true', default=None,
                            help='Generate labeled contact sheet grids (default: on when >= 4 frames).')
    sheets_grp.add_argument('--no-contact-sheet', dest='contact_sheet', action='store_false',
                            help='Skip contact sheet generation and list individual frames only.')
    ap.add_argument('--grid', type=str, default=None, help='Contact sheet grid size COLSxROWS (default: 3x3).')
    ap.add_argument('--compact', action='store_true',
                    help='Compact output for tight-context models (e.g. 16K context): saves long transcript to a file.')
    cookies = ap.add_mutually_exclusive_group()
    cookies.add_argument('--cookies', default=None, help='Explicit cookie file (yt-dlp may update this jar)')
    cookies.add_argument('--cookies-from-browser', default=None, help='Explicit yt-dlp browser selector')
    ap.add_argument('--engine', choices=['auto', 'gemini', 'local'], default=None,
                    help='local: contact sheets + frames + transcript locally. gemini: Google Gemini API (needs GEMINI_API_KEY).')
    ap.add_argument('--question', default=None, help='User question (passed to Gemini engine; noted in report).')
    args = ap.parse_args()
    if args.no_whisper and args.whisper:
        ap.error('--no-whisper conflicts with --whisper')

    config = get_config(backend_override='none' if args.no_whisper else args.whisper)
    detail = args.detail or config['detail']
    max_frames = args.max_frames if args.max_frames is not None else frame_cap(detail)
    budget_cap = max_frames if max_frames is not None else 72
    start_sec, end_sec = parse_time(args.start), parse_time(args.end)
    validate_controls(args.resolution, max_frames, start_sec, end_sec, args.fps)
    cue_timestamps = parse_timestamps(args.timestamps)
    cols, rows = parse_grid(args.grid or config['grid'])
    want_sheets = config['contact_sheet'] if args.contact_sheet is None else args.contact_sheet

    backend_choice = 'none' if args.no_whisper else args.whisper or config['whisper_backend']
    cookies_file = args.cookies if args.cookies is not None else (None if args.cookies_from_browser else config['cookies_file'])
    cookies_browser = args.cookies_from_browser if args.cookies_from_browser is not None else (None if args.cookies else config['cookies_from_browser'])
    auth_args(cookies_file, cookies_browser)
    auth = {'cookies_file': cookies_file, 'cookies_from_browser': cookies_browser}

    gemini_key = load_gemini_key()
    if resolve_engine(args.engine or config['engine'], bool(gemini_key)) == 'gemini':
        return run_gemini(args, config, gemini_key, start_sec, end_sec, auth)

    parent = Path(args.out_dir).expanduser().resolve() if args.out_dir else None
    if parent:
        parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='watch-', dir=parent))
    print(f'[watch] working dir: {work}', file=sys.stderr)
    url_source = is_url(args.source)
    dl = {'subtitle_path': None, 'info': {}, 'downloaded': False}
    errors = []
    all_segments = []
    track_available = False
    transcript_source = None
    video_path = None
    visual_error = None
    gaps = []

    if url_source:
        print('[watch] checking metadata/captions via yt-dlp…', file=sys.stderr)
        dl = fetch_captions(args.source, work / 'download', sub_lang=args.sub_lang or config['sub_lang'], **auth)
        errors.extend(dl.get('errors', []))
        if dl.get('subtitle_path'):
            try:
                all_segments = parse_vtt(dl['subtitle_path'])
                track_available = bool(all_segments)
                track = dl.get('caption_track') or {}
                transcript_source = (
                    f"captions ({track.get('language', 'unknown')}, "
                    f"{track.get('kind', 'unknown')}, {track.get('provenance', 'unknown')})"
                )
            except (OSError, ValueError) as exc:
                errors.append(f'Caption parsing failed: {exc}')

    audio_only = detail == 'transcript' and not cue_timestamps
    need_media = not (audio_only and (track_available or backend_choice == 'none') and url_source)
    if need_media:
        try:
            print('[watch] downloading media…' if url_source else '[watch] using local file…', file=sys.stderr)
            media = download(args.source, work / 'download', audio_only=audio_only,
                             **({'context': dl, **auth} if url_source else {}))
            dl.update(media)
            video_path = dl['video_path']
        except SystemExit as exc:
            visual_error = f'Media unavailable: {exc}'
            errors.append(visual_error)

    try:
        duration = float((dl.get('info') or {}).get('duration') or 0)
        if not math.isfinite(duration) or duration < 0:
            duration = 0.0
    except (TypeError, ValueError):
        duration = 0.0
    meta = {'duration_seconds': duration, 'width': None, 'height': None, 'codec': None,
            'has_audio': False, 'has_video': False}
    if video_path:
        try:
            meta = get_metadata(video_path)
        except SystemExit as exc:
            visual_error = f'Visuals/audio metadata unavailable: {exc}'
            errors.append(visual_error)

    full_duration = meta['duration_seconds']
    if full_duration > 0 and start_sec is not None and start_sec >= full_duration:
        raise SystemExit(f'--start {start_sec:.1f}s is past end of video ({full_duration:.1f}s)')
    effective_start = start_sec or 0.0
    effective_end = min(end_sec, full_duration) if end_sec is not None and full_duration > 0 else end_sec or full_duration
    effective_duration = max(0.0, effective_end - effective_start)
    focused = start_sec is not None or end_sec is not None
    fps, target = (auto_fps_focus if focused else auto_fps)(effective_duration, max_frames=budget_cap)
    if args.fps is not None:
        fps = min(args.fps, MAX_FPS)
        target = max(1, int(round(fps * effective_duration)))

    frames, cue_frames = [], []
    frame_meta = {'engine': 'none', 'candidate_count': 0, 'selected_count': 0, 'fallback': False}
    cue_meta = {}
    detail_budget = max_frames
    if video_path and meta.get('has_video', bool(meta.get('width'))):
        try:
            if cue_timestamps:
                cue_frames, cue_meta = extract_at_timestamps(
                    video_path, work / 'frames', cue_timestamps, resolution=args.resolution,
                    max_frames=max_frames, start_seconds=start_sec, end_seconds=effective_end or end_sec)
            detail_budget = None if max_frames is None else max_frames - len(cue_frames)
            if detail != 'transcript' and detail_budget != 0:
                kwargs = dict(resolution=args.resolution, max_frames=detail_budget,
                              start_seconds=start_sec, end_seconds=effective_end or end_sec, dedup=not args.no_dedup)
                if detail == 'efficient':
                    frames, frame_meta = extract_keyframes(video_path, work / 'frames', **kwargs)
                else:
                    frames, frame_meta = extract_scene_or_uniform(video_path, work / 'frames', fps=fps, target_frames=target, **kwargs)
        except SystemExit as exc:
            visual_error = f'Visual extraction unavailable: {exc}'
            errors.append(visual_error)
    elif video_path and not visual_error and (detail != 'transcript' or cue_timestamps):
        visual_error = 'No video stream; visual evidence is unavailable.'
    if cue_frames:
        frames = merge_frames(frames, cue_frames)

    sheets = []
    if want_sheets and len(frames) >= 4:
        sheets = build_contact_sheets(frames, work / 'sheets', cols=cols, rows=rows, video_meta=meta)

    transcript_state = 'missing'
    if not track_available and backend_choice != 'none' and video_path and meta.get('has_audio'):
        backend, api_key = _resolve_whisper_backend(backend_choice)
        if backend:
            try:
                all_segments, used_backend = transcribe_video(video_path, work / 'audio.mp3', backend=backend, api_key=api_key)
                gaps = getattr(all_segments, 'gaps', [])
                track_available = True
                transcript_state = 'no speech' if not all_segments else 'available'
                if used_backend == 'whisperx':
                    language = config['whisperx_language'] or 'auto (unverified)'
                    transcript_source = f"whisper (whisperx {config['whisperx_model']}, language {language})"
                elif used_backend.startswith('faster-whisper'):
                    transcript_source = f'whisper ({used_backend})'
                else:
                    transcript_source = f'whisper ({used_backend})'
            except SystemExit as exc:
                transcript_state = 'failed'
                errors.append(f'Transcription failed: {exc}')
        else:
            transcript_state = f'unavailable: backend {backend_choice} is not configured'
    elif not track_available and backend_choice == 'none':
        transcript_state = 'fallback disabled; no captions available'
    elif not track_available and video_path and not meta.get('has_audio'):
        transcript_state = 'no audio stream' if not visual_error else 'audio metadata unavailable'

    transcript_segments = filter_range(all_segments, start_sec, end_sec) if focused else all_segments
    transcript_text = format_transcript(transcript_segments)
    if track_available:
        transcript_state = 'available' if transcript_segments else ('no speech in selected range' if focused and all_segments else 'no speech')
    for error in errors:
        print(f'[watch] {error}', file=sys.stderr)

    transcript_file = None
    if transcript_text:
        transcript_file = work / 'transcript.txt'
        transcript_file.write_text(transcript_text + '\n', encoding='utf-8')

    info = dl.get('info') or {}

    print()
    print('# agent-watch: video report')
    print()
    print(f'- **Source:** {args.source}')
    if video_path:
        print(f'- **Local media:** `{video_path}`')
    if visual_error:
        print(f'- **Visual status:** {visual_error}')
    if dl.get('session_rejected'):
        print('- **Session note:** saved Instagram cookies were rejected; fetched anonymously (refresh `reel_helper/cookies.txt` for private/age-restricted reels).')
    if errors:
        print('- **Result:** partial evidence' if frames or transcript_segments else '- **Result:** unavailable evidence')
    if info.get('title'):
        print(f"- **Title:** {info['title']}")
    if info.get('uploader'):
        print(f"- **Uploader:** {info['uploader']}")
    print(f'- **Duration:** {format_time(full_duration)} ({full_duration:.1f}s)')
    if focused:
        print(f'- **Focus range:** {format_time(effective_start)} -> {format_time(effective_end)} ({effective_duration:.1f}s)')
    if meta.get('width') and meta.get('height'):
        print(f"- **Resolution:** {meta['width']}x{meta['height']} ({meta.get('codec') or 'unknown codec'})")
    range_mode = 'focused' if focused else 'full'
    print(f'- **Detail:** {detail}')
    detail_count = frame_meta.get('selected_count', 0)
    if detail != 'transcript':
        cap_label = 'unlimited' if detail_budget is None else str(detail_budget)
        engine = frame_meta.get('engine', 'scene')
        fallback = ' fallback' if frame_meta.get('fallback') else ''
        deduped = frame_meta.get('deduped_count', 0)
        dedup_note = f", {deduped} near-duplicate{'s' if deduped != 1 else ''} dropped" if deduped else ''
        print(
            f"- **Frames:** {detail_count} selected from {frame_meta.get('candidate_count', detail_count)} "
            f'candidates ({engine}{fallback}{dedup_note}, {range_mode} range, budget {target}, cap {cap_label})'
        )
    elif not cue_frames:
        print('- **Frames:** skipped (transcript detail)')
    if sheets:
        print(f'- **Contact sheets:** {len(sheets)} sheet(s) ({cols}x{rows} max grid) covering all {len(frames)} frames')
    if cue_frames:
        dropped = cue_meta.get('dropped_out_of_window', 0)
        drop_note = f', {dropped} dropped outside range' if dropped else ''
        print(f'- **Cue frames:** {len(cue_frames)} at transcript-flagged timestamps (transcript-cue{drop_note})')
    if frames:
        print(f'- **Frame size:** max {args.resolution}px wide, max 1998px tall')
    if transcript_segments:
        in_range = ' in range' if focused else ''
        print(f"- **Transcript:** {len(transcript_segments)} segments{in_range} (via {transcript_source or 'captions'})")
        if transcript_file:
            print(f'- **Transcript file:** `{transcript_file}`')
    else:
        print(f'- **Transcript:** {transcript_state}')
    if gaps:
        print('- **Transcript status:** partial; missing intervals:')
        for gap in gaps:
            end = gap['end'] if gap['end'] is not None else full_duration
            print(f"  - {format_time(gap['start'])} -> {format_time(end)}")

    if info.get('description'):
        print()
        print('## Caption / Description')
        print()
        print(info['description'])

    if detail == 'token-burner' and len(frames) > 250:
        print()
        print(f'> **Warning:** token-burner detail selected {len(frames)} frames. This may use many image tokens.')

    if not focused and full_duration > 600 and detail not in ('transcript', 'token-burner'):
        mins = int(full_duration // 60)
        print()
        print(
            f'> **Tip:** This is a {mins}-minute video. For dense detail on a specific section, '
            're-run with `--start HH:MM:SS --end HH:MM:SS`.'
        )

    if sheets:
        print()
        print('## Contact Sheets (Read These First)')
        print()
        print(
            '**View the contact sheet image(s) below first** with your image-viewing tool to scan the entire '
            'video in minimal calls. Each tile is labeled `#NN MM:SS`. Only open individual full-res frames '
            'below when you need to read small text, code, or fine visual details.'
        )
        print()
        for sheet in sheets:
            first_f = sheet['frames'][0]
            last_f = sheet['frames'][-1]
            print(
                f"- `{sheet['path']}` (grid {sheet['grid']}, frames #{first_f['index'] + 1:02d}-#{last_f['index'] + 1:02d}, "
                f"t={format_time(first_f['timestamp_seconds'])}..{format_time(last_f['timestamp_seconds'])})"
            )

    print()
    print('## Frames')
    print()
    if frames:
        print(f"Individual frames dir: `{work / 'frames'}`")
        if args.compact and sheets:
            print(f'_Compact mode: {len(frames)} individual frames omitted because contact sheets are listed above._')
        else:
            if not sheets:
                print('**View each frame path below with your image-viewing tool.**')
            print()
            for frame in frames:
                print(
                    f"- `#{frame['index'] + 1:02d}` `{frame['path']}` "
                    f"(t={format_time(frame['timestamp_seconds'])}, reason={frame.get('reason', 'selected')})"
                )
    else:
        print('_No frames extracted._')

    print()
    print('## Transcript')
    print()
    if transcript_text:
        label = transcript_source or 'captions'
        if focused:
            print(f'_Source: {label}. Filtered to {format_time(effective_start)} -> {format_time(effective_end)}:_')
        else:
            print(f'_Source: {label}._')
        print()
        if args.compact and len(transcript_text) > COMPACT_TRANSCRIPT_LIMIT:
            print('```')
            print(transcript_text[:COMPACT_TRANSCRIPT_LIMIT].rstrip())
            print(f'\n... [truncated for --compact; full transcript saved at {transcript_file}]')
            print('```')
        else:
            print('```')
            print(transcript_text)
            print('```')
    else:
        print(f'_{transcript_state.capitalize()}._')
        if detail == 'transcript' and not track_available:
            print('_Re-run with `--detail balanced` for visual evidence._')

    if errors:
        print()
        print('## Unavailable evidence')
        for error in errors:
            print(f'- {error}')

    print()
    print('---')
    print(f'_Work dir: `{work}` - delete when done._')

    return 1 if errors and not frames and not transcript_segments and not track_available else 0


if __name__ == '__main__':
    configure_stdio()
    try:
        raise SystemExit(main())
    except (ConfigError, OSError) as exc:
        raise SystemExit(str(exc)) from None
