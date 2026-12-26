#!/usr/bin/env python3
"""Read an Instagram Reel: metadata + caption + spoken transcript.

Usage:
    python read_reel.py "<instagram reel url>"

Pipeline:
    1. yt-dlp pulls the reel metadata (author, duration, caption) and the audio track,
       authenticated with the Netscape cookies file next to this script.
    2. faster-whisper ("base", int8, CPU) transcribes the audio with language auto-detect.
    3. The temporary audio file is always deleted.

If Instagram rejects the saved session (401/403 - typically an expired `sessionid`),
one bounded retry runs without the session cookie so public reels still work; the
report then says the session was rejected and that cookies.txt should be refreshed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HELPER_DIR = Path(__file__).resolve().parent
COOKIES = HELPER_DIR / "cookies.txt"

# Agent Reach ships a private ffmpeg; use it when PATH has none.
AGENT_REACH_FFMPEG_DIR = Path.home() / ".agent-reach" / "tools" / "ffmpeg" / "bin"

MODEL_SIZE = "base"
COMPUTE_TYPE = "int8"
SLEEP_REQUESTS = "2"

# Set when the saved session was refused and the reel had to be read anonymously.
SESSION_REJECTED = False

# yt-dlp stderr fragments that mean "the session, not the URL, is the problem".
AUTH_HINTS = (
    "login required",
    "login_required",
    "checkpoint",
    "cookies",
    "cookie",
    "401",
    "403",
    "unauthorized",
    "forbidden",
    "consent",
    "rate-limit",
    "rate limit",
    "too many requests",
    "not available in your country",
    "private",
)

# yt-dlp says this when Instagram answers without media: deleted, private, or region-locked.
ACCESS_HINTS = ("empty media response", "not granting access")

BAR = "=" * 66
SUB = "-" * 66


def setup_console() -> None:
    """Windows consoles default to a legacy code page; captions are not ASCII."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass


def note(message: str) -> None:
    """Progress goes to stderr so stdout stays a clean, paste-friendly report."""
    print(message, file=sys.stderr, flush=True)


def fail(message: str, code: int = 1) -> "NoReturn":
    print()
    print(BAR)
    print(" REEL READ FAILED")
    print(BAR)
    print(message.strip())
    print()
    sys.exit(code)


def cookies_message(detail: str) -> str:
    return (
        "Instagram refused the request (401 / 403). Two possible causes:\n"
        "  a) the saved session in cookies.txt has expired, or\n"
        "  b) this post is private, deleted, or region-locked for that account.\n\n"
        "Check both:\n"
        "  1. Open the link in your browser while logged in to Instagram.\n"
        "     - It does not play there  -> the post itself is unavailable to your account.\n"
        "     - It plays there          -> refresh the cookies below and retry.\n"
        f"  2. Overwrite (Netscape cookies.txt, exported while logged in to www.instagram.com):\n"
        f"       {COOKIES}\n"
        f"  3. Re-run: python \"{Path(__file__)}\" \"<reel url>\"\n\n"
        f"--- yt-dlp said ---\n{detail.strip()[:1500]}"
    )


def access_message(detail: str) -> str:
    return (
        "Instagram returned no media for this link, which usually means the post is deleted,\n"
        "private, age-restricted, or blocked in your region - not a fault in this script.\n\n"
        "Open the link in your browser while logged in. If it plays there, the saved session is\n"
        f"the problem: refresh {COOKIES} and re-run.\n\n"
        f"--- yt-dlp said ---\n{detail.strip()[:1500]}"
    )


def find_ffmpeg() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    candidate = AGENT_REACH_FFMPEG_DIR / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    return str(candidate) if candidate.exists() else None


def yt_dlp_command() -> list[str]:
    """Prefer an installed yt-dlp binary, else the module inside this venv."""
    found = shutil.which("yt-dlp")
    if found:
        return [found]
    return [sys.executable, "-m", "yt_dlp"]


