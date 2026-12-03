""" GUI for the thermometer category: one cell per channel showing its temperature, in a grid that
re-shapes itself to stay roughly square for however many channels the instrument has (8 channels
-> 3 x 3, 2 -> 2 x 1, 10 -> 4 x 3).

Each cell shows the temperature on an LCD and, when switched on, the raw sensor reading underneath.
Both are read-only readouts - a thermometer has no setpoints, so there are no Parameter* controls.
Both arrive with every poll (refresh_state() reads them).

The View menu offers:

- **Show Sensor Readings** - temperature only, or temperature plus the raw sensor value.
- **Temperature Units** - kelvin, Celsius or Fahrenheit.

The unit is a display preference of this panel. State is always kelvin, so the panel converts what
it shows and nothing is sent to the instrument; the driver's own `default_unit` is left alone (and
a panel watching someone else's instrument has no driver to change anyway).
"""

import math

from constellation.base import *
from constellation.instrument_control.temperature_controller.thermometer_ctg import *
from constellation.ui import *

from PyQt6.QtWidgets import QWidget, QGridLayout, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QGroupBox, QLCDNumber, QSizePolicy
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction, QActionGroup

# What each unit is called on screen.
UNIT_LABELS = {"K": "K", "C": "°C", "F": "°F"}

# Temperature LCD: "-459.670" is the longest value any unit can show, so eight digits.
LCD_DIGITS = 8
LCD_MIN_HEIGHT = 40
TEMPERATURE_DECIMALS = 3
SENSOR_DECIMALS = 4

def grid_shape(count:int) -> tuple:
	''' (rows, columns) of the roughly-square grid that holds `count` cells: columns is the
	square root rounded up, rows is whatever that needs. Always at least one of each, so an
	instrument that has not reported any channels yet still lays out. '''

	count = max(1, int(count))
	columns = math.ceil(math.sqrt(count))
	rows = math.ceil(count / columns)

	return rows, columns

def format_value(value, decimals:int) -> str:
	''' A reading as shown; "--" until one has been taken. '''

	if value is None:
		return "--"

	return f"{float(value):.{decimals}f}"

