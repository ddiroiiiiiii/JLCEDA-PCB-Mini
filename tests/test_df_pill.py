import contextlib
import hashlib
import io
import unittest
from unittest.mock import patch

from src.space import df_pill

BOARD = b"""  (gr_line (start 1 2) (end 31 2) (layer Edge.Cuts))
  (gr_line (start 31 2) (end 31 70.5) (layer Edge.Cuts))
  (gr_line (start 31 70.5) (end 1 70.5) (layer Edge.Cuts))
  (gr_line (start 1 70.5) (end 1 2) (layer Edge.Cuts))
  (module chip
    (fp_text reference U2 (at 0 0))
    (fp_text value STM32F103C8Tx (at 0 0))
    (pad 31 smd
      (net 36 /PA10)))
  (module jumper
    (fp_text reference JP11 (at 0 0))
    (pad 1 smd
      (net 36 /PA10)))
"""


class Baseline(unittest.TestCase):
    def test_wrong_revision(self):
        with self.assertRaises(ValueError):
            df_pill.measure(BOARD)

    def test_measure(self):
        with patch.object(df_pill, "DIGEST", hashlib.sha256(BOARD).hexdigest()):
            w, h, chip, pins = df_pill.measure(BOARD.replace(b"\n", b"\r\n"))
        self.assertEqual((w,h,chip), (30,68.5,"STM32F103C8Tx"))
        self.assertEqual(pins["PA10"], ["U2.31","JP11.1"])

    def run_cli(self, *args):
        with patch("sys.argv", ["pcb_mini.py", "board", "--pins","PA10",*args]), \
             patch("pathlib.Path.read_bytes", return_value=BOARD), \
             patch.object(df_pill, "DIGEST", hashlib.sha256(BOARD).hexdigest()), \
             contextlib.redirect_stdout(io.StringIO()) as out, \
             contextlib.redirect_stderr(io.StringIO()):
            df_pill.main()
            return out.getvalue()

    def test_budget(self):
        self.assertIn("50.0%", self.run_cli("--size","15","68.5"))

    def test_bad_size(self):
        for width in ["0","nan","31"]:
            with self.assertRaises(SystemExit):
                self.run_cli("--size",width,"50")
