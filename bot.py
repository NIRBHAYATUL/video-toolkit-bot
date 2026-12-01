import os, asyncio, re, shutil, subprocess, time, glob, json
from telethon import TelegramClient, events, Button
from telethon.tl.types import DocumentAttributeVideo

API_ID = int(os.environ["API_ID"]); API_HASH = os.environ["API_HASH"]; TOKEN = os.environ["BOT_TOKEN"]
OWNERS = {int(x) for x in os.environ.get("OWNER_IDS", "").split(",") if x.strip()}  # empty = anyone
WORK = os.environ.get("WORK_DIR", "/tmp/work"); os.makedirs(WORK, exist_ok=True)
MAX = 2000 * 1024 * 1024  # 2 GB Telegram limit for bots via MTProto
client = TelegramClient(os.environ.get("SESSION", "/tmp/botsession"), API_ID, API_HASH)
_orig_on = client.on
def _on(ev):
    def deco(fn):
        async def w(e):
            try: await fn(e)
            except Exception as ex:
                import traceback; traceback.print_exc()
                try: await e.respond("Error: " + repr(ex)[:400])
                except Exception: pass
        return _orig_on(ev)(w)
    return deco
client.on = _on
state = {}  # chat_id -> {"clips": [paths], "last": path}

HELP = ("Nirbhay Video Toolkit (limit 2 GB per file)\n\n"
 "Send me any video/file -> saved as 'last'.\n"
 "/dl <youtube-or-any-url> [720] - download video (height default 720)\n"
 "/ytv <youtube-url> - download video at MAX quality, never below 720p\n"
 "/ytt <youtube-url> [lang] - download transcript/subtitles (default en)\n"
 "/cut <start> <end> - cut 'last' video, e.g. /cut 00:01:30 00:05:00\n"
 "/add - add 'last' video to merge list (or just send videos then /merge)\n"
 "/list - show merge list, /clear - empty it\n"
 "/merge - join all videos in the list in order\n"
 "/yt [title] - upload 'last' video to YouTube (unlisted)")

def st(cid): return state.setdefault(cid, {"clips": [], "last": None, "auto": True})
def ok(e): return (not OWNERS) or e.sender_id in OWNERS
def sh(cmd): return subprocess.run(cmd, capture_output=True, text=True)
def dur(p):
    r = sh(["ffprobe","-v","error","-show_entries","format=duration","-of","csv=p=0",p]); 
    try: return float(r.stdout.strip())
    except: return 0.0
def ts(s):
    if re.fullmatch(r"\d+(\.\d+)?", s): return float(s)
    p = [float(x) for x in s.split(":")]; t = 0
    for x in p: t = t*60 + x
    return t
def hum(n): return f"{n/1048576:.1f} MB"

def bg_edit(msg, text):
    async def go():
        try: await asyncio.wait_for(msg.edit(text), 15)
        except Exception as ex: print("edit fail", repr(ex), flush=True)
    asyncio.ensure_future(go())

async def progress_cb(msg, label):
    last = [0]
    async def cb(cur, tot):
        if time.time() - last[0] > 5:
            last[0] = time.time()
            bg_edit(msg, f"{label} {cur*100//max(tot,1)}% ({hum(cur)}/{hum(tot)})")
    return cb