@register_gui(Thermometer)
class ThermometerWidget(InstrumentWidget):

	def __init__(self, main_window, bridge:InstrumentBridge, log:plf.LogPile):
		super().__init__(main_window, bridge, log)

		self.cells = {}            # channel_num -> QGroupBox
		self.temperature_lcds = {} # channel_num -> QLCDNumber
		self.unit_labels = {}      # channel_num -> QLabel
		self.sensor_rows = {}      # channel_num -> QWidget (label + field, shown or hidden as a unit)
		self.sensor_fields = {}    # channel_num -> QLineEdit

		# Display preferences, changed from the View menu.
		self.display_unit = "K"
		self.show_sensor = False

		# The latest kelvin reading and sensor value per channel, so a change of unit can redraw
		# straight away instead of waiting for the next poll.
		self._latest = {}          # channel_num -> (temperature_K, sensor_reading)

		self._unit_actions = {}
		self._sensor_action = None

		self.grid = QGridLayout()
		self.grid.setContentsMargins(4, 4, 4, 4)

		self.main_layout = QVBoxLayout()
		self.main_layout.addLayout(self.grid, 1)
		self.setLayout(self.main_layout)

	def on_state_changed(self, state):

		# Built from `state`, never a driver attribute, so a panel watching another process's
		# thermometer is identical. Anything new is built; the grid is re-shaped if the count moved.
		channels = list(range(state.first_channel, state.first_channel + state.num_channels))

		if [ch for ch in channels if ch not in self.cells]:
			self._build_cells(channels)
			self._reflow()

		for ch in channels:
			chan = state.channels[ch]
			self._latest[ch] = (chan.temperature, chan.sensor_reading)

		self._redraw()

	# --- construction ----------------------------------------------------------------------

	def _build_cells(self, channels:list):

		for ch in channels:

			if ch in self.cells:
				continue

			lcd = QLCDNumber()
			lcd.setDigitCount(LCD_DIGITS)
			lcd.setSegmentStyle(QLCDNumber.SegmentStyle.Flat)
			lcd.setSmallDecimalPoint(True)
			lcd.setMinimumHeight(LCD_MIN_HEIGHT)
			lcd.setMinimumWidth(int(LCD_MIN_HEIGHT * LCD_DIGITS * 0.45))
			lcd.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
			lcd.display(format_value(None, TEMPERATURE_DECIMALS))

			unit = QLabel(UNIT_LABELS[self.display_unit])

			temperature_row = QHBoxLayout()
			temperature_row.addWidget(lcd, 1)
			temperature_row.addWidget(unit)

			field = QLineEdit(format_value(None, SENSOR_DECIMALS))
			field.setReadOnly(True)
			field.setFocusPolicy(Qt.FocusPolicy.NoFocus)
			field.setToolTip("Raw sensor value, before any temperature curve is applied. "
				"Ohms for resistive sensors, volts for diodes.")

			sensor_layout = QHBoxLayout()
			sensor_layout.setContentsMargins(0, 0, 0, 0)
			sensor_layout.addWidget(QLabel("Sensor"))
			sensor_layout.addWidget(field, 1)

			sensor_row = QWidget()
			sensor_row.setLayout(sensor_layout)
			sensor_row.setVisible(self.show_sensor)

			layout = QVBoxLayout()
			layout.addLayout(temperature_row, 1)
			layout.addWidget(sensor_row)

			cell = QGroupBox(f"Channel {ch}")
			cell.setLayout(layout)

			self.cells[ch] = cell
			self.temperature_lcds[ch] = lcd
			self.unit_labels[ch] = unit
			self.sensor_rows[ch] = sensor_row
			self.sensor_fields[ch] = field

	def _reflow(self):
		''' Puts every cell in its place in a roughly-square grid. Cells are moved, never rebuilt,
		so nothing a cell holds is lost when the shape changes. '''

		# Detach everything first so no stale position or stretch survives a change of shape.
		for ch in sorted(self.cells):
			self.grid.removeWidget(self.cells[ch])

		for index in range(max(self.grid.rowCount(), self.grid.columnCount())):
			self.grid.setRowStretch(index, 0)
			self.grid.setColumnStretch(index, 0)

		rows, columns = grid_shape(len(self.cells))

		for position, ch in enumerate(sorted(self.cells)):
			self.grid.addWidget(self.cells[ch], position // columns, position % columns)

		# Equal shares, so the cells stay the same size - including when the last row is short.
		for row in range(rows):
			self.grid.setRowStretch(row, 1)
		for column in range(columns):
			self.grid.setColumnStretch(column, 1)

	# --- display ---------------------------------------------------------------------------

	def _redraw(self):

		for ch, (temperature_K, sensor) in self._latest.items():

			if ch not in self.cells:
				continue

			self.temperature_lcds[ch].display(format_value(convert_from_kelvin(temperature_K, self.display_unit), TEMPERATURE_DECIMALS))
			self.unit_labels[ch].setText(UNIT_LABELS[self.display_unit])
			self.sensor_fields[ch].setText(format_value(sensor, SENSOR_DECIMALS))

	def set_display_unit(self, unit:str):
		''' Shows temperatures in "K", "C" or "F" (case-insensitive). Only the display changes -
		state stays in kelvin and nothing is sent to the instrument. An unrecognised unit is
		ignored, with an error logged. '''

		try:
			convert_from_kelvin(0.0, unit)
		except ValueError as e:
			self.log.error(f"Display unit not changed. {e}")
			return

		self.display_unit = str(unit).strip().upper()
		self._redraw()

		# Keep the View menu's tick in step when this is changed from code. The action belongs to a
		# menu that is rebuilt whenever an instrument is added, so it may already be gone.
		try:
			action = self._unit_actions.get(self.display_unit)
			if action is not None and not action.isChecked():
				action.setChecked(True)
		except RuntimeError:
			self._unit_actions = {}

	def set_show_sensor(self, enabled:bool):
		''' Shows the raw sensor reading under each temperature (True), or the temperature alone. '''

		self.show_sensor = bool(enabled)

		for row in self.sensor_rows.values():
			row.setVisible(self.show_sensor)

		try:
			if self._sensor_action is not None and self._sensor_action.isChecked() != self.show_sensor:
				self._sensor_action.setChecked(self.show_sensor)
		except RuntimeError:
			self._sensor_action = None

	def has_view_actions(self) -> bool:
		return True

	def add_view_actions(self, menu) -> None:
		''' Rebuilt with the menu, so the actions are created fresh each time and ticked from the
		current settings. '''

		sensor = QAction("Show Sensor Readings", menu)
		sensor.setCheckable(True)
		sensor.setChecked(self.show_sensor)
		sensor.triggered.connect(self.set_show_sensor)
		menu.addAction(sensor)
		self._sensor_action = sensor

		units_menu = menu.addMenu("Temperature Units")
		group = QActionGroup(units_menu)
		group.setExclusive(True)
		self._unit_actions = {}

		for unit, name in (("K", "Kelvin (K)"), ("C", "Celsius (°C)"), ("F", "Fahrenheit (°F)")):
			action = QAction(name, units_menu)
			action.setCheckable(True)
			action.setChecked(unit == self.display_unit)
			action.triggered.connect(lambda checked=False, unit=unit: self.set_display_unit(unit))
			group.addAction(action)
			units_menu.addAction(action)
			self._unit_actions[unit] = action

		# The group is owned by the menu it was built for; hold a reference so it outlives this call.
		self._unit_group = group
