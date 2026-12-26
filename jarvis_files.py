"""Files between the owner's phone or laptop and this PC, for the app (owner asked). Part of jarvis_app.py.

They are kept in the folder "Jarvis files" in the owner's own user folder, outside this project, so they are never published and no repair session sees them.
What the app sends lands there, and what the owner puts there can be fetched from the app. Nothing outside that folder can be read or fetched, and nothing in it is ever opened or run.
A file goes to Claude only when the owner attaches it to a question, and into an email only when they have approved that email, file and all.
"""

import base64
import ctypes
import hashlib
import io
import mimetypes
import re
import sys
import threading
import zipfile
from pathlib import Path
from xml.etree import ElementTree

FOLDER = Path.home() / "Jarvis files"
MOST_BYTES = 100_000_000  # one file
EMAIL_BYTES = 18_000_000  # all the files of one email: Gmail stops at 25 MB, and sending makes them a third bigger
READ_BYTES = 20_000_000  # what Claude can be shown
MOST_WORDS = 60_000  # letters of one document
UNPACKED = 60_000_000  # a small Word file can unpack to something enormous
PICTURES = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff"}
WORDS = {".txt", ".md", ".csv", ".tsv", ".json", ".xml", ".html", ".htm", ".log", ".ics", ".vcf", ".py", ".js", ".ts", ".rs", ".c", ".h", ".cpp", ".java", ".css", ".sql", ".yml", ".yaml", ".toml", ".ini",
         ".tex", ".rtf", ".srt", ".r", ".m"}
OFFICE = {".docx", ".pptx", ".xlsx"}
RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", re.IGNORECASE)
lock = threading.Lock()


def clean(name: str) -> str:
    """A name that is only a name, whatever the phone called it."""
    name = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*\u200b-\u200f\u202a-\u202e\u2066-\u2069]', " ", str(name))  # the last ones can make "exe.pdf" out of "fdp.exe"
    name = " ".join(name.split()).strip(". ")
    if not name or RESERVED.fullmatch(name):
        name = "File " + name
    path = Path(name)
    return (path.stem[:100].strip(". ") or "File") + path.suffix[:12]


def save(name: str, source, size: int, folder: Path | None = None) -> str:
    """Keeps size bytes from source and says what the file is called. An older file with that name is never written over. Raises ValueError if it's too big or cut short."""
    if not 0 < size <= MOST_BYTES:
        raise ValueError("too big or empty")
    folder = folder or FOLDER
    folder.mkdir(exist_ok=True)
    name = clean(name)
    part = folder / f".{threading.get_ident()}.part"
    try:
        with open(part, "wb") as out:
            left = size
            while left:
                got = source.read(min(left, 1 << 20))
                if not got:
                    raise ValueError("cut short")
                out.write(got)
                left -= len(got)
        with lock:
            to, n = folder / name, 2
            while to.exists():
                to, n = folder / f"{Path(name).stem} ({n}){Path(name).suffix}", n + 1
            part.rename(to)
        return to.name
    finally:
        part.unlink(missing_ok=True)


def find(name: str, folder: Path | None = None) -> Path | None:
    """The file with exactly that name in the folder itself, or None. Never a link to somewhere else."""
    folder = folder or FOLDER
    if not isinstance(name, str) or not name or name != Path(name).name or name.startswith(".") or ":" in name:
        return None
    path = folder / name
    try:
        return path if path.is_file() and not path.is_symlink() and path.resolve().parent == folder.resolve() else None
    except OSError:
        return None


def show(most: int = 100, folder: Path | None = None) -> list[dict]:
    """The files there, newest first."""
    rows = []
    try:
        for path in (folder or FOLDER).iterdir():
            if path.name.lower() != "desktop.ini" and find(path.name, folder):
                at = path.stat()
                rows.append({"name": path.name, "size": at.st_size, "at": round(max(at.st_mtime, at.st_ctime)), "reads": reads(path)})
    except OSError:
        pass
    return sorted(rows, key=lambda r: -r["at"])[:most]


