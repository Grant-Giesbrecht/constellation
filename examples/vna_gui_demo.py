""" Minimal example: pop up the vector network analyzer GUI (see
src/constellation/instrument_control/vector_network_analyzer/vector_network_analyzer_gui.py and
docs/gui_authoring_guide.md), against a Keysight E5070B/E5071B/C or in --dummy mode.

Run:
  python vna_gui_demo.py --dummy
  python vna_gui_demo.py --resource "GPIB::17::INSTR"
  python vna_gui_demo.py --dummy --full      # every control in the full view (--compact for compact)

Click "Measure Traces" to read each trace's sweep and plot it; the settings refresh on their own.
"""

import argparse
import sys

from PyQt6 import QtWidgets

from constellation.all import *

parser = argparse.ArgumentParser()
parser.add_argument("--dummy", action="store_true", help="Run without hardware attached, using simulated dummy responses.")
parser.add_argument("--resource", default="GPIB::17::INSTR", help="VISA resource string for the VNA. Ignored with --dummy.")
add_view_arguments(parser)
args = parser.parse_args()

log = plf.LogPile()
log.str_format.show_detail = False
log.terminal_level = plf.INFO

vna = KeysightE5070(args.resource, log=log, dummy=args.dummy)

app = QtWidgets.QApplication(sys.argv)
app.setStyle("Fusion")

main_window = ConstellationWindow(log, parameter_view=view_from_arguments(args))
main_window.add_instrument(driver=vna, title="VNA" + (" (dummy)" if args.dummy else ""))
main_window.setWindowTitle("VNA GUI Demo")
main_window.resize(1100, 750)
main_window.show()

app.exec()
