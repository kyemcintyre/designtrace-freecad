# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Join PDF files into one, page after page. Pure Python, no FreeCAD.

`merge()` uses pypdf (or PyPDF2) when one is installed. Otherwise a small built-in joiner handles the plain PDFs FreeCAD
writes (classic objects, no object or cross-reference streams); anything else it refuses with a clear message.
"""

from __future__ import annotations

import re
import zlib
from pathlib import Path


class MergeError(Exception):
    pass


def merge(inputs: list[str | Path], output: str | Path) -> None:
    """Write `output`: every page of every input, in order. One input is simply copied."""
    inputs = [Path(p) for p in inputs]
    if not inputs:
        raise MergeError("There are no pages to join")
    output = Path(output)
    if len(inputs) == 1:
        output.write_bytes(inputs[0].read_bytes())
        return
    for name in ("pypdf", "PyPDF2"):
        try:
            lib = __import__(name)
        except ImportError:
            continue
        try:
            writer = lib.PdfWriter()
            for path in inputs:
                writer.append(str(path))
            with open(output, "wb") as fh:
                writer.write(fh)
            return
        except Exception:   # a library quirk is not the user's problem: the built-in joiner may still manage
            continue
    try:
        output.write_bytes(join([p.read_bytes() for p in inputs]))
    except MergeError:
        raise
    except Exception as exc:   # a damaged file must not escape as ValueError/IndexError, which the push would not catch
        raise MergeError(f"A PDF page could not be read ({type(exc).__name__}); install pypdf in FreeCAD's Python to join it") from None


def repair(path: str | Path) -> bool:
    """Fix what FreeCAD's PDF writer gets wrong in a finished file, in place; True when it changed something. Today that is a colour
    operator written without its operands (a bare `SCN`), which poppler tolerates but Acrobat reports as "an error exists on this page".
    A file this cannot read is left exactly as it is."""
    path = Path(path)
    fixed: list[int] = []
    try:
        data = path.read_bytes()
        out = _join([data], fixed)
    except Exception:   # unusual file (object streams, encryption...): not ours to rewrite
        return False
    if not fixed:
        return False
    tmp = path.with_name(path.name + ".fixed")
    try:
        tmp.write_bytes(out)
        tmp.replace(path)
    except OSError:   # a full disk or a locked file must not fail an export that already worked
        try:
            tmp.unlink()
        except OSError:
            pass
        return False
    return True


_BARE_COLOUR = re.compile(rb"(?m)^[ \t]*(?:SCN|scn|SC|sc)[ \t]*(?:\r?\n|\Z)")


def _repair_content(text: bytes, stream: bytes) -> tuple[bytes, bytes] | None:
    """(dict text, stream) with operand-less colour operators removed from a Flate page-content stream, or None when there is nothing to fix."""
    if b"/DecodeParms" in text:
        return None
    if b"/Filter" not in text:   # not compressed (another writer, or a PDF that was saved uncompressed)
        cleaned = _BARE_COLOUR.sub(b"", stream)
        return (text, cleaned) if cleaned != stream else None
    if b"/FlateDecode" not in text or b"/FlateDecode" in text.replace(b"/FlateDecode", b"", 1):
        return None
    try:
        raw = zlib.decompress(stream)
    except zlib.error:
        return None
    cleaned = _BARE_COLOUR.sub(b"", raw)
    if cleaned == raw:
        return None
    return text, zlib.compress(cleaned, 6)


# -- built-in joiner ----------------------------------------------------------------------------------------------

_WS = b" \t\r\n\x0c\x00"
_DELIM = b"()<>[]{}/%"
_REF = re.compile(rb"(\d+)\s+(\d+)\s+R(?![A-Za-z])")
_OBJ = re.compile(rb"(?<![0-9])(\d+)\s+(\d+)\s+obj\b")


def _skip_string(data: bytes, i: int) -> int:
    """`i` is at '(': the index after its matching ')'."""
    depth = 0
    while i < len(data):
        c = data[i:i + 1]
        if c == b"\\":
            i += 2
            continue
        if c == b"(":
            depth += 1
        elif c == b")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise MergeError("Unterminated string in the PDF")


def _end_of_value(data: bytes, i: int) -> int:
    """`i` is at the start of a value (dict, array, string, name, number or reference): the index just after it."""
    c = data[i:i + 1]
    if data[i:i + 2] == b"<<" or c == b"[":
        close = {b"<": b">>", b"[": b"]"}[c]
        i += 2 if c == b"<" else 1
        while i < len(data):
            j = i
            while j < len(data) and data[j:j + 1] in _WS:
                j += 1
            if data[j:j + len(close)] == close:
                return j + len(close)
            if j >= len(data):
                break
            i = _end_of_value(data, j)
        raise MergeError("Unterminated dictionary or array in the PDF")
    if c == b"(":
        return _skip_string(data, i)
    if c == b"<":
        return data.index(b">", i) + 1
    if c == b"/":
        j = i + 1
        while j < len(data) and data[j:j + 1] not in _WS and data[j:j + 1] not in _DELIM:
            j += 1
        return j
    m = _REF.match(data, i)
    if m:
        return m.end()
    j = i
    while j < len(data) and data[j:j + 1] not in _WS and data[j:j + 1] not in _DELIM:
        j += 1
    if j == i:
        raise MergeError("Unreadable value in the PDF")
    return j


def _dict_items(text: bytes) -> list[tuple[bytes, int, int]]:
    """Top-level (key, value start, value end) of a '<< ... >>' dictionary."""
    items = []
    i = text.index(b"<<") + 2
    while True:
        while i < len(text) and text[i:i + 1] in _WS:
            i += 1
        if text[i:i + 2] == b">>" or i >= len(text):
            return items
        if text[i:i + 1] != b"/":
            raise MergeError("Unreadable dictionary in the PDF")
        key_end = _end_of_value(text, i)
        j = key_end
        while text[j:j + 1] in _WS:
            j += 1
        end = _end_of_value(text, j)
        items.append((text[i:key_end], j, end))
        i = end


class _Obj:
    def __init__(self, text: bytes, stream: bytes | None):
        self.text, self.stream = text, stream   # the dictionary (or other value) and the raw stream, if any

    def get(self, key: bytes) -> bytes | None:
        if not self.text.lstrip().startswith(b"<<"):
            return None
        for k, a, b in _dict_items(self.text):
            if k == key:
                return self.text[a:b]
        return None


def _parse(data: bytes) -> dict[int, _Obj]:
    if data[:5] != b"%PDF-":
        raise MergeError("Not a PDF file")
    if re.search(rb"/Encrypt\s*(\d+\s+\d+\s+R|<<)", data[-4096:]):
        raise MergeError("The PDF is encrypted, which the built-in joiner cannot read. Install pypdf in FreeCAD's Python to join it")
    found = list(_OBJ.finditer(data))
    if not found:
        raise MergeError("The PDF has no objects")
    objs: dict[int, _Obj] = {}
    pos = 0
    for m in found:
        if m.start() < pos:
            continue   # an "N 0 obj" inside a stream's data
        i = m.end()
        while data[i:i + 1] in _WS:
            i += 1
        end = _end_of_value(data, i)
        text, stream = data[i:end], None
        j = end
        while data[j:j + 1] in _WS:
            j += 1
        if data[j:j + 6] == b"stream":
            j += 6
            if data[j:j + 2] == b"\r\n":
                j += 2
            elif data[j:j + 1] in (b"\n", b"\r"):
                j += 1
            declared = _declared_length(data, text)
            if declared is not None and _endstream_follows(data, j + declared):
                stream, k = data[j:j + declared], data.index(b"endstream", j + declared)   # exactly what the PDF says
            else:                                                                          # no usable /Length: look for the keyword
                k = data.index(b"endstream", j)
                stream = data[j:k]
                if stream.endswith(b"\r\n"):
                    stream = stream[:-2]
                elif stream.endswith(b"\n") or stream.endswith(b"\r"):
                    stream = stream[:-1]
            end = k + 9
        pos = data.find(b"endobj", end)
        pos = end if pos < 0 else pos + 6
        objs[int(m.group(1))] = _Obj(text, stream)
    return objs


def _endstream_follows(data: bytes, at: int) -> bool:
    """Whether `endstream` comes right after position `at` (allowing the end-of-line the spec puts before it)."""
    rest = data[at:at + 12].lstrip(b"\r\n")
    return rest.startswith(b"endstream") and len(data[at:at + 12]) - len(rest) <= 2


def _declared_length(data: bytes, dict_text: bytes) -> int | None:
    """The stream's /Length: a direct number, or the number in the object it points to."""
    if not dict_text.lstrip().startswith(b"<<"):
        return None
    for k, a, b in _dict_items(dict_text):
        if k != b"/Length":
            continue
        value = dict_text[a:b].strip()
        if value.isdigit():
            return int(value)
        m = _REF.fullmatch(value)
        if m:
            found = re.search(rb"(?<![0-9])" + m.group(1) + rb"\s+" + m.group(2) + rb"\s+obj\s+(\d+)\s+endobj", data)
            return int(found.group(1)) if found else None
    return None


