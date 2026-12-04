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
		self.add_param("measurement") # For example: BasicVectorNetworkAnalyzerState.MEAS_S11
		self.add_param("format") # For example: BasicVectorNetworkAnalyzerState.FORM_LOG_MAG
		
		self.add_param("data", is_data=True, value={"freq_Hz":[], "meas_dB":[]})

class VNAChannelState(InstrumentState):
	""" Describes the state of one VNA channel.
	"""
	
	__state_fields__ = ("enabled", "freq_start", "freq_end", "res_bw", "cal_enabled", "num_points", "power")
	
	def __init__(self, log:plf.LogPile=None):
		super().__init__(log)
		
		self.add_param("enabled", unit="bool", value=False)
		
		self.add_param("freq_start", unit="Hz")
		self.add_param("freq_end", unit="Hz")
		self.add_param("res_bw", unit="Hz")
		self.add_param("cal_enabled", unit="bool")
		
		self.add_param("num_points", unit="")
		self.add_param("power", unit="dBm")


class BasicVectorNetworkAnalyzerState(InstrumentState):
	
	__state_fields__ = ("first_channel", "num_channels", "first_trace", "num_traces", "rf_enable", "channels", "traces")
	
	def __init__(self, first_channel:int, num_channels:int, first_trace:int, num_traces:int, log:plf.LogPile=None):
		super().__init__(log)
		
		self.add_param("first_channel", unit="1", value=first_channel)
		self.add_param("num_channels", unit="1", value=num_channels)
		self.add_param("first_trace", unit="1", value=first_trace)
		self.add_param("num_traces", unit="1", value=num_traces)
		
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