def child_env(ffmpeg: str | None) -> dict[str, str]:
    env = os.environ.copy()
    if ffmpeg:
        env["PATH"] = str(Path(ffmpeg).parent) + os.pathsep + env.get("PATH", "")
        env["FFMPEG_BINARY"] = ffmpeg
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def looks_like_auth_problem(text: str) -> bool:
    low = text.lower()
    return any(hint in low for hint in AUTH_HINTS)


def looks_like_access_problem(text: str) -> bool:
    low = text.lower()
    return any(hint in low for hint in ACCESS_HINTS)


def format_duration(seconds: float | int | None) -> str:
    if not seconds:
        return "unknown"
    total = int(round(float(seconds)))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d} ({float(seconds):.1f}s)"
    return f"{minutes}:{secs:02d} ({float(seconds):.1f}s)"


def validate_url(url: str) -> None:
    if "instagram.com" not in url and "instagr.am" not in url:
        fail(
            f"That does not look like an Instagram link:\n  {url}\n\n"
            "Expected something like https://www.instagram.com/reel/XXXXXXXXXXX/",
            code=2,
        )


def check_prerequisites() -> str | None:
    if not COOKIES.exists():
        fail(
            "The Instagram cookies file is missing.\n\n"
            f"  expected: {COOKIES}\n\n"
            "Export your logged-in Instagram cookies as a Netscape cookies.txt file and save it there.",
            code=2,
        )
    if COOKIES.stat().st_size == 0:
        fail(f"The Instagram cookies file is empty: {COOKIES}", code=2)

    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        fail(
            "faster-whisper is not installed in this virtual environment.\n\n"
            f"  python: {sys.executable}\n\n"
            "Reinstall it with:\n"
            f'  uv pip install --python "{sys.executable}" -r "{HELPER_DIR / "requirements.txt"}"',
            code=2,
        )

    return find_ffmpeg()


def anonymous_cookies(cookies: Path) -> Path:
    """Same jar minus `sessionid`: the form Instagram accepts for public media."""
    target = cookies.with_name("cookies_anon.txt")
    kept: list[str] = []
    for line in cookies.read_text(encoding="utf-8", errors="replace").splitlines():
        fields = line.split("\t")
        if line.startswith("#") or len(fields) < 6 or fields[5] != "sessionid":
            kept.append(line)
    target.write_text("\n".join(kept) + "\n", encoding="utf-8")
    return target


def run_yt_dlp(url: str, cookies: Path, ffmpeg: str | None, env: dict[str, str], extra: list[str]) -> tuple[int, str, str]:
    cmd = yt_dlp_command() + ["--cookies", str(cookies), "--sleep-requests", SLEEP_REQUESTS, "--no-warnings", "--no-playlist"]
    cmd += extra
    if ffmpeg:
        cmd += ["--ffmpeg-location", ffmpeg]
    cmd.append(url)

    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    return proc.returncode, proc.stdout or "", (proc.stderr or "")


def run_with_fallback(url: str, cookies: Path, ffmpeg: str | None, env: dict[str, str], extra: list[str]) -> tuple[int, str, str]:
    """One bounded retry without the session cookie, for an expired/rejected login."""
    global SESSION_REJECTED
    code, out, err = run_yt_dlp(url, cookies, ffmpeg, env, extra)
    if code == 0:
        return code, out, err

    if looks_like_auth_problem(err or out):
        note(" saved session rejected by Instagram; retrying without it ...")
        code2, out2, err2 = run_yt_dlp(url, anonymous_cookies(cookies), ffmpeg, env, extra)
        if code2 == 0:
            SESSION_REJECTED = True
            return code2, out2, err2
        return code2, out2, err2 or err
    return code, out, err


def raise_for_failure(code: int, out: str, err: str, what: str) -> None:
    detail = err or out
    if looks_like_access_problem(detail):
        fail(access_message(detail), code=3)
    if looks_like_auth_problem(detail):
        fail(cookies_message(detail), code=3)
    fail(f"yt-dlp could not {what}.\n\n--- yt-dlp said ---\n{detail.strip()[:1500]}", code=1)