def kind(path: Path) -> str:
    return mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def mark(path: Path) -> str:
    """The file's fingerprint, so that what is sent is what was approved."""
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def drop(name: str) -> bool:
    """To the recycle bin, so it can still be got back at the PC."""
    path = find(name)
    if not path:
        return False

    class Op(ctypes.Structure):
        _fields_ = [("hwnd", ctypes.c_void_p), ("func", ctypes.c_uint), ("source", ctypes.c_wchar_p), ("to", ctypes.c_wchar_p), ("flags", ctypes.c_ushort), ("aborted", ctypes.c_int),
                    ("names", ctypes.c_void_p), ("title", ctypes.c_wchar_p)]
    op = Op(None, 3, str(path.resolve()) + "\0", None, 0x40 | 0x10 | 0x4 | 0x400)  # delete, with undo, no questions, no window
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not path.exists()


# What Claude is shown of a file.

def reads(path: Path) -> bool:
    return path.suffix.lower() in PICTURES | WORDS | OFFICE | {".pdf"}


def office(path: Path) -> str:
    """The words in a Word, PowerPoint or Excel file, without the rest of it."""
    said = []
    with zipfile.ZipFile(path) as box:
        names = [i.filename for i in box.infolist()]
        if sum(i.file_size for i in box.infolist()) > UNPACKED:
            raise ValueError("unpacks to too much")
        number = lambda n: int((re.findall(r"\d+", n) or ["0"])[-1])
        tag = lambda e: e.tag.rsplit("}", 1)[-1]
        if path.suffix.lower() == ".xlsx":
            words = []
            if "xl/sharedStrings.xml" in names:
                words = ["".join(t.text or "" for t in s.iter() if tag(t) == "t") for s in ElementTree.fromstring(box.read("xl/sharedStrings.xml")) if tag(s) == "si"]
            for sheet in sorted((n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)), key=number):
                said.append(f"[Sheet {number(sheet)}]")
                for row in (e for e in ElementTree.fromstring(box.read(sheet)).iter() if tag(e) == "row"):
                    cells = []
                    for c in row:
                        value = "".join(t.text or "" for t in c.iter() if tag(t) in ("v", "t"))
                        cells.append(f"{c.get('r')}: {words[int(value)] if c.get('t') == 's' and value.isdigit() and int(value) < len(words) else value}" if value else "")
                    said.append(" | ".join(filter(None, cells)))
        else:
            pages = ["word/document.xml"] if path.suffix.lower() == ".docx" else sorted((n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=number)
            for page in pages:
                if len(pages) > 1:
                    said.append(f"[Slide {number(page)}]")
                for p in (e for e in ElementTree.fromstring(box.read(page)).iter() if tag(e) == "p"):
                    said.append("".join("\t" if tag(t) == "tab" else t.text or "" for t in p.iter() if tag(t) in ("t", "tab")))
    return "\n".join(line for line in said if line.strip())


def blocks(path: Path) -> list[dict]:
    """The file as Claude can take it in with a question. If it can't, one line that says so."""
    ends, title = path.suffix.lower(), f"[File: {path.name}]"
    text = lambda words: [{"type": "text", "text": words}]
    try:
        if not reads(path):
            return text(f"{title} This kind of file can't be read here, only passed on or fetched.")
        if path.stat().st_size > READ_BYTES:
            return text(f"{title} Too big to read here, only to pass on or fetch.")
        if ends in PICTURES:
            from PIL import Image, ImageOps
            with Image.open(path) as picture:
                picture = ImageOps.exif_transpose(picture).convert("RGB")
                picture.thumbnail((1568, 1568))
                out = io.BytesIO()
                picture.save(out, "JPEG", quality=85)
            return text(title) + [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(out.getvalue()).decode()}}]
        if ends == ".pdf":
            return text(title) + [{"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": base64.b64encode(path.read_bytes()).decode()}}]
        if ends in OFFICE:
            words = office(path)
        else:
            raw = path.read_bytes()
            words = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", errors="replace")
        cut = f"\n[Cut off here: only the first {MOST_WORDS} letters are shown.]" if len(words) > MOST_WORDS else ""
        return text(f"{title}\n{words[:MOST_WORDS]}{cut}\n[End of {path.name}]")
    except Exception as e:  # a broken file is only a file that can't be read
        print(f"Couldn't read a file: {type(e).__name__}", file=sys.stderr)
        return text(f"{title} It couldn't be read. It may be damaged or locked with a password.")