def _refs(text: bytes) -> list[int]:
    return [int(m.group(1)) for m in _REF.finditer(text)]


def _root_of(data: bytes) -> int:
    m = None
    for m in re.finditer(rb"/Root\s+(\d+)\s+\d+\s+R", data):
        pass
    if m is None:
        raise MergeError("The PDF has no catalog")
    return int(m.group(1))


_INHERITED = (b"/MediaBox", b"/CropBox", b"/Resources", b"/Rotate")


def _pages_of(objs: dict[int, _Obj], root: int) -> list[tuple[int, dict[bytes, bytes]]]:
    """Leaf pages in order, each with the page attributes it inherits from its ancestors."""
    for o in objs.values():
        t = o.get(b"/Type")
        if t is not None and t.strip() in (b"/ObjStm", b"/XRef"):
            raise MergeError("This PDF uses compressed object or cross-reference streams, which the built-in joiner cannot read. "
                             "Install pypdf in FreeCAD's Python to join it")
    catalog = objs.get(root)
    pages_ref = catalog.get(b"/Pages") if catalog else None
    if pages_ref is None:
        raise MergeError("The PDF has no page tree")
    out: list[tuple[int, dict[bytes, bytes]]] = []

    def walk(num: int, inherited: dict[bytes, bytes], seen: set[int]) -> None:
        if num in seen or num not in objs:
            raise MergeError("The PDF's page tree is damaged")
        seen = seen | {num}
        node = objs[num]
        mine = dict(inherited)
        for key in _INHERITED:
            v = node.get(key)
            if v is not None:
                mine[key] = v
        kids = node.get(b"/Kids")
        if kids is not None:
            for k in _refs(kids):
                walk(k, mine, seen)
        else:
            out.append((num, mine))

    walk(_refs(pages_ref)[0], {}, set())
    return out