async def send_video(e, path, caption):
    size = os.path.getsize(path)
    if size > MAX:  # split into parts
        d = dur(path); n = int(size // (MAX*0.95)) + 1; part = d / n
        base = path.rsplit(".",1)[0]
        for i in range(n):
            out = f"{base}_part{i+1}.mp4"
            sh(["ffmpeg","-y","-ss",str(part*i),"-i",path,"-t",str(part),"-c","copy",out])
            await send_video(e, out, f"{caption} (part {i+1}/{n})"); os.remove(out)
        return
    m = await e.respond(f"Uploading {hum(size)} ...")
    cb = await progress_cb(m, "Uploading")
    d = dur(path)
    # width/height
    r = sh(["ffprobe","-v","error","-select_streams","v:0","-show_entries","stream=width,height","-of","csv=p=0",path])
    try: w,h = [int(x) for x in r.stdout.strip().split(",")[:2]]
    except: w=h=0
    attrs = [DocumentAttributeVideo(duration=int(d), w=w, h=h, supports_streaming=True)]
    await client.send_file(e.chat_id, path, caption=caption, attributes=attrs, supports_streaming=True, progress_callback=cb, force_document=False)
    await m.delete()

@client.on(events.NewMessage(pattern=r"^/diag"))
async def _diag(e):
    if not ok(e): return
    r = await asyncio.get_event_loop().run_in_executor(None, lambda: sh(["bash","-c","for u in https://test-videos.co.uk/vids/bigbuckbunny/mp4/h264/1080/Big_Buck_Bunny_1080_10s_30MB.mp4 https://archive.org/download/BigBuckBunny_124/Content/big_buck_bunny_720p_surround.mp4; do curl -sL -o /dev/null -m 25 -w '%{http_code} %{size_download}B %{speed_download}B/s %{time_total}s\n' $u; done; which ffprobe ffmpeg yt-dlp; df -h /home/runner | tail -1"]))
    await e.respond("diag:\n" + (r.stdout + r.stderr)[-900:])

@client.on(events.NewMessage(pattern=r"^/(start|help)"))
async def _help(e):
    if ok(e): await e.respond(HELP)

async def direct_download(url, msg, mid):
    """Stream plain video-file URLs directly with progress. Returns None if not a direct file."""
    import aiohttp
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=60)) as ses:
            async with ses.get(url, allow_redirects=True) as resp:
                ct = resp.headers.get("Content-Type", "")
                ext_ok = url.split("?")[0].lower().endswith((".mp4", ".mkv", ".mov", ".webm", ".ts"))
                if resp.status != 200 or not (ct.startswith("video/") or ext_ok):
                    return None
                name = re.sub(r"[^\w.\-]+", "_", url.split("?")[0].rsplit("/", 1)[-1]) or "video.mp4"
                if "." not in name: name += ".mp4"
                path = f"{WORK}/{mid}_{name}"; tot = int(resp.headers.get("Content-Length", 0)); got = 0; last = 0
                with open(path, "wb") as f:
                    async for chunk in resp.content.iter_chunked(1 << 20):
                        f.write(chunk); got += len(chunk)
                        if time.time() - last > 5:
                            last = time.time()
                            bg_edit(msg, f"Downloading {hum(got)}" + (f" / {hum(tot)}" if tot else ""))
                return path
    except Exception as ex:
        print("direct dl failed:", ex, flush=True); return None

@client.on(events.NewMessage(pattern=r"^/dl\s+(\S+)(?:\s+(\d+))?"))
async def _dl(e):
    if not ok(e): return
    url, h = e.pattern_match.group(1), e.pattern_match.group(2) or "720"
    s = st(e.chat_id); m = await e.respond("Downloading ...")
    out = f"{WORK}/{e.id}_%(title).80s.%(ext)s"
    fmt = f"bv*[height<={h}]+ba/b[height<={h}]/b"
    cmd = ytdlp_cmd(url, fmt, out)
    path = await direct_download(url, m, e.id)
    if path is None:
        loop = asyncio.get_event_loop()
        r = await loop.run_in_executor(None, lambda: sh(cmd + ["--socket-timeout","30"]))
        path = (r.stdout.strip().splitlines() or [""])[-1]
    else:
        class R: returncode = 0; stderr = ""
        r = R()
    if r.returncode != 0 or not os.path.exists(path):
        await m.edit("Download failed: " + (r.stderr.strip().splitlines() or ["?"])[-1][:300]); return
    s["last"] = path
    if s["auto"]: s["clips"].append(path)
    await m.edit(f"Downloaded {hum(os.path.getsize(path))}, {dur(path)/60:.1f} min. Sending ...")
    await send_video(e, path, os.path.basename(path))

