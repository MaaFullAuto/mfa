"""Read official APK version from its binary AndroidManifest via bounded HTTP ranges."""

import io
import re
import struct
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from .devices import PACKAGE

LATEST = "https://ak.hypergryph.com/downloads/android_lastest"
APK_LIMIT = 8 * 1024**3
MANIFEST_LIMIT = 8 * 1024**2


def _check(condition):
    if not condition:
        raise ValueError("官服 APK 元数据无效")


def _string_pool(chunk, header):
    count, _, flags, start = struct.unpack_from("<IIII", chunk, 8)
    _check(28 <= header <= header + 4 * count <= start <= len(chunk))
    utf8 = bool(flags & 0x100)

    def string(index):
        _check(index < count)
        pos = start + struct.unpack_from("<I", chunk, header + 4 * index)[0]

        def length():
            nonlocal pos
            fmt, width, high = ("B", 1, 128) if utf8 else ("<H", 2, 32768)
            value = struct.unpack_from(fmt, chunk, pos)[0]
            pos += width
            if value & high:
                value = ((value - high) << (width * 8)) | struct.unpack_from(fmt, chunk, pos)[0]
                pos += width
            return value

        chars = length()
        size = length() if utf8 else chars * 2
        end = pos + size
        _check(chunk[end : end + (1 if utf8 else 2)] == (b"\0" if utf8 else b"\0\0"))
        return chunk[pos:end].decode("utf-8" if utf8 else "utf-16-le")

    return string


def parse_manifest(data):
    kind, offset, total = struct.unpack_from("<HHI", data)
    _check(kind == 3 and 8 <= offset <= total == len(data) <= MANIFEST_LIMIT)
    string = None
    while offset < total:
        kind, header, size = struct.unpack_from("<HHI", data, offset)
        _check(8 <= header <= size <= total - offset)
        chunk = data[offset : offset + size]
        offset += size
        if kind == 1:
            string = _string_pool(chunk, header)
        if kind != 0x102:
            continue
        tag, begin, stride, count = struct.unpack_from("<IHHH", chunk, 20)
        _check(string is not None and string(tag) == "manifest")
        begin += 16
        _check(begin >= 36 and stride >= 20 and begin + stride * count <= size)
        fields = {}
        for pos in range(begin, begin + stride * count, stride):
            key, raw, value_type, value = struct.unpack_from("<II3xBI", chunk, pos + 4)
            key = string(key)
            if key not in ("versionName", "versionCode", "versionCodeMajor", "package"):
                continue
            _check(key not in fields)
            if raw != 0xFFFFFFFF:
                value = string(raw)
            elif value_type == 3:
                value = string(value)
            else:
                _check(value_type in (0x10, 0x11))
            fields[key] = value
        major, minor = int(fields.get("versionCodeMajor", 0)), int(fields["versionCode"])
        _check(
            fields["package"] == PACKAGE
            and isinstance(fields["versionName"], str)
            and fields["versionName"]
        )
        _check(0 <= major <= 0xFFFFFFFF and 0 <= minor <= 0xFFFFFFFF)
        return {
            "package": PACKAGE,
            "version_code": (major << 32) + minor,
            "version_name": fields["versionName"],
        }
    raise ValueError("缺少 APK 清单")


def read_apk(source):
    with zipfile.ZipFile(source) as apk:
        info = apk.getinfo("AndroidManifest.xml")
        _check(0 < info.file_size <= MANIFEST_LIMIT and info.compress_size <= 1024**2)
        return parse_manifest(apk.read(info))


def _official(url):
    parsed = urllib.parse.urlsplit(url)
    _check(
        parsed.scheme == "https"
        and parsed.netloc in ("ak.hycdn.cn", "ak.hycdn.cn:443")
        and parsed.path.endswith(".apk")
    )


def check_cancelled(stop):
    if stop is not None and stop.is_set():
        raise RuntimeError("cancelled")


class OfficialAPK(io.RawIOBase):
    """Seekable transport, fetching the ZIP directory and manifest before any bulk download."""

    def __init__(self, stop=None):
        self.stop = stop
        self.position = 0
        self.budget = 64 * 1024**2
        check_cancelled(stop)
        request = urllib.request.Request(LATEST, headers={"Range": "bytes=0-0"})
        with urllib.request.urlopen(request, timeout=30) as response:
            self.url = response.url
            _official(self.url)
            span = re.fullmatch(r"bytes 0-0/([0-9]+)", response.headers.get("Content-Range", ""))
            _check(response.status == 206 and span)
            self.length = int(span[1])
            _check(0 < self.length <= APK_LIMIT)
            self.etag = response.headers.get("ETag")
        self.target = read_apk(self)

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=0):
        self.position = (0, self.position, self.length)[whence] + offset
        _check(0 <= self.position <= self.length)
        return self.position

    def _get(self, headers=None):
        check_cancelled(self.stop)
        request = urllib.request.Request(self.url, headers=headers or {})
        if self.etag and not self.etag.startswith("W/"):
            request.add_header("If-Match", self.etag)
        return urllib.request.urlopen(request, timeout=60)

    def read(self, size=-1):
        available = self.length - self.position
        size = available if size < 0 else min(size, available)
        if not size:
            return b""
        self.budget -= size
        _check(self.budget >= 0)
        span = f"{self.position}-{self.position + size - 1}"
        with self._get({"Range": f"bytes={span}"}) as response:
            _check(response.status == 206 and response.url == self.url)
            _check(response.headers["Content-Range"] == f"bytes {span}/{self.length}")
            data = response.read(size + 1)
        _check(len(data) == size)
        self.position += size
        return data

    def download(self, destination: Path):
        with self._get() as response, destination.open("xb") as output:
            _check(response.status == 200 and response.url == self.url)
            while data := response.read(1024**2):
                check_cancelled(self.stop)
                _check(output.tell() + len(data) <= self.length)
                output.write(data)
            _check(output.tell() == self.length)
        _check(read_apk(destination) == self.target)
