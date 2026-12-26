import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from src.schematic.schematic_cli import documents, fix_no_connect, merge, plan


def _esch(docs):
    lines = []
    for doc in docs:
        for head, body in doc:
            lines.append(
                json.dumps(head, ensure_ascii=False, separators=(",", ":"))
                + "||"
                + (json.dumps(body, ensure_ascii=False, separators=(",", ":")) if body is not None else "")
                + "|"
            )
    return "\n".join(lines) + "\n"


def _synthetic_frame():
    return [
        [
            ({"type": "DOCHEAD"}, {"docType": "DEVICE", "uuid": "dev_f"}),
            ({"type": "META", "id": "META", "ticket": 2}, {"attributes": {"Symbol": "sym_f"}}),
        ],
        [
            ({"type": "DOCHEAD"}, {"docType": "SYMBOL", "uuid": "sym_f"}),
            ({"type": "META", "id": "META", "ticket": 2}, {"title": "frame"}),
        ],
        [
            ({"type": "DOCHEAD"}, {"docType": "SCH_PAGE", "uuid": "pg_f"}),
            ({"type": "META", "id": "META", "ticket": 2}, {"title": "P1"}),
            ({"type": "CANVAS", "id": "CANVAS", "ticket": 3}, {"originX": 0, "originY": 0}),
            ({"type": "COMPONENT", "id": "fc", "ticket": 4}, {"x": 0, "y": 0, "yAxisDirection": "up"}),
            ({"type": "ATTR", "id": "fa1", "ticket": 5}, {"parentId": "fc", "key": "Width", "value": "1170", "x": 100, "y": 20}),
            ({"type": "ATTR", "id": "fa2", "ticket": 6}, {"parentId": "fc", "key": "Device", "value": "dev_f"}),
            ({"type": "ATTR", "id": "fa3", "ticket": 7}, {"parentId": "fc", "key": "Name", "value": ""}),
        ],
    ]


def _synthetic_part(ref, add_bom="yes", dev_id="dev_1", sym_id="sym_1", fp_id="fp_1"):
    return [
        [
            ({"type": "DOCHEAD"}, {"docType": "DEVICE", "uuid": dev_id}),
            ({"type": "META", "id": "META", "ticket": 2}, {"attributes": {"Symbol": sym_id, "Footprint": fp_id}}),
        ],
        [
            ({"type": "DOCHEAD"}, {"docType": "SYMBOL", "uuid": sym_id}),
            ({"type": "META", "id": "META", "ticket": 2}, {"title": ref}),
        ],
        [
            ({"type": "DOCHEAD"}, {"docType": "FOOTPRINT", "uuid": fp_id}),
            ({"type": "META", "id": "META", "ticket": 2}, {"title": ref}),
        ],
        [
            ({"type": "DOCHEAD"}, {"docType": "SCH_PAGE", "uuid": "pg_" + ref}),
            ({"type": "META", "id": "META", "ticket": 2}, {"title": "Parts"}),
            ({"type": "CANVAS", "id": "CANVAS", "ticket": 3}, {"originX": 0, "originY": 0}),
            ({"type": "COMPONENT", "id": "c_" + ref, "ticket": 4}, {"x": 100, "y": 100, "yAxisDirection": "up"}),
            ({"type": "ATTR", "id": "a1_" + ref, "ticket": 5}, {"parentId": "c_" + ref, "key": "Designator", "value": ref, "x": 100, "y": 120}),
            ({"type": "ATTR", "id": "a2_" + ref, "ticket": 6}, {"parentId": "c_" + ref, "key": "Device", "value": dev_id}),
            ({"type": "ATTR", "id": "a3_" + ref, "ticket": 7}, {"parentId": "c_" + ref, "key": "Add into BOM", "value": add_bom}),
            ({"type": "ATTR", "id": "a4_" + ref, "ticket": 8}, {"parentId": "c_" + ref, "key": "Name", "value": "old", "x": 100, "y": 80}),
        ],
    ]


