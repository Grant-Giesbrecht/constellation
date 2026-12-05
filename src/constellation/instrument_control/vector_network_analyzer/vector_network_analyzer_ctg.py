from constellation.base import *
import math
from stardust.units import lin_to_dB

def plot_vna_mag(data:dict, label:str=""):
	''' Helper function to plot the data output from a VNA get_trace_data() call.
	
	Args:
		data (dict): VNA trace data to plot
		label (str): Optional label for data
	
	Returns:
		None
	'''
	plt.plot(np.array(data['x'])/1e9, lin_to_dB(np.abs(data['y'])), label=label)
	
	plt.grid(True)
	plt.xlabel("Frequency [GHz]")
	plt.ylabel("S-Parameters [dB]")

def plot_vna_phase(data:dict, label:str=""):
	''' Helper function to plot the data output from a VNA get_trace_data() call.
	
	Args:
		data (dict): VNA trace data to plot
		label (str): Optional label for data
	
	Returns:
		None
	'''
	plt.plot(np.array(data['x'])/1e9, (np.angle(data['y'], deg=True)), label=label)
	
	plt.grid(True)
	plt.xlabel("Frequency [GHz]")
	plt.ylabel("Angle (def)")

class VNATraceState(InstrumentState):
	""" Class used to represent a trace that is active on the VNA.
	"""
	
	__state_fields__ = ("enabled", "id_str", "measurement", "format", "data")
	
	def __init__(self, log:plf.LogPile=None):
		super().__init__(log)
		
		self.add_param("enabled", unit="bool", value=False)
		
		self.add_param("id_str") # Trace name, per the instrument. This is used in many instruments' SCPI commands to determine which trace is being referred to.
		self.add_param("measurement") # For example: VectorNetworkAnalyzerState.MEAS_S11
		self.add_param("format") # For example: VectorNetworkAnalyzerState.FORM_LOG_MAG
		
		self.add_param("data", is_data=True, value={"freq_Hz":[], "meas_dB":[]})

class VNAPortState(InstrumentState):
	""" Source power of one test port within a channel. Only meaningful while the channel's ports
	are decoupled; while coupled every port simply follows the channel power. """
	
	__state_fields__ = ("power",)
	
	def __init__(self, log:plf.LogPile=None):
		super().__init__(log)
		
		self.add_param("power", unit="dBm")

class VNAChannelState(InstrumentState):
	""" Describes the state of one VNA channel.
	"""
	
	# The most test ports any VNA this category covers is expected to have. It only sizes the
	# lazily-filled `ports` list; the instrument's real count is VectorNetworkAnalyzerState.num_ports.
	MAX_PORTS = 16
	
	__state_fields__ = ("enabled", "freq_start", "freq_end", "res_bw", "cal_enabled", "num_points", "power", "couple_port_power", "ports")
	
	def __init__(self, log:plf.LogPile=None):
		super().__init__(log)
		
		self.add_param("enabled", unit="bool", value=False)
		
		self.add_param("freq_start", unit="Hz")
		self.add_param("freq_end", unit="Hz")
		self.add_param("res_bw", unit="Hz")
		self.add_param("cal_enabled", unit="bool")
		
		self.add_param("num_points", unit="")
		
		# Channel (global) source power. While `couple_port_power` is True this is every port's power.
		self.add_param("power", unit="dBm")
		self.add_param("couple_port_power", unit="bool")
		
		# Per-port power, filled in lazily as ports are read or set (see VNAPortState)
		self.add_param("ports", unit="", value=IndexedList(1, self.MAX_PORTS, validate_type=VNAPortState, log=log))


class VectorNetworkAnalyzerState(InstrumentState):
	
	__state_fields__ = ("first_channel", "num_channels", "first_trace", "num_traces", "num_ports", "rf_enable", "channels", "traces")
	
	def __init__(self, first_channel:int, num_channels:int, first_trace:int, num_traces:int, log:plf.LogPile=None):
		super().__init__(log)
		
		self.add_param("first_channel", unit="1", value=first_channel)
		self.add_param("num_channels", unit="1", value=num_channels)
		self.add_param("first_trace", unit="1", value=first_trace)
		self.add_param("num_traces", unit="1", value=num_traces)
		self.add_param("num_ports", unit="1") # Test ports the instrument has; read with get_num_ports()
		
		self.add_param("rf_enable", unit="bool")
		self.add_param("channels", unit="", value=IndexedList(self.first_channel, self.num_channels, validate_type=VNAChannelState, log=log))
		self.add_param("traces", unit="", value=IndexedList(self.first_trace, self.num_traces, validate_type=VNATraceState, log=log))
		
		
		
		#NOTE: Unlike the oscilloscope state object, which immediately creates
		# all channel objects, this will dynamically create more as needed. This is to prevent the
		# state dict from getting massive (max possible size) when only a few traces or channels
		# are needed. THis is particularly important due to the large number of channels and traces
		# permitted for VNAs.
		
		# # Initialize channels
		# for ch in self.channels.get_range():
		# 	self.channels[ch] = VNAChannelState(log=log)
		
		# # Initialize traces
		# for tr in self.traces.get_range():
		# 	self.traces[tr] = VNATraceState(log=log)