@client.on(events.NewMessage(func=lambda e: e.video or (e.document and (e.document.mime_type or "").startswith("video"))))
async def _incoming(e):
    if not ok(e): return
    s = st(e.chat_id); m = await e.respond("Receiving ...")
    cb = await progress_cb(m, "Receiving")
    # Re-fetch the message first: forwards of older messages can carry a stale
    # file reference, which makes download_media silently produce a 0-byte file.
    p = None
    for attempt in (1, 2):
        try:
            fresh = await client.get_messages(e.chat_id, ids=e.id)
            p = await (fresh or e).download_media(file=f"{WORK}/{e.id}_in.mp4", progress_callback=cb)
        except Exception as ex:
            print("download attempt", attempt, "failed:", repr(ex), flush=True); p = None
        if p and os.path.exists(p) and os.path.getsize(p) > 0:
            break
        if attempt == 1: await asyncio.sleep(3)
    if not p or not os.path.exists(p) or os.path.getsize(p) == 0:
        await m.edit("Download failed: 0 bytes (bad/expired file reference). Re-send or re-forward the video, then retry.")
        return
    s["last"] = p
    if s["auto"]: s["clips"].append(p)
    await m.edit(f"Got {hum(os.path.getsize(p))}, {dur(p)/60:.2f} min. Added to merge list as #{len(s['clips'])}. Use /cut, /merge, /clear.")

def drive_creds():
    js_ = os.environ.get("DRIVE_SA_JSON"); fid = os.environ.get("DRIVE_FOLDER_ID")
    if not js_ or not fid: return None
    from google.oauth2 import service_account
    return service_account.Credentials.from_service_account_info(json.loads(js_), scopes=["https://www.googleapis.com/auth/drive.file"]), fid

async def drive_upload(e, path):
    """Optional: upload to Drive only when DRIVE_SA_JSON + DRIVE_FOLDER_ID secrets exist.
    Default delivery is the Telegram chat (send_video / send_file)."""
    c = drive_creds()
    if not c: return
    creds, fid = c
    try:
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload
        drv = build("drive", "v3", credentials=creds, cache_discovery=False)
        meta = {"name": os.path.basename(path), "parents": [fid]}
        def up():
            return drv.files().create(body=meta, media_body=MediaFileUpload(path, chunksize=64*1024*1024, resumable=True), fields="id").execute()
        f = await asyncio.get_event_loop().run_in_executor(None, up)
        await e.respond(f"Drive: https://drive.google.com/file/d/{f['id']}/view")
    except Exception as ex:
        await e.respond("Drive upload failed: " + repr(ex)[:300])

@client.on(events.NewMessage(pattern=r"^/ytv\s+(\S+)"))
async def _ytv(e):
    """YouTube download at maximum available quality, hard floor 720p.
    Never silently drops below 720p: fails loudly instead."""
    if not ok(e): return
    url = e.pattern_match.group(1)
    s = st(e.chat_id); m = await e.respond("Downloading best quality (>=720p) ...")
    out = f"{WORK}/{e.id}_%(title).80s.%(ext)s"
    fmt = "bv*[height>=720]+ba/b[height>=720]"
    cmd = ytdlp_cmd(url, fmt, out)
    r = await asyncio.get_event_loop().run_in_executor(None, lambda: sh(cmd))
    path = (r.stdout.strip().splitlines() or [""])[-1]
    if r.returncode != 0 or not path or not os.path.exists(path) or os.path.getsize(path) == 0:
        err = (r.stderr.strip().splitlines() or ["?"])[-1][:260]
        await m.edit("YouTube download failed at >=720p (not lowering quality): " + err)
        return
    s["last"] = path
    if s["auto"]: s["clips"].append(path)
    await m.edit(f"Downloaded {hum(os.path.getsize(path))}, {dur(path)/60:.1f} min. Added to merge list as #{len(s['clips'])}. Sending ...")
    await send_video(e, path, os.path.basename(path))
    await drive_upload(e, path)

