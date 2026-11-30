# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
import unittest

from designtrace_fc import model


def rev(id, rev_letter, status, current=False, delivered=False, files=()):
    return {"id": id, "rev": rev_letter, "ref": f"X-{rev_letter}", "status": status, "date_release": None,
            "release_note": "", "is_current": current, "is_delivered": delivered, "files": list(files)}


def comp(id, ref, type, revisions=(), children=(), external=False, flag=None, current=None, drawing_type=None, design_ref="DSN-0001", label=""):
    return {"id": id, "ref": ref, "label": label or ref.lower(), "type": type, "drawing_type": drawing_type,
            "design_id": 1, "design_ref": design_ref, "external": external, "flag": flag, "held_revision": None,
            "delivered_revision": None, "current_revision": current, "newer_revision": False,
            "revisions": list(revisions), "children": [{"component_id": c, "link": link} for c, link in children]}


FILE = {"id": 9, "filename": "PRT-0001-bracket.FCStd", "role": 1, "format": "fcstd", "size": 2048, "sha256": "ab" * 32, "visibility": 0}

OVERVIEW = {
    "id": 1, "ref": "DSN-0001", "label": "Frame",
    "roots": [10, 12],
    "tree": [
        comp(10, "ASM-0001", "assembly", [rev(100, "A", 2, current=True, delivered=True), rev(101, "B", 0)], [(11, "uses"), (13, "uses")], current=100, flag="needs_update"),
        comp(11, "PRT-0001", "part", [rev(110, "A", 2, current=True, files=[FILE])], current=110),
        comp(12, "DRW-0001", "drawing", [rev(120, "A", 1)], [(10, "depicts")], drawing_type=2),
        comp(13, "PRT-0900", "part", [rev(130, "C", 2, current=True)], external=True, design_ref="DSN-0005", current=130),
        comp(14, "PRT-0002", "part", []),
    ],
}


class OverviewTest(unittest.TestCase):
    def setUp(self):
        self.ov = model.DesignOverview.parse(OVERVIEW)

    def test_walk_is_depth_first_with_link_types(self):
        got = [(d, c.ref, link) for d, c, link in self.ov.walk()]
        self.assertEqual(got, [
            (0, "ASM-0001", ""), (1, "PRT-0001", "uses"), (1, "PRT-0900", "uses"),
            (0, "DRW-0001", ""), (1, "ASM-0001", "depicts"), (2, "PRT-0001", "uses"), (2, "PRT-0900", "uses"),
        ])

    def test_unreachable_lists_own_components_only(self):
        self.assertEqual([c.ref for c in self.ov.unreachable()], ["PRT-0002"])

    def test_walk_skips_a_cycle(self):
        data = {"id": 1, "ref": "D", "label": "", "roots": [1],
                "tree": [comp(1, "ASM-1", "assembly", children=[(2, "uses")]), comp(2, "ASM-2", "assembly", children=[(1, "uses")])]}
        refs = [c.ref for _, c, _ in model.DesignOverview.parse(data).walk()]
        self.assertEqual(refs, ["ASM-1", "ASM-2"])

    def test_component_badges_and_revision_picks(self):
        asm = self.ov.components[10]
        self.assertEqual(asm.open_revision.rev, "B", "the draft is the one being worked on")
        self.assertEqual(asm.current.rev, "A")
        self.assertEqual(asm.badges, ["B Draft", "Needs update"])
        self.assertEqual(self.ov.components[11].badges, ["A Released"])
        self.assertEqual(self.ov.components[13].badges, ["C Released", "external"])
        self.assertEqual(self.ov.components[14].badges, ["no revisions"])
        self.assertEqual(self.ov.components[12].badges, ["A In review"])

    def test_labels(self):
        self.assertEqual(self.ov.components[12].type_label, "Drawing (proof)")
        self.assertEqual(self.ov.components[10].type_label, "Assembly")
        self.assertEqual(self.ov.components[10].flag_label, "Needs update")
        self.assertEqual(self.ov.components[10].revisions[0].badges, ["Released", "current", "delivered"])
        self.assertEqual(self.ov.components[10].title, "ASM-0001  asm-0001")

    def test_files(self):
        f = self.ov.components[11].current.source_file()
        self.assertEqual((f.filename, f.role_label, f.sha256), ("PRT-0001-bracket.FCStd", "source", "ab" * 32))
        self.assertIsNone(self.ov.components[10].current.source_file())

    def test_human_size(self):
        self.assertEqual([model.human_size(n) for n in (0, 1023, 2048, 5 * 1024 * 1024)], ["0 B", "1023 B", "2.0 KB", "5.0 MB"])


class ListTest(unittest.TestCase):
    ITEM = {"id": 3, "ref": "DSN-0003", "label": "Lamp", "status": "active", "customer": "ACME", "parts": 4, "assemblies": 1,
            "drawings": 2, "needs": {"approval": True, "declined": False, "eco": False, "needs_update": True, "licence": None},
            "needs_action": True}

    def test_page_and_badges(self):
        page = model.DesignPage.parse({"total": 120, "page": 0, "limit": 50, "items": [self.ITEM]})
        self.assertTrue(page.has_more)
        d = page.items[0]
        self.assertEqual((d.title, d.customer), ("DSN-0003  Lamp", "ACME"))
        self.assertEqual(d.badges, ["active", "approval", "needs update"])
        last = model.DesignPage.parse({"total": 120, "page": 2, "limit": 50, "items": []})
        self.assertFalse(last.has_more)

    def test_empty_payloads(self):
        self.assertEqual(model.DesignPage.parse({}).items, [])
        self.assertEqual(list(model.DesignOverview.parse({"id": 1}).walk()), [])


if __name__ == "__main__":
    unittest.main()


class DesignUpdatedTest(unittest.TestCase):
    BASE = {"id": 7, "ref": "DSN-0007", "label": "x", "status": "active"}

    def test_modified_time_is_read(self):
        d = model.DesignSummary.parse({**self.BASE, "date_modification": 1795963784})
        self.assertEqual(d.updated, 1795963784)
        self.assertRegex(d.updated_text, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")

    def test_missing_or_bad_time_is_blank(self):
        for value in (None, 0, "", "soon", -5):
            d = model.DesignSummary.parse({**self.BASE, "date_modification": value})
            self.assertEqual(d.updated_text, "", value)
        self.assertEqual(model.DesignSummary.parse(self.BASE).updated_text, "")


class ReleasedTimeTest(unittest.TestCase):
    def comp_with(self, stamps):
        from tests.test_sync import comp, rev

        revisions = []
        for i, stamp in enumerate(stamps, 1):
            r = rev(100 + i, "ABC"[i - 1], [])
            r["date_release"] = stamp
            revisions.append(r)
        return model.ComponentInfo.parse(comp(1, "PRT-0001", "part", revisions))

    def test_revision_and_component_show_the_release_time(self):
        c = self.comp_with([1795963784, None])
        self.assertRegex(c.revisions[0].released_text, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
        self.assertEqual(c.revisions[1].released_text, "")   # a draft has no release time
        self.assertEqual(c.updated_text, c.revisions[0].released_text)

    def test_component_shows_its_newest_release(self):
        c = self.comp_with([1795963784, 1796000000])
        self.assertEqual(c.updated_text, c.revisions[1].released_text)

    def test_nothing_released_is_blank(self):
        self.assertEqual(self.comp_with([None]).updated_text, "")
        self.assertEqual(self.comp_with([]).updated_text, "")
