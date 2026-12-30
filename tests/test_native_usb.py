import unittest
from src.project.native_usb import edits, verify
from src.project.prune import usb_links


class NativeUsb(unittest.TestCase):
    def setUp(self):
        def part(module,*nets):
            return dict(module=module,pinCount=len(nets),nets=list(nets),
                        pinNets={str(i):n for i,n in enumerate(nets,1)})
        self.parts = {
            'U5':dict(part('mcu_core','PX','PY'),isMcu=True,mpn='MCU'),
            'U6':part('usb_uart_bridge','DP','DM'),
            'J2':part('usb_interface','DP','DM'),
            'J4':part('headers_connectors','PX','PY'),
            'R2':dict(part('other','A','B'),package='0603'),
            'R3':dict(part('other','C','D'),package='0603')}
        def leg(n,gpio,usb,r):
            return dict(pin=n,gpioNet=gpio,usbNet=usb,release=['J4',n],series=r,
                        expectedPins=dict(self.parts[r]['pinNets']))
        self.spec = dict(mcu='U5',model='MCU',connector='J2',bridge='U6',
                         positive=leg('1','PX','DP','R2'),negative=leg('2','PY','DM','R3'))

    def test_paths_and_removal(self):
        parts = self.parts
        for r,changes in edits(parts,self.spec).items():
            parts[r]['pinNets'].update(changes)
            parts[r]['nets'] = list(parts[r]['pinNets'].values())
            if r.startswith('R'):
                parts[r]['lcsc'] = 'C23345'
        self.assertEqual(usb_links(parts,parts.keys()-{'U6'})[0]['after'],['U5'])
        self.assertEqual(usb_links(parts,parts.keys()-{'U6','R2'})[0]['after'],[])
        del parts['U6']
        self.assertEqual(len(verify(parts,self.spec)),2)
        parts['J4']['pinNets']['1'] = 'PX'
        with self.assertRaises(ValueError):
            verify(parts,self.spec)

    def test_keep_other_loads(self):
        self.parts['J3'] = self.parts['J4']
        with self.assertRaises(ValueError):
            edits(self.parts,self.spec)

    def test_incorrect_device(self):
        self.spec['model'] = 'different'
        with self.assertRaises(ValueError):
            edits(self.parts,self.spec)
