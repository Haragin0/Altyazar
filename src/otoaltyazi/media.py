"""Medya işlemleri: bilgi okuma (PyAV), altyazı gömme ve yakma (ffmpeg)."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import languages

log = logging.getLogger(__name__)

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_EXE = ".exe" if os.name == "nt" else ""

FFMPEG_INSTALL_HINT = (
    "ffmpeg bulunamadı. Kurmak için PowerShell'de 'winget install Gyan.FFmpeg' çalıştırıp "
    "uygulamayı yeniden başlatın ya da Ayarlar'dan ffmpeg.exe'nin yolunu gösterin."
)


class MediaError(RuntimeError):
    pass


class FFmpegNotFoundError(MediaError):
    pass


@dataclass(frozen=True)
class FFmpegPaths:
    ffmpeg: str


def _bundled_dir() -> Path | None:
    """Kurulum paketiyle gelen ffmpeg klasörü (kaynaktan çalışırken yok)."""
    from . import config  # döngüsel içe aktarmayı önlemek için burada

    return config.APP_ROOT / "ffmpeg" if config.APP_ROOT != config.PROJECT_ROOT else None


def _candidate_dirs() -> list[Path]:
    dirs: list[Path] = []
    local = os.environ.get("LOCALAPPDATA")
    if local:
        winget = Path(local) / "Microsoft" / "WinGet"
        dirs.append(winget / "Links")
        packages = winget / "Packages"
        if packages.is_dir():
            dirs.extend(sorted(packages.glob("Gyan.FFmpeg*/*/bin"), reverse=True))
    dirs += [Path(r"C:\ffmpeg\bin"), Path(r"C:\Program Files\ffmpeg\bin")]
    return dirs


def find_ffmpeg(configured: str = "") -> FFmpegPaths:
    """Önce ayarlardaki yola, sonra paketle gelen ffmpeg'e, PATH'e ve bilinen kurulum klasörlerine bakar."""

    def from_dir(folder: Path) -> FFmpegPaths | None:
        ffmpeg = folder / f"ffmpeg{_EXE}"
        return FFmpegPaths(str(ffmpeg)) if ffmpeg.is_file() else None

    if configured:
        p = Path(configured)
        found = from_dir(p if p.is_dir() else p.parent)
        if found:
            return found
        log.warning("Ayarlardaki ffmpeg yolu geçersiz: %s", configured)
    bundled = _bundled_dir()
    if bundled is not None and (found := from_dir(bundled)):
        return found
    which_ffmpeg = shutil.which("ffmpeg")
    if which_ffmpeg:
        return FFmpegPaths(which_ffmpeg)
    for folder in _candidate_dirs():
        found = from_dir(folder)
        if found:
            return found
    raise FFmpegNotFoundError(FFMPEG_INSTALL_HINT)


@dataclass
class MediaInfo:
    path: Path
    duration: float
    format_name: str
    has_video: bool
    has_audio: bool
    width: int = 0
    height: int = 0
    video_codec: str = ""
    audio_codec: str = ""
    frame_rate: float = 0.0  # kare/sn (bilinmiyorsa 0)


PEAK_RATE = 100  # dalga formu: saniyede 100 tepe değeri (10 ms)
_PEAK_SAMPLE_RATE = 8000


def waveform_peaks(path: str | Path, paths: FFmpegPaths, should_stop: Callable[[], bool] | None = None):
    """Sesin 10 ms'lik dilimlerdeki en yüksek genliği (0–1, float32); ses yoksa boş dizi.

    ffmpeg sesi 8 kHz tek kanala çözer; çıktı parça parça okunduğu için uzun videolarda da
    bellek az kullanılır. Kareler arasındaki zaman boşlukları sessizlikle doldurulur (aresample async),
    böylece dalga formu transkriptle (transcribe.decode_audio) aynı zaman çizelgesindedir. should_stop True dönerse yarıda bırakılır (None döner).
    """
    import numpy as np

    step = _PEAK_SAMPLE_RATE // PEAK_RATE
    cmd = [paths.ffmpeg, "-v", "error", "-nostdin", "-i", str(path), "-vn",
           "-af", "aresample=async=1:min_hard_comp=0.001:first_pts=0", "-ac", "1",
           "-ar", str(_PEAK_SAMPLE_RATE), "-f", "f32le", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    peaks: list = []
    rest = np.zeros(0, dtype=np.float32)
    block = step * 4 * 1000  # 10 sn
    try:
        assert proc.stdout is not None
        while True:
            if should_stop is not None and should_stop():
                proc.kill()
                return None
            data = proc.stdout.read(block)
            if not data:
                break
            samples = np.concatenate([rest, np.frombuffer(data[: len(data) // 4 * 4], dtype=np.float32)])
            usable = len(samples) // step * step
            if usable:
                peaks.append(np.abs(samples[:usable]).reshape(-1, step).max(axis=1))
            rest = samples[usable:]
        if rest.size:
            peaks.append(np.array([np.abs(rest).max()], dtype=np.float32))
    finally:
        if proc.poll() is None:
            proc.kill()
        if proc.stdout is not None:
            proc.stdout.close()
        proc.wait()
    return np.minimum(np.concatenate(peaks), 1.0).astype(np.float32) if peaks else np.zeros(0, np.float32)


def probe(path: str | Path, paths: FFmpegPaths | None = None) -> MediaInfo:
    """Süre, kapsayıcı, akışlar, boyut, kodekler ve kare hızı; PyAV ile (ffprobe gerekmez).

    paths kullanılmaz; eski çağrılar bozulmasın diye kabul edilir. Kapak resmi (attached_pic) video sayılmaz.
    """
    import av

    path = Path(path).resolve()
    try:
        container = av.open(str(path), metadata_errors="ignore")
    except (av.FFmpegError, OSError, UnicodeDecodeError) as exc:
        raise MediaError(f"Medya dosyası okunamadı: {path.name}\n{exc}") from exc
    with container:
        video = next((s for s in container.streams.video if not _attached_pic(s)), None)
        audio = next(iter(container.streams.audio), None)
        duration = container.duration / av.time_base if container.duration else 0.0
        if not duration:
            stream = video or audio
            if stream is not None and stream.duration and stream.time_base:
                duration = float(stream.duration * stream.time_base)
        return MediaInfo(
            path=path,
            duration=float(duration),
            format_name=container.format.name or "",
            has_video=video is not None,
            has_audio=audio is not None,
            width=int(video.codec_context.width or 0) if video is not None else 0,
            height=int(video.codec_context.height or 0) if video is not None else 0,
            video_codec=_codec_name(video),
            audio_codec=_codec_name(audio),
            frame_rate=(_rate(video.average_rate) or _rate(video.base_rate)) if video is not None else 0.0,
        )


def _attached_pic(stream) -> bool:
    import av

    return bool(stream.disposition & av.stream.Disposition.attached_pic)


def _codec_name(stream) -> str:
    """Kod çözücünün değil kodeğin adı (ffprobe'un codec_name'i gibi: "av1", "libdav1d" değil)."""
    if stream is None:
        return ""
    try:
        return stream.codec_context.codec.canonical_name or ""
    except Exception:  # kod çözücüsü olmayan akış
        return ""


def _rate(value) -> float:
    """Kare hızı (Fraction ya da "24000/1001") → kare/sn; geçersizse 0."""
    try:
        num, _, den = str(value or "").partition("/")
        rate = float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        return 0.0
    return rate if 1.0 <= rate <= 1000.0 else 0.0


def _to_float(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def run_ffmpeg(
    args: list[str],
    *,
    paths: FFmpegPaths,
    duration: float = 0.0,
    progress: Callable[[float], None] | None = None,
    cwd: str | Path | None = None,
) -> None:
    """ffmpeg'i çalıştırır, -progress çıktısından ilerleme bildirir, hatada son satırları gösterir."""
    cmd = [paths.ffmpeg, "-hide_banner", "-nostdin", "-y", "-progress", "pipe:1", "-nostats", *args]
    log.info("ffmpeg: %s", subprocess.list2cmdline(cmd))
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(cwd) if cwd else None,
        creationflags=_NO_WINDOW,
    )
    tail: deque[str] = deque(maxlen=40)

    def read_stderr() -> None:
        assert proc.stderr is not None
        for raw in proc.stderr:
            tail.append(raw.decode("utf-8", "replace").rstrip())

    reader = threading.Thread(target=read_stderr, daemon=True)
    reader.start()
    assert proc.stdout is not None
    for raw in proc.stdout:
        line = raw.decode("utf-8", "replace").strip()
        if progress and duration > 0 and line.startswith(("out_time_us=", "out_time_ms=")):
            try:
                micro = int(line.split("=", 1)[1])
            except ValueError:
                continue
            progress(min(max(micro / 1e6 / duration, 0.0), 1.0))
    proc.wait()
    reader.join(timeout=5)
    if proc.returncode != 0:
        detail = "\n".join(list(tail)[-12:])
        raise MediaError(f"ffmpeg hata verdi (kod {proc.returncode}):\n{detail}")
    if progress:
        progress(1.0)


