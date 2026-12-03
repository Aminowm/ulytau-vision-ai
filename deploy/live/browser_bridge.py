"""Мост браузерной камеры: JPEG-кадры из stdin → RTSP (M-JPEG) в шлюз MediaMTX стенда (127.0.0.1).

Запускает API (app/services/browser_cam.py) интерпретатором CV-окружения (нужен PyAV).
Формат stdin: [4 байта длины, big-endian][JPEG] … ; EOF — завершение.
Адрес публикации с паролем — в переменной окружения UV_BRIDGE_URL (не в аргументах).

Отметки времени — время ПРИЁМА кадра сервером (часам телефона не доверяем). Если кадры не приходят
дольше IDLE_S, публикация закрывается: путь в шлюзе пустеет, воркер видит потерю сигнала — разрыв
связи не маскируется повтором старого кадра.
"""
import fractions
import io
import os
import select
import struct
import sys
import time

import av
from PIL import Image

IDLE_S = 3.0
TB = fractions.Fraction(1, 90000)


def read_exact(fd, n, deadline):
    buf = b""
    while len(buf) < n:
        left = deadline - time.monotonic()
        if left <= 0:
            return None if not buf else buf   # неполный кадр после паузы → будет отброшен
        r, _, _ = select.select([fd], [], [], left)
        if not r:
            continue
        chunk = os.read(fd, n - len(buf))
        if not chunk:
            raise EOFError
        buf += chunk
    return buf


class Output:
    def __init__(self, url):
        self.url, self.out, self.stream, self.size, self.t0 = url, None, None, None, None

    def close(self):
        if self.out is not None:
            try:
                self.out.close()
            except Exception:  # noqa: BLE001
                pass
        self.out, self.stream, self.size = None, None, None

    def write(self, jpeg):
        # RTP/JPEG (RFC 2435) в FFmpeg принимает только базовый JPEG со стандартными таблицами Хаффмана;
        # браузеры кодируют canvas с оптимизированными таблицами — такие кадры FFmpeg молча отбрасывает.
        with Image.open(io.BytesIO(jpeg)) as im:
            im = im.convert("RGB")
            size = im.size
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=85, optimize=False, progressive=False, subsampling="4:2:0")
            jpeg = buf.getvalue()
        if self.out is None or size != self.size:
            self.close()
            self.out = av.open(self.url, "w", format="rtsp", options={"rtsp_transport": "tcp"})
            self.stream = self.out.add_stream("mjpeg", rate=10)
            self.stream.width, self.stream.height = size
            self.stream.pix_fmt = "yuvj420p"
            self.stream.time_base = TB
            self.size, self.t0, self.last = size, time.monotonic(), -1
        pts = int((time.monotonic() - self.t0) * 90000)
        if pts <= self.last:
            pts = self.last + 1
        self.last = pts
        p = av.Packet(jpeg)
        p.stream, p.pts, p.dts, p.time_base = self.stream, pts, pts, TB
        self.out.mux(p)


def main():
    url = os.environ.pop("UV_BRIDGE_URL")
    fd = sys.stdin.fileno()
    out = Output(url)
    try:
        while True:
            head = read_exact(fd, 4, time.monotonic() + IDLE_S)
            if head is None or len(head) < 4:
                out.close()            # пауза: публикация закрыта, шлюз и воркер видят потерю сигнала
                continue
            (n,) = struct.unpack(">I", head)
            if not 0 < n <= 4 * 1024 * 1024:
                sys.exit(2)
            body = read_exact(fd, n, time.monotonic() + IDLE_S)
            if body is None or len(body) < n:
                out.close()
                continue
            try:
                out.write(body)
            except Exception as e:  # noqa: BLE001 — шлюз перезапускается: переподключиться на следующем кадре
                print(f"bridge: publish failed: {type(e).__name__}", file=sys.stderr, flush=True)
                out.close()
    except EOFError:
        pass
    finally:
        out.close()


if __name__ == "__main__":
    main()
