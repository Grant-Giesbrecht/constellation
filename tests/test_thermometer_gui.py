""" The thermometer panel. Runs headless (`QT_QPA_PLATFORM=offscreen`) against a dummy Lake Shore
218, with state handed to on_state_changed() directly - no bridge thread, so every test is
deterministic. """

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PyQt6")

import pylogfile.base as plf

@pytest.fixture(scope="module")
def qt_app():

	from PyQt6.QtWidgets import QApplication

	yield QApplication.instance() or QApplication([])

@pytest.fixture
def log():

	pile = plf.LogPile()
	pile.terminal_level = plf.CRITICAL

	return pile

def _panel(log, channels=8):

	from constellation.ui import ConstellationWindow, OwningBridge
	from constellation.instrument_control.temperature_controller.drivers.LakeShore_218_dvr import LakeShore218
	from constellation.instrument_control.temperature_controller.thermometer_gui import ThermometerWidget

	driver = LakeShore218("DUMMY", log, dummy=True, max_channels=channels)
	window = ConstellationWindow(log, add_menu=False)
	widget = ThermometerWidget(window, OwningBridge(driver), log)
	widget.on_state_changed(driver.state)

	return widget, driver

def _positions(widget):
	""" channel -> (row, column) as the grid actually has them. """
	out = {}
	for ch, cell in widget.cells.items():
		row, column, _, _ = widget.grid.getItemPosition(widget.grid.indexOf(cell))
		out[ch] = (row, column)
	return out

def _lcd_value(widget, ch):
	return widget.temperature_lcds[ch].value()

@pytest.mark.parametrize("count,expected", [
	(1, (1, 1)), (2, (1, 2)), (3, (2, 2)), (4, (2, 2)), (5, (2, 3)), (6, (2, 3)),
	(8, (3, 3)), (9, (3, 3)), (10, (3, 4)), (16, (4, 4)), (17, (4, 5)), (0, (1, 1)),
])
def test_grid_shape_is_roughly_square(count, expected):

	from constellation.instrument_control.temperature_controller.thermometer_gui import grid_shape

	assert grid_shape(count) == expected

@pytest.mark.parametrize("count", range(1, 21))
def test_grid_shape_always_fits_and_never_wastes_a_row_or_column(count):

	from constellation.instrument_control.temperature_controller.thermometer_gui import grid_shape

	rows, columns = grid_shape(count)

	assert rows * columns >= count
	assert (rows - 1) * columns < count    # no empty trailing row
	assert abs(rows - columns) <= 1        # roughly square

def test_the_widget_is_registered_for_the_category(qt_app):

	from constellation.ui import _GUI_REGISTRY
	from constellation.instrument_control.temperature_controller.thermometer_ctg import Thermometer
	from constellation.instrument_control.temperature_controller.thermometer_gui import ThermometerWidget

	assert _GUI_REGISTRY[Thermometer] is ThermometerWidget

def test_one_cell_per_channel_laid_out_in_the_expected_grid(qt_app, log):

	widget, _ = _panel(log, channels=8)

	assert sorted(widget.cells) == list(range(1, 9))
	positions = _positions(widget)
	assert sorted(positions.values()) == [(r, c) for r in range(3) for c in range(3)][:8]
	assert positions[1] == (0, 0) and positions[3] == (0, 2) and positions[4] == (1, 0) and positions[8] == (2, 1)

@pytest.mark.parametrize("channels,rows,columns", [(1, 1, 1), (2, 1, 2), (4, 2, 2), (5, 2, 3)])
def test_grid_matches_the_channel_count(qt_app, log, channels, rows, columns):

	widget, _ = _panel(log, channels=channels)

	positions = _positions(widget).values()
	assert max(r for r, c in positions) + 1 == rows
	assert max(c for r, c in positions) + 1 == columns

def test_reshapes_when_the_channel_count_changes_without_rebuilding_cells(qt_app, log):

	from constellation.instrument_control.temperature_controller.thermometer_ctg import ThermometerState

	widget, _ = _panel(log, channels=4)
	cells_before = dict(widget.cells)
	assert max(c for r, c in _positions(widget).values()) + 1 == 2

	widget.on_state_changed(ThermometerState(1, 9, log=log))

	assert len(widget.cells) == 9
	assert all(widget.cells[ch] is cell for ch, cell in cells_before.items()) # moved, not rebuilt
	assert max(c for r, c in _positions(widget).values()) + 1 == 3
	assert max(r for r, c in _positions(widget).values()) + 1 == 3

def test_cells_show_kelvin_by_default(qt_app, log):

	widget, driver = _panel(log)

	assert widget.display_unit == "K"
	assert _lcd_value(widget, 1) == pytest.approx(driver.state.channels[1].temperature, abs=1e-3)
	assert widget.unit_labels[1].text() == "K"