@client.on(events.NewMessage(pattern=r"^/ytt\s+(\S+)(?:\s+([\w-]+))?"))
async def _ytt(e):
    """Transcript/subtitles via yt-dlp (real subs first, auto-subs as fallback)."""
    if not ok(e): return
    url = e.pattern_match.group(1); lang = e.pattern_match.group(2) or "en"
    m = await e.respond("Fetching transcript ...")
    out = f"{WORK}/{e.id}_%(title).80s.%(ext)s"
    cmd = ["yt-dlp","--skip-download","--write-subs","--write-auto-subs",
           "--sub-langs",f"{lang}.*,{lang}","--convert-subs","srt",
           "--no-playlist","--socket-timeout","30"] + cookie_args() + ["-o",out,url]
    r = await asyncio.get_event_loop().run_in_executor(None, lambda: sh(cmd))
    subs = sorted(glob.glob(f"{WORK}/{e.id}_*.srt"))
    if not subs:
        err = (r.stderr.strip().splitlines() or ["no subtitles found"])[-1][:260]
        await m.edit("Transcript failed: " + err); return
    for p in subs:
        await client.send_file(e.chat_id, p, caption=os.path.basename(p), force_document=True)
    await m.delete()
    await drive_upload(e, subs[0])

@client.on(events.NewMessage(pattern=r"^/ytdbg\s+(\S+)"))
async def _ytdbg(e):
    """Debug: yt-dlp -v -F with the bot's cookie/runtime args; sends full log as a file."""
    if not ok(e): return
    url = e.pattern_match.group(1)
    cmd = ["yt-dlp","-v","-F","--no-playlist","--socket-timeout","30"] + cookie_args() + [url]
    r = await asyncio.get_event_loop().run_in_executor(None, lambda: sh(cmd))
    p = f"{WORK}/{e.id}_ytdbg.txt"
    open(p,"w").write("CMD: "+" ".join(cmd)+"\n\nSTDOUT:\n"+r.stdout+"\n\nSTDERR:\n"+r.stderr)
    await client.send_file(e.chat_id, p, caption="ytdbg", force_document=True)
    txt = (r.stderr + "\n" + r.stdout)
    import re as _re
    txt = _re.sub(r"(?i)(cookie|authorization)[^\n]*", r"\1 [redacted]", txt)
    for i in range(0, min(len(txt), 12000), 3500):
        await e.respond("```\n" + txt[i:i+3500] + "\n```")

YT_COOKIES = "/tmp/yt_cookies.txt"

def cookie_args():
    """YouTube blocks datacenter IPs; owner-supplied cookies (repo secret YT_COOKIES) fix it."""
    if os.path.exists(YT_COOKIES) and os.path.getsize(YT_COOKIES) > 0:
        return ["--cookies", YT_COOKIES, "--js-runtimes", "deno", "--js-runtimes", "node", "--extractor-args", "youtube:player_js_variant=tv"]
    return ["--js-runtimes", "deno", "--js-runtimes", "node", "--extractor-args", "youtube:player_js_variant=tv"]

def ytdlp_cmd(url, fmt, out):
    """yt-dlp with aria2c multi-connection segments when aria2c is installed (much faster on throttled links)."""
    cmd = ["yt-dlp","-f",fmt,"--merge-output-format","mp4","--no-playlist",
           "--socket-timeout","30"] + cookie_args() + ["-o",out,"--print","after_move:filepath"]
    if shutil.which("aria2c"):
        cmd += ["--downloader","aria2c","--downloader-args","aria2c:-x 16 -s 16 -k 1M --file-allocation=none --summary-interval=0"]
    return cmd + [url]

