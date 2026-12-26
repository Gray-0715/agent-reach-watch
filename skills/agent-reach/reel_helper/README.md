# reel_helper — Instagram Reel reader for the `agent-reach` skill

Reads an Instagram Reel's **caption + spoken transcript** using the saved Instagram session.

## Run it

```powershell
%USERPROFILE%\.agents\skills\agent-reach\reel_helper\.venv\Scripts\python.exe `
  %USERPROFILE%\.agents\skills\agent-reach\reel_helper\read_reel.py "<instagram reel url>"
```

Output sections: `Author`, `Duration`, `Caption`, `Full Transcript`.
The downloaded audio goes to a temp folder and is deleted when the run ends.

## What is in here

| Path | Purpose |
|---|---|
| `.venv\` | Private venv (Python 3.12) with `faster-whisper` + `yt-dlp` |
| `cookies.txt` | Netscape cookies for `www.instagram.com` (read-only use; never printed) |
| `read_reel.py` | The reader script |
| `requirements.txt` | Pinned dependency set for rebuilds |

`ffmpeg` is not bundled: the script uses `ffmpeg` from `PATH` when present, otherwise Agent
Reach's private copy at `%USERPROFILE%\.agent-reach\tools\ffmpeg\bin\ffmpeg.exe`.
`yt-dlp` resolves from `PATH` first, otherwise from this venv (`python -m yt_dlp`).

`cookies.txt` is never modified by the script: each run copies it into a temp folder, because
yt-dlp rewrites the cookie jar it is handed (that rewrite is what silently drops `sessionid`).

## If the session is rejected

When Instagram answers `401 / 403`, the script retries **once** without the `sessionid` cookie so
public reels still work. The report then shows:

```
 Session  : saved cookies were rejected - this reel was read anonymously.
            Refresh cookies.txt to read private or age-restricted reels.
```

Refresh the cookies as described below to read private, followers-only, or age-restricted reels.

## Refreshing an expired login

Symptom: `REEL READ FAILED` + "Instagram refused the request" / `login required` / 401 / 403.

1. Log in to Instagram in your browser.
2. Re-export the `www.instagram.com` cookies as a Netscape `cookies.txt`.
3. Overwrite `%USERPROFILE%\.agents\skills\agent-reach\reel_helper\cookies.txt`.
4. Re-run the same command.

Never paste cookies into chat; the file is read by the script only.

## First-run note

The first transcription downloads the whisper `base` model (~140 MB) into the Hugging Face cache
(`%USERPROFILE%\.cache\huggingface`). Later runs are offline.

## ⚠️ `agent-reach update` overwrites SKILL.md

`agent-reach update` rewrites `~\.agents\skills\agent-reach\SKILL.md` from the upstream template,
which drops the top-priority Reel rule. After any update, paste this block back into `SKILL.md`
immediately above the `## 选路` section (and keep the `reel_helper\` folder — it is not touched):

```markdown
## 最高优先级：Instagram Reel / 帖子链接

用户贴出 `instagram.com/reel/` 或 `instagram.com/p/` 的链接，或者说"读一下/转录这个 Reel"时，**不要**跑 `agent-reach instagram`（它只能拿到主页和帖子列表，拿不到文案和语音）。直接跑这一条，拿文案 + 语音转录：

```powershell
%USERPROFILE%\.agents\skills\agent-reach\reel_helper\.venv\Scripts\python.exe %USERPROFILE%\.agents\skills\agent-reach\reel_helper\read_reel.py "<url>"
```

- 输出固定四段：`Author` / `Duration` / `Caption` / `Full Transcript`；音频临时文件在结束时删除。
- 首次运行会下载 whisper `base` 模型（约 140MB），之后本地可用。
- 报 cookies 失效时，只告诉用户重新导出 `www.instagram.com` 的 cookies 覆盖 `reel_helper\cookies.txt`；绝不代登录、不打开或输出 cookie 内容。
- 纯图片帖（`/p/` 且无视频）可能没有音轨：此时照样给 `Caption`，并说明没有可转录的语音，不要编造转录。
- 这条规则优先于下面的通用"选路"；其他 Instagram 页面（主页、多图帖列表）仍走 `agent-reach instagram`。
```

## Rebuilding from scratch

```powershell
$helper = "%USERPROFILE%\.agents\skills\agent-reach\reel_helper"
uv venv --python 3.12 "$helper\.venv"
uv pip install --python "$helper\.venv\Scripts\python.exe" -r "$helper\requirements.txt"
```

`requirements.txt` pins `av<19`: PyAV 19 removed the `metadata_errors` kwarg that
faster-whisper 1.2.1 passes to `av.open()`, and transcription fails with
`TypeError: open() got an unexpected keyword argument 'metadata_errors'` on av 19.
