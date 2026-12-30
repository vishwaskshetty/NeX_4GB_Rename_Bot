import os
import sys
import time
import math
import html
import shutil
import asyncio
import traceback
import inspect
import gc
import random
import logging
import json
import subprocess
from typing import Tuple, List, Dict, Optional
from PIL import Image

logger = logging.getLogger(__name__)
log = logger

try:
    from hachoir.metadata import extractMetadata
    from hachoir.parser import createParser
except ImportError:
    extractMetadata = None
    createParser = None

# NeX 4GB Rename Bot - FFmpeg Engine
# Developed by @Nex_bots

# Instant startup: only load static_ffmpeg if system ffmpeg/ffprobe binaries are not found
if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
    try:
        import static_ffmpeg
        static_ffmpeg.add_paths()
    except Exception as e:
        print(f"static_ffmpeg auto-init info: {e}")


def _wrap_nice(cmd: List[str]) -> List[str]:
    """
    Wraps command with 'nice -n 10' on Linux/Unix systems so heavy FFmpeg tasks
    never starve the event loop or freeze concurrent file downloads/uploads.
    """
    if sys.platform != "win32" and shutil.which("nice"):
        return ["nice", "-n", "10"] + cmd
    return cmd


async def _run_ffprobe_json(cmd: List[str], timeout: float = 12.0) -> Optional[dict]:
    """Runs ffprobe with a strict 12s timeout, kills on timeout, and logs stderr on failure."""
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *_wrap_nice(cmd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        err_txt = stderr.decode("utf-8", errors="ignore").strip() if stderr else ""
        if proc.returncode != 0:
            print(f"⚠️ ffprobe non-zero exit ({proc.returncode}): {err_txt[:400]}", flush=True)
            if not stdout:
                return None
        if not stdout:
            if err_txt:
                print(f"⚠️ ffprobe empty stdout: {err_txt[:400]}", flush=True)
            return None
        return json.loads(stdout.decode("utf-8", errors="ignore"))
    except asyncio.TimeoutError:
        print(f"⚠️ ffprobe timed out after {timeout}s: {' '.join(cmd[:6])}", flush=True)
        if proc and proc.returncode is None:
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
        return None
    except Exception as e:
        print(f"⚠️ ffprobe exception: {e}", flush=True)
        if proc and proc.returncode is None:
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
        return None


async def _run_subprocess_text(cmd: List[str], timeout: float = 12.0) -> str:
    """Runs a probe subprocess with a strict 12s timeout, kills on timeout, and logs stderr."""
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *_wrap_nice(cmd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        err_txt = stderr.decode("utf-8", errors="ignore").strip() if stderr else ""
        if proc.returncode != 0 and err_txt:
            print(f"⚠️ probe non-zero exit ({proc.returncode}): {err_txt[:400]}", flush=True)
        return stdout.decode("utf-8", errors="ignore") if stdout else ""
    except asyncio.TimeoutError:
        print(f"⚠️ probe timed out after {timeout}s: {' '.join(cmd[:4])}", flush=True)
        if proc and proc.returncode is None:
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
        return ""
    except Exception as e:
        print(f"⚠️ probe exception: {e}", flush=True)
        if proc and proc.returncode is None:
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
        return ""


async def get_smart_audio_args(input_path: str, audio_idx: int = 0) -> Tuple[List[str], bool, bool]:
    """
    Probes the selected audio stream via ffprobe (15s timeout) and returns (ffmpeg_audio_args, has_audio, was_transcoded).
    - If aac/mp3 with <= 2 channels: -c:a copy
    - Otherwise (eac3, ac3, dts, truehd, flac, opus, or >2 channels): -c:a aac -b:a 192k -ac 2
    - If ffprobe confirms 0 audio streams: ([], False, False)
    - If ffprobe times out/fails: falls back to -c:a aac -b:a 192k -ac 2 so audio is preserved.
    """
    cmd = [
        "ffprobe", "-v", "quiet",
        "-select_streams", f"a:{int(audio_idx)}",
        "-show_entries", "stream=codec_name,channels",
        "-of", "json",
        input_path,
    ]
    try:
        data = await _run_ffprobe_json(cmd, timeout=15.0)
        if data is None:
            return ["-c:a", "aac", "-b:a", "192k", "-ac", "2"], True, True
        streams = data.get("streams", []) or []
        if not streams:
            return [], False, False
        st = streams[0]
        codec = str(st.get("codec_name") or "").lower()
        channels = int(st.get("channels") or 2)
        if codec in ("aac", "mp3") and channels <= 2:
            return ["-c:a", "copy"], True, False
        return ["-c:a", "aac", "-b:a", "192k", "-ac", "2"], True, True
    except Exception as e:
        logger.warning(f"get_smart_audio_args error: {e}")
        return ["-c:a", "aac", "-b:a", "192k", "-ac", "2"], True, True


async def inject_metadata(input_path: str, output_path: str, meta_text: str) -> bool:
    """
    Losslessly injects custom metadata tags into container and audio/video/subtitle streams.
    """
    cmd = [
        "ffmpeg", "-y",
        "-threads", "2",
        "-i", input_path,
        "-map", "0",
        "-c", "copy",
        "-metadata", f"title={meta_text}",
        "-metadata", f"author={meta_text}",
        "-metadata", f"artist={meta_text}",
        "-metadata", f"comment={meta_text}",
        "-metadata:s:v", f"title={meta_text}",
        "-metadata:s:a", f"title={meta_text}",
        "-metadata:s:s", f"title={meta_text}",
        output_path
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *_wrap_nice(cmd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        await proc.communicate()
        return os.path.exists(output_path) and os.path.getsize(output_path) > 0
    except Exception as e:
        print(f"FFmpeg inject_metadata error: {e}")
        return False


async def generate_sample_video(input_path: str, output_path: str, total_duration: int, sample_sec: int, start_mode: str = "auto") -> bool:
    """
    Cuts a lossless sample video clip of sample_sec length based on timeline start mode:
    - 'auto': 15% into the video
    - 'start': 60s (00:01:00)
    - 'mid': 50% middle of video
    - 'ten' / '10:00': 600s
    - or custom MM:SS / numeric seconds
    """
    start_sec = 0
    try:
        mode_lower = str(start_mode).strip().lower()
        if mode_lower == "auto":
            start_sec = int(total_duration * 0.15) if total_duration > (sample_sec + 10) else 0
        elif mode_lower in ("start", "01:00"):
            start_sec = 60
        elif mode_lower in ("mid", "50%"):
            start_sec = int(total_duration * 0.50)
        elif mode_lower in ("ten", "10:00"):
            start_sec = 600
        elif ":" in mode_lower:
            parts = mode_lower.split(":")
            if len(parts) == 2:
                start_sec = int(parts[0]) * 60 + int(parts[1])
            elif len(parts) == 3:
                start_sec = int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
        else:
            start_sec = int(float(mode_lower))
    except Exception:
        start_sec = int(total_duration * 0.15) if total_duration > (sample_sec + 10) else 0

    if total_duration > sample_sec:
        start_sec = max(0, min(start_sec, total_duration - sample_sec))
    else:
        start_sec = 0

    cmd = [
        "ffmpeg", "-y",
        "-threads", "2",
        "-ss", str(start_sec),
        "-i", input_path,
        "-t", str(sample_sec),
        "-c", "copy",
        output_path
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *_wrap_nice(cmd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        await proc.communicate()
        return os.path.exists(output_path) and os.path.getsize(output_path) > 0
    except Exception as e:
        print(f"FFmpeg generate_sample_video error: {e}")
        return False


_NVENC_AVAILABLE = None

async def check_nvenc_support() -> bool:
    """
    Auto-detects host NVIDIA GPU NVENC encoder support (h264_nvenc) asynchronously.
    Cached in _NVENC_AVAILABLE for zero overhead on subsequent checks.
    """
    global _NVENC_AVAILABLE
    if _NVENC_AVAILABLE is not None:
        return _NVENC_AVAILABLE
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=s=64x64:d=0.04",
            "-c:v", "h264_nvenc", "-f", "null", "-",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        await asyncio.wait_for(proc.communicate(), timeout=5.0)
        _NVENC_AVAILABLE = (proc.returncode == 0)
    except Exception:
        _NVENC_AVAILABLE = False
    return _NVENC_AVAILABLE


async def apply_video_watermark(
    input_path: str,
    output_path: str,
    text: str = "",
    wm_type: str = "image",
    image_path: str = None,
    position: str = "top_left",
    size: int = 28,
    opacity: float = 0.78,
    color: str = "white",
    status_msg = None,
    client = None,
    total_duration: int = 0
) -> bool:
    """
    Applies clean OTT-style corner logo or text watermark over video using FFmpeg.
    - PNG mode: Pre-scales logo once with Pillow to 11% of video width preserving aspect ratio,
      applies opacity (0.78 default), and overlays using [0:v][1:v]overlay=...:shortest=1:format=auto.
    - Text mode: Uses drawtext with bold system font (DejaVuSans-Bold), auto-scaled to video height
      (fontsize=h*0.04) with subtle shadow. Default text is 'KNR MOVIEES'.
    - Hardware Acceleration: Auto-detects NVIDIA GPU NVENC (h264_nvenc) with automatic fast CPU fallback
      (libx264 ultrafast CRF 26).
    - Shows live FFmpeg encoding progress (% + ETA + Speed + Encoder badge) in Telegram status message.
    - Always deletes temporary or failed files in a finally: block.
    """
    from helper.utils import CANCEL_REQUESTS, edit_message_content
    from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton

    dur, vid_w, vid_h = await get_video_duration_and_dims(input_path)
    if total_duration <= 0:
        total_duration = int(dur or 0)
    if vid_w <= 0:
        vid_w = 1280
    if vid_h <= 0:
        vid_h = 720

    norm_pos = str(position).lower().strip() if position else "top_left"
    pos_coords_img = {
        "top_left": "x=W*0.03:y=H*0.04",
        "top_right": "x=W-w-W*0.03:y=H*0.04",
        "center": "x=(W-w)/2:y=(H-h)/2",
        "bottom_left": "x=W*0.03:y=H-h-H*0.04",
        "bottom_right": "x=W-w-W*0.03:y=H-h-H*0.04"
    }
    coords_img = pos_coords_img.get(norm_pos, "x=W*0.03:y=H*0.04")

    pos_coords_text = {
        "top_left": "x=w*0.03:y=h*0.04",
        "top_right": "x=w-tw-w*0.03:y=h*0.04",
        "center": "x=(w-tw)/2:y=(h-th)/2",
        "bottom_left": "x=w*0.03:y=h-th-h*0.04",
        "bottom_right": "x=w-tw-w*0.03:y=h-th-h*0.04"
    }
    coords_txt = pos_coords_text.get(norm_pos, "x=w*0.03:y=h*0.04")

    op = max(0.1, min(1.0, float(opacity if opacity is not None else 0.78)))
    is_img = bool(wm_type == "image" and image_path and os.path.exists(image_path) and os.path.getsize(image_path) > 0)

    s_val = str(size or "medium").lower().strip()
    if s_val in ("small",) or (s_val.isdigit() and int(s_val) <= 20) or (s_val.isdigit() and 100 <= int(s_val) <= 140):
        img_ratio, txt_ratio = 0.08, "h*0.03"
    elif s_val in ("large",) or (s_val.isdigit() and int(s_val) >= 35 and int(s_val) < 100) or (s_val.isdigit() and int(s_val) >= 220):
        img_ratio, txt_ratio = 0.17, "h*0.06"
    else:
        img_ratio, txt_ratio = 0.12, "h*0.045"
    wm_width = max(16, (int(vid_w * img_ratio) // 2) * 2)

    wm_ready_path = None
    if is_img:
        filter_complex = (
            f"[1:v]scale={wm_width}:-1,format=rgba,colorchannelmixer=aa={op:.2f}[wm];"
            f"[0:v][wm]overlay={coords_img}:eof_action=repeat,format=yuv420p[vout]"
        )
        filter_args = [
            "-i", input_path,
            "-i", image_path,
            "-filter_complex", filter_complex,
            "-map", "[vout]",
            "-map", "0:a:0?",
            "-map", "0:s?"
        ]
    else:
        font_candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "C:/Windows/Fonts/arial.ttf"
        ]
        font_file = None
        for fc in font_candidates:
            if os.path.exists(fc):
                font_file = fc.replace("\\", "/").replace(":", "\\:")
                break
        font_clause = f"fontfile='{font_file}':" if font_file else ""
        text_content = str(text or "").strip() or "KNR MOVIEES"
        safe_text = text_content.replace('\\', '\\\\').replace("'", "'\\\\''").replace(':', '\\:').replace('%', '\\%')
        font_color = str(color).lower() if str(color).lower() in ("white", "yellow", "cyan", "red", "green") else "white"

        vf_filter = (
            f"drawtext={font_clause}text='{safe_text}':fontcolor={font_color}@{op:.2f}:"
            f"fontsize={txt_ratio}:shadowcolor=black@0.6:shadowx=2:shadowy=2:{coords_txt}"
        )
        filter_args = [
            "-i", input_path,
            "-vf", vf_filter,
            "-map", "0:v:0",
            "-map", "0:a:0?",
            "-map", "0:s?"
        ]

    smart_audio_args, has_audio, _ = await get_smart_audio_args(input_path, 0)
    if not has_audio:
        filter_args = [x for x in filter_args if x not in ("-map", "0:a:0?")]

    def get_encoder_options(use_gpu: bool) -> Tuple[List[str], str]:
        if use_gpu:
            return [
                "-c:v", "h264_nvenc",
                "-preset", "p1",
                "-rc", "vbr",
                "-cq", "24",
                "-pix_fmt", "yuv420p",
                *smart_audio_args,
                "-c:s", "copy",
                "-movflags", "+faststart"
            ], "🎮 NVIDIA NVENC GPU"
        else:
            return [
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-crf", "23",
                "-pix_fmt", "yuv420p",
                *smart_audio_args,
                "-c:s", "copy",
                "-threads", "0",
                "-movflags", "+faststart"
            ], "⚡ CPU Veryfast"

    # Auto-detect host NVENC; fallback to CPU if not supported or on failure
    gpu_available = await check_nvenc_support()
    attempts = [True, False] if gpu_available else [False]

    proc = None
    try:
        for try_gpu in attempts:
            enc_args, enc_badge = get_encoder_options(try_gpu)
            cmd = ["ffmpeg", "-y"] + filter_args + enc_args + [
                "-progress", "pipe:1",
                "-nostats",
                output_path
            ]

            proc = await asyncio.create_subprocess_exec(
                *_wrap_nice(cmd),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )

            start_time = time.time()
            last_edit_time = 0.0
            current_sec = 0.0
            speed_val = "1.0x"

            msg_id = getattr(status_msg, 'id', None)
            chat_id = getattr(status_msg.chat, 'id', None) if (status_msg and getattr(status_msg, 'chat', None)) else None

            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                line_str = line.decode('utf-8', errors='ignore').strip()

                if line_str.startswith("out_time_us="):
                    try:
                        out_us = int(line_str.split("=")[1])
                        current_sec = out_us / 1_000_000.0
                    except Exception:
                        pass
                elif line_str.startswith("speed="):
                    speed_val = line_str.split("=")[1].strip()
                elif line_str.startswith("progress="):
                    prog = line_str.split("=")[1].strip()
                    now = time.time()

                    if msg_id and (
                        msg_id in CANCEL_REQUESTS
                        or (chat_id and (f"{chat_id}_{msg_id}" in CANCEL_REQUESTS or chat_id in CANCEL_REQUESTS))
                    ):
                        try:
                            proc.terminate()
                        except Exception:
                            pass
                        return False

                    if status_msg and total_duration > 0 and (now - last_edit_time >= 3.5 or prog == "end"):
                        last_edit_time = now
                        pct = min(99.0, max(0.0, (current_sec / total_duration) * 100.0))
                        completed_blocks = min(20, max(0, math.floor(pct / 5.0)))
                        progress_bar = '▣' * completed_blocks + '▢' * (20 - completed_blocks)

                        elapsed = max(now - start_time, 0.001)
                        rem_sec = max(0.0, total_duration - current_sec)
                        try:
                            speed_mult = float(speed_val.replace('x', '').strip())
                        except Exception:
                            speed_mult = 1.0

                        if speed_mult > 0.1:
                            eta_sec = int(rem_sec / speed_mult)
                        elif current_sec > 0:
                            eta_sec = int((elapsed / current_sec) * rem_sec)
                        else:
                            eta_sec = 0

                        eta_str = f"{eta_sec // 60}m {eta_sec % 60}s" if eta_sec >= 60 else f"{eta_sec}s"
                        curr_fmt = f"{int(current_sec) // 60:02d}:{int(current_sec) % 60:02d}"
                        tot_fmt = f"{int(total_duration) // 60:02d}:{int(total_duration) % 60:02d}"

                        status_text = (
                            "<b>◈ ᴀᴘᴘʟʏɪɴɢ ᴠɪᴅᴇᴏ ᴡᴀᴛᴇʀᴍᴀʀᴋ... 💧</b>\n\n"
                            f"{progress_bar} <b>{pct:.1f}%</b>\n\n"
                            f"▸ <b>Eɴᴄᴏᴅᴇʀ :</b> <code>{enc_badge}</code>\n"
                            f"▸ <b>Sᴘᴇᴇᴅ :</b> <code>{speed_val}</code>\n"
                            f"▸ <b>Tɪᴍᴇ :</b> <code>{curr_fmt} / {tot_fmt}</code>\n"
                            f"▸ <b>ETA :</b> <code>{eta_str}</code>\n\n"
                            "⚡ <b>NᴇX 4GB Rᴇɴᴀᴍᴇ Bᴏᴛ</b> | @Nex_bots"
                        )
                        try:
                            cancel_markup = InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data=f"cancel_{msg_id}")]])
                            await edit_message_content(status_msg, status_text, reply_markup=cancel_markup)
                        except Exception:
                            pass

            stderr_data = await proc.stderr.read()
            await proc.wait()

            if proc.returncode == 0 and os.path.exists(output_path) and os.path.getsize(output_path) > 0:
                return True

            err_msg = stderr_data.decode('utf-8', errors='ignore') if stderr_data else ""
            print(f"FFmpeg apply_video_watermark ({enc_badge}) non-zero exit ({proc.returncode}): {err_msg[-1000:]}", flush=True)

            if try_gpu:
                # NVENC failed during encoding; log and fallback to CPU ultrafast
                print("⚠️ NVENC failed. Retrying with ultrafast CPU encoding...", flush=True)
                if os.path.exists(output_path):
                    try:
                        os.remove(output_path)
                    except Exception:
                        pass
                continue

            # If CPU also failed (or was only attempt)
            if status_msg:
                try:
                    await edit_message_content(
                        status_msg,
                        f"❌ <b>Watermark Encoding Failed!</b>\n\n<code>{html.escape(err_msg[-200:].strip())}</code>\n\n⚡ @Nex_bots"
                    )
                except Exception:
                    pass
            return False

        return os.path.exists(output_path) and os.path.getsize(output_path) > 0
    except Exception as e:
        print(f"FFmpeg apply_video_watermark error: {e}")
        return False
    finally:
        if proc and proc.returncode is None:
            try:
                proc.terminate()
                await asyncio.sleep(0.2)
                if proc.returncode is None:
                    proc.kill()
            except Exception:
                pass
        if wm_ready_path and os.path.exists(wm_ready_path) and wm_ready_path != image_path:
            try:
                os.remove(wm_ready_path)
            except Exception:
                pass
        if not (os.path.exists(output_path) and os.path.getsize(output_path) > 0):
            if os.path.exists(output_path):
                try:
                    os.remove(output_path)
                except Exception:
                    pass


async def get_video_stream_details(file_path: str) -> dict:
    """
    Extracts duration, codec_name, profile, pix_fmt, r_frame_rate, width, height, and time_base using ffprobe.
    """
    details = {
        "duration": 0.0,
        "codec_name": "h264",
        "profile": "",
        "pix_fmt": "yuv420p",
        "r_frame_rate": "24/1",
        "width": 1280,
        "height": 720,
        "time_base": "1/1000"
    }
    try:
        cmd = [
            "ffprobe", "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "stream=codec_name,profile,pix_fmt,r_frame_rate,width,height,time_base:format=duration",
            "-of", "json",
            file_path
        ]
        data = await _run_ffprobe_json(cmd, timeout=15.0)
        if data:
            if "format" in data and "duration" in data["format"]:
                try:
                    details["duration"] = float(data["format"]["duration"])
                except Exception:
                    pass
            streams = data.get("streams", [])
            if streams:
                st = streams[0]
                details["codec_name"] = str(st.get("codec_name", "h264")).lower()
                details["profile"] = str(st.get("profile", "") or "").strip()
                details["pix_fmt"] = str(st.get("pix_fmt", "yuv420p"))
                details["r_frame_rate"] = str(st.get("r_frame_rate", "24/1"))
                details["width"] = int(st.get("width", 1280) or 1280)
                details["height"] = int(st.get("height", 720) or 720)
                details["time_base"] = str(st.get("time_base", "1/1000") or "1/1000")
                if not details["duration"] and "duration" in st:
                    try:
                        details["duration"] = float(st["duration"])
                    except Exception:
                        pass
    except Exception as e:
        logger.warning(f"get_video_stream_details error: {e}")
    return details


async def get_keyframes_in_window(file_path: str, start_sec: float, end_sec: float) -> List[float]:
    """
    Extracts keyframe presentation timestamps within [start_sec, end_sec] using ffprobe -read_intervals.
    """
    s_int = max(0.0, float(start_sec))
    e_int = max(s_int + 1.0, float(end_sec))
    cmd = [
        "ffprobe", "-v", "error",
        "-read_intervals", f"{s_int:.2f}%{e_int:.2f}",
        "-select_streams", "v:0",
        "-skip_frame", "nokey",
        "-show_entries", "frame=pts_time",
        "-of", "csv=p=0",
        file_path
    ]
    try:
        stdout_text = await _run_subprocess_text(cmd, timeout=15.0)
        pts_list = []
        if stdout_text:
            for line in stdout_text.splitlines():
                line = line.strip()
                if line:
                    try:
                        pts_list.append(float(line))
                    except ValueError:
                        pass
        return sorted(list(set(pts_list)))
    except Exception as e:
        logger.warning(f"get_keyframes_in_window error: {e}")
        return []


async def apply_smart_interval_watermark(
    input_path: str,
    output_path: str,
    text: str = "",
    wm_type: str = "image",
    image_path: str = None,
    position: str = "top_left",
    size: int = 28,
    opacity: float = 0.78,
    color: str = "white",
    interval: int = 600,
    clip_duration: int = 10,
    status_msg = None,
    client = None,
    total_duration: int = 0
) -> bool:
    """
    Smart Interval Permanent Watermark:
    Permanently burns PNG logo or text at regular keyframe-aligned intervals (e.g. intro + every 10 minutes)
    for 10 seconds, while stream-copying the rest of the movie for 2-3 minute total execution.
    """
    from helper.utils import CANCEL_REQUESTS, edit_message_content
    from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton

    details = await get_video_stream_details(input_path)
    dur = details["duration"] or total_duration
    if dur <= 0:
        dur, _, _ = await get_video_duration_and_dims(input_path)
    if dur <= 0:
        dur = 60.0

    codec_name = details["codec_name"]
    profile_raw = details.get("profile", "")
    pix_fmt = details["pix_fmt"]
    r_frame_rate = details["r_frame_rate"]
    vid_w = details["width"]
    vid_h = details["height"]

    is_hevc = codec_name in ("hevc", "h265")
    is_h264 = codec_name in ("h264", "avc", "avc1")
    use_ts = is_h264 or is_hevc
    bsf_name = "hevc_mp4toannexb" if is_hevc else "h264_mp4toannexb"
    seg_ext = "ts" if use_ts else "mkv"

    norm_pos = str(position).lower().strip() if position else "top_left"
    pos_coords_img = {
        "top_left": "x=W*0.03:y=H*0.04",
        "top_right": "x=W-w-W*0.03:y=H*0.04",
        "center": "x=(W-w)/2:y=(H-h)/2",
        "bottom_left": "x=W*0.03:y=H-h-H*0.04",
        "bottom_right": "x=W-w-W*0.03:y=H-h-H*0.04"
    }
    coords_img = pos_coords_img.get(norm_pos, "x=W*0.03:y=H*0.04")

    pos_coords_text = {
        "top_left": "x=w*0.03:y=h*0.04",
        "top_right": "x=w-tw-w*0.03:y=h*0.04",
        "center": "x=(w-tw)/2:y=(h-th)/2",
        "bottom_left": "x=w*0.03:y=h-th-h*0.04",
        "bottom_right": "x=w-tw-w*0.03:y=h-th-h*0.04"
    }
    coords_txt = pos_coords_text.get(norm_pos, "x=w*0.03:y=h*0.04")
    op = max(0.1, min(1.0, float(opacity if opacity is not None else 0.78)))
    is_img = bool(wm_type == "image" and image_path and os.path.exists(image_path) and os.path.getsize(image_path) > 0)

    # 1. Target timestamp planning
    int_sec = max(60, int(interval if interval else 600))
    clip_len = max(3, min(60, int(clip_duration if clip_duration else 10)))

    target_ts = [0.0]
    t = float(int_sec)
    while t < (dur - 15.0):
        target_ts.append(t)
        t += float(int_sec)
    if len(target_ts) == 1 and dur >= 120.0:
        target_ts.append(round(dur / 2.0, 1))

    # 2. Keyframe snapping around each target window
    wm_ranges = []
    prev_end = 0.0
    for target in target_ts:
        if target == 0.0:
            k_start = 0.0
        else:
            k_cands = await get_keyframes_in_window(input_path, max(prev_end, target - 12.0), target + 12.0)
            if k_cands:
                k_start = min(k_cands, key=lambda k: abs(k - target))
            else:
                k_start = target

        if k_start < prev_end:
            k_start = prev_end

        target_end = k_start + clip_len
        end_cands = await get_keyframes_in_window(input_path, k_start + clip_len - 2.0, k_start + clip_len + 12.0)
        valid_end_cands = [k for k in end_cands if k > k_start + 3.0]
        if valid_end_cands:
            k_end = min(valid_end_cands, key=lambda k: abs(k - target_end))
        else:
            k_end = min(dur, k_start + clip_len)

        if k_end > dur:
            k_end = dur

        if k_end - k_start >= 3.0:
            wm_ranges.append((round(k_start, 6), round(k_end, 6)))
            prev_end = k_end

    # 3. Build sequence of alternating unwatermarked (copy) and watermarked (wm) segments
    segments = []
    curr = 0.0
    for (w_s, w_e) in wm_ranges:
        if w_s > curr + 0.2:
            segments.append(("copy", curr, w_s))
        segments.append(("wm", w_s, w_e))
        curr = w_e
    if curr < dur - 0.5:
        segments.append(("copy", curr, dur))

    if not segments:
        return False

    # 4. Prepare pre-scaled logo or drawtext filter
    wm_ready_path = None
    if is_img:
        wm_ready_path = os.path.join(os.path.dirname(output_path), f"wm_ready_{int(time.time()*1000)}.png")
        try:
            with Image.open(image_path) as img:
                img = img.convert("RGBA")
                orig_w, orig_h = img.size
                target_w = max(16, int(vid_w * 0.11))
                scale = target_w / float(orig_w) if orig_w > 0 else 1.0
                target_h = max(16, int(round(orig_h * scale)))
                resized = img.resize((target_w, target_h), Image.Resampling.LANCZOS)
                r, g, b, a = resized.split()
                a = a.point(lambda p: int(p * op))
                resized.putalpha(a)
                resized.save(wm_ready_path, "PNG")
        except Exception as err:
            logger.error(f"Pillow pre-scaling error: {err}")
            wm_ready_path = image_path
    else:
        font_candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "C:/Windows/Fonts/arial.ttf"
        ]
        font_file = None
        for fc in font_candidates:
            if os.path.exists(fc):
                font_file = fc.replace("\\", "/").replace(":", "\\:")
                break
        font_clause = f"fontfile='{font_file}':" if font_file else ""
        text_content = str(text or "").strip() or "KNR MOVIEES"
        safe_text = text_content.replace('\\', '\\\\').replace("'", "'\\\\''").replace(':', '\\:').replace('%', '\\%')
        font_color = str(color).lower() if str(color).lower() in ("white", "yellow", "cyan", "red", "green") else "white"
        vf_filter = (
            f"drawtext={font_clause}text='{safe_text}':fontcolor={font_color}@{op:.2f}:"
            f"fontsize=h*0.04:shadowcolor=black@0.6:shadowx=2:shadowy=2:{coords_txt}"
        )

    # 5. Matching codec, profile & encoder
    use_gpu = await check_nvenc_support()
    smart_audio_args, has_audio, _ = await get_smart_audio_args(input_path, 0)
    audio_map = ["-map", "0:a:0?"] if has_audio else []
    if is_hevc:
        v_codec = "hevc_nvenc" if use_gpu else "libx265"
    else:
        v_codec = "h264_nvenc" if use_gpu else "libx264"

    prof_key = str(profile_raw or "").lower().replace(" ", "")
    prof_map_h264 = {
        "constrainedbaseline": "baseline",
        "baseline": "baseline",
        "main": "main",
        "high": "high",
        "high10": "high10",
        "high422": "high422",
        "high444": "high444",
    }
    prof_map_hevc = {
        "main": "main",
        "main10": "main10",
        "mainstillpicture": "mainstillpicture",
    }
    mapped_profile = prof_map_hevc.get(prof_key) if is_hevc else prof_map_h264.get(prof_key)
    if mapped_profile == "high10" and pix_fmt in ("yuv420p", "nv12"):
        mapped_profile = "high"

    enc_params = [
        "-c:v", v_codec,
        "-preset", "p4" if use_gpu else "ultrafast",
        "-cq" if use_gpu else "-crf", "26",
        "-pix_fmt", pix_fmt,
        "-r", r_frame_rate,
        "-g", "48",
    ]
    if mapped_profile:
        enc_params.extend(["-profile:v", mapped_profile])
    if use_gpu:
        enc_params.extend(["-no-scenecut", "1"])
    elif is_hevc:
        enc_params.extend(["-x265-params", "scenecut=0"])
    else:
        enc_params.extend(["-sc_threshold", "0"])
    if use_ts:
        enc_params.extend(["-bsf:v", bsf_name])

    # Temporary directory for segments
    seg_dir = os.path.join(os.path.dirname(output_path), f"smart_wm_{int(time.time()*1000)}")
    os.makedirs(seg_dir, exist_ok=True)
    seg_files = []

    msg_id = getattr(status_msg, 'id', None)
    chat_id = getattr(status_msg.chat, 'id', None) if (status_msg and getattr(status_msg, 'chat', None)) else None
    cancel_markup = InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data=f"cancel_{msg_id}")]]) if msg_id else None

    try:
        total_segs = len(segments)
        for i, (seg_type, s_time, e_time) in enumerate(segments):
            if msg_id and (
                msg_id in CANCEL_REQUESTS
                or (chat_id and (f"{chat_id}_{msg_id}" in CANCEL_REQUESTS or chat_id in CANCEL_REQUESTS))
            ):
                return False

            seg_out = os.path.join(seg_dir, f"seg_{i:04d}.{seg_ext}")
            seg_files.append(seg_out)
            seg_dur = max(0.1, e_time - s_time)

            if status_msg and (i % 2 == 0 or i == total_segs - 1):
                try:
                    pct = int((i / total_segs) * 100.0)
                    completed_blocks = min(20, max(0, math.floor(pct / 5.0)))
                    progress_bar = '▣' * completed_blocks + '▢' * (20 - completed_blocks)
                    seg_label = "💧 Watermark Bug" if seg_type == "wm" else "⚡ Fast Stream-Copy"
                    status_text = (
                        "<b>◈ ᴀᴘᴘʟʏɪɴɢ ꜱᴍᴀʀᴛ ɪɴᴛᴇʀᴠᴀʟ ᴡᴀᴛᴇʀᴍᴀʀᴋ... ⚡</b>\n\n"
                        f"{progress_bar} <b>{pct}%</b>\n\n"
                        f"▸ <b>Sᴇɢᴍᴇɴᴛ :</b> <code>{i + 1} / {total_segs}</code> ({seg_label})\n"
                        f"▸ <b>Tɪᴍᴇ :</b> <code>{int(s_time)}s - {int(e_time)}s</code>\n"
                        f"▸ <b>Iɴᴛᴇʀᴠᴀʟ :</b> <code>Every {int_sec // 60}m ({clip_len}s clip)</code>\n\n"
                        "⚡ <b>NᴇX 4GB Rᴇɴᴀᴍᴇ Bᴏᴛ</b> | @Nex_bots"
                    )
                    await edit_message_content(status_msg, status_text, reply_markup=cancel_markup)
                except Exception:
                    pass

            if s_time > 0.0:
                pre_ss = max(0.0, s_time - 0.5)
                post_ss = max(0.0, s_time - pre_ss - 0.01)
                seek_in_args = ["-ss", f"{pre_ss:.6f}"]
                seek_post_args = ["-ss", f"{post_ss:.6f}"] if post_ss > 0.0 else []
            else:
                seek_in_args = []
                seek_post_args = []

            if seg_type == "copy":
                cmd = [
                    "ffmpeg", "-y",
                    *seek_in_args,
                    "-i", input_path,
                    *seek_post_args,
                    "-t", f"{seg_dur:.6f}",
                    "-avoid_negative_ts", "make_zero",
                    "-map", "0:v:0",
                    *audio_map,
                    "-sn",
                    "-c:v", "copy",
                ]
                if use_ts:
                    cmd.extend(["-bsf:v", bsf_name])
                if has_audio:
                    cmd.extend(smart_audio_args)
                if use_ts:
                    cmd.extend(["-f", "mpegts"])
                else:
                    cmd.extend(["-reset_timestamps", "1"])
                cmd.append(seg_out)
            else:
                if is_img:
                    cmd = [
                        "ffmpeg", "-y",
                        *seek_in_args,
                        "-i", input_path,
                        "-i", wm_ready_path,
                        *seek_post_args,
                        "-t", f"{seg_dur:.6f}",
                        "-avoid_negative_ts", "make_zero",
                        "-filter_complex", f"[0:v][1:v]overlay={coords_img}:shortest=1:format=auto[outv]",
                        "-map", "[outv]",
                        *audio_map,
                        "-sn",
                        *enc_params,
                        *smart_audio_args,
                        "-reset_timestamps", "1",
                    ]
                else:
                    cmd = [
                        "ffmpeg", "-y",
                        *seek_in_args,
                        "-i", input_path,
                        *seek_post_args,
                        "-t", f"{seg_dur:.6f}",
                        "-avoid_negative_ts", "make_zero",
                        "-vf", vf_filter,
                        "-map", "0:v:0",
                        *audio_map,
                        "-sn",
                        *enc_params,
                        *smart_audio_args,
                        "-reset_timestamps", "1",
                    ]
                if use_ts:
                    cmd.extend(["-f", "mpegts"])
                cmd.append(seg_out)

            proc = await asyncio.create_subprocess_exec(
                *_wrap_nice(cmd),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            _, err_bytes = await proc.communicate()
            if proc.returncode != 0:
                err_text = err_bytes.decode('utf-8', errors='ignore') if err_bytes else ""
                print(f"❌ [SMART WM] Segment {i} failed ({proc.returncode}):\n{err_text[-800:]}", flush=True)
                logger.error(f"Segment {i} failed ({proc.returncode}): {err_text[-800:]}")
                return False

        # 6. Concat all segments together
        if status_msg:
            try:
                await edit_message_content(
                    status_msg,
                    "<b>◈ ꜱᴛɪᴛᴄʜɪɴɢ ꜱᴇɢᴍᴇɴᴛꜱ (ᴢᴇʀᴏ-ᴅɪꜱᴋ ᴄᴏɴᴄᴀᴛ)... 🎬</b>\n\n<i>Merging keyframe-aligned segments losslessly...</i>",
                    reply_markup=cancel_markup
                )
            except Exception:
                pass

        list_file = os.path.join(seg_dir, "list.txt")
        with open(list_file, "w", encoding="utf-8") as f:
            for s_file in seg_files:
                escaped = os.path.basename(s_file).replace("'", "'\\''")
                f.write(f"file '{escaped}'\n")

        concat_cmd = [
            "ffmpeg", "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", list_file,
            "-map", "0",
            "-c", "copy",
            "-fflags", "+genpts",
            "-movflags", "+faststart",
            output_path
        ]
        proc = await asyncio.create_subprocess_exec(
            *_wrap_nice(concat_cmd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        _, err_bytes = await proc.communicate()
        if proc.returncode != 0:
            err_text = err_bytes.decode('utf-8', errors='ignore') if err_bytes else ""
            print(f"❌ [SMART WM] Concat failed ({proc.returncode}):\n{err_text[-800:]}", flush=True)
            logger.error(f"Concat failed ({proc.returncode}): {err_text[-800:]}")
            return False

        return os.path.exists(output_path) and os.path.getsize(output_path) > 0
    except Exception as e:
        logger.error(f"apply_smart_interval_watermark error: {e}")
        return False
    finally:
        if os.path.exists(seg_dir):
            try:
                shutil.rmtree(seg_dir, ignore_errors=True)
            except Exception:
                pass
        if wm_ready_path and os.path.exists(wm_ready_path) and wm_ready_path != image_path:
            try:
                os.remove(wm_ready_path)
            except Exception:
                pass
        if not (os.path.exists(output_path) and os.path.getsize(output_path) > 0):
            if os.path.exists(output_path):
                try:
                    os.remove(output_path)
                except Exception:
                    pass


async def generate_screenshots(input_path: str, output_folder: str, total_duration: int, count: int) -> List[str]:
    """
    Extracts count high-quality evenly spaced JPEG screenshots from video.
    """
    os.makedirs(output_folder, exist_ok=True)
    screenshots = []
    if count <= 0:
        return screenshots

    if total_duration <= 0:
        total_duration = 60

    step = max(1, total_duration // (count + 1))
    for i in range(1, count + 1):
        target_time = step * i
        img_out = os.path.join(output_folder, f"screenshot_{i}.jpg")
        cmd = [
            "ffmpeg", "-y",
            "-threads", "2",
            "-ss", str(target_time),
            "-i", input_path,
            "-frames:v", "1",
            "-q:v", "2",
            img_out
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *_wrap_nice(cmd),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            await proc.communicate()
            if os.path.exists(img_out) and os.path.getsize(img_out) > 0:
                screenshots.append(img_out)
        except Exception as e:
            print(f"FFmpeg screenshot generation error at {target_time}s: {e}")

    return screenshots


async def get_video_duration_and_dims(file_path: str) -> Tuple[int, int, int]:
    """
    Reliably extracts duration (seconds), width, and height using ffprobe with hachoir fallback.
    """
    duration = 0
    width = 0
    height = 0

    # 1. Try ffprobe (fast & accurate, 15s timeout)
    try:
        cmd = [
            "ffprobe", "-v", "error",
            "-show_entries", "stream=width,height,duration:format=duration",
            "-of", "json",
            file_path
        ]
        data = await _run_ffprobe_json(cmd, timeout=15.0)
        if data:
            if "format" in data and "duration" in data["format"]:
                try:
                    duration = int(float(data["format"]["duration"]))
                except (ValueError, TypeError):
                    pass
            for stream in data.get("streams", []):
                if stream.get("width") and not width:
                    width = int(stream["width"])
                if stream.get("height") and not height:
                    height = int(stream["height"])
                if stream.get("duration") and not duration:
                    try:
                        duration = int(float(stream["duration"]))
                    except (ValueError, TypeError):
                        pass
    except Exception:
        pass

    # 2. Fallback to hachoir if ffprobe was missing or incomplete
    if not (duration and width and height) and createParser and extractMetadata:
        try:
            parser = createParser(file_path)
            if parser:
                with parser:
                    metadata = extractMetadata(parser)
                    if metadata:
                        if not duration and metadata.has("duration"):
                            duration = getattr(metadata.get("duration"), "seconds", 0) or 0
                        if not width and metadata.has("width"):
                            width = metadata.get("width") or 0
                        if not height and metadata.has("height"):
                            height = metadata.get("height") or 0
        except Exception:
            pass

    return int(duration or 0), int(width or 0), int(height or 0)


async def get_media_streams(file_path: str) -> Dict[str, list]:
    """
    Inspects all video, audio, and subtitle streams in a media file using ffprobe.
    """
    res = {"video": [], "audio": [], "subtitle": []}
    try:
        cmd = [
            "ffprobe", "-v", "quiet",
            "-print_format", "json",
            "-show_streams",
            file_path
        ]
        data = await _run_ffprobe_json(cmd, timeout=15.0)
        if data:
            for stream in data.get("streams", []):
                stype = stream.get("codec_type")
                tags = stream.get("tags", {})
                info = {
                    "index": int(stream.get("index", 0)),
                    "codec": stream.get("codec_name", "unknown"),
                    "lang": tags.get("language", "und"),
                    "title": tags.get("title", tags.get("handler_name", ""))
                }
                if stype == "video":
                    info["width"] = stream.get("width")
                    info["height"] = stream.get("height")
                    res["video"].append(info)
                elif stype == "audio":
                    info["channels"] = stream.get("channels", 2)
                    res["audio"].append(info)
                elif stype == "subtitle":
                    res["subtitle"].append(info)
    except Exception as e:
        print(f"ffprobe get_media_streams error: {e}")
    return res


async def remux_select_streams(
    input_path: str,
    output_path: str,
    a_indices: List[int] = None,
    s_indices: List[int] = None
) -> bool:
    """
    Losslessly strips unwanted tracks or selects specific audio/subtitle streams in under 5 seconds.
    """
    cmd = ["ffmpeg", "-y", "-threads", "2", "-i", input_path, "-map", "0:v"]

    if a_indices:
        for idx in a_indices:
            cmd.extend(["-map", f"0:{idx}"])
    else:
        cmd.extend(["-map", "0:a?"])

    if s_indices:
        for idx in s_indices:
            cmd.extend(["-map", f"0:{idx}"])
    elif s_indices is not None and len(s_indices) == 0:
        # Strip all subtitles if empty list provided
        pass
    else:
        cmd.extend(["-map", "0:s?"])

    cmd.extend(["-c", "copy", output_path])

    try:
        proc = await asyncio.create_subprocess_exec(
            *_wrap_nice(cmd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        await proc.communicate()
        return os.path.exists(output_path) and os.path.getsize(output_path) > 0
    except Exception as e:
        print(f"FFmpeg remux_select_streams error: {e}")
        return False


async def remux_container(input_path: str, output_path: str) -> bool:
    """
    Fast lossless container remuxing between MKV and MP4 in 4-8 seconds without CPU re-encoding.
    """
    cmd = ["ffmpeg", "-y", "-threads", "2", "-i", input_path, "-c", "copy"]
    if output_path.lower().endswith(".mp4"):
        cmd.extend(["-movflags", "+faststart"])
    cmd.append(output_path)

    try:
        proc = await asyncio.create_subprocess_exec(
            *_wrap_nice(cmd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        await proc.communicate()
        return os.path.exists(output_path) and os.path.getsize(output_path) > 0
    except Exception as e:
        print(f"FFmpeg remux_container error: {e}")
        return False


async def generate_screenshot_grid(input_path: str, output_path: str, total_duration: int) -> bool:
    """
    Generates a high-resolution 3x3 contact sheet (9 evenly spaced frames) in a single image.
    """
    if total_duration <= 0:
        total_duration = 120

    # Extract 9 frames evenly distributed and tile them 3x3
    interval = max(5, total_duration // 10)
    # Fast select filter to pick 9 frames
    vf = f"select='not(mod(n\\,{interval}))',scale=480:-1,tile=3x3"
    cmd = [
        "ffmpeg", "-y",
        "-threads", "2",
        "-i", input_path,
        "-vf", vf,
        "-frames:v", "1",
        "-q:v", "2",
        output_path
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *_wrap_nice(cmd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        await proc.communicate()
        return os.path.exists(output_path) and os.path.getsize(output_path) > 0
    except Exception as e:
        print(f"FFmpeg generate_screenshot_grid error: {e}")
        return False


def format_hhmmss(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


async def apply_clip_watermark(
    input_path: str,
    output_path: str,
    start_sec: float,
    dur_sec: float,
    text: str = "",
    wm_type: str = "text",
    image_path: str = None,
    position: str = "top_left",
    opacity: float = 0.78,
    color: str = "white",
    size: int = 28,
    audio_idx: int = 0,
) -> Tuple[bool, str]:
    """
    Freeze-Free Single-Pass Clip Watermark:
    Extracts and re-encodes the entire selected clip in a single continuous pass
    with eof_action=repeat, yuv420p, libx264 veryfast, and smart AAC audio.
    """
    details = await get_video_stream_details(input_path)
    src_fps = details.get("r_frame_rate") or "24/1"
    vid_w = int(details.get("width") or 1280)

    norm_pos = str(position).lower().strip() if position else "top_left"
    pos_coords_img = {
        "top_left": "W*0.03:H*0.04",
        "top_right": "W-w-W*0.03:H*0.04",
        "center": "(W-w)/2:(H-h)/2",
        "bottom_left": "W*0.03:H-h-H*0.04",
        "bottom_right": "W-w-W*0.03:H-h-H*0.04",
    }
    coords_img = pos_coords_img.get(norm_pos, "W*0.03:H*0.04")

    pos_coords_text = {
        "top_left": "x=w*0.03:y=h*0.04",
        "top_right": "x=w-tw-w*0.03:y=h*0.04",
        "center": "x=(w-tw)/2:y=(h-th)/2",
        "bottom_left": "x=w*0.03:y=h-th-h*0.04",
        "bottom_right": "x=w-tw-w*0.03:y=h-th-h*0.04",
    }
    coords_txt = pos_coords_text.get(norm_pos, "x=w*0.03:y=h*0.04")
    op = max(0.1, min(1.0, float(opacity if opacity is not None else 0.78)))
    is_img = bool(wm_type == "image" and image_path and os.path.exists(image_path) and os.path.getsize(image_path) > 0)

    s_val = str(size or "medium").lower().strip()
    if s_val in ("small",) or (s_val.isdigit() and int(s_val) <= 20) or (s_val.isdigit() and 100 <= int(s_val) <= 140):
        img_ratio, txt_ratio = 0.08, "h*0.03"
    elif s_val in ("large",) or (s_val.isdigit() and int(s_val) >= 35 and int(s_val) < 100) or (s_val.isdigit() and int(s_val) >= 220):
        img_ratio, txt_ratio = 0.17, "h*0.06"
    else:
        img_ratio, txt_ratio = 0.12, "h*0.045"
    wm_width = max(16, (int(vid_w * img_ratio) // 2) * 2)

    smart_audio_args, has_audio, _ = await get_smart_audio_args(input_path, audio_idx)
    audio_map = ["-map", f"0:a:{int(audio_idx)}?"] if has_audio else []

    try:
        if is_img:
            filter_complex = (
                f"[1:v]scale={wm_width}:-1,format=rgba,colorchannelmixer=aa={op:.2f}[wm];"
                f"[0:v][wm]overlay={coords_img}:eof_action=repeat,format=yuv420p[vout]"
            )
            cmd = [
                "ffmpeg", "-y",
                "-ss", f"{float(start_sec):.3f}",
                "-t", f"{float(dur_sec):.3f}",
                "-i", input_path,
                "-i", image_path,
                "-filter_complex", filter_complex,
                "-map", "[vout]",
                *audio_map,
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-crf", "23",
                "-pix_fmt", "yuv420p",
                "-r", str(src_fps),
                "-vsync", "cfr",
                *smart_audio_args,
                "-movflags", "+faststart",
                output_path,
            ]
        else:
            font_candidates = [
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
                "C:/Windows/Fonts/arialbd.ttf",
                "C:/Windows/Fonts/arial.ttf",
            ]
            font_file = None
            for fc in font_candidates:
                if os.path.exists(fc):
                    font_file = fc.replace("\\", "/").replace(":", "\\:")
                    break
            font_clause = f"fontfile='{font_file}':" if font_file else ""
            text_content = str(text or "").strip() or "@Nex_bots"
            safe_text = text_content.replace("\\", "\\\\").replace("'", "'\\\\''").replace(":", "\\:").replace("%", "\\%")
            font_color = str(color).lower() if str(color).lower() in ("white", "yellow", "cyan", "red", "green") else "white"
            vf_filter = (
                f"drawtext={font_clause}text='{safe_text}':fontcolor={font_color}@{op:.2f}:"
                f"fontsize={txt_ratio}:shadowcolor=black@0.6:shadowx=2:shadowy=2:{coords_txt}"
            )
            cmd = [
                "ffmpeg", "-y",
                "-ss", f"{float(start_sec):.3f}",
                "-t", f"{float(dur_sec):.3f}",
                "-i", input_path,
                "-vf", vf_filter,
                "-map", "0:v:0",
                *audio_map,
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-crf", "23",
                "-pix_fmt", "yuv420p",
                "-r", str(src_fps),
                "-vsync", "cfr",
                *smart_audio_args,
                "-movflags", "+faststart",
                output_path,
            ]

        proc = await asyncio.create_subprocess_exec(
            *_wrap_nice(cmd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, err_bytes = await proc.communicate()
        err_text = err_bytes.decode("utf-8", errors="ignore") if err_bytes else ""
        if proc.returncode != 0:
            print(f"❌ [CLIP WM] FFmpeg failed ({proc.returncode}):\n{err_text[-800:]}", flush=True)
            return False, err_text[-400:]
        ok = os.path.exists(output_path) and os.path.getsize(output_path) > 0
        return ok, "" if ok else "Empty output file produced"
    except Exception as e:
        traceback.print_exc()
        return False, str(e)


async def generate_sample_range(
    input_path: str,
    output_path: str,
    start_sec: float,
    end_sec: float,
    audio_idx: int = 0,
) -> Tuple[bool, str, bool]:
    """
    Exports a timeline sample clip in original video quality with smart Telegram-compatible audio.
    Returns (ok, error_msg, was_audio_transcoded).
    """
    clip_dur = max(1.0, float(end_sec) - float(start_sec))
    smart_audio_args, has_audio, was_transcoded = await get_smart_audio_args(input_path, audio_idx)
    audio_map = ["-map", f"0:a:{int(audio_idx)}?"] if has_audio else []
    cmd = [
        "ffmpeg", "-y",
        "-ss", f"{float(start_sec):.3f}",
        "-i", input_path,
        "-t", f"{clip_dur:.3f}",
        "-map", "0:v:0",
        *audio_map,
        "-c:v", "copy",
        *smart_audio_args,
        "-avoid_negative_ts", "make_zero",
        "-movflags", "+faststart",
        output_path,
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *_wrap_nice(cmd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, err_bytes = await proc.communicate()
        err_text = err_bytes.decode("utf-8", errors="ignore") if err_bytes else ""
        if proc.returncode != 0:
            print(f"❌ [SAMPLE RANGE] FFmpeg failed ({proc.returncode}):\n{err_text[-800:]}", flush=True)
            return False, err_text[-400:], was_transcoded
        ok = os.path.exists(output_path) and os.path.getsize(output_path) > 0
        return ok, "" if ok else "Empty sample file produced", was_transcoded
    except Exception as e:
        traceback.print_exc()
        return False, str(e), False


async def generate_screenshots_at_timestamps(input_path: str, output_dir: str, timestamps: List[float]) -> List[str]:
    """
    Extracts original-resolution PNG screenshots at specified timestamps asynchronously.
    """
    os.makedirs(output_dir, exist_ok=True)
    shots = []
    for idx, ts in enumerate(timestamps, start=1):
        out_png = os.path.join(output_dir, f"shot_{idx:02d}.png")
        cmd = [
            "ffmpeg", "-y",
            "-ss", f"{float(ts):.3f}",
            "-i", input_path,
            "-frames:v", "1",
            "-q:v", "1",
            out_png,
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *_wrap_nice(cmd),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await proc.communicate()
            if os.path.exists(out_png) and os.path.getsize(out_png) > 0:
                shots.append(out_png)
        except Exception as e:
            print(f"Screenshot error at {ts}s: {e}", flush=True)
    return shots


async def extract_mediainfo(input_path: str, filename: str, file_size: int) -> Tuple[str, str]:
    """
    Runs ffprobe (format, streams, chapters) and mediainfo (if installed) asynchronously.
    Returns (unicode_small_caps_summary, full_uncut_txt_report).
    """
    cmd = [
        "ffprobe", "-v", "quiet",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        "-show_chapters",
        input_path,
    ]
    data = await _run_ffprobe_json(cmd, timeout=15.0) or {}

    # Also run mediainfo CLI if installed (e.g. in Docker)
    mi_cli_text = ""
    if shutil.which("mediainfo"):
        mi_cli_text = (await _run_subprocess_text(["mediainfo", input_path], timeout=15.0)).strip()

    fmt = data.get("format", {}) or {}
    streams = data.get("streams", []) or []
    chapters = data.get("chapters", []) or []
    fmt_tags = fmt.get("tags", {}) or {}

    dur_sec = float(fmt.get("duration") or 0)
    bitrate_bps = int(fmt.get("bit_rate") or 0)
    if not bitrate_bps and dur_sec > 0 and file_size > 0:
        bitrate_bps = int((file_size * 8) / dur_sec)
    bitrate_str = f"{bitrate_bps // 1000} kbps" if bitrate_bps > 0 else "Unknown"
    container = str(fmt.get("format_long_name") or fmt.get("format_name") or "Unknown").split(",")[0]
    size_mb = file_size / (1024 * 1024)
    size_str = f"{size_mb / 1024:.2f} GB" if size_mb >= 1024 else f"{size_mb:.2f} MB"
    writing_app = fmt_tags.get("encoder") or fmt_tags.get("writing_application") or fmt_tags.get("ENCODER") or "N/A"
    muxing_lib = fmt_tags.get("muxing_library") or fmt_tags.get("writing_library") or "N/A"

    v_lines, v_full = [], []
    a_lines, a_full = [], []
    s_lines, s_full = [], []

    for idx, st in enumerate(streams):
        stype = st.get("codec_type", "")
        codec = str(st.get("codec_name", "unknown")).upper()
        st_tags = st.get("tags", {}) or {}
        disp = st.get("disposition", {}) or {}
        flags = []
        if disp.get("default"):
            flags.append("Default")
        if disp.get("forced"):
            flags.append("Forced")
        flag_str = f" [{', '.join(flags)}]" if flags else ""

        if stype == "video":
            w = st.get("width", 0)
            h = st.get("height", 0)
            dar = st.get("display_aspect_ratio") or "N/A"
            prof = st.get("profile") or ""
            lvl = st.get("level")
            prof_str = f"{prof}@{lvl}" if (prof and lvl not in (None, -99)) else (prof or "N/A")
            pix = str(st.get("pix_fmt") or "yuv420p")
            chroma = "4:2:0" if "420" in pix else ("4:2:2" if "422" in pix else ("4:4:4" if "444" in pix else pix))
            fps_raw = str(st.get("r_frame_rate") or "0/1")
            try:
                n, d = fps_raw.split("/")
                fps_val = f"{float(n)/float(d):.3f}".rstrip("0").rstrip(".") if float(d) else fps_raw
            except Exception:
                fps_val = fps_raw
            is_10bit = "10" in pix or "12" in pix
            bit_depth = "10-bit" if is_10bit else "8-bit"
            ct = str(st.get("color_transfer") or "").lower()
            cp = str(st.get("color_primaries") or "").upper()
            cs = str(st.get("color_space") or "").upper()
            side_data = json.dumps(st.get("side_data_list", []) or []).lower()
            if "dovi" in side_data or "dolby" in side_data:
                hdr_tag = "Dolby Vision"
            elif "hdr10+" in side_data or "smpte2094" in side_data:
                hdr_tag = "HDR10+"
            elif ct in ("smpte2084", "arib-std-b67"):
                hdr_tag = "HDR10" if ct == "smpte2084" else "HLG"
            else:
                hdr_tag = "SDR"
            vb = int(st.get("bit_rate") or st_tags.get("BPS") or 0)
            vb_str = f"{vb // 1000} kbps" if vb > 0 else "N/A"
            v_lines.append(f"• {codec} ({prof_str}) | {w}×{h} ({dar}) | {fps_val} FPS | {bit_depth} {chroma} | {hdr_tag}")
            v_full.append(
                f"Video #{idx}: {codec} | Profile: {prof_str} | {w}x{h} (DAR {dar}) | "
                f"FPS: {fps_val} | Bit Depth: {bit_depth} | Chroma: {chroma} ({pix}) | "
                f"Color: {cs}/{cp}/{ct or 'sdr'} | HDR: {hdr_tag} | Bitrate: {vb_str}{flag_str}"
            )
        elif stype == "audio":
            lang = (st_tags.get("language") or "und").upper()
            title = st_tags.get("title") or ""
            ch = st.get("channels", 2)
            ch_layout = st.get("channel_layout") or ("5.1" if ch == 6 else ("7.1" if ch == 8 else ("2.0" if ch == 2 else f"{ch}ch")))
            sr = st.get("sample_rate") or "N/A"
            ab = int(st.get("bit_rate") or st_tags.get("BPS") or 0)
            ab_str = f"{ab // 1000} kbps" if ab > 0 else "N/A"
            prof = str(st.get("profile") or "")
            codec_disp = f"{codec} ({prof})" if prof and prof.lower() != "unknown" else codec
            t_disp = f" ({title})" if title else ""
            a_lines.append(f"• [{lang}] {codec_disp} | {ch_layout} | {ab_str}{flag_str}")
            a_full.append(
                f"Audio #{idx}: [{lang}]{t_disp} | {codec_disp} | Channels: {ch} ({ch_layout}) | "
                f"Sample Rate: {sr} Hz | Bitrate: {ab_str}{flag_str}"
            )
        elif stype == "subtitle":
            lang = (st_tags.get("language") or "und").upper()
            title = st_tags.get("title") or ""
            t_disp = f" ({title})" if title else ""
            s_lines.append(f"• [{lang}] {codec}{flag_str}")
            s_full.append(f"Subtitle #{idx}: [{lang}]{t_disp} | Format: {codec}{flag_str}")

    summary = (
        "<b>📊 ꜰɪʟᴇ &amp; ᴠɪᴅᴇᴏ ɪɴꜰᴏʀᴍᴀᴛɪᴏɴ</b>\n\n"
        f"▸ <b>ꜰɪʟᴇ :</b> <code>{html.escape(filename)}</code>\n"
        f"▸ <b>ꜱɪᴢᴇ :</b> <code>{size_str}</code> | <b>ꜰᴏʀᴍᴀᴛ :</b> <code>{html.escape(container)}</code>\n"
        f"▸ <b>ᴅᴜʀᴀᴛɪᴏɴ :</b> <code>{format_hhmmss(dur_sec)}</code> | <b>ʙɪᴛʀᴀᴛᴇ :</b> <code>{bitrate_str}</code>\n"
        f"▸ <b>ᴄʜᴀᴘᴛᴇʀꜱ :</b> <code>{len(chapters)}</code> | <b>ᴀᴘᴘ :</b> <code>{html.escape(str(writing_app)[:40])}</code>\n\n"
        f"<b>🎬 ᴠɪᴅᴇᴏ ({len(v_lines)}):</b>\n"
        + ("\n".join(f"<code>{html.escape(x)}</code>" for x in v_lines[:4]) if v_lines else "<code>None</code>")
        + f"\n\n<b>🔊 ᴀᴜᴅɪᴏ ({len(a_lines)}):</b>\n"
        + ("\n".join(f"<code>{html.escape(x)}</code>" for x in a_lines[:8]) if a_lines else "<code>None</code>")
        + f"\n\n<b>💬 ꜱᴜʙᴛɪᴛʟᴇꜱ ({len(s_lines)}):</b>\n"
        + ("\n".join(f"<code>{html.escape(x)}</code>" for x in s_lines[:8]) if s_lines else "<code>None</code>")
        + "\n\n<i>📄 Complete uncut MediaInfo .txt attached below!</i>"
    )
    if len(summary) > 3950:
        summary = summary[:3900] + "\n...</i>"

    raw_sections = [
        "NeX MediaInfo Full Report",
        "=========================",
        f"File Name: {filename}",
        f"File Size: {size_str} ({file_size} bytes)",
        f"Container: {container}",
        f"Duration: {format_hhmmss(dur_sec)} ({dur_sec:.2f}s)",
        f"Overall Bitrate: {bitrate_str}",
        f"Writing Application: {writing_app}",
        f"Muxing Library: {muxing_lib}",
        f"Chapters: {len(chapters)}",
        "",
        f"Video Streams ({len(v_full)}):",
        *(v_full or ["None"]),
        "",
        f"Audio Streams ({len(a_full)}):",
        *(a_full or ["None"]),
        "",
        f"Subtitle Streams ({len(s_full)}):",
        *(s_full or ["None"]),
        "",
    ]
    if mi_cli_text:
        raw_sections.extend(["--- MediaInfo CLI Output ---", mi_cli_text, ""])
    raw_sections.extend(["--- Raw ffprobe JSON ---", json.dumps(data, indent=2)])
    raw_txt = "\n".join(raw_sections)
    return summary, raw_txt


async def list_extractable_tracks(input_path: str) -> dict:
    """
    Probes audio and subtitle tracks using ffprobe asynchronously.
    Returns {"audio": [...], "subtitles": [...]}.
    """
    cmd = [
        "ffprobe", "-v", "quiet",
        "-print_format", "json",
        "-show_streams",
        input_path,
    ]
    res = {"audio": [], "subtitles": []}
    try:
        data = await _run_ffprobe_json(cmd, timeout=15.0)
        if not data:
            return res
        a_idx = 0
        s_idx = 0
        for st in data.get("streams", []) or []:
            stype = st.get("codec_type", "")
            codec = str(st.get("codec_name", "unknown")).lower()
            tags = st.get("tags", {}) or {}
            lang = str(tags.get("language") or "und").upper()
            title = str(tags.get("title") or "").strip()
            if stype == "audio":
                ch = st.get("channels", 2)
                ch_str = "5.1" if ch == 6 else ("7.1" if ch == 8 else ("2.0" if ch == 2 else f"{ch}ch"))
                res["audio"].append({
                    "a_idx": a_idx,
                    "codec": codec,
                    "lang": lang,
                    "channels": ch_str,
                    "title": title,
                })
                a_idx += 1
            elif stype == "subtitle":
                res["subtitles"].append({
                    "s_idx": s_idx,
                    "codec": codec,
                    "lang": lang,
                    "title": title,
                })
                s_idx += 1
    except Exception as e:
        print(f"list_extractable_tracks error: {e}", flush=True)
    return res


async def extract_audio_track(input_path: str, audio_idx: int, output_path: str) -> Tuple[bool, str]:
    """
    Extracts a single audio track in exact original quality using -c copy.
    """
    cmd = [
        "ffmpeg", "-y",
        "-i", input_path,
        "-map", f"0:a:{int(audio_idx)}",
        "-c", "copy",
        output_path,
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *_wrap_nice(cmd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, err_bytes = await proc.communicate()
        err_text = err_bytes.decode("utf-8", errors="ignore") if err_bytes else ""
        if proc.returncode != 0:
            return False, err_text[-400:]
        ok = os.path.exists(output_path) and os.path.getsize(output_path) > 0
        return ok, "" if ok else "Empty audio output"
    except Exception as e:
        return False, str(e)


async def extract_subtitle_track(input_path: str, sub_idx: int, codec_name: str, output_path: str) -> Tuple[bool, str]:
    """
    Extracts a subtitle track (copies SRT/ASS directly or converts text subs to SRT; bitmap subs copied to MKS).
    """
    c_low = str(codec_name or "").lower()
    if c_low in ("hdmv_pgs_subtitle", "dvd_subtitle", "pgssub", "vobsub"):
        sub_codec_args = ["-c:s", "copy"]
    elif output_path.lower().endswith(".ass") and c_low in ("ass", "ssa"):
        sub_codec_args = ["-c:s", "copy"]
    elif output_path.lower().endswith(".srt") and c_low in ("subrip", "srt"):
        sub_codec_args = ["-c:s", "copy"]
    else:
        sub_codec_args = ["-c:s", "srt"] if output_path.lower().endswith(".srt") else ["-c:s", "copy"]

    cmd = [
        "ffmpeg", "-y",
        "-i", input_path,
        "-map", f"0:s:{int(sub_idx)}",
        *sub_codec_args,
        output_path,
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *_wrap_nice(cmd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, err_bytes = await proc.communicate()
        err_text = err_bytes.decode("utf-8", errors="ignore") if err_bytes else ""
        if proc.returncode != 0:
            return False, err_text[-400:]
        ok = os.path.exists(output_path) and os.path.getsize(output_path) > 0
        return ok, "" if ok else "Empty subtitle output"
    except Exception as e:
        return False, str(e)


