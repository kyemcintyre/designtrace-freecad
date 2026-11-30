# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
import tempfile
import unittest
from pathlib import Path

from designtrace_fc import pdfmerge


def make_pdf(texts, box="[0 0 300 400]", inherit=False, indirect_length=False):
    """A plain PDF (classic xref table) with one page per text; `inherit` puts MediaBox and the font on the page tree."""
    objs: list[bytes] = [b"", b""]                        # 1 catalog, 2 pages: filled below
    font = 3
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    kids = []
    for text in texts:
        page, content = len(objs) + 1, len(objs) + 2
        stream = f"BT /F1 24 Tf 50 300 Td ({text} \\(x\\)) Tj ET".encode()
        extra = b"" if inherit else f" /MediaBox {box} /Resources << /Font << /F1 {font} 0 R >> >>".encode()
        objs.append(b"<< /Type /Page /Parent 2 0 R /Contents " + f"{content} 0 R".encode() + extra + b" >>")
        length = f"{content + 1} 0 R" if indirect_length else str(len(stream))
        objs.append(f"<< /Length {length} >>\nstream\n".encode() + stream + b"\nendstream")
        if indirect_length:
            objs.append(str(len(stream)).encode())
        kids.append(page)
    objs[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    tree = "<< /Type /Pages /Kids [" + " ".join(f"{k} 0 R" for k in kids) + f"] /Count {len(kids)}"
    if inherit:
        tree += f" /MediaBox {box} /Resources << /Font << /F1 {font} 0 R >> >>"
    objs[1] = (tree + " >>").encode()
    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    return out + f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()


class JoinTest(unittest.TestCase):
    def pages(self, data):
        import re
        return re.findall(rb"/Type /Page\b(?!s)", data)

    def test_pages_in_order_with_their_own_sizes(self):
        data = pdfmerge.join([make_pdf(["ONE", "TWO"], "[0 0 300 400]"), make_pdf(["THREE"], "[0 0 500 200]")])
        self.assertTrue(data.startswith(b"%PDF-"))
        self.assertEqual(len(self.pages(data)), 3)
        self.assertIn(b"/Count 3", data)
        self.assertLess(data.index(b"ONE"), data.index(b"TWO"))
        self.assertLess(data.index(b"TWO"), data.index(b"THREE"))
        self.assertIn(b"/MediaBox [0 0 500 200]", data)

    def test_inherited_attributes_and_their_objects_are_carried(self):
        data = pdfmerge.join([make_pdf(["A"], inherit=True), make_pdf(["B"], inherit=True)])
        self.assertEqual(data.count(b"/BaseFont /Helvetica"), 2)       # each input's font object came along
        self.assertEqual(data.count(b"/MediaBox"), 2)                  # and every page has its own MediaBox now
        self.assertNotIn(b"null", data)

    def test_indirect_length_and_strings_with_parentheses(self):
        data = pdfmerge.join([make_pdf(["A"], indirect_length=True), make_pdf(["B"], indirect_length=True)])
        self.assertEqual(len(self.pages(data)), 2)
        self.assertIn(b"(A \\(x\\))", data)
        self.assertNotIn(b"6 0 R", data.split(b"stream")[0])            # lengths are direct numbers now

    def test_cross_reference_offsets_are_right(self):
        import re
        data = pdfmerge.join([make_pdf(["A"]), make_pdf(["B"])])
        start = int(re.search(rb"startxref\s+(\d+)", data).group(1))
        self.assertTrue(data[start:].startswith(b"xref"))
        rows = re.findall(rb"(\d{10}) \d{5} n ", data[start:])
        self.assertTrue(rows)
        for n, off in enumerate(rows, 1):
            self.assertTrue(data[int(off):].startswith(f"{n} 0 obj".encode()), n)

    def test_object_streams_are_refused_clearly(self):
        data = make_pdf(["A"]).replace(b"/Type /Font", b"/Type /ObjStm")
        with self.assertRaises(pdfmerge.MergeError):
            pdfmerge.join([data, make_pdf(["B"])])

    def test_not_a_pdf(self):
        with self.assertRaises(pdfmerge.MergeError):
            pdfmerge.join([b"hello", make_pdf(["B"])])


class MergeFilesTest(unittest.TestCase):
    def test_one_input_is_copied_and_none_refused(self):
        with tempfile.TemporaryDirectory() as d:
            src, out = Path(d) / "a.pdf", Path(d) / "out.pdf"
            src.write_bytes(make_pdf(["A"]))
            pdfmerge.merge([src], out)
            self.assertEqual(out.read_bytes(), src.read_bytes())
            with self.assertRaises(pdfmerge.MergeError):
                pdfmerge.merge([], out)

    def test_two_files(self):
        with tempfile.TemporaryDirectory() as d:
            a, b, out = Path(d) / "a.pdf", Path(d) / "b.pdf", Path(d) / "out.pdf"
            a.write_bytes(make_pdf(["A"]))
            b.write_bytes(make_pdf(["B1", "B2"]))
            pdfmerge.merge([a, b], out)
            self.assertTrue(out.stat().st_size > 0)


if __name__ == "__main__":
    unittest.main()
