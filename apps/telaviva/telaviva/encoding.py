import functools
import shutil
import subprocess
from dataclasses import dataclass

from .platform_win import NO_WINDOW_FLAGS

QUALITIES = {
    "alta": "Alta (arquivo menor)",
    "maxima": "Máxima (recomendado)",
    "sem_perdas": "Sem perdas (arquivo enorme, .mkv)",
}

ENCODERS = {
    "auto": "Automático",
    "libx264": "Processador (x264)",
    "h264_nvenc": "Placa NVIDIA (NVENC)",
    "h264_qsv": "Intel Quick Sync",
    "h264_amf": "Placa AMD (AMF)",
}

HARDWARE_ORDER = ("h264_nvenc", "h264_qsv", "h264_amf")


@functools.cache
def ffmpeg_exe():
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        found = shutil.which("ffmpeg")
        if found:
            return found
        raise RuntimeError("FFmpeg não foi encontrado. Rode: pip install imageio-ffmpeg")


def run_ffmpeg(args, timeout=None):
    return subprocess.run(
        [ffmpeg_exe(), "-hide_banner", "-nostdin", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        creationflags=NO_WINDOW_FLAGS,
    )


@functools.cache
def encoder_works(name):
    result = run_ffmpeg(
        ["-f", "lavfi", "-i", "color=c=black:s=320x240:r=30", "-frames:v", "3",
         "-c:v", name, "-pix_fmt", "yuv420p", "-f", "null", "-"],
        timeout=20,
    )
    return result.returncode == 0


def resolve_encoder(choice, quality):
    if quality == "sem_perdas":
        return "libx264"
    if choice == "auto":
        for name in HARDWARE_ORDER:
            if encoder_works(name):
                return name
        return "libx264"
    if choice != "libx264" and not encoder_works(choice):
        return "libx264"
    return choice


def video_codec_args(encoder, quality):
    color = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]
    if quality == "sem_perdas":
        return ["-c:v", "libx264rgb", "-preset", "ultrafast", "-qp", "0", "-pix_fmt", "bgr0"]
    level = {"alta": 0, "maxima": 1}[quality]
    if encoder == "h264_nvenc":
        cq = ("23", "17")[level]
        args = ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", cq, "-b:v", "0",
                "-profile:v", "high"]
    elif encoder == "h264_qsv":
        args = ["-c:v", "h264_qsv", "-preset", "medium", "-global_quality", ("23", "17")[level]]
    elif encoder == "h264_amf":
        qp = ("22", "16")[level]
        args = ["-c:v", "h264_amf", "-quality", "quality", "-rc", "cqp", "-qp_i", qp, "-qp_p", qp]
    else:
        args = ["-c:v", "libx264", "-preset", "veryfast", "-crf", ("20", "14")[level]]
    return [*args, "-pix_fmt", "yuv420p", *color]


def color_filter(quality):
    if quality == "sem_perdas":
        return "format=bgr0"
    return "scale=out_color_matrix=bt709:out_range=tv:flags=accurate_rnd+full_chroma_int,format=yuv420p"


def container_extension(quality):
    return ".mkv" if quality == "sem_perdas" else ".mp4"


@dataclass(frozen=True)
class Timing:
    capture_fps: float
    input_rate: float
    output_fps: int


MAX_CAPTURE_FPS = 60.0


def plan_timing(output_fps, speed):
    capture_fps = min(output_fps / speed, MAX_CAPTURE_FPS)
    return Timing(capture_fps=capture_fps, input_rate=capture_fps * speed, output_fps=output_fps)


def atempo_chain(speed):
    factors = []
    remaining = speed
    while remaining > 2.0:
        factors.append(2.0)
        remaining /= 2.0
    while remaining < 0.5:
        factors.append(0.5)
        remaining /= 0.5
    if abs(remaining - 1.0) > 1e-6:
        factors.append(remaining)
    return ",".join(f"atempo={factor:.6g}" for factor in factors)


def encoder_command(width, height, timing, encoder, quality, output_path):
    return [
        ffmpeg_exe(), "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{width}x{height}",
        "-framerate", f"{timing.input_rate:.6f}", "-i", "-",
        "-vf", color_filter(quality),
        *video_codec_args(encoder, quality),
        "-r", str(timing.output_fps),
        *(["-movflags", "+faststart"] if output_path.lower().endswith(".mp4") else []),
        output_path,
    ]


def mux_audio(video_path, audio_paths, speed, output_path):
    args = ["-y", "-i", video_path]
    for path in audio_paths:
        args += ["-i", path]
    labels = "".join(f"[{index + 1}:a]" for index in range(len(audio_paths)))
    if len(audio_paths) > 1:
        graph = f"{labels}amix=inputs={len(audio_paths)}:duration=longest:normalize=0"
    else:
        graph = f"{labels}anull"
    tempo = atempo_chain(speed)
    if tempo:
        graph += "," + tempo
    graph += ",apad[a]"
    args += [
        "-filter_complex", graph, "-map", "0:v", "-map", "[a]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", "-shortest",
    ]
    if output_path.lower().endswith(".mp4"):
        args += ["-movflags", "+faststart"]
    args.append(output_path)
    result = run_ffmpeg(args)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip()[-800:] or "Falha ao juntar o áudio")
