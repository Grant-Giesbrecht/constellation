""" Minimal example: pop up the thermometer GUI (see
src/constellation/instrument_control/temperature_controller/thermometer_gui.py), either against a
real Lake Shore 218 or in --dummy mode.

Run:
  python thermometer_gui_demo.py --dummy
  python thermometer_gui_demo.py --resource "GPIB0::4::INSTR"
"""

import argparse
import sys
from constellation.all import *
from PyQt6 import QtWidgets

parser = argparse.ArgumentParser()
parser.add_argument("--dummy", action="store_true", help="Run without physical hardware attached, using simulated dummy responses.")
parser.add_argument("--resource", default="GPIB0::4::INSTR", help="VISA resource string for the Lake Shore 218. Ignored with --dummy.")
parser.add_argument("--channels", type=int, default=8, help="Number of channels, to see the grid re-shape (dummy mode).")
args = parser.parse_args()

log = plf.LogPile()
log.str_format.show_detail = False
log.terminal_level = plf.DEBUG

thermometer = LakeShore218(args.resource, log, dummy=args.dummy, max_channels=args.channels)

app = QtWidgets.QApplication(sys.argv)
app.setStyle("Fusion")

main_window = ConstellationWindow(log)
main_window.add_instrument(driver=thermometer, title="Thermometer" + (" (dummy)" if args.dummy else ""))
main_window.setWindowTitle("Thermometer GUI Demo")
main_window.resize(900, 600)
main_window.show()

app.exec()
