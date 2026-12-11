"""EC Audio · private, same-origin WSGI application."""
import hmac
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import unicodedata
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit, quote

ROOT = Path(__file__).resolve().parent
MAX_INPUT = 100 * 1024 * 1024
MAX_OUTPUT = 250 * 1024 * 1024
MAX_DURATION = 3600
SLOT = threading.BoundedSemaphore(1)
FORMATS = {"mp3": "audio/mpeg", "m4a": "audio/mp4", "wav": "audio/wav"}
QUALITIES = {"128", "192", "256", "320"}
ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{11}$")


class Problem(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def canonical_url(value):
    """Accept single public video URLs; reject non-YouTube hosts and playlists."""
    if not isinstance(value, str) or len(value) > 2048:
        raise Problem("400 Bad Request", "El enlace no es válido.")
    try:
        u = urlsplit(value.strip())
        if u.scheme != "https" or u.username or u.password or u.port is not None:
            raise ValueError()
        host = u.hostname
        parts = u.path.strip("/").split("/")
        if host == "youtu.be" and len(parts) == 1:
            video_id = parts[0]
        elif host in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}:
            if u.path == "/watch":
                ids = parse_qs(u.query).get("v", [])
                video_id = ids[0] if len(ids) == 1 else ""
            elif len(parts) == 2 and parts[0] in {"shorts", "live", "embed"}:
                video_id = parts[1]
            else:
                video_id = ""
        else:
            video_id = ""
        if not ID_PATTERN.fullmatch(video_id):
            raise ValueError()
        return "https://www.youtube.com/watch?v=" + video_id
    except (ValueError, TypeError):
        raise Problem("400 Bad Request", "Pega un enlace HTTPS de un video individual de YouTube.")


def options(fmt, quality):
    if fmt not in FORMATS or quality not in QUALITIES:
        raise Problem("400 Bad Request", "Selecciona un formato y calidad válidos.")
    return fmt, quality


def read_body(env, limit):
    try:
        size = int(env.get("CONTENT_LENGTH") or "")
    except ValueError:
        raise Problem("411 Length Required", "No se pudo determinar el tamaño del envío.")
    if size <= 0 or size > limit:
        raise Problem("413 Payload Too Large", "El archivo o solicitud excede el tamaño permitido.")
    return size


def run(args, seconds):
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            start_new_session=(os.name == "posix"))
    try:
        stdout, stderr = proc.communicate(timeout=seconds)
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            proc.kill()
        proc.communicate()
        raise Problem("504 Gateway Timeout", "La conversión tardó demasiado; prueba un video más corto.")
    if proc.returncode != 0:
        # Never return remote downloader errors, paths or internal process details to clients.
        raise Problem("422 Unprocessable Entity",
                      "No fue posible procesar el medio. Puede estar restringido, no disponible o tener un formato incompatible.")
    return stdout


def safe_name(name, fmt):
    name = unicodedata.normalize("NFKC", str(name))
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', "_", name).strip(" .")[:120]
    return (name or "audio") + "." + fmt


def dependencies(youtube=False):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise Problem("503 Service Unavailable", "FFmpeg no está instalado en el servidor.")
    if youtube and not shutil.which("yt-dlp"):
        raise Problem("503 Service Unavailable", "yt-dlp no está instalado en el servidor.")