class VectorNetworkAnalyzerCtg(Driver):
	
	# Measurement options
	MEAS_S11 = "meas-s11"
	MEAS_S21 = "meas-s21"
	MEAS_S12 = "meas-s12"
	MEAS_S22 = "meas-s22"
	
	FORM_LOG_MAG = "form-log-mag"
	FORM_PHASE = "form-phase"
	FORM_SMITH = "form-smith"
	FORM_POLAR = "form-polar"
	FORM_SWR = "form-SWR"
	FORM_LIN_MAG = "form-lin-mag"
	FORM_REAL = "form-real"
	FORM_IMAG = "form-imag"
	FORM_SMITH_INV = "form-smith-inv" # Normalized admittance smith chart
	FORM_PHASE_UW = "form-phase-uw" # Unwrapped phase from start of sweep
	FORM_OTHER = "form-other"
	
	# Sweep types
	SWEEP_CONTINUOUS = "sweep-continuous"
	SWEEP_SINGLE = "sweep-single"
	SWEEP_OFF = "sweep-off"
	
	# State parameters
	CHANNELS = "channels"
	RF_ENABLE = "rf-enable[bool]"
	TRACES = "traces"
	
	def __init__(self, address:str, log:plf.LogPile, max_channels:int=24, max_traces:int=16, expected_idn:str="", first_channel:int=1, first_trace:int=1, relay:CommandRelay=None, **kwargs):
		_state = VectorNetworkAnalyzerState(first_channel, max_channels, first_trace, max_traces, log=log)
		super().__init__(address, log, relay=relay, state=_state, expected_idn=expected_idn, first_channel_num=first_channel, first_trace_num=first_trace, **kwargs)
		
		self.max_channels = max_channels
		self.max_traces = max_traces # This is per-channel
		
		if self.dummy:
			self.init_dummy_state()
	
	def modify_state(self, query_func:callable, params:tuple, value, indices:tuple=None, fragment:str=None):
		''' Creates the channel state object on first use, then defers to Driver.modify_state().

		Channel state is built lazily (see VectorNetworkAnalyzerState), and nothing
		guarantees refresh_channels_and_traces() ran before the first get_*/set_* on a real
		instrument. Without this, `get_freq_start(1)` read the value fine and then failed to
		store it with "channels index 1 is not populated". A channel (or port) the caller
		addresses directly is by definition one they expect to exist, so it is created on demand.
		Indices outside the instrument's channel range are left alone to fail as before. '''

		if params and params[0] == self.CHANNELS and indices and indices[0] is not None:
			ch = indices[0]
			in_range = self.first_channel <= ch < self.first_channel + self.max_channels
			if in_range and not self.state.channels.idx_is_populated(ch):
				self.state.channels[ch] = VNAChannelState(log=self.log)
			
			# Same for a port within the channel (["channels", "ports", ...] with indices [ch, port])
			if in_range and len(params) > 1 and params[1] == "ports" and len(indices) > 1 and indices[1] is not None:
				ports = self.state.channels[ch].ports
				if 1 <= indices[1] <= VNAChannelState.MAX_PORTS and not ports.idx_is_populated(indices[1]):
					ports[indices[1]] = VNAPortState(log=self.log)
		
		return super().modify_state(query_func, params, value, indices=indices, fragment=fragment)

	def init_dummy_state(self) -> None:
		''' Seeds a plausible starting state so dummy mode has something to read back.
		
		Since modify_state() became the single dummy dispatch point, a dummy getter returns
		whatever is tracked in state - so a category that never seeds its state returns None from
		every getter and the dummy instrument can't exercise anything downstream. The VNA had no
		init_dummy_state() at all.
		
		Note the extra step this category needs: unlike the oscilloscope, VNA channels and traces
		are created lazily (a VNA can have hundreds, and pre-allocating them all would make the
		state dict enormous - see the note in VectorNetworkAnalyzerState). So the first
		channel object has to be constructed here before anything can be written into it;
		otherwise every state.set() reports "index is not populated".
		'''
		
		ch = self.first_channel
		
		if not self.state.channels.idx_is_populated(ch):
			self.state.channels[ch] = VNAChannelState(log=self.log)
		
		self.set_freq_start(1e9, channel=ch)
		self.set_freq_end(10e9, channel=ch)
		self.set_num_points(201, channel=ch)
		
		# Two ports, coupled at the channel power. The ports are created first so that the
		# global set below has something to propagate the power to.
		self.state.set(["num_ports"], 2)
		for port in (1, 2):
			self.state.channels[ch].ports[port] = VNAPortState(log=self.log)
		self.set_rf_power(-10, channel=ch)
		self.set_res_bandwidth(1e3, channel=ch)
		self.set_cal_enabled(False, channel=ch)
		self.set_rf_enable(True)
		
		self.state.channels[ch].enabled = True
		
		# One trace, so get_trace_data() has somewhere to land.
		tr = self.first_trace
		if not self.state.traces.idx_is_populated(tr):
			trace = VNATraceState(log=self.log)
			trace.enabled = True
			trace.id_str = f"dummy_trace_{tr}"
			trace.measurement = VectorNetworkAnalyzerCtg.MEAS_S21
			trace.format = VectorNetworkAnalyzerCtg.FORM_LOG_MAG
			self.state.traces[tr] = trace
		
		self.remake_dummy_traces()
	
	def remake_dummy_traces(self) -> None:
		''' Regenerates synthetic S-parameter data for every populated trace, consistent with
		the current dummy state.
		
		Unlike the settings above this IS invented data - a trace is a measurement, and there is
		nothing in state to read it back from. Values are complex (a VNA measures magnitude and
		phase), matching what `plot_vna_mag`/`plot_vna_phase` expect of `data['y']`.
		
		Returns:
			None
		'''
		
		ch = self.first_channel
		
		f_start = self.state.get(["channels", "freq_start"], indices=[ch])
		f_end = self.state.get(["channels", "freq_end"], indices=[ch])
		npoints = self.state.get(["channels", "num_points"], indices=[ch])
		
		# A partially-seeded state shouldn't crash the synthesis.
		if f_start is None:
			f_start = 1e9
		if f_end is None or f_end <= f_start:
			f_end = f_start + 9e9
		if not npoints or npoints < 2:
			npoints = 201
		
		freqs = np.linspace(f_start, f_end, int(npoints))
		
		# A single-pole lowpass-ish response with linear phase - enough structure that magnitude
		# and phase plots both show something, without pretending to model a real device.
		f_corner = f_start + (f_end - f_start) * 0.4
		response = 1.0 / (1.0 + 1j*(freqs/f_corner))
		response = response * np.exp(-1j * 2 * np.pi * freqs * 1e-9)
		
		for tr_idx, trace in self.state.traces.populated_items():
			trace.data = {
				"x": [float(f) for f in freqs],
				"y": [complex(v) for v in response],
				"x_units": "Hz",
				"y_units": "lin-mag",
			}
	
	def dummy_responder(self, func_name:str, *args, **kwargs):
		''' Supplies SYNTHETIC dummy values only - see Oscilloscope.dummy_responder. Plain
		set_*/get_* methods are handled generically by modify_state() and need no case here.
		'''
		
		# Put everything in a try-catch in case arguments are missing or similar
		try:
			
			match func_name:
				case "get_trace_data":
					self.remake_dummy_traces()
					trace_name = args[0] if len(args) > 0 else kwargs.get("trace_name", None)
					idx = self._get_trace_idx(trace_name) if trace_name is not None else self.first_trace
					rval = self.state.get(["traces", "data"], indices=[idx])
				case _:
					return super().dummy_responder(func_name, *args, **kwargs)
			
			self.debug(f"Dummy responder sending >{protect_str(rval)}< to synthetic function (>{func_name}<).")
			return rval
		except Exception as e:
			self.error(f"Failed to respond to dummy instruction. ({e})")
			return None
	
	# True while a discovery started by _ensure_traces_discovered() is running, so the lookups the
	# refresh itself makes can't start another.
	_discovering = False
	
	def _ensure_traces_discovered(self) -> bool:
		''' Looks the instrument's channels and traces up if none are known yet, so that a first
		call on a trace works without a refresh_state() beforehand. refresh_state() is a convenience
		for re-reading everything, not a prerequisite for using the instrument.
		
		Traces appear in state only through refresh_channels_and_traces(), so "no traces in state"
		means discovery hasn't happened. Called by each driver where a trace lookup would otherwise
		fail; does nothing in dummy mode, which seeds its own trace, or if traces are already known
		(an unknown NAME is then a real error, not a stale state).
		
		Returns:
			bool: True if a discovery ran now.
		'''
		
		if self.dummy or self._discovering:
			return False
		
		if any(True for _ in self.state.traces):
			return False
		
		self._discovering = True
		try:
			self.debug("No traces known yet - discovering channels and traces.")
			self.refresh_channels_and_traces()
		finally:
			self._discovering = False
		
		return True
	
	def find_trace(self, meas:str, format:str=FORM_LOG_MAG) -> str:
		''' Looks for a trace with the specified measurement and format, and if found,
		returns the trace's name. Returns NOne if no such trace is found.
		'''
		
		self._ensure_traces_discovered()
		
		for tr in self.state.traces:
			if (tr.measurement == meas) and (tr.format == format):
				return tr.id_str
		
		return None
	
	@abstractmethod
	def _get_trace_idx(self, trace_name:str) -> int:
		pass
	
	@abstractmethod
	def valid_trace_name(self, name:str):
		pass
	
	@abstractmethod
	def set_freq_start(self, f_Hz:float, channel:int=1):
		self.modify_state(lambda: self.get_freq_start(channel), ["channels", "freq_start"], f_Hz, indices=[channel])
	
	@abstractmethod
	def get_freq_start(self, channel:int=1):
		return self.modify_state(None, ["channels", "freq_start"], self._super_hint, indices=[channel])
	
	@abstractmethod
	def set_freq_end(self, f_Hz:float, channel:int=1):
		self.modify_state(lambda: self.get_freq_end(channel), ["channels", "freq_end"], f_Hz, indices=[channel])
	
	@abstractmethod
	def get_freq_end(self, channel:int=1):
		return self.modify_state(None, ["channels", "freq_end"], self._super_hint, indices=[channel])
	
	@abstractmethod
	def set_num_points(self, points:int, channel:int=1):
		self.modify_state(lambda: self.get_num_points(channel), ["channels", "num_points"], points, indices=[channel])
	
	@abstractmethod
	def get_num_points(self, channel:int=1):
		return self.modify_state(None, ["channels", "num_points"], self._super_hint, indices=[channel])
	
	@abstractmethod
	def set_res_bandwidth(self, rbw_Hz:float, channel:int=1):
		self.modify_state(lambda: self.get_res_bandwidth(channel), ["channels", "res_bw"], rbw_Hz, indices=[channel])
	
	@abstractmethod
	def get_res_bandwidth(self, channel:int=1):
		return self.modify_state(None, ["channels", "res_bw"], self._super_hint, indices=[channel])
	
	@abstractmethod
	def set_cal_enabled(self, enable:bool, channel:int=1):
		self.modify_state(lambda: self.get_cal_enabled(channel), ["channels", "cal_enabled"], enable, indices=[channel])
	
	@abstractmethod
	def get_cal_enabled(self, channel:int=1):
		return self.modify_state(None, ["channels", "cal_enabled"], self._super_hint, indices=[channel])
	
	@abstractmethod
	def clear_traces(self):
		self.state.traces.clear()
	
	@abstractmethod
	def add_trace(self, channel:int, trace_name:str, measurement:str) -> bool:
		''' Returns trace number '''
		pass
		#TODO: Add to state tracking somehow
	
	@abstractmethod
	@enabledummy
	def get_trace_data(self, trace_name:str=None):
		# No such trace, or the driver's read failed: there is nothing to record. Going on would
		# try to write into state at index None and log a second, misleading error on top of
		# the driver's real one (and, for a failed read, overwrite the last good sweep with None).
		idx = self._get_trace_idx(trace_name)
		if idx is None or self._super_hint is None:
			return None
		
		return self.modify_state(None, ["traces", "data"], self._super_hint, indices=[idx])
	
	@abstractmethod
	def set_rf_enable(self, enable:bool):
		self.modify_state(self.get_rf_enable, ["rf_enable"], enable)
	
	@abstractmethod
	def get_rf_enable(self):
		return self.modify_state(None, ["rf_enable"], self._super_hint)
	
	def _parse_int(self, response:str):
		''' Integer out of a reply, tolerating the "+1.0E+0" form. None if unparsable. '''
		try:
			return int(float(response.strip()))
		except (ValueError, AttributeError):
			return None

	@abstractmethod
	def get_num_ports(self):
		''' Number of test ports the instrument has. Needed to enumerate per-port power. '''
		return self.modify_state(None, ["num_ports"], self._super_hint)
	
	@abstractmethod
	def set_rf_power(self, power_dBm:float, channel:int=1, port:int=None):
		''' Sets the RF source power, in dBm.
		
		`port=None` (default) is the GLOBAL setting: the channel's power, applied to every test
		port, and it turns port-power coupling back on (see set_couple_port_power()). `port=n` sets
		only that port's power and turns coupling off for the channel, leaving the other ports
		where they were.
		
		Power is a property of the channel, so it is shared by every trace on it.
		'''
		
		if port is None:
			self.modify_state(lambda: self.get_rf_power(channel), ["channels", "power"], power_dBm, indices=[channel])
			
			# A global set re-couples the ports, so every port now sits at the channel power.
			self.modify_state(lambda: self.get_couple_port_power(channel), ["channels", "couple_port_power"], True, indices=[channel])
			self._sync_known_ports(channel, power_dBm)
		else:
			self.modify_state(lambda: self.get_rf_power(channel, port), ["channels", "ports", "power"], power_dBm, indices=[channel, port])
			self.modify_state(lambda: self.get_couple_port_power(channel), ["channels", "couple_port_power"], False, indices=[channel])
	
	@abstractmethod
	def get_rf_power(self, channel:int=1, port:int=None):
		''' Reads the RF source power, in dBm: the channel's global power for `port=None`, or the
		power at one test port for `port=n` (which equals the channel power while coupled). '''
		
		if port is None:
			return self.modify_state(None, ["channels", "power"], self._super_hint, indices=[channel])
		return self.modify_state(None, ["channels", "ports", "power"], self._super_hint, indices=[channel, port])
	
	@abstractmethod
	def set_couple_port_power(self, couple:bool, channel:int=1):
		''' Couples or decouples the test ports' source power for a channel.
		
		Coupled (True): every port outputs the channel power, and set_rf_power() with no port
		changes them all together. Enabling it pulls every port back to the channel power.
		Decoupled (False): each port's power can be set on its own with set_rf_power(port=n).
		Setting a single port's power decouples automatically, so this is mainly for re-coupling
		without choosing a new level, or decoupling without changing any level yet.
		'''
		
		self.modify_state(lambda: self.get_couple_port_power(channel), ["channels", "couple_port_power"], couple, indices=[channel])
		
		if couple:
			# Ports snap to the channel power.
			power = self.state.get(["channels", "power"], indices=[channel])
			self._sync_known_ports(channel, power)
	
	@abstractmethod
	def get_couple_port_power(self, channel:int=1):
		''' Whether the channel's test-port powers are coupled (all equal to the channel power). '''
		return self.modify_state(None, ["channels", "couple_port_power"], self._super_hint, indices=[channel])
	
	def _sync_known_ports(self, channel:int, power_dBm:float):
		''' After the ports are coupled, brings every port already tracked in state to the channel
		power: re-read from the instrument, or (dummy mode) set directly. '''
		
		if power_dBm is None or not self.state.channels.idx_is_populated(channel):
			return
		
		for port, _ in self.state.channels[channel].ports.populated_items():
			self.modify_state(lambda port=port: self.get_rf_power(channel, port), ["channels", "ports", "power"], power_dBm, indices=[channel, port])
	
	@abstractmethod
	def refresh_channels_and_traces(self):
		pass
	
	def refresh_state(self):
		self.get_num_ports()
		self.refresh_channels_and_traces()
		self.get_rf_enable()
	
	def apply_state(self, new_state):
		# Skipping - not sure how to handle querying number of traces
		self.warning(f">:qapply_state()< not implemented.")
	

