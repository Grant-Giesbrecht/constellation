""" The VNA panel. Runs headless (`QT_QPA_PLATFORM=offscreen`) against a dummy Keysight E5070, with
state handed to on_state_changed() directly - no bridge thread, so every test is deterministic.
A stub relay is passed because even a dummy driver constructs a DirectSCPIRelay by default, which
needs a VISA backend. """

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest

pytest.importorskip("PyQt6")

import pylogfile.base as plf

from constellation.relay import CommandRelay

class _StubRelay(CommandRelay):
	def connect(self): return True
	def close(self): pass
	def write(self, cmd): return True
	def read(self): return True, ""
	def query(self, cmd): return True, "0"
	def query_binary(self, cmd, datatype='B'): return True, []

@pytest.fixture(scope="module")
def qt_app():
	from PyQt6.QtWidgets import QApplication
	yield QApplication.instance() or QApplication([])

@pytest.fixture
def log():
	pile = plf.LogPile()
	pile.terminal_level = plf.CRITICAL
	return pile

def _panel(log):
	from constellation.ui import ConstellationWindow, OwningBridge
	from constellation.instrument_control.vector_network_analyzer.drivers.Keysight_E5070_dvr import KeysightE5070
	from constellation.instrument_control.vector_network_analyzer.vector_network_analyzer_gui import VectorNetworkAnalyzerWidget

	driver = KeysightE5070("DUMMY", log, dummy=True, relay=_StubRelay())
	window = ConstellationWindow(log, add_menu=False)
	widget = VectorNetworkAnalyzerWidget(window, OwningBridge(driver), log)
	widget.on_state_changed(driver.state)

	return widget, driver

def test_gui_is_registered_for_every_vna_driver():
	from constellation.ui import _GUI_REGISTRY
	from constellation.instrument_control.vector_network_analyzer.vector_network_analyzer_ctg import VectorNetworkAnalyzerCtg
	from constellation.instrument_control.vector_network_analyzer.vector_network_analyzer_gui import VectorNetworkAnalyzerWidget

	assert _GUI_REGISTRY[VectorNetworkAnalyzerCtg] is VectorNetworkAnalyzerWidget

def test_a_box_is_built_for_each_populated_channel(qt_app, log):
	widget, driver = _panel(log)

	assert list(widget.channel_controls) == [1]
	assert set(widget.channel_controls[1]) == {"start", "stop", "points", "ifbw", "power", "couple", "cal", "ports"}

def test_channels_appearing_later_are_added_in_order_and_kept(qt_app, log):
	from constellation.instrument_control.vector_network_analyzer.vector_network_analyzer_ctg import VNAChannelState

	widget, driver = _panel(log)
	first_box = widget._channel_panels[1]

	driver.state.channels[3] = VNAChannelState(log=log)
	widget.on_state_changed(driver.state)
	driver.state.channels[2] = VNAChannelState(log=log)  # shows up after 3 was already built
	widget.on_state_changed(driver.state)

	assert list(widget.channel_controls) == [1, 3, 2]
	order = [widget.channels_splitter.widget(i) for i in range(widget.channels_splitter.count())]
	assert order == [widget._channel_panels[c] for c in (1, 2, 3)]

	# A poll that misses a channel must not tear its controls down.
	driver.state.channels.clear()
	widget.on_state_changed(driver.state)
	assert widget._channel_panels[1] is first_box

def test_each_channel_control_reads_its_own_channel(qt_app, log):
	from constellation.instrument_control.vector_network_analyzer.vector_network_analyzer_ctg import VNAChannelState

	widget, driver = _panel(log)
	driver.state.channels[2] = VNAChannelState(log=log)
	driver.state.channels[2].freq_start = 5e6
	driver.state.channels[1].freq_start = 1e6
	widget.on_state_changed(driver.state)

	# Closures built in a loop: each must be bound to its own channel.
	assert widget.channel_controls[1]["start"].get(driver.state) == 1e6
	assert widget.channel_controls[2]["start"].get(driver.state) == 5e6

def test_set_arguments_put_the_value_before_the_channel(qt_app, log):
	widget, _ = _panel(log)
	c = widget.channel_controls[1]

	assert c["start"].set_args(2e6) == (2e6, 1)
	assert c["power"].set_args(-10.0) == (-10.0, 1)
	assert c["points"].set_args(401.0) == (401, 1)  # points go to the instrument as an int
	assert c["cal"].set_args(True) == (True, 1)

def test_measure_requests_each_trace_by_name(qt_app, log):
	widget, driver = _panel(log)
	sent = []
	widget.bridge.request = lambda method, *a: sent.append((method, a))

	widget._measure_traces()

	assert sent == [("get_trace_data", ("dummy_trace_1",))]

def test_captured_sweep_is_cached_and_plotted_as_db_and_degrees(qt_app, log):
	widget, driver = _panel(log)
	x = [1e9, 2e9, 3e9]
	y = [0.1+0j, 0.01+0j, 1j]

	widget._on_command_result("get_trace_data", ("dummy_trace_1",), True, {"x": x, "y": y})

	assert "dummy_trace_1" in widget._data_cache
	line = widget.ax_mag.lines[0]
	assert list(line.get_ydata()) == pytest.approx([-20, -40, 0])
	assert list(widget.ax_phase.lines[0].get_ydata()) == pytest.approx([0, 0, 90])
	assert "S21" in widget.ax_mag.get_legend().get_texts()[0].get_text()

def test_failed_or_foreign_results_are_ignored(qt_app, log):
	widget, _ = _panel(log)

	widget._on_command_result("get_trace_data", ("dummy_trace_1",), False, None)
	widget._on_command_result("get_rf_enable", (), True, True)
	widget._on_command_result("get_trace_data", ("dummy_trace_1",), True, None)

	assert widget._data_cache == {}

def test_cache_drops_traces_that_no_longer_exist(qt_app, log):
	widget, driver = _panel(log)
	widget._on_command_result("get_trace_data", ("gone",), True, {"x": [1.0], "y": [1+0j]})
	assert "gone" in widget._data_cache

	widget.on_state_changed(driver.state)

	assert "gone" not in widget._data_cache

def test_db_conversion_survives_a_zero_sample():
	from constellation.instrument_control.vector_network_analyzer.vector_network_analyzer_gui import sparam_to_db

	assert np.isfinite(sparam_to_db([0j])).all()

def test_port_power_boxes_follow_the_ports_the_driver_reports(qt_app, log):
	widget, driver = _panel(log)

	assert sorted(widget.channel_controls[1]["ports"]) == [1, 2]
	box = widget.channel_controls[1]["ports"][2]
	assert box.set_args(-30.0) == (-30.0, 1, 2)   # value, channel, port
	assert widget.channel_controls[1]["power"].set_args(-30.0) == (-30.0, 1)  # global: no port

	driver.state.channels[1].ports[3] = type(driver.state.channels[1].ports[1])(log=log)
	widget.on_state_changed(driver.state)
	assert sorted(widget.channel_controls[1]["ports"]) == [1, 2, 3]
	assert widget.channel_controls[1]["ports"][3].get(driver.state) is None  # never read: not invented