# --- Yarım kalan çıktılar -----------------------------------------------------------

PARTIAL_MARK = ".yarim"  # ffmpeg'in henüz bitmemiş çıktısı: video.tr.yakilmis.yarim.mp4


def partial_path(output: Path) -> Path:
    return output.with_name(f"{output.stem}{PARTIAL_MARK}{output.suffix}")


def _publish(partial: Path, output: Path) -> Path:
    """Biten dosyayı asıl adına taşır. O ad kilitliyse (ör. eskisi oynatıcıda açık) boş bir ada yazar."""
    try:
        os.replace(partial, output)
        return output
    except PermissionError as exc:
        for n in range(2, 100):
            other = output.with_name(f"{output.stem} ({n}){output.suffix}")
            if not other.exists():
                os.replace(partial, other)
                log.warning("%s değiştirilemedi (başka bir programda açık olabilir); yeni dosya: %s",
                            output.name, other.name)
                return other
        raise MediaError(f"Dosya yazılamadı: {output}. Başka bir programda açık olabilir.") from exc


def _encode(output: Path, encode: Callable[[Path], None]) -> Path:
    """encode(yarım dosya) bitince dosyayı yerine koyar; iptal ya da hata eski çıktıyı bozmaz."""
    partial = partial_path(output)
    try:
        partial.touch()
    except OSError as exc:
        raise MediaError(f"Çıktı klasörüne yazılamıyor: {output.parent}\n{exc.strerror or exc}") from exc
    try:
        encode(partial)
        return _publish(partial, output)
    finally:
        try:
            partial.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("Yarım dosya silinemedi: %s (%s)", partial, exc)