@pytest.mark.parametrize("unit,convert,label", [
	("C", lambda k: k - 273.15, "°C"),
	("F", lambda k: (k - 273.15)*9/5 + 32, "°F"),
	("c", lambda k: k - 273.15, "°C"),
])
def test_changing_the_unit_converts_the_display_but_not_the_state(qt_app, log, unit, convert, label):

	widget, driver = _panel(log)
	kelvin = driver.state.channels[2].temperature

	widget.set_display_unit(unit)

	assert _lcd_value(widget, 2) == pytest.approx(convert(kelvin), abs=1e-3)
	assert widget.unit_labels[2].text() == label
	assert driver.state.channels[2].temperature == kelvin # state stays in kelvin
	assert driver.get_default_unit() == "K"                # and so does the driver's default

def test_unit_change_redraws_immediately_and_survives_the_next_poll(qt_app, log):

	widget, driver = _panel(log)
	widget.set_display_unit("C")
	widget.on_state_changed(driver.state)

	assert widget.unit_labels[1].text() == "°C"
	assert _lcd_value(widget, 1) == pytest.approx(driver.state.channels[1].temperature - 273.15, abs=1e-3)

def test_an_unknown_unit_is_ignored(qt_app, log):

	widget, _ = _panel(log)
	widget.set_display_unit("C")
	widget.set_display_unit("rankine")

	assert widget.display_unit == "C"

def test_sensor_readings_are_hidden_by_default_and_toggle_as_a_unit(qt_app, log):

	widget, driver = _panel(log)

	# isHidden() is the row's own show/hide state; isVisible() would also need the window shown.
	assert widget.show_sensor is False
	assert all(row.isHidden() for row in widget.sensor_rows.values())

	widget.set_show_sensor(True)
	assert not any(row.isHidden() for row in widget.sensor_rows.values())
	assert float(widget.sensor_fields[1].text()) == pytest.approx(driver.state.channels[1].sensor_reading, abs=1e-4)

	widget.set_show_sensor(False)
	assert all(row.isHidden() for row in widget.sensor_rows.values())

def test_sensor_reading_is_updated_even_while_hidden(qt_app, log):
	""" Switching it on should show the current value, not a blank waiting for the next poll. """

	widget, driver = _panel(log)
	driver.state.channels[3].sensor_reading = 123.4567
	widget.on_state_changed(driver.state)
	widget.set_show_sensor(True)

	assert widget.sensor_fields[3].text() == "123.4567"

def test_unread_values_show_dashes(qt_app, log):

	from constellation.instrument_control.temperature_controller.thermometer_ctg import ThermometerState

	widget, _ = _panel(log, channels=2)
	widget.on_state_changed(ThermometerState(1, 2, log=log)) # a state with nothing read yet

	assert widget.sensor_fields[1].text() == "--"

def test_view_menu_offers_both_options_and_stays_in_step_with_the_widget(qt_app, log):

	from PyQt6.QtWidgets import QMenu

	widget, _ = _panel(log)
	assert widget.has_view_actions()

	menu = QMenu()
	widget.add_view_actions(menu)

	titles = [a.text() for a in menu.actions()]
	assert "Show Sensor Readings" in titles
	units_menu = next(a.menu() for a in menu.actions() if a.menu() is not None)
	assert [a.text() for a in units_menu.actions()] == ["Kelvin (K)", "Celsius (°C)", "Fahrenheit (°F)"]
	assert [a.isChecked() for a in units_menu.actions()] == [True, False, False]

	# Triggering the menu items drives the widget...
	units_menu.actions()[2].trigger()
	assert widget.display_unit == "F"
	sensor_action = next(a for a in menu.actions() if a.text() == "Show Sensor Readings")
	sensor_action.trigger()
	assert widget.show_sensor is True

	# ...and changing it from code moves the ticks.
	widget.set_display_unit("C")
	assert [a.isChecked() for a in units_menu.actions()] == [False, True, False]
	widget.set_show_sensor(False)
	assert sensor_action.isChecked() is False

def test_a_freshly_rebuilt_menu_is_ticked_from_current_settings(qt_app, log):

	from PyQt6.QtWidgets import QMenu

	widget, _ = _panel(log)
	widget.set_display_unit("F")
	widget.set_show_sensor(True)

	menu = QMenu()
	widget.add_view_actions(menu)
	units_menu = next(a.menu() for a in menu.actions() if a.menu() is not None)

	assert [a.isChecked() for a in units_menu.actions()] == [False, False, True]
	assert next(a for a in menu.actions() if a.text() == "Show Sensor Readings").isChecked()

def test_the_panel_never_touches_the_driver(qt_app, log):
	""" The hard rule from the authoring guide. """

	import inspect
	from constellation.instrument_control.temperature_controller import thermometer_gui

	assert "bridge.driver" not in inspect.getsource(thermometer_gui).replace('"bridge.driver"', "").replace("`bridge.driver`", "")
