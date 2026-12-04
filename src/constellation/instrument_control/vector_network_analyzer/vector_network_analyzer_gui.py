""" Reference GUI for the vector network analyzer category.

Same pattern as the oscilloscope panel (read docs/gui_authoring_guide.md): `Parameter*` controls
in their COMPACT view, a box per channel built lazily from state, and slow data capture kept
manual. Two things are particular to a VNA:

- **Channels appear and disappear while the panel is open.** A scope's channel count is fixed, a
  VNA's is whatever the user has set up on it, and the driver rediscovers it on every poll. So
  channel boxes are built incrementally as they show up in `state.channels`, not once.
- **Trace data is a sweep, not a poll.** `get_trace_data()` is a full binary transfer, so it only
  happens when "Measure Traces" is clicked; the plot shows the last captured sweep of each trace.
  Trace *definitions* (name, measurement, format) arrive with every state update for free.
"""

import numpy as np

from constellation.base import *
from constellation.instrument_control.vector_network_analyzer.vector_network_analyzer_ctg import *
from constellation.ui import *

from PyQt6.QtWidgets import QGridLayout, QHBoxLayout, QVBoxLayout, QLabel, QPushButton, QMessageBox
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QDoubleValidator, QIntValidator

# Display name for each measurement constant, used in plot legends.
MEASUREMENT_LABELS = {
	VectorNetworkAnalyzerCtg.MEAS_S11: "S11",
	VectorNetworkAnalyzerCtg.MEAS_S21: "S21",
	VectorNetworkAnalyzerCtg.MEAS_S12: "S12",
	VectorNetworkAnalyzerCtg.MEAS_S22: "S22",
}

def sparam_to_db(y) -> np.ndarray:
	''' Complex S-parameter samples -> magnitude in dB. A true zero would be -inf and break the
	axis limits, so it is floored at -300 dB. '''

	return 20*np.log10(np.maximum(np.abs(np.asarray(y, dtype=complex)), 1e-15))

def sparam_to_phase_deg(y) -> np.ndarray:
	return np.angle(np.asarray(y, dtype=complex), deg=True)