def tdr_time_to_distance(time_s:float, velocity_factor:float=1.0) -> float:
	''' Converts a TDR time-axis value to distance along the line. TDR time is round trip (the
	pulse goes out and the reflection comes back), hence the factor of 2.
	
	Args:
		time_s (float): Time on the TDR axis, in seconds.
		velocity_factor (float): Propagation speed as a fraction of c (e.g. ~0.66 for PTFE coax).
	
	Returns:
		float: Distance to the reflection, in meters.
	'''
	
	return time_s * 299792458.0 * velocity_factor / 2.0

class VNATDRTraceState(InstrumentState):
	""" Time-domain settings for one trace. Time-domain transforms are per trace, not per
	channel, so the same channel can show S11 in frequency domain beside S11 as a TDR step.
	"""
	
	__state_fields__ = ("trace_name", "enabled", "mode", "stimulus", "time_start", "time_stop", "window", "window_beta", "edge_time",
		"gate_enabled", "gate_type", "gate_shape", "gate_start", "gate_stop", "gate_center", "gate_span", "data")
	
	def __init__(self, log:plf.LogPile=None):
		super().__init__(log=log)
		
		self.add_param("trace_name", unit="") # Matches VNATraceState.id_str
		self.add_param("enabled", unit="bool")
		self.add_param("mode", unit="") # e.g. TDRMixin.MODE_LOWPASS
		self.add_param("stimulus", unit="") # e.g. TDRMixin.STIM_STEP
		self.add_param("time_start", unit="s")
		self.add_param("time_stop", unit="s")
		self.add_param("window", unit="") # e.g. TDRMixin.WINDOW_NORMAL
		self.add_param("edge_time", unit="s")
		
		# The window's shape parameter itself. `window` above is only the nearest named preset, so
		# a beta set from the front panel (or by set_tdr_window_beta) would otherwise be lost.
		# Beta, edge_time and the window preset are linked on the hardware: changing one changes
		# the others, so a driver refreshes all three after setting any of them.
		self.add_param("window_beta", unit="")
		
		# Gating: removes everything outside (or, for a notch gate, inside) a window of time
		# from the time-domain data, to isolate one reflection. start/stop and center/span are
		# two descriptions of the same gate and also move together.
		self.add_param("gate_enabled", unit="bool")
		self.add_param("gate_type", unit="") # e.g. TDRMixin.GATE_BANDPASS
		self.add_param("gate_shape", unit="") # e.g. TDRMixin.GATE_SHAPE_NORMAL
		self.add_param("gate_start", unit="s")
		self.add_param("gate_stop", unit="s")
		self.add_param("gate_center", unit="s")
		self.add_param("gate_span", unit="s")
		
		# The last time-domain sweep read with get_tdr_data(), in that method's dict shape
		# ({"x": time_s, "y": ..., "x_units", "y_units"}). Kept apart from VNATraceState.data,
		# which holds the same trace's frequency-domain sweep: one trace can have both.
		self.add_param("data", is_data=True, value={"x": [], "y": []})

