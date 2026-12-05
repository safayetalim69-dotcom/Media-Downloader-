import os, re, tempfile, time
from collections import defaultdict
from urllib.parse import urlparse, quote

import yt_dlp
from flask import Flask, after_this_request, jsonify, render_template, request, send_file

app = Flask(__name__)

ALLOWED = ("youtube.com", "youtu.be", "tiktok.com", "facebook.com", "fb.watch", "fb.com")
hits = defaultdict(list)

def allowed(url):
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in ALLOWED)

def too_many(ip, limit=15, window=60):
    now = time.time()
    hits[ip] = [t for t in hits[ip] if now - t < window]
    hits[ip].append(now)
    return len(hits[ip]) > limit

def extract(url):
    opts = {
        "quiet": True,
        "noplaylist": True,
        "skip_download": True,
        "nocheckcertificate": True,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.extract_info(url, download=False)

def playable(info):
    out = []
    for f in info.get("formats", []):
        if f.get("vcodec") in (None, "none") or f.get("acodec") in (None, "none"):
            continue
        if not f.get("url") or f.get("protocol", "").startswith(("m3u8", "mpd")):
            continue
        note = (f.get("format_note") or "") + (f.get("format") or "")
        out.append({
            "id": f["format_id"],
            "label": f"{f.get('height') or '?'}p {f.get('ext', 'mp4')}",
            "height": f.get("height") or 0,
            "watermark": "watermark" in note.lower(),
        })
    out.sort(key=lambda x: (x["watermark"], -x["height"]))
    return out

@app.get("/")
def index():
    return render_template("index.html")

@app.post("/api/info")
def info():
    if too_many(request.remote_addr):
        return jsonify(error="Too many requests. Wait a minute and try again."), 429
    url = (request.get_json(silent=True) or {}).get("url", "").strip()
    if not allowed(url):
        return jsonify(error="Paste a YouTube, TikTok or Facebook link."), 400
    try:
        data = extract(url)
    except Exception:
        return jsonify(error="Could not read this link. It may be private or removed."), 422
    formats = playable(data)
    if not formats:
        return jsonify(error="No downloadable format found for this video."), 422
    return jsonify(title=data.get("title"), thumbnail=data.get("thumbnail"),
                   duration=data.get("duration"), formats=formats)

@app.get("/api/download")
def download():
    if too_many(request.remote_addr):
        return "Too many requests", 429
    url = request.args.get("url", "")
    fid = request.args.get("format_id", "")
    if not allowed(url) or not fid:
        return "Bad link", 400

    tmp_dir = tempfile.mkdtemp()
    out_tmpl = os.path.join(tmp_dir, "video.%(ext)s")
    opts = {
        "quiet": True,
        "noplaylist": True,
        "nocheckcertificate": True,
        "format": fid,
        "outtmpl": out_tmpl,
    }

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            data = ydl.extract_info(url, download=True)
            filepath = ydl.prepare_filename(data)
    except Exception as e:
        return f"Download failed: {str(e)}", 422

    @after_this_request
    def cleanup(response):
        try:
            if os.path.exists(filepath):
                os.remove(filepath)
            os.rmdir(tmp_dir)
        except Exception:
            pass
        return response

    raw_title = data.get("title") or "video"
    ascii_name = re.sub(r"[^a-zA-Z0-9\-_ ]+", "", raw_title)[:60].strip() or "video"
    utf8_name = quote(re.sub(r'[\\/*?:"<>|]', "", raw_title)[:60].strip() or "video")
    ext = data.get("ext") or "mp4"

    response = send_file(filepath, as_attachment=True, download_name=f"{ascii_name}.{ext}")
    response.headers["Content-Disposition"] = (
        f"attachment; filename=\"{ascii_name}.{ext}\"; filename*=UTF-8''{utf8_name}.{ext}"
    )
    return response

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
    
