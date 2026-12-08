import os
import re
import time
import asyncio
import secrets
import logging
from aiohttp import web
from pyrogram import raw
from pyrogram.file_id import FileId

from config import Config

logger = logging.getLogger(__name__)
log = logger

routes = web.RouteTableDef()

# One-time localhost-only HTTP Byte-Range stream registry
STREAM_TOKENS = {}
_TG_STREAM_CHUNK = 1048576  # 1 MB (1024 KB aligned for Telegram upload.GetFile)


def register_stream_token(client, message, file_size: int, ttl: float = 900.0) -> str:
    now = time.time()
    # Prune expired tokens opportunistically
    for k in [k for k, v in STREAM_TOKENS.items() if now > v.get("exp", 0)]:
        STREAM_TOKENS.pop(k, None)

    token = secrets.token_urlsafe(16)
    media = getattr(message, "video", None) or getattr(message, "document", None) or getattr(message, "audio", None)
    file_id = getattr(media, "file_id", None) if media else None
    STREAM_TOKENS[token] = {
        "client": client,
        "message": message,
        "file_id": file_id,
        "file_size": int(file_size or getattr(media, "file_size", 0) or 0),
        "exp": now + ttl,
        "cache": {},  # aligned_offset -> bytes (max 2 blocks = 2 MB)
    }
    return token


def unregister_stream_token(token: str) -> None:
    if token:
        STREAM_TOKENS.pop(token, None)


def get_stream_url(token: str) -> str:
    port = int(getattr(Config, "PORT", 8080) or 8080)
    return f"http://127.0.0.1:{port}/stream/{token}"


@routes.get("/", allow_head=True)
@routes.get("/health", allow_head=True)
@routes.get("/ping", allow_head=True)
async def health_check_handler(request):
    """
    Bulletproof 200 OK health diagnostic endpoint.
    Reports real-time RAM usage via psutil and process uptime for monitoring.
    """
    try:
        import psutil
        process = psutil.Process(os.getpid())
        ram_bytes = process.memory_info().rss
        ram_mb = round(ram_bytes / (1024 * 1024), 2)
        ram_percent = round(process.memory_percent(), 2)
    except Exception:
        ram_mb = 0.0
        ram_percent = 0.0

    uptime_sec = 0.0
    try:
        from bot import BOT_START_TIME
        uptime_sec = round(time.time() - BOT_START_TIME, 2)
    except Exception:
        app_start = getattr(request.app, "_start_time", time.time())
        uptime_sec = round(time.time() - app_start, 2)

    return web.json_response({
        "status": "ok",
        "bot": "NeX 4GB Rename Bot",
        "developer": "@Nex_bots",
        "uptime_seconds": uptime_sec,
        "ram_usage_mb": ram_mb,
        "ram_percent": ram_percent,
    }, status=200)


@routes.get("/stream/{token}", allow_head=True)
async def stream_media_range_handler(request: web.Request):
    # Restrict strictly to localhost
    remote = request.remote or ""
    if remote not in ("127.0.0.1", "::1", "localhost", ""):
        return web.Response(status=403, text="Forbidden")

    token = request.match_info.get("token", "")
    entry = STREAM_TOKENS.get(token)
    if not entry or time.time() > entry.get("exp", 0) or not entry.get("file_id"):
        return web.Response(status=404, text="Stream token not found or expired")

    file_size = int(entry["file_size"])
    if file_size <= 0:
        return web.Response(status=404, text="Invalid file size")

    range_header = request.headers.get("Range")
    start = 0
    end = file_size - 1
    status_code = 200

    if range_header:
        m = re.match(r"bytes=(\d+)-(\d*)", range_header.strip())
        if not m:
            return web.Response(status=416, headers={"Content-Range": f"bytes */{file_size}"})
        start = int(m.group(1))
        end = int(m.group(2)) if m.group(2) else (file_size - 1)
        end = min(end, file_size - 1)
        if start > end or start >= file_size:
            return web.Response(status=416, headers={"Content-Range": f"bytes */{file_size}"})
        status_code = 206

    content_length = end - start + 1
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Type": "application/octet-stream",
        "Content-Length": str(content_length),
    }
    if status_code == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"

    if request.method == "HEAD":
        return web.Response(status=status_code, headers=headers)

    client = entry["client"]
    msg = entry["message"]
    decoded = FileId.decode(entry["file_id"])
    dc_id = decoded.dc_id
    location = raw.types.InputDocumentFileLocation(
        id=decoded.media_id,
        access_hash=decoded.access_hash,
        file_reference=decoded.file_reference,
        thumb_size=decoded.thumbnail_size or "",
    )

    from helper.fast_transfer import MediaSessionPool, get_media_session
    try:
        sessions = await asyncio.wait_for(MediaSessionPool.get_pool(client, dc_id, pool_size=4), timeout=10.0)
    except Exception:
        sessions = [await asyncio.wait_for(get_media_session(client, dc_id), timeout=10.0)]

    resp = web.StreamResponse(status=status_code, headers=headers)
    await resp.prepare(request)

    cur_pos = start
    block_cache = entry["cache"]
    sess_idx = 0

    try:
        while cur_pos <= end:
            aligned_offset = (cur_pos // _TG_STREAM_CHUNK) * _TG_STREAM_CHUNK
            data_block = block_cache.get(aligned_offset)

            if data_block is None:
                for attempt in range(4):
                    session = sessions[(sess_idx + attempt) % len(sessions)]
                    try:
                        r = await asyncio.wait_for(
                            session.invoke(
                                raw.functions.upload.GetFile(
                                    location=location,
                                    offset=aligned_offset,
                                    limit=_TG_STREAM_CHUNK,
                                ),
                                sleep_threshold=getattr(client, "sleep_threshold", 60),
                            ),
                            timeout=20.0,
                        )
                        if isinstance(r, raw.types.upload.File):
                            data_block = r.bytes
                            if len(block_cache) >= 2:
                                block_cache.pop(next(iter(block_cache)))
                            block_cache[aligned_offset] = data_block
                            break
                    except Exception as ex:
                        if "file_reference" in str(ex).lower() and hasattr(msg, "chat") and msg.chat:
                            try:
                                refreshed = await client.get_messages(msg.chat.id, msg.id)
                                ref_obj = refreshed.document or refreshed.video or refreshed.audio
                                if ref_obj:
                                    location.file_reference = FileId.decode(ref_obj.file_id).file_reference
                            except Exception:
                                pass
                        if attempt == 3:
                            raise
                        await asyncio.sleep(0.3 * (attempt + 1))
                sess_idx += 1

            if not data_block:
                break

            slice_start = cur_pos - aligned_offset
            slice_end = min(len(data_block), end - aligned_offset + 1)
            if slice_start >= slice_end:
                break

            await resp.write(data_block[slice_start:slice_end])
            cur_pos += (slice_end - slice_start)
    except (ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
        pass
    except Exception as e:
        logger.warning(f"/stream/{token} error at offset {cur_pos}: {e}")

    try:
        await resp.write_eof()
    except Exception:
        pass
    return resp


async def web_server():
    web_app = web.Application(client_max_size=30000000)
    web_app._start_time = time.time()
    web_app.add_routes(routes)
    return web_app
