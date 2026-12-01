"""Pinned Vietnamese model files included in the portable and hosted builds."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import file_digest
from http.client import HTTPException
from pathlib import Path
from shutil import copyfile, copyfileobj
import time
from urllib.request import Request, urlopen
from zipfile import ZipFile, ZipInfo


WHISPER = "https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/"
M2M100 = "https://huggingface.co/auralmira/m2m100-418M-ct2-int8/resolve/e205afefce2fd6933a1dca3b92b5063894f2f2bb/"
ASSETS = {
    "ggml-small-q5_1.bin": (WHISPER, 190085487, "ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb"),
    "translate-vi_zh-m2m100/config.json": (M2M100, 223, "8f6496adfc930cbfecbe8281112197705c488fab47d34b4829b06d7f478909af"),
    "translate-vi_zh-m2m100/model.bin": (M2M100, 490667752, "137949450f9cf691f3c92084f14123e82d05ecb23ac3cd688308ce1a95214572"),
    "translate-vi_zh-m2m100/sentencepiece.bpe.model": (M2M100, 2423393, "d8f7c76ed2a5e0822be39f0a4f95a55eb19c78f4593ce609e2edbc2aea4d380a"),
    "translate-vi_zh-m2m100/shared_vocabulary.json": (M2M100, 2796509, "7eb5d0ff184c6095c7c10f9911c0aea492250abd12854f9c3d787c64b1c6397e"),
}


def verify(path, size, digest):
    if path.stat().st_size != size:
        raise ValueError(f"Incorrect size for {path.name}")
    with path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError(f"Incorrect SHA-256 for {path.name}")


def download_models(directory):
    def download(item):
        name, (base, size, digest) = item
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(6):
            start = path.stat().st_size if path.exists() else 0
            headers = {"Range":f"bytes={start}-"} if start else {}
            try:
                if start < size:
                    url = base + Path(name).name + "?download=true&xread=" + str(time.time_ns())
                    with urlopen(Request(url, headers=headers), timeout=45) as response:
                        if response.status == 206 and response.headers.get("Content-Range") != f"bytes {start}-{size-1}/{size}":
                            raise OSError(f"Incorrect download range for {name}")
                        with path.open("ab" if response.status == 206 else "wb") as stream:
                            copyfileobj(response, stream, 1024**2)
                verify(path, size, digest)
            except (OSError, ValueError, HTTPException):
                if attempt == 5:
                    raise
                if path.exists() and path.stat().st_size >= size:
                    path.unlink()
                time.sleep(min(8, 2**attempt))
            else:
                return
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(download, ASSETS.items()))


def assemble(core, target, models):
    copyfile(core, target)
    with ZipFile(target, "a") as archive:
        for name, (_, size, digest) in ASSETS.items():
            path = models / name
            verify(path, size, digest)
            entry = ZipInfo(f"Xread/models/{name}")
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            entry.file_size = size
            with path.open("rb") as source, archive.open(entry, "w") as dest:
                copyfileobj(source, dest, 1024**2)