@client.on(events.NewMessage(pattern=r"^/cut(?:\s+\S+){2,}$"))
async def _cut(e):
    """Multi-range single-pass cut: /cut a b [c d ...] cuts (a-b)+(c-d)+... from 'last'
    in ONE ffmpeg pass - each range is its own fast-seeked input, one encode total."""
    if not ok(e): return
    s = st(e.chat_id)
    if not s["last"]: await e.respond("Send a video first."); return
    args = e.text.split()[1:]
    if len(args) % 2: await e.respond("Need start/end pairs: /cut 0:10 0:20 [1:00 1:30 ...]"); return
    ranges = [(ts(args[i]), ts(args[i+1])) for i in range(0, len(args), 2)]
    out = f"{WORK}/{e.id}_cut.mp4"; m = await e.respond(f"Cutting {len(ranges)} range(s), single pass ...")
    if len(ranges) == 1:
        a, b = ranges[0]
        cmd = ["ffmpeg","-y","-ss",str(a),"-i",s["last"],"-t",str(b-a),"-c:v","libx264","-preset","veryfast","-crf","20","-c:a","aac","-b:a","160k","-movflags","+faststart",out]
    else:
        ins = []; fc_v = []; fc_a = []
        for i, (a, b) in enumerate(ranges):
            ins += ["-ss",str(a),"-t",str(b-a),"-i",s["last"]]
            fc_v.append(f"[{i}:v:0]scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1[v{i}]")
            fc_a.append(f"[{i}:a:0]aformat=sample_fmts=fltp:channel_layouts=stereo[a{i}]")
        fc = ";".join(fc_v + fc_a) + ";" + "".join(f"[v{i}][a{i}]" for i in range(len(ranges))) + f"concat=n={len(ranges)}:v=1:a=1[v][a]"
        cmd = ["ffmpeg","-y",*ins,"-filter_complex",fc,"-map","[v]","-map","[a]","-c:v","libx264","-preset","veryfast","-crf","20","-c:a","aac","-b:a","160k","-movflags","+faststart",out]
    r = await asyncio.get_event_loop().run_in_executor(None, lambda: sh(cmd))
    if r.returncode: await m.edit("Cut failed: "+r.stderr[-300:]); return
    s["last"] = out; await m.delete(); await send_video(e, out, "cut " + " ".join(args))

@client.on(events.NewMessage(pattern=r"^/add"))
async def _add(e):
    s = st(e.chat_id)
    if ok(e) and s["last"]: s["clips"].append(s["last"]); await e.respond(f"Added. List has {len(s['clips'])}.")
@client.on(events.NewMessage(pattern=r"^/list"))
async def _list(e):
    if ok(e): await e.respond("\n".join(f"{i+1}. {os.path.basename(p)} ({dur(p)/60:.1f} min)" for i,p in enumerate(st(e.chat_id)["clips"])) or "Empty.")
@client.on(events.NewMessage(pattern=r"^/clear"))
async def _clear(e):
    if ok(e): st(e.chat_id)["clips"] = []; await e.respond("Cleared.")

@client.on(events.NewMessage(pattern=r"^/merge"))
async def _merge(e):
    if not ok(e): return
    s = st(e.chat_id); clips = s["clips"]
    if len(clips) < 2: await e.respond("Need 2+ videos in list."); return
    m = await e.respond(f"Merging {len(clips)} clips ...")
    out = f"{WORK}/{e.id}_merged.mp4"; lst = f"{WORK}/{e.id}_list.txt"
    open(lst,"w").write("".join(f"file '{p}'\n" for p in clips))
    loop = asyncio.get_event_loop()
    r = await loop.run_in_executor(None, lambda: sh(["ffmpeg","-y","-f","concat","-safe","0","-i",lst,"-c","copy","-movflags","+faststart",out]))
    expected = sum(dur(p) for p in clips)
    if r.returncode or abs(dur(out)-expected) > 2:  # fall back to re-encode (different codecs / bad copy join)
        await m.edit("Stream-copy join not clean, re-encoding (slower) ...")
        ins = sum([["-i",p] for p in clips], [])
        def has_audio(p):
            q = sh(["ffprobe","-v","error","-select_streams","a:0","-show_entries","stream=codec_type","-of","csv=p=0",p]); return "audio" in q.stdout
        def vsize(p):
            q = sh(["ffprobe","-v","error","-select_streams","v:0","-show_entries","stream=width,height","-of","csv=p=0",p])
            try: a,b = [int(x) for x in q.stdout.strip().split(",")[:2]]; return a - a%2, b - b%2
            except Exception: return 1280, 720
        W,H = vsize(clips[0]); parts = []
        for i,p in enumerate(clips):
            parts.append(f"[{i}:v:0]scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p[v{i}]")
            if has_audio(p): parts.append(f"[{i}:a:0]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[a{i}]")
            else: parts.append(f"anullsrc=r=44100:cl=stereo,atrim=duration={dur(p):.3f}[a{i}]")
        fc = ";".join(parts) + ";" + "".join(f"[v{i}][a{i}]" for i in range(len(clips))) + f"concat=n={len(clips)}:v=1:a=1[v][a]"
        r = await loop.run_in_executor(None, lambda: sh(["ffmpeg","-y",*ins,"-filter_complex",fc,"-map","[v]","-map","[a]","-c:v","libx264","-preset","veryfast","-crf","21","-c:a","aac","-b:a","160k","-movflags","+faststart",out]))
        if r.returncode: await m.edit("Merge failed: "+r.stderr[-300:]); return
    s["last"] = out
    await m.edit(f"Merged: {dur(out)/60:.2f} min (expected {expected/60:.2f}), {hum(os.path.getsize(out))}")
    await send_video(e, out, "merged")

