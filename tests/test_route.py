import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

from shapely.geometry import LineString, Point, box

from src.pcb.place import PLACEMENT, df_pill_pins
from src.pcb.route import Copper, MM, POWER, check, generate, live, primitives, render


def synthetic_board():
    """Nominal pitches and dimensions, independent of any private project."""
    items = []
    for key, net in df_pill_pins().items():
        ref, number = key.split(".")
        x, y, angle = PLACEMENT[ref]
        n = int(number)-1
        if ref == "U2":
            side, index = divmod(n, 12)
            center = complex(x, y) + (-1j)**side * complex(.5*index-2.75, 4.25)
            delta = (-1j)**side * .615j
            core = LineString([(z.real, z.imag) for z in (center-delta, center+delta)])
            items.append(Copper(net or "", 1, core, .135, key))
        elif ref.startswith("J"):
            count, r, drill = {"J1": (10, .8, 1), "J2": (9, .75, .8),
                               "J3": (3, .762, .9144), "J4": (3, .762, .9144)}[ref]
            y += (2*n-count+1)*(1 if angle == 270 else -1)
            core = Point(x, y) if n else box(x-r, y-r, x+r, y+r)
            items.append(Copper(net, 3, core, r if n else 0, key, drill))
        else:
            offset, w, h = (.7534, .40325, .432) if ref.startswith("R") else (.7, .4, .45)
            center = complex(x, y) + (-1j)**(angle//90)*(2*n-1)*offset
            x, y = center.real, center.imag
            if angle % 180:
                w, h = h, w
            items.append(Copper(net, 1, box(x-w, y-h, x+w, y+h), 0, key))
    for kind, v in primitives():
        if kind == "LINE":
            ends = [(v[s+"X"]*MM, -v[s+"Y"]*MM) for s in ("start", "end")]
            items.append(Copper(v["netName"], v["layerId"], LineString(ends), v["width"]*MM/2))
        else:
            items.append(Copper(v["netName"], 3, Point(v["centerX"]*MM, -v["centerY"]*MM),
                                v["viaDiameter"]*MM/2, drill=v["holeDiameter"]*MM))
    return items


class RoutingTest(unittest.TestCase):
    def test_all_pins(self):
        stats = check(synthetic_board())
        self.assertEqual((stats["nets"], stats["connectedPins"], stats["nc"]), (21, 71, 20))
        self.assertGreaterEqual(stats["gapMm"], .2)
        self.assertGreaterEqual(stats["edgeMm"], .5)
        self.assertEqual(stats["widthsMm"], [.22, .4, .45])

    def test_missing_via(self):
        with self.assertRaisesRegex(ValueError, "断网 PA10"):
            check([i for i in synthetic_board() if not (i.via and i.net == "PA10")])

    def test_nc_and_edge_and_width(self):
        pad = Copper(POWER, 1, Point(2, 2), .2, "A")
        for item, reason in [(Copper("", 1, Point(2.5, 2), .2, "NC"), "间距"),
                             (Copper(POWER, 1, Point(.6, 2), .2, "B"), "板边"),
                             (Copper(POWER, 1, LineString([(2, 2), (3, 2)]), .15), "线宽")]:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                check([pad, item])

    def test_no_overwrite(self):
        with self.assertRaises(ValueError):
            generate(Path("."), Path("."))

    def test_svg(self):
        with patch.object(Path, "write_text") as write:
            render(synthetic_board(), Path("test.svg"))
        svg = ElementTree.fromstring(write.call_args.args[0])
        for name in ("TOP / L1", "BOTTOM / L2", "U2.2 NC", "J4.1 PA10"):
            self.assertIn(name, list(svg.itertext()))

    @patch("src.pcb.route.Editor")
    def test_strict_drc(self, editor):
        for flag, findings in [(False, []), (True, [{"name": "Warning"}])]:
            editor.return_value.run.side_effect = [True, flag, [[], findings, []]]
            with self.assertRaisesRegex(ValueError, "findings"):
                live(None, "id", "exe", {})
            editor.return_value.close.assert_called()