def fetch_metadata(url: str, cookies: Path, ffmpeg: str | None, env: dict[str, str]) -> dict:
    code, out, err = run_with_fallback(url, cookies, ffmpeg, env, ["--skip-download", "--dump-single-json"])
    if code != 0 or not out.strip():
        raise_for_failure(code, out, err, "read this reel")
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        fail(f"yt-dlp returned output I could not parse:\n\n{out[:1200]}", code=1)


def download_audio(url: str, cookies: Path, workdir: Path, ffmpeg: str | None, env: dict[str, str]) -> Path:
    template = str(workdir / "audio.%(ext)s")
    code, out, err = run_with_fallback(url, cookies, ffmpeg, env, ["-f", "bestaudio/best", "-o", template])
    if code != 0:
        raise_for_failure(code, out, err, "download the audio")

    audio = sorted(p for p in workdir.glob("audio.*") if p.is_file())
    if not audio:
        fail("yt-dlp reported success but produced no audio file.", code=1)
    return audio[0]


def transcribe(audio: Path) -> tuple[str, str, float]:
    from faster_whisper import WhisperModel

    model = WhisperModel(MODEL_SIZE, device="cpu", compute_type=COMPUTE_TYPE)
    segments, info = model.transcribe(
        str(audio),
        beam_size=5,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 500},
    )
    pieces = [segment.text.strip() for segment in segments if segment.text.strip()]
    return " ".join(pieces).strip(), info.language or "unknown", float(info.duration or 0.0)


def cleanup(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def main() -> None:
    setup_console()

    if len(sys.argv) != 2 or sys.argv[1] in {"-h", "--help"}:
        print(__doc__.strip())
        print()
        print('Example: python read_reel.py "https://www.instagram.com/reel/ABC123/"')
        sys.exit(0 if len(sys.argv) == 2 else 2)

    from urllib.parse import unquote

    url = unquote(sys.argv[1].strip())
    if not url.startswith(("http://", "https://")):
        url = "https://" + url.lstrip("/")

    validate_url(url)
    ffmpeg = check_prerequisites()
    env = child_env(ffmpeg)

    workdir = Path(tempfile.mkdtemp(prefix="reel_audio_"))
    # yt-dlp rewrites the jar it is given; work on a copy so cookies.txt stays exactly as exported.
    cookies = workdir / "cookies.txt"
    shutil.copyfile(COOKIES, cookies)

    audio: Path | None = None
    try:
        metadata = fetch_metadata(url, cookies, ffmpeg, env)

        author = metadata.get("uploader") or metadata.get("channel") or metadata.get("uploader_id") or "unknown"
        caption = (metadata.get("description") or metadata.get("title") or "").strip()
        duration = metadata.get("duration") or metadata.get("duration_seconds")

        note(" downloading audio ...")
        audio = download_audio(url, cookies, workdir, ffmpeg, env)
        note(f" transcribing with faster-whisper ({MODEL_SIZE}, {COMPUTE_TYPE}) ...")
        transcript, language, audio_duration = transcribe(audio)
    finally:
        if audio is not None:
            cleanup(audio)
        shutil.rmtree(workdir, ignore_errors=True)

    # Instagram often omits duration from Reel metadata; the decoded audio knows it.
    duration = duration or audio_duration

    print()
    print(BAR)
    print(" INSTAGRAM REEL")
    print(BAR)
    print(f" URL      : {url}")
    print(f" Author   : {author}")
    print(f" Duration : {format_duration(duration)}")
    if SESSION_REJECTED:
        print(" Session  : saved cookies were rejected - this reel was read anonymously.")
        print("            Refresh cookies.txt to read private or age-restricted reels.")
    print(SUB)
    print(" Caption")
    print(SUB)
    print(caption if caption else "(no caption)")
    print(SUB)
    print(f" Full Transcript  (language={language}, audio={audio_duration:.1f}s)")
    print(SUB)
    print(transcript if transcript else "(no speech detected)")
    print(BAR)
    print()


if __name__ == "__main__":
    main()