@client.on(events.NewMessage(pattern=r"^/gdrive"))
async def _gd(e):
    if not ok(e): return
    s = st(e.chat_id)
    if not s["last"]: await e.respond("Nothing to upload."); return
    if not os.environ.get("GDRIVE_TOKEN_JSON"): await e.respond("Google Drive not configured yet."); return
    from gdrive import upload
    m = await e.respond("Uploading to Drive ...")
    link = await asyncio.get_event_loop().run_in_executor(None, lambda: upload(s["last"]))
    await m.edit("Drive link (anyone with link): " + link)

@client.on(events.NewMessage(pattern=r"^/yt(\s|$)"))
async def _yt(e):
    if not ok(e): return
    s = st(e.chat_id)
    if not s["last"]: await e.respond("Nothing to upload. /merge ya /dl pehle."); return
    if not os.environ.get("YOUTUBE_REFRESH_TOKEN"): await e.respond("YouTube not configured."); return
    title = e.raw_text[3:].strip() or "Upload " + time.strftime("%Y-%m-%d %H:%M")
    m = await e.respond("Uploading to YouTube (unlisted) ...")
    def up():
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload
        cr = Credentials(None, refresh_token=os.environ["YOUTUBE_REFRESH_TOKEN"], token_uri="https://oauth2.googleapis.com/token", client_id=os.environ["YOUTUBE_CLIENT_ID"], client_secret=os.environ["YOUTUBE_CLIENT_SECRET"])
        yt = build("youtube", "v3", credentials=cr, cache_discovery=False)
        body = {"snippet": {"title": title[:100], "description": "", "categoryId": "27"}, "status": {"privacyStatus": "unlisted", "selfDeclaredMadeForKids": False}}
        req = yt.videos().insert(part="snippet,status", body=body, media_body=MediaFileUpload(s["last"], chunksize=64*1024*1024, resumable=True))
        resp = None
        while resp is None: _, resp = req.next_chunk()
        vid = resp["id"]
        st_ = yt.videos().list(part="status", id=vid).execute()["items"][0]["status"]
        return vid, st_.get("privacyStatus"), st_.get("uploadStatus"), st_.get("rejectionReason") or st_.get("failureReason")
    try:
        vid, priv, upl, why = await asyncio.get_event_loop().run_in_executor(None, up)
        await m.edit(f"YouTube: https://youtu.be/{vid}\nprivacy: {priv}, upload: {upl} {why or ''}")
    except Exception as ex:
        await m.edit("YouTube upload failed: " + str(ex)[:400])

async def health():
    from aiohttp import web
    async def h(_): return web.Response(text="ok")
    app = web.Application(); app.router.add_get("/", h)
    r = web.AppRunner(app); await r.setup()
    await web.TCPSite(r, "0.0.0.0", int(os.environ.get("PORT", "7860"))).start()

async def main():
    await health()
    from telethon.errors import FloodWaitError
    while True:
        try:
            await client.start(bot_token=TOKEN); break
        except FloodWaitError as fw:
            print("flood wait", fw.seconds, flush=True); await asyncio.sleep(fw.seconds + 5)
    me = await client.get_me(); print("running as @"+me.username, flush=True)
    await client.run_until_disconnected()
if __name__ == "__main__":
    asyncio.run(main())