class BasicVectorNetworkAnalyzerCtg(Driver):
	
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
		_state = BasicVectorNetworkAnalyzerState(first_channel, max_channels, first_trace, max_traces, log=log)
		super().__init__(address, log, relay=relay, state=_state, expected_idn=expected_idn, first_channel_num=first_channel, first_trace_num=first_trace, **kwargs)
		
		self.max_channels = max_channels
		self.max_traces = max_traces # This is per-channel
		
		if self.dummy:
			self.init_dummy_state()
	
	def modify_state(self, query_func:callable, params:tuple, value, indices:tuple=None, fragment:str=None):
		''' Creates the channel state object on first use, then defers to Driver.modify_state().

		Channel state is built lazily (see BasicVectorNetworkAnalyzerState), and nothing
		guarantees refresh_channels_and_traces() ran before the first get_*/set_* on a real
		instrument. Without this, `get_freq_start(1)` read the value fine and then failed to
		store it with "channels index 1 is not populated". A channel the caller addresses
		directly is by definition one they expect to exist, so it is created on demand.
		Indices outside the instrument's channel range are left alone to fail as before. '''

		if params and params[0] == self.CHANNELS and indices and indices[0] is not None:
			ch = indices[0]
			in_range = self.first_channel <= ch < self.first_channel + self.max_channels
			if in_range and not self.state.channels.idx_is_populated(ch):
				self.state.channels[ch] = VNAChannelState(log=self.log)

		return super().modify_state(query_func, params, value, indices=indices, fragment=fragment)

	def init_dummy_state(self) -> None:
		''' Seeds a plausible starting state so dummy mode has something to read back.
		
		Since modify_state() became the single dummy dispatch point, a dummy getter returns
		whatever is tracked in state - so a category that never seeds its state returns None from
		every getter and the dummy instrument can't exercise anything downstream. The VNA had no
		init_dummy_state() at all.
		
		Note the extra step this category needs: unlike the oscilloscope, VNA channels and traces
		are created lazily (a VNA can have hundreds, and pre-allocating them all would make the
		state dict enormous - see the note in BasicVectorNetworkAnalyzerState). So the first
		channel object has to be constructed here before anything can be written into it;
		otherwise every state.set() reports "index is not populated".
		'''
		
		ch = self.first_channel
		
		if not self.state.channels.idx_is_populated(ch):
			self.state.channels[ch] = VNAChannelState(log=self.log)
		
		self.set_freq_start(1e9, channel=ch)
		self.set_freq_end(10e9, channel=ch)
		self.set_num_points(201, channel=ch)
		self.set_power(-10, channel=ch)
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
			trace.measurement = BasicVectorNetworkAnalyzerCtg.MEAS_S21
			trace.format = BasicVectorNetworkAnalyzerCtg.FORM_LOG_MAG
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
	
	def find_trace(self, meas:str, format:str=FORM_LOG_MAG) -> str:
		''' Looks for a trace with the specified measurement and format, and if found,
		returns the trace's name. Returns NOne if no such trace is found.
		'''
		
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
		self.modify_state(self.get_freq_start, ["channels", "freq_start"], f_Hz, indices=[channel])
	
	@abstractmethod
	def get_freq_start(self, channel:int=1):
		return self.modify_state(None, ["channels", "freq_start"], self._super_hint, indices=[channel])
	
	@abstractmethod
	def set_freq_end(self, f_Hz:float, channel:int=1):
		self.modify_state(self.get_freq_end, ["channels", "freq_end"], f_Hz, indices=[channel])
	
	@abstractmethod
	def get_freq_end(self, channel:int=1):
		return self.modify_state(None, ["channels", "freq_end"], self._super_hint, indices=[channel])
	
	@abstractmethod
	def set_power(self, p_dBm:float, channel:int=1):
		self.modify_state(self.get_power, ["channels", "power"], p_dBm, indices=[channel])
	
	@abstractmethod
	def get_power(self, channel:int=1):
		return self.modify_state(None, ["channels", "power"], self._super_hint, indices=[channel])
	
	@abstractmethod
	def set_num_points(self, points:int, channel:int=1):
		self.modify_state(self.get_num_points, ["channels", "num_points"], points, indices=[channel])
	
	@abstractmethod
	def get_num_points(self, channel:int=1):
		return self.modify_state(None, ["channels", "num_points"], self._super_hint, indices=[channel])
	
	@abstractmethod
	def set_res_bandwidth(self, rbw_Hz:float, channel:int=1):
		self.modify_state(self.get_res_bandwidth, ["channels", "res_bw"], rbw_Hz, indices=[channel])
	
	@abstractmethod
	def get_res_bandwidth(self, channel:int=1):
		return self.modify_state(None, ["channels", "res_bw"], self._super_hint, indices=[channel])
	
	@abstractmethod
	def set_cal_enabled(self, enable:bool, channel:int=1):
		self.modify_state(self.get_cal_enabled, ["channels", "cal_enabled"], enable, indices=[channel])
	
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
	def get_trace_data(self, trace_name:str):
		return self.modify_state(None, ["traces", "data"], self._super_hint, indices=[self._get_trace_idx(trace_name)])
	
	@abstractmethod
	def set_rf_enable(self, enable:bool):
		self.modify_state(self.get_rf_enable, ["rf_enable"], enable)
	
	@abstractmethod
	def get_rf_enable(self):
		return self.modify_state(None, ["rf_enable"], self._super_hint)
	
	@abstractmethod
	def set_rf_power(self, power_dBm:float, channel:int=1):
		self.modify_state(self.get_rf_power, ["channels", "power"], power_dBm, indices=[channel])
	
	@abstractmethod
	def get_rf_power(self, channel:int=1):
		return self.modify_state(None, ["channels", "power"], self._super_hint, indices=[channel])
	
	@abstractmethod
	def refresh_channels_and_traces(self):
		pass
	
	def refresh_state(self):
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
	
	__state_fields__ = ("trace_name", "enabled", "mode", "stimulus", "time_start", "time_stop", "window", "edge_time")
	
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

class VNATDRMixinState(InstrumentState):
	
	__state_fields__ = ("traces",)
	
	def __init__(self, log:plf.LogPile=None):
		super().__init__(log=log)
		
		# Created lazily, like the core VNA's traces - an entry appears the first time a TDR
		# setting is touched for a trace. Looked up by trace NAME (see TDRMixin._tdr_slot), not
		# by the core trace index, because the core indices are renumbered by every refresh.
		self.add_param("traces", unit="", value=IndexedList(first_index=1, num_indices=128, validate_type=VNATDRTraceState, log=log))

class TDRMixin:
	''' Time domain reflectometry for VNAs that offer it (typically as a licensed option).
	
	A VNA does TDR by measuring in the frequency domain and inverse-transforming the result,
	so these settings sit *on top of* an ordinary S-parameter trace: enable the transform on a
	trace, pick how the frequency data is windowed and which stimulus to synthesize, and read
	the trace back as a function of time. TDR is normally S11 or S22 in `FORM_REAL`.
	
	Use as `class MyVNA(BasicVectorNetworkAnalyzerCtg, TDRMixin)`. All settings are per trace,
	addressed by the same trace names as `get_trace_data()`.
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
	
	@abstractmethod
	def get_tdr_window(self, trace_name:str):
		return self._tdr_get("window", trace_name)
	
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
			return self._dummy_tdr_data(trace_name)
		
		return self._super_hint
	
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