class SchematicCliTests(unittest.TestCase):
    def test_plan_auto_paper_and_titleblock(self):
        spec = {
            "title": "Demo",
            "subtitle": "Sub",
            "modules": [{"name": "MCU", "box": [35, 350, 300, 200], "parts": {"U1": [150, 450]}}],
        }
        self.assertEqual(plan(spec, ["U1"]), ("A4", {"U1": [150, 450]}))
        wide = {
            "title": "Demo",
            "subtitle": "Sub",
            "modules": [{"name": "MCU", "box": [35, 350, 1200, 200], "parts": {"U1": [150, 450]}}],
        }
        self.assertEqual(plan(wide, ["U1"]), ("A3", {"U1": [150, 450]}))
        with self.assertRaises(ValueError):
            plan(wide, ["U1"], requested="A4")

    def test_plan_rejects_overlap_and_bad_refs(self):
        overlap = {
            "title": "Demo",
            "subtitle": "Sub",
            "modules": [
                {"name": "A", "box": [35, 350, 200, 200], "parts": {"U1": [100, 450]}},
                {"name": "B", "box": [200, 350, 200, 200], "parts": {"U2": [300, 450]}},
            ],
        }
        with self.assertRaisesRegex(ValueError, "重叠"):
            plan(overlap, ["U1", "U2"])
        single = {
            "title": "Demo",
            "subtitle": "Sub",
            "modules": [{"name": "A", "box": [35, 350, 200, 200], "parts": {"U1": [100, 450]}}],
        }
        with self.assertRaisesRegex(ValueError, "不一致"):
            plan(single, ["U2"])

    def test_fix_no_connect_only_flips_negated_match(self):
        doc = [
            [
                ({"type": "DOCHEAD"}, {"docType": "SCH_PAGE", "uuid": "p"}),
                ({"type": "ATTR", "id": "a1", "ticket": 2}, {"parentId": "pin1", "key": "NO_CONNECT", "x": 145, "y": -625, "value": "yes"}),
                ({"type": "ATTR", "id": "a2", "ticket": 3}, {"parentId": "pin2", "key": "NO_CONNECT", "x": 145, "y": 615, "value": "yes"}),
                ({"type": "ATTR", "id": "a3", "ticket": 4}, {"parentId": "pin3", "key": "NO_CONNECT", "x": 145, "y": -500, "value": "yes"}),
                ({"type": "ATTR", "id": "a4", "ticket": 5}, {"parentId": "pin1", "key": "Designator", "x": 145, "y": -625, "value": "U2"}),
            ]
        ]
        with TemporaryDirectory() as d:
            fp = Path(d) / "Parts.esch2"
            fp.write_text(_esch(doc), encoding="utf8")
            fixed = fix_no_connect(fp, {"pin1": 625, "pin2": 615})
            self.assertEqual(fixed, 1)
            recs = list(documents(fp)["p"])
            ys = {h["id"]: v["y"] for h, v in recs if h["type"] == "ATTR"}
            self.assertEqual(ys, {"a1": 625, "a2": 615, "a3": -500, "a4": -625})

    def test_merge_catalog_only(self):
        with TemporaryDirectory() as d:
            base = Path(d)
            frame = base / "frame.esch2"
            catalog = base / "catalog.esch2"
            target = base / "target.esch2"
            frame.write_text(_esch(_synthetic_frame()), encoding="utf8")
            catalog.write_text(_esch(_synthetic_part("R1")), encoding="utf8")
            target.write_text(
                _esch(
                    [
                        [
                            ({"type": "DOCHEAD"}, {"docType": "SCH_PAGE", "uuid": "newp"}),
                            ({"type": "META", "id": "META", "ticket": 2}, {"title": "Parts"}),
                            ({"type": "CANVAS", "id": "CANVAS", "ticket": 3}, {"originX": 0, "originY": 0}),
                        ]
                    ]
                ),
                encoding="utf8",
            )
            merge(None, catalog, frame, target, {"title": "T", "subtitle": "S"}, "A4", {"R1": [300, 400]})
            docs = documents(target)
            pg = docs["newp"]
            r1 = next(v for h, v in pg if h["type"] == "COMPONENT" and h["id"] == "c_R1")
            self.assertEqual((r1["x"], r1["y"]), (300, 400))
            name_attr = next(v for h, v in pg if h["type"] == "ATTR" and h["id"] == "a4_R1")
            self.assertEqual(name_attr["value"], "={Value}")
            self.assertEqual((name_attr["x"], name_attr["y"]), (300, 380))
            with self.assertRaisesRegex(ValueError, "未找到"):
                merge(None, catalog, frame, target, {"title": "T", "subtitle": "S"}, "A4", {"R1": [300, 400], "R2": [500, 400]})
            with self.assertRaisesRegex(ValueError, "多出"):
                merge(None, catalog, frame, target, {"title": "T", "subtitle": "S"}, "A4", {"R2": [500, 400]})

    def test_real_header_sheet(self):
        from src.schematic.schematic_cli import df_pill_pins
        import csv
        root = Path(__file__).resolve().parents[1] / "hardware/DF-Pill"
        pins = df_pill_pins()
        self.assertEqual((len(pins), list(pins.values()).count(None)), (91, 20))
        with (root / "bom-headers.csv").open(encoding="utf-8-sig") as f:
            refs = {row["Ref"] for row in csv.DictReader(f) if row["LCSC"]}
        nets = {}
        for pin, net in pins.items():
            ref, number = pin.split(".")
            nets.setdefault(ref, {})[number] = net or ""
        layout = json.loads((root / "layout.json").read_text("utf-8"))
        size, positions = plan(layout, nets, "auto")
        self.assertEqual(size, "A4")
        self.assertEqual(set(positions), refs)
        self.assertEqual(len(refs), 14)