def join(pdfs: list[bytes]) -> bytes:
    """One PDF holding every page of every input, in order. Raises MergeError for anything it cannot read."""
    try:
        return _join(pdfs)
    except MergeError:
        raise
    except (ValueError, IndexError, KeyError, TypeError, RecursionError) as exc:
        raise MergeError(f"The PDF is damaged or unusual ({type(exc).__name__})") from None


def _join(pdfs: list[bytes], fixed: list[int] | None = None) -> bytes:
    numbered: list[tuple[int, bytes]] = []
    next_num = 3                  # 1 = catalog, 2 = page tree
    page_refs: list[int] = []
    for data in pdfs:
        objs = _parse(data)
        pages = _pages_of(objs, _root_of(data))
        if not pages:
            raise MergeError("A PDF has no pages")
        # the objects every page needs, found from the pages themselves (never through /Parent, which would pull in the old tree)
        needed: dict[int, None] = {}
        by_page_all = dict(pages)
        stack = [n for n, _ in pages]
        for _n, attrs in pages:
            for value in attrs.values():
                stack += _refs(value)   # inherited resources (fonts...) are objects too
        while stack:
            n = stack.pop()
            if n in needed or n not in objs:
                continue
            needed[n] = None
            o = objs[n]
            text = o.text
            if n in by_page_all:
                text = _without_key(text, b"/Parent")
            stack += _refs(text)
        contents: set[int] = set()   # the page content streams: the only ones looked at for repair
        for n, _attrs in pages:
            value = _key_of(objs[n].text, b"/Contents") or b""
            todo = _refs(value)
            while todo:
                c = todo.pop()
                if c in objs and objs[c].stream is None:
                    todo += _refs(objs[c].text)   # an indirect array of streams
                else:
                    contents.add(c)
        mapping = {old: next_num + i for i, old in enumerate(sorted(needed))}
        next_num += len(mapping)
        by_page = dict(pages)
        for old in sorted(needed):
            o = objs[old]
            text = o.text
            text = _REF.sub(lambda m: str(mapping[int(m.group(1))]).encode() + b" 0 R" if int(m.group(1)) in mapping else b"null", text)
            if old in by_page:
                text = _without_key(text, b"/Parent")
                # what the page inherited is written on it, and it hangs under the new page tree (object 2)
                extra = b"".join(k + b" " + _REF.sub(lambda m: str(mapping[int(m.group(1))]).encode() + b" 0 R", v) + b"\n"
                                 for k, v in by_page[old].items() if _key_of(text, k) is None)
                text = text.rstrip()[:-2] + b"\n" + extra + b"/Parent 2 0 R\n>>"
                page_refs.append(mapping[old])
            if o.stream is not None:
                stream = o.stream
                if fixed is not None and old in contents:
                    repaired = _repair_content(text, stream)
                    if repaired is not None:
                        text, stream = repaired
                        fixed.append(mapping[old])
                text = _fix_length(text, len(stream))
                blob = text + b"\nstream\n" + stream + b"\nendstream"
            else:
                blob = text
            numbered.append((mapping[old], blob))

    kids = b" ".join(f"{n} 0 R".encode() for n in page_refs)
    numbered.append((1, b"<< /Type /Catalog /Pages 2 0 R >>"))
    numbered.append((2, b"<< /Type /Pages /Kids [" + kids + b"] /Count " + str(len(page_refs)).encode() + b" >>"))
    numbered.sort()
    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = {}
    for num, blob in numbered:
        offsets[num] = len(out)
        out += f"{num} 0 obj\n".encode() + blob + b"\nendobj\n"
    xref = len(out)
    size = max(offsets) + 1
    out += f"xref\n0 {size}\n".encode() + b"0000000000 65535 f \n"
    for n in range(1, size):
        out += (f"{offsets[n]:010d} 00000 n \n" if n in offsets else "0000000000 65535 f \n").encode()
    out += f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def _key_of(text: bytes, key: bytes) -> bytes | None:
    for k, a, b in _dict_items(text):
        if k == key:
            return text[a:b]
    return None


def _without_key(text: bytes, key: bytes) -> bytes:
    if not text.lstrip().startswith(b"<<"):
        return text
    for k, a, b in _dict_items(text):
        if k == key:
            start = text.rindex(key, 0, a)
            return text[:start] + text[b:]
    return text


def _fix_length(text: bytes, length: int) -> bytes:
    """The stream's /Length as a direct number (the original may be an indirect object we did not carry over)."""
    for k, a, b in _dict_items(text):
        if k == b"/Length":
            return text[:a] + str(length).encode() + text[b:]
    return text.rstrip()[:-2] + f"/Length {length}\n>>".encode()
