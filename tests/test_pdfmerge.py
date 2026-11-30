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


class HardeningTest(unittest.TestCase):
    def test_stream_data_ending_in_a_newline_is_kept_whole(self):
        """The declared /Length decides where the data ends, so a data byte that is a newline is not taken for the line break."""
        data = make_pdf(["A"])
        marker = b"BT /F1 24 Tf 50 300 Td (A \\(x\\)) Tj ET"
        raw = data.replace(b"<< /Length " + str(len(marker)).encode() + b" >>\nstream\n" + marker + b"\nendstream",
                           b"<< /Length 4 >>\nstream\nabc\nendstream")
        self.assertNotEqual(raw, data)
        joined = pdfmerge.join([raw, make_pdf(["B"])])
        self.assertIn(b"/Length 4", joined)
        self.assertIn(b"stream\nabc\n\nendstream", joined)       # abc + its newline byte, then the line break we add

    def test_missing_endstream_is_a_merge_error_not_a_value_error(self):
        broken = make_pdf(["A"]).replace(b"endstream", b"")
        with self.assertRaises(pdfmerge.MergeError):
            pdfmerge.join([broken, make_pdf(["B"])])

    def test_encrypted_pdf_is_refused(self):
        enc = make_pdf(["A"]).replace(b"/Root 1 0 R", b"/Root 1 0 R /Encrypt 9 0 R")
        with self.assertRaises(pdfmerge.MergeError) as ctx:
            pdfmerge.join([enc, make_pdf(["B"])])
        self.assertIn("encrypted", str(ctx.exception))

    def test_any_failure_of_the_builtin_joiner_reaches_the_caller_as_merge_error(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as d, mock.patch.dict("sys.modules", {"pypdf": None, "PyPDF2": None}), \
                mock.patch.object(pdfmerge, "join", side_effect=ValueError("boom")):
            a, b = Path(d) / "a.pdf", Path(d) / "b.pdf"
            a.write_bytes(make_pdf(["A"]))
            b.write_bytes(make_pdf(["B"]))
            with self.assertRaises(pdfmerge.MergeError):
                pdfmerge.merge([a, b], Path(d) / "out.pdf")

    def test_a_failing_library_falls_back_to_the_builtin_joiner(self):
        from unittest import mock
        import types as _types

        class BadWriter:
            def append(self, *_a):
                raise RuntimeError("library quirk")

        fake = _types.SimpleNamespace(PdfWriter=BadWriter)
        with tempfile.TemporaryDirectory() as d, mock.patch.dict("sys.modules", {"pypdf": fake, "PyPDF2": None}):
            a, b, out = Path(d) / "a.pdf", Path(d) / "b.pdf", Path(d) / "out.pdf"
            a.write_bytes(make_pdf(["A"]))
            b.write_bytes(make_pdf(["B"]))
            pdfmerge.merge([a, b], out)
            self.assertIn(b"/Count 2", out.read_bytes())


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


def flate_pdf(content: bytes, extra_dict: bytes = b"", compress: bool = True) -> bytes:
    import zlib

    stream = zlib.compress(content) if compress else content
    flt = b"/Filter /FlateDecode " if compress else b""
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /Contents 4 0 R /MediaBox [0 0 100 100] /Resources << >> >>",
            b"<< " + flt + extra_dict + f"/Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream"]
    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    return out + f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()


def page_content(pdf: bytes) -> bytes:
    import re
    import zlib

    m = re.search(rb"stream\n(.*?)\nendstream", pdf, re.S)
    return zlib.decompress(m.group(1))


class RepairTest(unittest.TestCase):
    BAD = b"q\n/CSp CS\n0 0 0 SCN\n1 w\n/CSp CS\nSCN\n3.5 w\n0 0 m\n10 10 l\nS\nQ\n"

    def repaired(self, data: bytes):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "a.pdf")
            p.write_bytes(data)
            changed = pdfmerge.repair(p)
            return changed, p.read_bytes()

    def test_a_bare_colour_operator_is_removed_and_the_rest_kept(self):
        changed, out = self.repaired(flate_pdf(self.BAD))
        self.assertTrue(changed)
        self.assertEqual(page_content(out), b"q\n/CSp CS\n0 0 0 SCN\n1 w\n/CSp CS\n3.5 w\n0 0 m\n10 10 l\nS\nQ\n")
        self.assertIn(b"/Count 1", pdfmerge.join([out]))   # still a PDF the joiner can read

    def test_an_uncompressed_content_stream_is_repaired_too(self):
        changed, out = self.repaired(flate_pdf(b"q\nSCN\nQ\n", compress=False))
        self.assertTrue(changed)
        self.assertIn(b"stream\nq\nQ\n\nendstream", out)

    def test_a_write_failure_leaves_the_file_alone(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "a.pdf")
            data = flate_pdf(self.BAD)
            p.write_bytes(data)
            with mock.patch.object(Path, "write_bytes", side_effect=OSError("disk full")):
                self.assertFalse(pdfmerge.repair(p))
            self.assertEqual(p.read_bytes(), data)

    def test_a_good_file_is_not_rewritten(self):
        data = flate_pdf(b"q\n0 0 0 SCN\n1 0 0 rg\nQ\n")
        changed, out = self.repaired(data)
        self.assertFalse(changed)
        self.assertEqual(out, data)

    def test_only_operand_less_lines_match(self):
        changed, _ = self.repaired(flate_pdf(b"0.5 sc\n/P1 scn\n1 1 1 SCN\n"))
        self.assertFalse(changed)

    def test_unreadable_or_unusual_files_are_left_alone(self):
        for data in (b"not a pdf", flate_pdf(self.BAD, b"/DecodeParms << /Predictor 12 >> ")):
            changed, out = self.repaired(data)
            self.assertFalse(changed)
            self.assertEqual(out, data)

    def test_a_joined_file_is_repaired_as_the_export_does(self):
        joined = pdfmerge.join([flate_pdf(self.BAD), flate_pdf(self.BAD)])
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "j.pdf")
            p.write_bytes(joined)
            self.assertTrue(pdfmerge.repair(p))   # export joins first, then repairs the result