def find_partials(folder: Path, stem: str = "", since: float = 0.0) -> list[Path]:
    """Kodlamadan kalan yarım dosyalar. stem boşsa (indirilen videonun adı bilinmiyor) since'ten sonra yazılanlar."""
    out = []
    if folder.is_dir() and (stem or since):
        for path in folder.iterdir():
            if not path.stem.endswith(PARTIAL_MARK) or path.suffix not in (".mp4", ".mkv"):
                continue
            if stem and not path.name.startswith(stem + "."):
                continue
            try:
                if path.stat().st_mtime >= since:
                    out.append(path)
            except OSError:
                pass  # bu arada silinmiş
    return out


def remove_partials(folder: Path, stem: str = "", since: float = 0.0) -> int:
    """İptal edilen (süreci öldürülen) kodlamadan kalan yarım dosyaları siler; silinen sayısı."""
    removed = 0
    for path in find_partials(folder, stem, since):
        try:
            path.unlink(missing_ok=True)
            removed += 1
        except OSError as exc:
            log.warning("Yarım dosya silinemedi: %s (%s)", path, exc)
    return removed


# --- Gömülü (aç/kapa) altyazı ----------------------------------------------------


@dataclass
class SubtitleTrack:
    path: Path
    lang: str
    title: str


def soft_container_for(info: MediaInfo, preference: str = "auto") -> str:
    if preference == "mkv":
        return "mkv"
    if info.path.suffix.lower() in (".mp4", ".m4v", ".mov") and info.has_video:
        return "mp4"
    return "mkv"


def build_soft_mux_args(info: MediaInfo, tracks: list[SubtitleTrack], output: Path, container: str) -> list[str]:
    args = ["-i", str(info.path)]
    for track in tracks:
        args += ["-i", str(track.path)]
    args += ["-map", "0:v?", "-map", "0:a?"]
    for i in range(len(tracks)):
        args += ["-map", f"{i + 1}:0"]
    args += ["-c:v", "copy", "-c:a", "copy", "-c:s", "mov_text" if container == "mp4" else "srt"]
    for i, track in enumerate(tracks):
        lang = languages.get_or_fallback(track.lang)
        code = lang.iso3 if container == "mp4" else lang.iso3b
        args += [
            f"-metadata:s:s:{i}", f"language={code}",
            f"-metadata:s:s:{i}", f"title={track.title}",
            f"-disposition:s:{i}", "default" if i == 0 else "0",
        ]
    if container == "mp4":
        args += ["-movflags", "+faststart"]
    args.append(str(output))
    return args


def mux_soft_subtitles(
    info: MediaInfo,
    tracks: list[SubtitleTrack],
    output: Path,
    container: str,
    *,
    paths: FFmpegPaths,
    progress: Callable[[float], None] | None = None,
) -> Path:
    if not tracks:
        raise MediaError("Gömülecek altyazı yok.")
    return _encode(output, lambda partial: run_ffmpeg(
        build_soft_mux_args(info, tracks, partial, container), paths=paths, duration=info.duration,
        progress=progress))


