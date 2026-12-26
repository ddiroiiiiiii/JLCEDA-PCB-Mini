import json
import unittest
from pathlib import Path
from src.pcb.verify_board import verify

BASE = Path(__file__).resolve().parents[1]/"hardware"/"DF-Pill"


class CompactBoard(unittest.TestCase):
    def test_pin_map(self):
        pins, gap, edge = verify(BASE/"mini.kicad_pcb")
        original = json.loads((BASE/"baseline.json").read_text())[3]
        ports = {
            "J1": "+3V3 GND NRST BOOT0 PB7 PB6 PA14 PA13 GND +3V3",
            "J2": "GND PA3 PA4 PA5 PA6 PA7 PB0 PB1 +3V3",
            "J3": "PA0 PA1 PA2",
            "J4": "PA10 PA9 GND",
        }
        for ref, nets in ports.items():
            for i, net in enumerate(nets.split(),1):
                self.assertEqual(pins[f"{ref}.{i}"], net)
                if net.startswith("P"):
                    cpu = next(p for p in original[net] if p.startswith("U2."))
                    self.assertEqual(pins[cpu],net)
        self.assertGreaterEqual(gap,.1999)
        self.assertGreaterEqual(edge,.5999)
        for i in (1,9,24,36,48):
            self.assertEqual(pins[f"U2.{i}"],"+3V3")
        for i in (8,23,35,47):
            self.assertEqual(pins[f"U2.{i}"],"GND")

class CircuitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pads = verify(BASE/"mini.kicad_pcb")[0]

    def test_complete(self):
        from src.schematic.circuit_check import crosscheck
        self.assertEqual(crosscheck(BASE,self.pads),(14,20))

    def test_swapped_uart(self):
        from src.schematic.circuit_check import crosscheck
        with self.assertRaisesRegex(ValueError,"J4"):
            crosscheck(BASE,{**self.pads,"J4.1":"PA9","J4.2":"PA10"})

    def test_nc_connected(self):
        from src.schematic.circuit_check import crosscheck
        with self.assertRaisesRegex(ValueError,"U2.2"):
            crosscheck(BASE,{**self.pads,"U2.2":"GND"})

    def test_wrong_capacitor(self):
        from src.schematic.circuit_check import crosscheck
        from tempfile import TemporaryDirectory
        from shutil import copyfile
        with TemporaryDirectory() as tmp:
            for name in ("mini.kicad_pcb","mini.kicad_sch"):
                copyfile(BASE/name,Path(tmp)/name)
            data=(BASE/"bom.csv").read_text("utf-8-sig")
            (Path(tmp)/"bom.csv").write_text(data.replace("C1,100n","C1,10n"),"utf8")
            with self.assertRaisesRegex(ValueError,"物料表"):
                crosscheck(Path(tmp),self.pads)

class AssemblyBudget(unittest.TestCase):
    def test_flat_wire(self):
        from src.space.assembly import check_assembly
        self.assertEqual(check_assembly(BASE)[:3], ("U2",2.9,4.3))

    def test_wire_too_high(self):
        from src.space.assembly import check_assembly
        with self.assertRaisesRegex(ValueError,"超出"):
            check_assembly(BASE,wire=3.8)

class SchematicOnlyTests(unittest.TestCase):
    def test_without_board(self):
        from src.schematic.circuit_check import schematic
        from tempfile import TemporaryDirectory
        from shutil import copyfile
        with TemporaryDirectory() as tmp:
            copyfile(BASE/"mini.kicad_sch",Path(tmp)/"mini.kicad_sch")
            devices,pins = schematic(Path(tmp))
            self.assertEqual(len(devices),14)
            self.assertEqual(len(pins),91)

    def test_faults_before_layout(self):
        from src.schematic.circuit_check import schematic
        from tempfile import TemporaryDirectory
        source = (BASE/"mini.kicad_sch").read_text("utf8")
        with TemporaryDirectory() as tmp:
            for wrong in ["+3V3","BOOT0","NRST","PA10","PA14"]:
                with self.subTest(wrong=wrong):
                    broken = source.replace(f'(label "{wrong}"', '(label "GND"',1)
                    self.assertNotEqual(source,broken)
                    (Path(tmp)/"mini.kicad_sch").write_text(broken,"utf8")
                    with self.assertRaisesRegex(ValueError,"应接"):
                        schematic(Path(tmp))