def download_youtube(url, fmt, quality, directory):
    dependencies(youtube=True)
    # No accounts, cookies, proxy rotation, DRM circumvention or private videos.
    cmd = ["yt-dlp", "--ignore-config", "--no-playlist", "--no-progress",
           "--no-warnings", "--socket-timeout", "15", "--retries", "1",
           "--fragment-retries", "1", "--no-cache-dir"]
    # Optional installed runtime; downloads are restricted to authorized sources.
    if shutil.which("node"):
        cmd += ["--js-runtimes", "node"]
    try:
        info = json.loads(run(cmd + ["--dump-single-json", "--skip-download", "--", url], 45))
        duration = float(info.get("duration") or 0)
    except (ValueError, TypeError):
        raise Problem("422 Unprocessable Entity", "No se pudo conocer la duración del video.")
    if info.get("is_live") or info.get("live_status") in {"is_live", "is_upcoming", "post_live"}:
        raise Problem("422 Unprocessable Entity", "No se admiten emisiones en directo.")
    if not 0 < duration <= MAX_DURATION:
        raise Problem("422 Unprocessable Entity", "Solo se admiten videos de hasta 60 minutos.")
    target = directory / ("audio." + fmt)
    args = cmd + ["--no-simulate", "--no-overwrites", "--max-filesize", "200M",
                  "--match-filters", "duration <= 3600 & !is_live",
                  "-f", "bestaudio/best", "-x", "--audio-format", fmt,
                  "-o", str(directory / "audio.%(ext)s")]
    if fmt != "wav":
        args += ["--audio-quality", quality + "K"]
    run(args + ["--", url], 150)
    if not target.is_file():
        raise Problem("422 Unprocessable Entity", "No se produjo un archivo de audio descargable.")
    return target, safe_name(info.get("title") or "audio", fmt)


def convert_local(env, fmt, quality, directory):
    dependencies()
    remaining = read_body(env, MAX_INPUT)
    source = directory / "upload"
    with source.open("wb") as output:
        while remaining:
            chunk = env["wsgi.input"].read(min(remaining, 1024 * 1024))
            if not chunk:
                raise Problem("400 Bad Request", "El archivo está incompleto.")
            output.write(chunk)
            remaining -= len(chunk)
    try:
        # Restrict local media demuxers so an uploaded manifest cannot fetch external URLs.
        allowed = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mp3,wav,flac,aac,ogg,mpegts,mpeg,asf"
        probe = json.loads(run(["ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe",
                              "-format_whitelist", allowed, "-show_entries",
                              "format=duration:stream=codec_type", "-of", "json", str(source)], 20))
        duration = float(probe.get("format", {}).get("duration") or 0)
    except (ValueError, TypeError):
        raise Problem("422 Unprocessable Entity", "No se pudo leer la duración del archivo.")
    if not 0 < duration <= MAX_DURATION or not any(
            s.get("codec_type") == "audio" for s in probe.get("streams", [])):
        raise Problem("422 Unprocessable Entity", "Se requiere una pista de audio y duración máxima de 60 minutos.")
    target = directory / ("audio." + fmt)
    codec = {"mp3": "libmp3lame", "m4a": "aac", "wav": "pcm_s16le"}[fmt]
    args = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-protocol_whitelist", "file,pipe",
            "-format_whitelist", allowed, "-i", str(source), "-map", "0:a:0", "-vn", "-sn",
            "-dn", "-map_metadata", "-1", "-c:a", codec, "-threads", "2", "-t", str(MAX_DURATION)]
    if fmt != "wav":
        args += ["-b:a", quality + "k"]
    else:
        args += ["-ar", "44100", "-ac", "2"]
    run(args + [str(target)], 150)
    name = unquote(env.get("HTTP_X_AUDIO_NAME", "audio"))[:200]
    return target, safe_name(Path(name).stem, fmt)


def respond(start, status, body, content_type="application/json; charset=utf-8", headers=()):
    start(status, [("Content-Type", content_type), ("Content-Length", str(len(body))),
                   ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                   ("Referrer-Policy", "no-referrer"), *headers])
    return [body]


def json_response(start, status, data):
    return respond(start, status, json.dumps(data, ensure_ascii=False).encode("utf-8"))


class Download:
    """Close response stream, delete temporary data and release the job lock."""
    def __init__(self, path, tmp):
        self.stream = path.open("rb")
        self.tmp = tmp
        self.closed = False

    def __iter__(self):
        return self

    def __next__(self):
        data = self.stream.read(256 * 1024)
        if not data:
            self.close()
            raise StopIteration
        return data

    def close(self):
        if not self.closed:
            self.closed = True
            self.stream.close()
            try:
                self.tmp.cleanup()
            finally:
                SLOT.release()