class VNATDRMixinState(InstrumentState):
	
	__state_fields__ = ("traces",)
	
	def __init__(self, log:plf.LogPile=None):
		super().__init__(log=log)
		
		# Created lazily, like the core VNA's traces - an entry appears the first time a TDR
		# setting is touched for a trace. Looked up by trace NAME (see TDRMixin._tdr_slot), not
		# by the core trace index, because the core indices are renumbered by every refresh.
		self.add_param("traces", unit="", value=IndexedList(first_index=1, num_indices=128, validate_type=VNATDRTraceState, log=log))

class TDRMixin:
	''' Time domain reflectometry for VNAs that offer it (a licensed option on some models).
	
	A VNA does TDR by measuring in the frequency domain and inverse-transforming the result,
	so these settings sit *on top of* an ordinary S-parameter trace: enable the transform on a
	trace, pick how the frequency data is windowed and which stimulus to synthesize, and read
	the trace back as a function of time. TDR is normally S11 or S22 in `FORM_REAL`.
	
	Use as `class MyVNA(VectorNetworkAnalyzerCtg, TDRMixin)`. All settings are per trace,
	addressed by the same trace names as `get_trace_data()`.
	
	**Signal power is not a TDR setting.** The instrument sweeps frequency and computes the time
	trace from that measurement, so there is no separate TDR stimulus level: the power is the
	channel's source power, `set_rf_power()`, shared by every trace on the channel. Lowering it makes
	the time-domain trace noisier but does not change its scale (a reflection coefficient is a
	ratio, so an open still reads about +1); the IF bandwidth is the other noise control.
	'''
	
	__state_key__ = "tdr"
	__state_fragment__ = VNATDRMixinState
	
	# Transform type. Low-pass needs a harmonic frequency grid (see apply_tdr_lowpass_grid()) and
	# can synthesize a step; band-pass takes any grid and gives an impulse response only.
	MODE_LOWPASS = "tdr-mode-lowpass"
	MODE_BANDPASS = "tdr-mode-bandpass"
	
	# Stimulus to synthesize (low-pass mode only)
	STIM_STEP = "tdr-stim-step"
	STIM_IMPULSE = "tdr-stim-impulse"
	
	# Window applied to the frequency data before transforming, named by how hard it suppresses
	# ringing: MINIMUM is rectangular (sharpest edges, worst ringing), MAXIMUM is the smoothest.
	WINDOW_MINIMUM = "tdr-window-minimum"
	WINDOW_NORMAL = "tdr-window-normal"
	WINDOW_MAXIMUM = "tdr-window-maximum"
	
	# Gate type: BANDPASS keeps what is inside the gate (isolate one reflection), NOTCH removes it
	# (cut one reflection out).
	GATE_BANDPASS = "tdr-gate-bandpass"
	GATE_NOTCH = "tdr-gate-notch"
	
	# Gate edge sharpness, named like the windows: MINIMUM is the sharpest cut-off with the most
	# ringing, MAXIMUM the gentlest.
	GATE_SHAPE_MINIMUM = "tdr-gate-shape-minimum"
	GATE_SHAPE_NORMAL = "tdr-gate-shape-normal"
	GATE_SHAPE_WIDE = "tdr-gate-shape-wide"
	GATE_SHAPE_MAXIMUM = "tdr-gate-shape-maximum"
	
	# What dummy mode reports for the window preset <-> beta relation. Invented, only so a dummy
	# instrument stays self-consistent; real hardware reports its own.
	_DUMMY_WINDOW_BETA = {WINDOW_MINIMUM: 0.0, WINDOW_NORMAL: 6.0, WINDOW_MAXIMUM: 13.0}
	
	def _tdr_fragment(self):
		return self.state.state_fragments[self.__state_key__]
	
	def _tdr_slot(self, trace_name:str):
		''' Index of the trace's entry in the TDR fragment, creating it on first use. Returns None
		(with an error logged) if the trace doesn't exist.
		
		In dummy mode a new entry is seeded with plausible values, since a dummy getter can only
		read back what is tracked. On real hardware it is left empty rather than asserting
		defaults the instrument may not have.
		'''
		
		if self._get_trace_idx(trace_name) is None:
			self.error(f"Cannot access TDR settings. Trace >'{trace_name}'< does not exist.")
			return None
		
		traces = self._tdr_fragment().traces
		
		for idx, entry in traces.populated_items():
			if entry.trace_name == trace_name:
				return idx
		
		idx = traces.first_index
		while traces.idx_is_populated(idx):
			idx += 1
		
		entry = VNATDRTraceState(log=self.log)
		entry.trace_name = trace_name
		if self.dummy:
			entry.enabled = False
			entry.mode = TDRMixin.MODE_LOWPASS
			entry.stimulus = TDRMixin.STIM_STEP
			entry.time_start = 0.0
			entry.time_stop = 10e-9
			entry.window = TDRMixin.WINDOW_NORMAL
			entry.edge_time = 100e-12
			entry.window_beta = TDRMixin._DUMMY_WINDOW_BETA[TDRMixin.WINDOW_NORMAL]
			entry.gate_enabled = False
			entry.gate_type = TDRMixin.GATE_BANDPASS
			entry.gate_shape = TDRMixin.GATE_SHAPE_NORMAL
			entry.gate_start = -10e-9
			entry.gate_stop = 10e-9
			entry.gate_center = 0.0
			entry.gate_span = 20e-9
		traces[idx] = entry
		
		return idx
	
	def _tdr_set(self, getter:callable, field:str, value, trace_name:str):
		''' Shared body of every TDR setter. '''
		
		idx = self._tdr_slot(trace_name)
		if idx is None:
			return
		self.modify_state(lambda: getter(trace_name), ["traces", field], value, indices=[idx], fragment=self.__state_key__)
	
	def _tdr_get(self, field:str, trace_name:str):
		''' Shared body of every TDR getter. '''
		
		idx = self._tdr_slot(trace_name)
		if idx is None:
			return None
		return self.modify_state(None, ["traces", field], self._super_hint, indices=[idx], fragment=self.__state_key__)
	
	def _dummy_link(self, trace_name:str, changed:str):
		''' Dummy mode only: keeps settings the hardware couples consistent after `changed` is
		set - window preset <-> beta, gate start/stop <-> center/span. A real instrument does this
		itself and its driver re-reads the siblings; a dummy one has nothing to re-read. '''
		
		if not self.dummy:
			return
		idx = self._tdr_slot(trace_name)
		if idx is None:
			return
		e = self._tdr_fragment().traces[idx]
		
		if changed == "window" and e.window in self._DUMMY_WINDOW_BETA:
			e.window_beta = self._DUMMY_WINDOW_BETA[e.window]
		elif changed == "window_beta" and e.window_beta is not None:
			e.window = min(self._DUMMY_WINDOW_BETA, key=lambda w: abs(self._DUMMY_WINDOW_BETA[w] - e.window_beta))
		elif changed in ("gate_start", "gate_stop") and None not in (e.gate_start, e.gate_stop):
			e.gate_center = (e.gate_start + e.gate_stop) / 2
			e.gate_span = e.gate_stop - e.gate_start
		elif changed in ("gate_center", "gate_span") and None not in (e.gate_center, e.gate_span):
			e.gate_start = e.gate_center - e.gate_span / 2
			e.gate_stop = e.gate_center + e.gate_span / 2
	
	@abstractmethod
	def set_tdr_enable(self, enable:bool, trace_name:str):
		self._tdr_set(self.get_tdr_enable, "enabled", enable, trace_name)
	
	@abstractmethod
	def get_tdr_enable(self, trace_name:str):
		return self._tdr_get("enabled", trace_name)
	
	@abstractmethod
	def set_tdr_mode(self, mode:str, trace_name:str):
		self._tdr_set(self.get_tdr_mode, "mode", mode, trace_name)
	
	@abstractmethod
	def get_tdr_mode(self, trace_name:str):
		return self._tdr_get("mode", trace_name)
	
	@abstractmethod
	def set_tdr_stimulus(self, stimulus:str, trace_name:str):
		self._tdr_set(self.get_tdr_stimulus, "stimulus", stimulus, trace_name)
	
	@abstractmethod
	def get_tdr_stimulus(self, trace_name:str):
		return self._tdr_get("stimulus", trace_name)
	
	@abstractmethod
	def set_tdr_time_start(self, time_s:float, trace_name:str):
		self._tdr_set(self.get_tdr_time_start, "time_start", time_s, trace_name)
	
	@abstractmethod
	def get_tdr_time_start(self, trace_name:str):
		return self._tdr_get("time_start", trace_name)
	
	@abstractmethod
	def set_tdr_time_stop(self, time_s:float, trace_name:str):
		self._tdr_set(self.get_tdr_time_stop, "time_stop", time_s, trace_name)
	
	@abstractmethod
	def get_tdr_time_stop(self, trace_name:str):
		return self._tdr_get("time_stop", trace_name)
	
	@abstractmethod
	def set_tdr_window(self, window:str, trace_name:str):
		self._tdr_set(self.get_tdr_window, "window", window, trace_name)
		self._dummy_link(trace_name, "window")
	
	@abstractmethod
	def get_tdr_window(self, trace_name:str):
		return self._tdr_get("window", trace_name)
	
	@abstractmethod
	def set_tdr_window_beta(self, beta:float, trace_name:str):
		''' Sets the window's shape parameter directly, for settings between the named presets.
		Larger values give less ringing and a slower edge. The valid range is the instrument's;
		one that clamps will report the value it actually took. Linked to the window preset and
		to edge time. '''
		self._tdr_set(self.get_tdr_window_beta, "window_beta", beta, trace_name)
		self._dummy_link(trace_name, "window_beta")
	
	@abstractmethod
	def get_tdr_window_beta(self, trace_name:str):
		return self._tdr_get("window_beta", trace_name)
	
	@abstractmethod
	def set_tdr_gate_enable(self, enable:bool, trace_name:str):
		self._tdr_set(self.get_tdr_gate_enable, "gate_enabled", enable, trace_name)
	
	@abstractmethod
	def get_tdr_gate_enable(self, trace_name:str):
		return self._tdr_get("gate_enabled", trace_name)
	
	@abstractmethod
	def set_tdr_gate_type(self, gate_type:str, trace_name:str):
		self._tdr_set(self.get_tdr_gate_type, "gate_type", gate_type, trace_name)
	
	@abstractmethod
	def get_tdr_gate_type(self, trace_name:str):
		return self._tdr_get("gate_type", trace_name)
	
	@abstractmethod
	def set_tdr_gate_shape(self, shape:str, trace_name:str):
		self._tdr_set(self.get_tdr_gate_shape, "gate_shape", shape, trace_name)
	
	@abstractmethod
	def get_tdr_gate_shape(self, trace_name:str):
		return self._tdr_get("gate_shape", trace_name)
	
	@abstractmethod
	def set_tdr_gate_start(self, time_s:float, trace_name:str):
		self._tdr_set(self.get_tdr_gate_start, "gate_start", time_s, trace_name)
		self._dummy_link(trace_name, "gate_start")
	
	@abstractmethod
	def get_tdr_gate_start(self, trace_name:str):
		return self._tdr_get("gate_start", trace_name)
	
	@abstractmethod
	def set_tdr_gate_stop(self, time_s:float, trace_name:str):
		self._tdr_set(self.get_tdr_gate_stop, "gate_stop", time_s, trace_name)
		self._dummy_link(trace_name, "gate_stop")
	
	@abstractmethod
	def get_tdr_gate_stop(self, trace_name:str):
		return self._tdr_get("gate_stop", trace_name)
	
	@abstractmethod
	def set_tdr_gate_center(self, time_s:float, trace_name:str):
		self._tdr_set(self.get_tdr_gate_center, "gate_center", time_s, trace_name)
		self._dummy_link(trace_name, "gate_center")
	
	@abstractmethod
	def get_tdr_gate_center(self, trace_name:str):
		return self._tdr_get("gate_center", trace_name)
	
	@abstractmethod
	def set_tdr_gate_span(self, time_s:float, trace_name:str):
		self._tdr_set(self.get_tdr_gate_span, "gate_span", time_s, trace_name)
		self._dummy_link(trace_name, "gate_span")
	
	@abstractmethod
	def get_tdr_gate_span(self, trace_name:str):
		return self._tdr_get("gate_span", trace_name)
	
	@abstractmethod
	def set_tdr_edge_time(self, time_s:float, trace_name:str):
		''' Sets the synthesized stimulus's edge speed: the 10-90% rise time of a step, or the
		width of an impulse, whichever the trace's mode/stimulus currently produces. It is the
		main limit on TDR resolution, and can't be faster than the sweep bandwidth allows. '''
		self._tdr_set(self.get_tdr_edge_time, "edge_time", time_s, trace_name)
	
	@abstractmethod
	def get_tdr_edge_time(self, trace_name:str):
		return self._tdr_get("edge_time", trace_name)
	
	@abstractmethod
	def apply_tdr_lowpass_grid(self, trace_name:str):
		''' Retunes the trace's channel to the harmonic frequency grid low-pass mode requires
		(start = step, stop = N * step). This CHANGES the channel's start/stop frequency and
		point count, so the driver should refresh those afterward. Not a state-tracked
		parameter, just an action. '''
		pass
	
	@abstractmethod
	def get_tdr_data(self, trace_name:str):
		''' Reads a TDR trace as a function of time. Returns the same dict shape as
		get_trace_data(), except x is time:
		
			* x: time (s), round trip - see tdr_time_to_distance()
			* y: the trace as formatted on the instrument. Real-valued; for a TDR step response
			  use FORM_REAL, which reads as reflection coefficient. (Not complex.)
			* x_units: 's'
			* y_units: Units of the current format
		
		Returns None on failure.
		'''
		
		if self.dummy:
			idx = self._tdr_slot(trace_name)
			if idx is None:
				return None
			# Invented data, so it has to be written into state here: modify_state() would read
			# the (empty) tracked value back instead of storing a new one.
			data = self._dummy_tdr_data(trace_name)
			self.state.set(["traces", "data"], data, indices=[idx], fragment=self.__state_key__)
			return data
		
		if self._super_hint is None: # the driver's read failed; don't overwrite the last good sweep
			return None
		idx = self._tdr_slot(trace_name)
		if idx is None:
			return None
		return self.modify_state(None, ["traces", "data"], self._super_hint, indices=[idx], fragment=self.__state_key__)
	
	def _dummy_tdr_data(self, trace_name:str):
		''' Synthesizes a plausible step-response TDR trace from the dummy TDR/channel state: a
		50 ohm line with a short 75 ohm section at 2-4 ns and an open end at 8 ns. Invented data,
		like the VNA's synthetic S-parameters, but it follows the configured time span, point
		count and edge time. '''
		
		erf = np.vectorize(math.erf)
		
		idx = self._tdr_slot(trace_name)
		if idx is None:
			return None
		entry = self._tdr_fragment().traces[idx]
		
		npoints = None
		# Drivers attach .channel to trace state ad hoc (it's not a declared field), and the
		# dummy trace doesn't have one
		ch = getattr(self.state.traces[self._get_trace_idx(trace_name)], 'channel', None)
		if ch is None:
			ch = self.first_channel
		if self.state.channels.idx_is_populated(ch):
			npoints = self.state.get(["channels", "num_points"], indices=[ch])
		if not npoints or npoints < 2:
			npoints = 201
		
		t = np.linspace(entry.time_start, entry.time_stop, int(npoints))
		edge = max(entry.edge_time or 100e-12, 1e-12)
		
		def step(t0):
			return 0.5 * (1 + erf((t - t0) / (0.8 * edge)))
		
		gamma = 0.2*step(2e-9) - 0.2*step(4e-9) + 1.0*step(8e-9)
		
		return {"x": [float(v) for v in t], "y": [float(v) for v in gamma], "x_units": "s", "y_units": "reflection coefficient, unitless"}
