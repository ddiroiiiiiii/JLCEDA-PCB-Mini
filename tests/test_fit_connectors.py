"""Tests for generic side-entry connector edge alignment and mating corridor keepout."""
import unittest

from src.project.fit import (
    constraints,
    mating_corridor,
    mating_edge_distance,
    side_entry_vector,
    source_compact,
    validate,
)


def make_wafer(ref, x, y, rot=0):
    # 8x5.5 mm side-entry JST/SH1.0 connector: pads along top edge (y=-2.0), opening faces +Y (bottom) at rot=0.
    pads = [dict(pin=str(i + 1), center=(-2.5 + i * 1.0, -2.0), box=[-2.7 + i * 1.0, -2.5, -2.3 + i * 1.0, -1.5])
            for i in range(6)]
    box = [-4.0, -2.75, 4.0, 2.75]
    return dict(
        ref=ref, mpn='WAFER-SH1.0-6PWB', module='headers_connectors',
        posMm=[x, y], rotation=rot, pinCount=6, pinNets={},
        geometry=dict(box=box, padBox=[-3.0, -2.5, 3.0, -1.5], pads=pads),
    )


def make_res(ref, x, y):
    pads = [dict(pin='1', center=(-0.5, 0.0), box=[-0.8, -0.3, -0.2, 0.3]),
            dict(pin='2', center=(0.5, 0.0), box=[0.2, -0.3, 0.8, 0.3])]
    return dict(
        ref=ref, mpn='0402', module='passive',
        posMm=[x, y], rotation=0, pinCount=2, pinNets={},
        geometry=dict(box=[-0.8, -0.3, 0.8, 0.3], padBox=[-0.8, -0.3, 0.8, 0.3], pads=pads),
    )


def make_sym_header(ref, x, y):
    pads = [dict(pin=str(i + 1), center=(-1.5 + i, 0.0), box=[-1.8 + i, -0.5, -1.2 + i, 0.5]) for i in range(4)]
    return dict(
        ref=ref, mpn='HDR-1X4', module='headers_connectors',
        posMm=[x, y], rotation=0, pinCount=4, pinNets={},
        geometry=dict(box=[-2.5, -1.0, 2.5, 1.0], padBox=[-1.8, -0.5, 1.8, 0.5], pads=pads),
    )


class ConnectorMatingTests(unittest.TestCase):
    def test_detects_side_entry_and_skips_symmetric(self):
        j1 = make_wafer('J1', 5, 25, 0)
        h1 = make_sym_header('H1', 10, 10)
        r1 = make_res('R1', 15, 15)
        self.assertEqual(side_entry_vector('J1', j1), (0, 1))
        self.assertIsNone(side_entry_vector('H1', h1))
        self.assertIsNone(side_entry_vector('R1', r1))
        self.assertEqual(mating_corridor('J1', j1, (10, 20, 0), (40, 36)), (6.0, 22.75, 14.0, 36))
        self.assertEqual(mating_corridor('J1', j1, (10, 20, 270), (40, 36)), (0.0, 16.0, 7.25, 24.0))

    def test_validate_blocks_part_or_hole_in_corridor(self):
        parts = {'J1': make_wafer('J1', 10, 25, 0), 'R1': make_res('R1', 10, 32)}
        c = constraints({'size': [40, 36], 'edge': 0.4, 'gap': 1.0}, parts, (40, 36))
        errors, _ = validate(parts, c, {'J1': (10, 25, 0), 'R1': (10, 32, 0)})
        self.assertTrue(any(e[0] == 'J1' and e[1] == '插拔通道受阻' and e[2] == 'R1' for e in errors))

        c_mech = constraints({'size': [40, 36], 'edge': 0.4, 'gap': 1.0,
                              'mechanical': {'cornerRadiusMm': 2.0, 'screw': 'M2'}}, parts, (40, 36))
        errors_m, _ = validate(parts, c_mech, {'J1': (5.0, 25.0, 0), 'R1': (25.0, 15.0, 0)})
        self.assertTrue(any(e[0] == 'J1' and e[1] == '插拔通道受阻' and '禁布区' in e[2] for e in errors_m))

    def test_source_compact_snaps_edge_and_falls_back_to_clear_edge(self):
        # J2 fixed on left edge; J1 wants left edge too, but M2 holes + J2 leave insufficient room -> snaps to bottom edge!
        parts = {
            'J2': make_wafer('J2', 4.0, 18.0, 270),
            'J1': make_wafer('J1', 4.0, 28.0, 270),
            'R1': make_res('R1', 10.0, 32.0),
        }
        c = constraints({
            'size': [30, 26], 'edge': 0.4, 'gap': 1.0,
            'fixed': {'J2': [3.2, 13.0, 270]},
            'mechanical': {'cornerRadiusMm': 2.0, 'screw': 'M2'},
        }, parts, (30, 26))
        poses = source_compact(parts, c)
        errors, _ = validate(parts, c, poses)
        self.assertEqual(errors, [])
        self.assertLessEqual(mating_edge_distance('J1', parts['J1'], poses['J1'], c['size']), 1.0)


if __name__ == '__main__':
    unittest.main()