def application(env, start):
    route = env.get("PATH_INFO", "/")
    method = env.get("REQUEST_METHOD", "GET")
    try:
        if method == "GET" and route == "/":
            return respond(start, "200 OK", (ROOT / "index.html").read_bytes(),
                           "text/html; charset=utf-8", [
                               ("X-Frame-Options", "DENY"),
                               ("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")])
        if method == "GET" and route == "/health":
            return json_response(start, "200 OK", {"status": "ok",
                "configured": bool(os.getenv("APP_PASSWORD")), "youtube": bool(shutil.which("yt-dlp")),
                "ffmpeg": bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))})
        if method != "POST" or route not in {"/api/youtube", "/api/local"}:
            raise Problem("404 Not Found", "Ruta no encontrada.")
        password = os.getenv("APP_PASSWORD", "")
        if not password:
            raise Problem("503 Service Unavailable", "Configura APP_PASSWORD en el servidor.")
        key = unquote(env.get("HTTP_X_APP_KEY", ""))
        if not hmac.compare_digest(key.encode("utf-8"), password.encode("utf-8")):
            raise Problem("401 Unauthorized", "La clave de acceso no es correcta.")
        if env.get("HTTP_X_AUTHORIZED_MEDIA") != "yes":
            raise Problem("400 Bad Request", "Confirma que tienes autorización para descargar y convertir este medio.")
        if route == "/api/youtube":
            size = read_body(env, 8192)
            try:
                data = json.loads(env["wsgi.input"].read(size))
                url = canonical_url(data.get("url"))
                fmt, quality = options(data.get("format"), data.get("quality"))
            except (ValueError, AttributeError, TypeError):
                raise Problem("400 Bad Request", "Solicitud no válida.")
        else:
            query = parse_qs(env.get("QUERY_STRING", ""))
            fmt, quality = options(query.get("format", [""])[0], query.get("quality", [""])[0])
            read_body(env, MAX_INPUT)
        if not SLOT.acquire(blocking=False):
            raise Problem("429 Too Many Requests", "Ya hay una conversión en curso. Inténtalo al finalizar.")
        tmp = None
        transferred = False
        try:
            tmp = tempfile.TemporaryDirectory(prefix="ec-audio-")
            directory = Path(tmp.name)
            if route == "/api/youtube":
                target, name = download_youtube(url, fmt, quality, directory)
            else:
                target, name = convert_local(env, fmt, quality, directory)
            size = target.stat().st_size
            if size == 0 or size > MAX_OUTPUT:
                raise Problem("422 Unprocessable Entity", "El audio generado supera el límite o está vacío.")
            stream = Download(target, tmp)
            try:
                start("200 OK", [("Content-Type", FORMATS[fmt]),
                    ("Content-Length", str(size)), ("Cache-Control", "no-store"),
                    ("X-Content-Type-Options", "nosniff"),
                    ("Content-Disposition", "attachment; filename=audio." + fmt +
                    "; filename*=UTF-8''" + quote(name, safe=""))])
            except Exception:
                # The finally block owns temporary directory and lock on this path.
                stream.stream.close()
                raise
            transferred = True
            return stream
        finally:
            if not transferred:
                try:
                    if tmp:
                        tmp.cleanup()
                finally:
                    SLOT.release()
    except Problem as e:
        return json_response(start, e.status, {"error": str(e)})
    except Exception:
        # Do not disclose server paths, authorization keys or stack traces.
        return json_response(start, "500 Internal Server Error", {"error": "Error inesperado al procesar la solicitud."})


if __name__ == "__main__":
    from socketserver import ThreadingMixIn
    from wsgiref.simple_server import WSGIServer, make_server
    class ThreadedServer(ThreadingMixIn, WSGIServer):
        daemon_threads = True
    if not os.getenv("APP_PASSWORD"):
        sys.exit("Configura APP_PASSWORD antes de iniciar.")
    port = int(os.getenv("PORT", "8000"))
    print(f"EC Audio: http://127.0.0.1:{port}", flush=True)
    with make_server("127.0.0.1", port, application, server_class=ThreadedServer) as server:
        server.serve_forever()