@register_gui(VectorNetworkAnalyzerCtg)
class VectorNetworkAnalyzerWidget(InstrumentWidget):
	''' One box per channel (sweep range, points, IF bandwidth, power, calibration), an RF/measure
	box set apart, and a magnitude + phase plot of the traces captured by "Measure Traces". '''

	def __init__(self, main_window, bridge:InstrumentBridge, log:plf.LogPile):
		super().__init__(main_window, bridge, log)

		self.channel_controls = {}  # channel_num -> dict of Parameter* controls
		self._channel_panels = {}   # channel_num -> CollapsiblePanel, in channel order
		self._channel_layouts = {}  # channel_num -> (grid layout, first free row), for per-port boxes
		self._trace_labels = {}     # trace name -> legend label, from the latest state
		self._data_cache = {}       # trace name -> last captured {"x": ..., "y": ...}

		bridge.command_result.connect(self._on_command_result)

		# --- RF and measurement actions. RF output is a setting (Parameter*); capturing is an
		# action, so it is a plain button. ---
		self.rf_enable = ParameterToggle(
			bridge, "RF Output", get=lambda s: s.rf_enable, set_method="set_rf_enable",
			on_text="ON", off_text="OFF")
		self.measure_button = QPushButton("Measure Traces")
		self.measure_button.setToolTip("Reads every trace's sweep from the instrument and plots it. "
			"Manual because a full transfer can take a while.")
		self.measure_button.clicked.connect(self._measure_traces)

		self.rf_box = CollapsiblePanel("Measurement")
		rf_layout = QVBoxLayout()
		rf_layout.setContentsMargins(0, 0, 0, 0)
		rf_layout.addWidget(self.rf_enable)
		rf_layout.addWidget(self.measure_button)
		rf_layout.addStretch(1)
		self.rf_box.set_content_layout(rf_layout)

		# --- Channels: filled in by _build_channels() as they appear in state. ---
		self.channels_box = CollapsiblePanel("Channels")
		self.channels_splitter = make_splitter(Qt.Orientation.Horizontal)
		channels_layout = QHBoxLayout()
		channels_layout.setContentsMargins(0, 0, 0, 0)
		channels_layout.addWidget(self.channels_splitter)
		self.channels_box.set_content_layout(channels_layout)

		# --- Plot: magnitude over phase, sharing the frequency axis ---
		self.plot_widget = PlotWidget(main_window, log)
		self.plot_widget.fig1.clf()
		self.ax_mag, self.ax_phase = self.plot_widget.fig1.subplots(2, 1, sharex=True)
		self._redraw_plot()

		self.save_trace_button = QPushButton("Save Trace...")
		self.save_trace_button.clicked.connect(self._save_trace)

		plot_actions = QHBoxLayout()
		plot_actions.setContentsMargins(0, 0, 0, 0)
		plot_actions.addWidget(self.save_trace_button)
		plot_actions.addStretch(1)

		plot_layout = QVBoxLayout()
		plot_layout.setContentsMargins(0, 0, 0, 0)
		plot_layout.addLayout(plot_actions)
		plot_layout.addWidget(self.plot_widget, 1)

		self.trace_box = CollapsiblePanel("Traces")
		self.trace_box.set_content_layout(plot_layout)

		# --- Assembly: same nesting as the oscilloscope panel ---
		self.upper_splitter = make_splitter(Qt.Orientation.Horizontal, self.trace_box, self.rf_box,
			stretch=[4, 1])
		self.body_splitter = make_splitter(Qt.Orientation.Vertical, self.upper_splitter,
			self.channels_box, stretch=[3, 2])

		self.main_layout = QVBoxLayout()
		self.main_layout.addWidget(self.body_splitter, 1)
		self.setLayout(self.main_layout)

	def on_state_changed(self, state):

		self._build_channels(state)
		self._build_ports(state)
		self._update_traces(state)

	def _build_channels(self, state):
		''' Adds a box for each channel in `state` that doesn't have one yet, keeping them in
		channel order. Channels that vanish are left in place: the driver rebuilds its channel
		list on every poll, so a single poll that missed one must not tear its controls down
		(and discard their setpoints). '''

		for ch, _ in state.channels.populated_items():

			if ch in self._channel_panels:
				continue

			group = CollapsiblePanel(f"Channel {ch}", fold=Qt.Orientation.Horizontal)
			layout = QGridLayout()
			layout.setContentsMargins(0, 0, 0, 0)

			# Bind `ch` as a default argument: these lambdas are built in a loop.
			f_start = ParameterBox(
				self.bridge, "Start", get=(lambda s, ch=ch: s.channels[ch].freq_start),
				set_method="set_freq_start", set_args=(lambda v, ch=ch: (v, ch)), get_args=(ch,),
				validator=QDoubleValidator(), unit="Hz", abs_tolerance=1.0, prefixes=("", "k", "M", "G"))
			f_end = ParameterBox(
				self.bridge, "Stop", get=(lambda s, ch=ch: s.channels[ch].freq_end),
				set_method="set_freq_end", set_args=(lambda v, ch=ch: (v, ch)), get_args=(ch,),
				validator=QDoubleValidator(), unit="Hz", abs_tolerance=1.0, prefixes=("", "k", "M", "G"))
			points = ParameterBox(
				self.bridge, "Points", get=(lambda s, ch=ch: s.channels[ch].num_points),
				set_method="set_num_points", set_args=(lambda v, ch=ch: (int(v), ch)), get_args=(ch,),
				validator=QIntValidator(), abs_tolerance=0.5)
			ifbw = ParameterBox(
				self.bridge, "IF BW", get=(lambda s, ch=ch: s.channels[ch].res_bw),
				set_method="set_res_bandwidth", set_args=(lambda v, ch=ch: (v, ch)), get_args=(ch,),
				validator=QDoubleValidator(), unit="Hz", abs_tolerance=1.0, prefixes=("", "k"))
			power = ParameterBox(
				self.bridge, "Power", get=(lambda s, ch=ch: s.channels[ch].power),
				set_method="set_rf_power", set_args=(lambda v, ch=ch: (v, ch)), get_args=(ch,),
				validator=QDoubleValidator(), unit="dBm", abs_tolerance=0.05)
			# Setting Power here is the global setting, which also re-couples the ports. Per-port
			# boxes are added below the controls as the driver reports the ports.
			couple = ParameterToggle(
				self.bridge, "Couple ports", get=(lambda s, ch=ch: s.channels[ch].couple_port_power),
				set_method="set_couple_port_power", set_args=(lambda v, ch=ch: (v, ch)), get_args=(ch,),
				on_text="COUPLED", off_text="PER PORT")
			cal = ParameterToggle(
				self.bridge, "Calibration", get=(lambda s, ch=ch: s.channels[ch].cal_enabled),
				set_method="set_cal_enabled", set_args=(lambda v, ch=ch: (v, ch)), get_args=(ch,),
				on_text="ON", off_text="OFF")

			controls = (f_start, f_end, points, ifbw, power, couple, cal)
			for row, control in enumerate(controls):
				layout.addWidget(control, row, 0)

			layout.setColumnStretch(1, 1)
			layout.setRowStretch(100, 1) # slack goes below the port boxes, wherever they end up
			group.set_content_layout(layout)

			self._channel_panels[ch] = group
			self._channel_layouts[ch] = (layout, len(controls))
			self.channel_controls[ch] = {"start": f_start, "stop": f_end, "points": points,
				"ifbw": ifbw, "power": power, "couple": couple, "cal": cal, "ports": {}}

			# Channels are built in whatever order they show up; keep the strip sorted.
			position = sum(1 for other in self._channel_panels if other < ch)
			self.channels_splitter.insertWidget(position, group)

	def _build_ports(self, state):
		''' Adds a power box for each test port the driver has reported for each channel. They
		appear on demand because the port list is filled lazily, like the channels. '''

		for ch, channel_state in state.channels.populated_items():

			if ch not in self._channel_layouts:
				continue

			layout, first_row = self._channel_layouts[ch]
			built = self.channel_controls[ch]["ports"]

			for port, _ in channel_state.ports.populated_items():

				if port in built:
					continue

				box = ParameterBox(
					self.bridge, f"Port {port}", get=(lambda s, ch=ch, port=port: s.channels[ch].ports[port].power),
					set_method="set_rf_power", set_args=(lambda v, ch=ch, port=port: (v, ch, port)), get_args=(ch, port),
					validator=QDoubleValidator(), unit="dBm", abs_tolerance=0.05)
				layout.addWidget(box, first_row + port, 0)
				built[port] = box

	def _update_traces(self, state):
		''' Remembers each trace's legend label and drops cached sweeps of traces that no longer
		exist. Trace names come from state, never from a driver attribute. '''

		labels = {}
		for trace in state.traces:
			if trace.id_str is None:
				continue
			meas = MEASUREMENT_LABELS.get(trace.measurement, str(trace.measurement or "?"))
			labels[trace.id_str] = f"{trace.id_str} ({meas})"

		self._trace_labels = labels

		stale = [name for name in self._data_cache if name not in labels]
		for name in stale:
			del self._data_cache[name]
		if stale:
			self._redraw_plot()

	def _measure_traces(self):
		''' One get_trace_data request per trace. Manual, like the scope's "Capture Waveforms". '''

		for name in self._trace_labels:
			self.bridge.request("get_trace_data", name)

	def _on_command_result(self, method_name, args, success, result):

		if method_name != "get_trace_data" or not success:
			return

		name = args[0] if args else None
		if name is None or not isinstance(result, dict) or result.get("y") is None:
			return

		self._data_cache[name] = result
		self._redraw_plot()

	def _redraw_plot(self):

		for ax in (self.ax_mag, self.ax_phase):
			ax.cla()
			ax.grid(True)

		for name, data in self._data_cache.items():
			x = np.asarray(data["x"], dtype=float)
			label = self._trace_labels.get(name, name)
			self.ax_mag.plot(x/1e9, sparam_to_db(data["y"]), label=label)
			self.ax_phase.plot(x/1e9, sparam_to_phase_deg(data["y"]), label=label)

		self.ax_mag.set_ylabel("Magnitude [dB]")
		self.ax_phase.set_ylabel("Phase [deg]")
		self.ax_phase.set_xlabel("Frequency [GHz]")
		if self._data_cache:
			self.ax_mag.legend()

		self.plot_widget.fig1.tight_layout()
		self.plot_widget.fig1.canvas.draw_idle()

	def _traces(self) -> list:
		''' Captured sweeps as generic Trace records for the export dialog: magnitude and phase
		as separate traces, since a complex value fits neither a column nor a plot. '''

		traces = []

		for name, data in self._data_cache.items():
			label = self._trace_labels.get(name, name)
			x = data["x"]
			traces.append(Trace(f"{label} magnitude", x, sparam_to_db(data["y"]), x_unit="Hz", y_unit="dB",
				metadata={"trace": name}))
			traces.append(Trace(f"{label} phase", x, sparam_to_phase_deg(data["y"]), x_unit="Hz", y_unit="deg",
				metadata={"trace": name}))

		return traces

	def _save_trace(self):

		traces = self._traces()

		if not traces:
			QMessageBox.information(self, "Nothing to save",
				"No traces have been measured yet - use \"Measure Traces\" first.")
			return

		dialog = SaveTraceDialog(traces, figure=self.plot_widget.fig1,
			metadata={"instrument": getattr(self, "panel_title", "vector network analyzer"),
				"description": "Captured with Constellation"},
			parent=self, log=self.log)

		dialog.exec()