# --- Yakılmış (kalıcı) altyazı ------------------------------------------------------

VIDEO_ENCODERS = {
    "nvenc": ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "21", "-b:v", "0", "-pix_fmt", "yuv420p"],
    "x264": ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p"],
}

_nvenc_cache: dict[str, bool] = {}


def nvenc_available(paths: FFmpegPaths) -> bool:
    """NVIDIA donanım kodlayıcısı gerçekten çalışıyor mu (küçük bir deneme kodlamasıyla)."""
    if paths.ffmpeg not in _nvenc_cache:
        cmd = [
            paths.ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=black:s=320x240:d=0.2",
            "-c:v", "h264_nvenc", "-f", "null", "-",
        ]
        try:
            ok = subprocess.run(cmd, capture_output=True, creationflags=_NO_WINDOW, timeout=60).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        _nvenc_cache[paths.ffmpeg] = ok
    return _nvenc_cache[paths.ffmpeg]


def build_burn_args(info: MediaInfo, ass_name: str, output: Path, encoder: str) -> list[str]:
    if not info.has_video:
        raise MediaError("Altyazıyı yakmak için görüntü gerekli; bu dosyada yalnızca ses var.")
    args = ["-i", str(info.path), "-map", "0:v:0", "-map", "0:a:0?", "-vf", f"ass={ass_name}"]
    args += VIDEO_ENCODERS[encoder]
    if info.has_audio:
        if info.audio_codec in ("aac", "mp3"):
            args += ["-c:a", "copy"]
        else:
            args += ["-c:a", "aac", "-b:a", "192k"]
    args += ["-movflags", "+faststart", str(output)]
    return args


PREVIEW_MAX_WIDTH = 1280


def build_preview_args(info: MediaInfo, ass_name: str, seconds: float, output: Path,
                       max_width: int = PREVIEW_MAX_WIDTH) -> list[str]:
    """Yakmayla aynı ass filtresiyle tek kare. -copyts: hızlı atlamada zaman damgaları korunur,
    yoksa filtre karenin zamanını 0 sanıp videonun başındaki altyazıyı çizer."""
    if not info.has_video:
        raise MediaError("Önizleme için görüntü gerekli; bu dosyada yalnızca ses var.")
    seconds = max(0.0, min(seconds, max(0.0, info.duration - 0.05))) if info.duration else max(0.0, seconds)
    vf = f"ass={ass_name}"
    if info.width > max_width:  # küçültme yazı çizildikten sonra: görünüm yakılmış videoyla aynı kalır
        vf += f",scale={max_width}:-2"
    return ["-v", "error", "-nostdin", "-y", "-ss", f"{seconds:.3f}", "-copyts", "-i", str(info.path),
            "-map", "0:v:0", "-vf", vf, "-frames:v", "1", "-update", "1", str(output)]


def render_preview_frame(info: MediaInfo, ass_path: Path, seconds: float, output: Path, *,
                         paths: FFmpegPaths) -> Path:
    args = build_preview_args(info, ass_path.name, seconds, output)
    proc = subprocess.run([paths.ffmpeg, *args], capture_output=True, cwd=ass_path.parent,
                          creationflags=_NO_WINDOW, check=False, timeout=60)
    if proc.returncode != 0 or not output.is_file():
        err = proc.stderr.decode("utf-8", "replace").strip()
        raise MediaError(f"Önizleme karesi üretilemedi.\n{err[-500:]}")
    return output


def burn_subtitles(
    info: MediaInfo,
    ass_path: Path,
    output: Path,
    *,
    paths: FFmpegPaths,
    encoder: str = "auto",
    progress: Callable[[float], None] | None = None,
) -> Path:
    """ASS altyazıyı görüntüye yakar.

    ffmpeg, ASS dosyasının klasöründe çalıştırılır ve dosyaya göreli adla başvurulur; böylece
    Windows yollarındaki 'C:' gibi karakterlerin filtre sözdiziminde kaçış sorunu yaşanmaz.
    """
    if encoder == "auto":
        encoder = "nvenc" if nvenc_available(paths) else "x264"

    def run(partial: Path, name: str) -> None:
        run_ffmpeg(build_burn_args(info, ass_path.name, partial, name), paths=paths, duration=info.duration,
                   progress=progress, cwd=ass_path.parent)

    def encode(partial: Path) -> None:
        try:
            run(partial, encoder)
        except MediaError:
            if encoder != "nvenc":
                raise
            log.warning("NVENC ile kodlama başarısız; libx264 ile yeniden deneniyor.")
            run(partial, "x264")

    return _encode(output.resolve(), encode)
