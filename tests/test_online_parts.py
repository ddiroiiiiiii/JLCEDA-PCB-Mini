import json
from pathlib import Path
import shutil
import tempfile
import unittest
import uuid
from unittest.mock import patch

from test_shrink_resolve import fixture
from src.parts.online import (
    build_queries,
    filter_and_rank,
    infer_led_color,
    is_official_hit,
    norm_package,
    online_resolve_missing,
    parse_tolerance_pct,
    parse_voltage_v,
    search_parts,
)
from src.parts.shrink import analyze_shrink, load_replacements, resolve_shrink


def _hit(code, mpn, *, mfg='UNI-ROYAL(厚声)', pkg='0402', cls=('电阻', '贴片电阻'),
         jlc='Extended Part', val='31.6kΩ', tol='±1%', temp='±100ppm/℃',
         volt='50V', ptype='厚膜电阻', has3d=True, desc=''):
    return dict(
        code=code, mpn=mpn, mfg=mfg, package=pkg, footprintName=pkg,
        cls=list(cls), jlcClass=jlc, value=val, tolerance=tol, tempCoeff=temp,
        voltage=volt, partType=ptype, has3d=has3d, model='m1' if has3d else '',
        symbol='sym1', footprint='fp1', description=desc,
    )


class OnlinePartsTest(unittest.TestCase):
    def test_normalizers(self):
        self.assertEqual(norm_package('R0402'), '0402')
        self.assertEqual(norm_package('0402(1005)'), '0402')
        self.assertEqual(norm_package('LED0402'), '0402')
        self.assertEqual(norm_package('SOT23-5'), 'SOT-23-5')
        self.assertNotEqual(norm_package('LED-TH 0402'), '0402')
        self.assertEqual(parse_voltage_v('容值:33nF;额定电压:25V;温度系数:X7R;'), 25.0)
        self.assertEqual(parse_voltage_v('1kV'), 1000.0)
        self.assertEqual(parse_tolerance_pct('±1%'), 1.0)
        self.assertEqual(infer_led_color('YLED0805Y 黄色'), 'yellow')
        self.assertEqual(infer_led_color('黄绿 LED'), 'green')
        self.assertIsNone(infer_led_color('WS2812 RGB LED'))

    def test_reject_community_junk(self):
        self.assertFalse(is_official_hit(_hit('C99001234', 'junk', mfg='', cls=())))
        self.assertFalse(is_official_hit(_hit('C12345', 'no-mfg', mfg='', cls=('电阻',))))
        self.assertFalse(is_official_hit(_hit('C12345', 'no-cls', mfg='FH', cls=())))
        self.assertTrue(is_official_hit(_hit('C321443', 'RC-02W3162FT')))

    def test_rank_resistors(self):
        hits = [
            _hit('C990001', 'junk', mfg='', cls=()),
            _hit('C100', 'wrong-val', val='33kΩ'),
            _hit('C101', 'wrong-pkg', pkg='0603'),
            _hit('C102', 'array', desc='排阻 4P 31.6kΩ'),
            _hit('C103', 'no-3d', has3d=False, jlc='Basic Part'),
            _hit('C104', 'thin-film', mfg='VISHAY', ptype='薄膜电阻', tol='±0.1%'),
            _hit('C105', 'loose-5pct', mfg='FH(风华)', tol='±5%'),
            _hit('C321443', 'RC-02W3162FT', mfg='FH(风华)', tol='±1%', ptype='厚膜电阻'),
            _hit('C25744', '0402WGF3162TCE', mfg='UNI-ROYAL(厚声)', jlc='Basic Part', tol='±1%'),
        ]
        ranked = filter_and_rank(hits, kind='R', target_package='0402', value='31.6kΩ')
        codes = [c['code'] for c in ranked]
        self.assertEqual(codes[0], 'C25744')
        self.assertEqual(codes[1], 'C321443')
        self.assertNotIn('C100', codes)
        self.assertNotIn('C101', codes)
        self.assertNotIn('C102', codes)
        self.assertEqual(codes[-1], 'C103')

    def test_rank_capacitors(self):
        hits = [
            _hit('C201', 'y5v', cls=('电容', '贴片电容(MLCC)'), val='33nF', temp='Y5V', volt='', desc='额定电压:25V'),
            _hit('C202', 'low-v', cls=('电容', '贴片电容(MLCC)'), val='33nF', temp='X7R', volt='', desc='额定电压:10V'),
            _hit('C203', 'x5r-25v', cls=('电容', '贴片电容(MLCC)'), val='33nF', temp='X5R', volt='', desc='额定电压:25V'),
            _hit('C204', 'x7r-25v', mfg='muRata(村田)', cls=('电容', '贴片电容(MLCC)'), val='33nF', temp='X7R', volt='', desc='额定电压:25V'),
            _hit('C205', 'x7r-16v', mfg='SAMSUNG(三星)', cls=('电容', '贴片电容(MLCC)'), val='33nF', temp='X7R', volt='', desc='额定电压:16V'),
        ]
        ranked = filter_and_rank(hits, kind='C', target_package='0402', value='33nF', min_voltage=16.0)
        codes = [c['code'] for c in ranked]
        self.assertEqual(codes, ['C204', 'C205', 'C203'])

    def test_rank_leds_and_ics(self):
        led_hits = [
            _hit('C301', 'rgb', cls=('光电器件', '发光二极管/LED'), val='', desc='RGB全彩'),
            _hit('C302', 'red', cls=('光电器件', '发光二极管/LED'), val='', desc='发光颜色:红色'),
            _hit('C303', 'yel', mfg='XINGLIGHT(成兴光)', cls=('光电器件', '发光二极管/LED'), val='', desc='发光颜色:黄色'),
        ]
        ranked = filter_and_rank(led_hits, kind='LED', target_package='0402', color='yellow')
        self.assertEqual([c['code'] for c in ranked], ['C303'])

        ic_hits = [
            _hit('C99652', 'CH340E', mfg='WCH(沁恒)', pkg='MSOP-10', cls=('通信接口芯片', 'USB转换芯片'), val=''),
            _hit('C14267', 'CH340G', mfg='WCH(沁恒)', pkg='SOP-16', cls=('通信接口芯片', 'USB转换芯片'), val=''),
        ]
        with patch('src.parts.online.search_devices', return_value={'CH340': ic_hits}):
            res = search_parts('CH340', 'mock-eda', package='MSOP-10', require_3d=True)
            self.assertEqual([c['code'] for c in res['candidates']], ['C99652'])

    def test_online_resolve_skips_ics_and_resolves_passives(self):
        missing = {
            'R6': dict(ref='R6', targetPackage='0402', value='31.6kΩ', mpn='RC0603', package='0603'),
            'U1': dict(ref='U1', targetPackage='SOT-23-5', value='LDO', mpn='AMS1117', package='SOT-223'),
        }
        r_hit = _hit('C321443', 'RC-02W3162FT', mfg='FH(风华)', val='31.6kΩ')
        with patch('src.parts.online.search_devices', return_value={'厚膜电阻 31.6kΩ 0402': [r_hit]}):
            found, audit = online_resolve_missing(missing, 'mock-eda')
        self.assertEqual(found['R6']['lcsc'], 'C321443')
        self.assertNotIn('U1', found)
        self.assertIn('skipped', audit['U1'])

    def test_resolve_shrink_online_fallback(self):
        root = Path(tempfile.gettempdir()) / uuid.uuid4().hex
        root.mkdir()
        self.addCleanup(shutil.rmtree, root)
        src = fixture(root / 'source', True)
        plan = analyze_shrink(src, include_review=False)

        def fake_fetch(folder, codes, eda):
            fixture(folder, False)
            path = folder / 'sch/Main/Parts.esch2'
            txt = path.read_text('utf8').replace('"C1"', '"C25744"').replace('"C2"', '"C1546"')
            path.write_text(txt.replace('MnewR7', '0402WGF1002TCE').replace('MnewC1', '0402CG101J500NT'), 'utf8')

        fake_online = ({'C1': dict(lcsc='C1546', mpn='0402CG101J500NT', source='online')},
                       {'C1': dict(chosen=dict(code='C1546', mpn='0402CG101J500NT'))})
        # Custom catalog only has R7; C1 falls back to --online
        custom = dict(rules=[dict(targetPackage='0402', value='10kΩ', lcsc='C25744', mpn='0402WGF1002TCE')])
        with patch('src.parts.shrink._fetch', side_effect=fake_fetch), \
             patch('src.parts.online.online_resolve_missing', return_value=fake_online):
            res = resolve_shrink(plan, custom, root / 'resolved', eda='mock', online=True)
        items = load_replacements(res)
        self.assertEqual(items['R7']['resolvedLcsc'], 'C25744')
        self.assertEqual(items['C1']['resolvedLcsc'], 'C1546')
        self.assertEqual(res['unresolvedRefs'], [])
        self.assertIn('C1', res['onlineResolve'])
