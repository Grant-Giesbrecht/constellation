''' Driver for the Agilent / Keysight E5070B / E5071B ENA network analyzers (and the E5071C).

The SCPI used here follows the "E5070B/E5071B commands" chapter of the programming manual. The
E5071C is not named in that manual but is the same command family, and is the model this driver
is being tested on. Other ENAs (E5072A, and the E5061B/E5063A line) are NOT covered; the E5072A
may well work but nothing here was checked against it.

	E5070B/E5071B Programmer's Guide / SCPI Command Reference (chapter 14).

Where this differs from the R&S ZVA driver it was started from:

- **Traces are numbered, not named.** A ZVA trace is created with a name ('Trc1') and addressed
  by it. On the E5071C a channel just has N traces, `CALC<ch>:PAR<n>`, and nothing to name them
  with. The category API addresses traces by string, so this driver keeps the name -> (channel,
  trace number) table itself (`_trace_addr`). Names given to `add_trace()` are remembered for the
  life of the driver object; traces found on the instrument by `refresh_channels_and_traces()`
  that this driver didn't create are called `Ch<ch>_Tr<n>`.
- **Traces can't be deleted individually**, and a channel always has at least one. `clear_traces()`
  therefore resets every channel to a single trace.
- **Source power is per channel, optionally per port.** The ports are coupled by default
  (`SOUR<ch>:POW:PORT:COUP`), so one level applies to all of them; `set_rf_power(port=n)`
  decouples and sets just that port, and a global `set_rf_power()` re-couples.
- **Time domain / TDR (`TDRMixin`) is the `CALC<ch>:TRAN:TIME` transform** (manual ch. 6,
  "Analysis in Time Domain"). The manual names no option for it, though other Keysight material
  calls it Option 010, so whether a given unit is licensed is unconfirmed; the class always
  inherits the mixin and a unit without it will just error on those commands.
  `has_tdr_option()` checks `*OPT?` as a hint. The separate Enhanced Time Domain Analysis
  (E5071C-TDR) software is NOT covered.
- **Binary transfers go through `Driver.query_binary()`** (and so work over a networked relay),
  not through `relay.inst`.

None of the SCPI below has been checked against hardware yet. In particular the way channel
existence is probed in `refresh_channels_and_traces()` (see there) is a guess.
'''

from constellation.base import *
from constellation.instrument_control.vector_network_analyzer.vector_network_analyzer_ctg import *

# Category constant <-> the token `CALC<ch>:SEL:FORM` uses. The reverse lookup is generated from
# the same table so the setter and the getter cannot drift into different vocabularies. Formats
# the category has no constant for (group delay, the SLIN/SLOG/SCOM Smith variants, PLIN/PLOG)
# read back as FORM_OTHER.
FORMAT_CODES = {
	VectorNetworkAnalyzerCtg.FORM_LOG_MAG: "MLOG",
	VectorNetworkAnalyzerCtg.FORM_PHASE: "PHAS",
	VectorNetworkAnalyzerCtg.FORM_SMITH: "SMIT",
	VectorNetworkAnalyzerCtg.FORM_POLAR: "POL",
	VectorNetworkAnalyzerCtg.FORM_SWR: "SWR",
	VectorNetworkAnalyzerCtg.FORM_LIN_MAG: "MLIN",
	VectorNetworkAnalyzerCtg.FORM_REAL: "REAL",
	VectorNetworkAnalyzerCtg.FORM_IMAG: "IMAG",
	VectorNetworkAnalyzerCtg.FORM_SMITH_INV: "SADM", # Smith chart, admittance
	VectorNetworkAnalyzerCtg.FORM_PHASE_UW: "UPH",
}
FORMAT_CODES_INV = {code: fmt for fmt, code in FORMAT_CODES.items()}

# Only the four S-parameters the category defines. A 4-port E5071C can also measure S13...S44 and
# the like, which the category has no constants for.
MEASUREMENT_CODES = {
	VectorNetworkAnalyzerCtg.MEAS_S11: "S11",
	VectorNetworkAnalyzerCtg.MEAS_S12: "S12",
	VectorNetworkAnalyzerCtg.MEAS_S21: "S21",
	VectorNetworkAnalyzerCtg.MEAS_S22: "S22",
}
MEASUREMENT_CODES_INV = {code: meas for meas, code in MEASUREMENT_CODES.items()}

# Category constants <-> the tokens the `CALC<ch>:TRAN:TIME` commands use.
TDR_MODE_CODES = {TDRMixin.MODE_LOWPASS: "LPAS", TDRMixin.MODE_BANDPASS: "BPAS"}
TDR_MODE_CODES_INV = {code: mode for mode, code in TDR_MODE_CODES.items()}
TDR_STIM_CODES = {TDRMixin.STIM_STEP: "STEP", TDRMixin.STIM_IMPULSE: "IMP"}
TDR_STIM_CODES_INV = {code: stim for stim, code in TDR_STIM_CODES.items()}

# The instrument windows with a Kaiser-Bessel shape, set by its beta parameter (0 - 13). These
# are the three presets the front panel offers; any other beta read back is mapped to the
# nearest of them.
TDR_WINDOW_BETA = {TDRMixin.WINDOW_MINIMUM: 0.0, TDRMixin.WINDOW_NORMAL: 6.0, TDRMixin.WINDOW_MAXIMUM: 13.0}

# Gating (`CALC<ch>:FILT:TIME`, manual p.314-320)
TDR_GATE_TYPE_CODES = {TDRMixin.GATE_BANDPASS: "BPAS", TDRMixin.GATE_NOTCH: "NOTC"}
TDR_GATE_TYPE_CODES_INV = {code: t for t, code in TDR_GATE_TYPE_CODES.items()}
TDR_GATE_SHAPE_CODES = {TDRMixin.GATE_SHAPE_MINIMUM: "MIN", TDRMixin.GATE_SHAPE_NORMAL: "NORM",
	TDRMixin.GATE_SHAPE_WIDE: "WIDE", TDRMixin.GATE_SHAPE_MAXIMUM: "MAX"}
TDR_GATE_SHAPE_CODES_INV = {code: sh for sh, code in TDR_GATE_SHAPE_CODES.items()}

# What the formatted trace means, for the y_units of get_tdr_data()
TDR_FORMAT_UNITS = {"MLOG": "dB", "MLIN": "unitless", "REAL": "unitless", "IMAG": "unitless", "SWR": "unitless", "PHAS": "deg"}

class KeysightE5070(VectorNetworkAnalyzerCtg, TDRMixin):

	MAX_CHANNELS = 9
	MAX_TRACES_PER_CHANNEL = 9

	def __init__(self, address:str, log:plf.LogPile, relay:CommandRelay=None, expected_idn:str="E507", **kwargs):
		''' Args:
			expected_idn (str): Default "E507" matches the E5070B/E5071B/E5071C (and would also let an E5072A through). It is the
				model prefix and not the vendor because the same instrument answers "Agilent
				Technologies,E5071C,..." or "Keysight Technologies,E5071C,..." depending on its
				firmware vintage. Pass your exact model for a stricter check.

		`max_channels`/`max_traces` are not parameters - they are properties of the instrument.
		'''

		# name -> (channel, trace number on that channel). Declared before super().__init__()
		# because dummy mode runs init_dummy_state() from inside it.
		self._trace_addr = {}

		super().__init__(address, log, relay=relay, expected_idn=expected_idn,
			max_channels=self.MAX_CHANNELS, max_traces=self.MAX_CHANNELS*self.MAX_TRACES_PER_CHANNEL, **kwargs)

	def preset(self) -> None:
		''' Presets the instrument. Uses SYST:PRES, which on this instrument also resets the
		display and channel layout; `*RST` does not. '''
		self.write("SYST:PRES")
		self._trace_addr.clear()

	def _get_trace_idx(self, trace_name:str) -> int:
		''' Returns the state index for the requested trace, or None if not found. '''

		self._ensure_traces_discovered()

		for idx, tr in self.state.traces.populated_items():
			if tr.id_str == trace_name:
				return idx

		return None

	def valid_trace_name(self, name:str) -> bool:
		''' The instrument never sees the name, so the only rule is that it can identify a trace:
		a non-empty string. '''

		return isinstance(name, str) and name.strip() != ""

	def _from_format_code(self, code:str) -> str:
		''' Hardware format token -> category format constant (FORM_OTHER if unrecognized). '''

		_code = code.strip().strip('"').upper()
		if _code not in FORMAT_CODES_INV:
			self.debug(f"Format code >{_code}< has no category constant, using FORM_OTHER.")
			return VectorNetworkAnalyzerCtg.FORM_OTHER
		return FORMAT_CODES_INV[_code]

	def _from_meas_code(self, code:str) -> str:
		''' Hardware measurement token -> category measurement constant. Returns None for
		measurements the category can't express (S13, ...), rather than mislabeling them. '''

		_code = code.strip().strip('"').upper()
		if _code not in MEASUREMENT_CODES_INV:
			self.debug(f"Measurement code >{_code}< has no category constant.")
			return None
		return MEASUREMENT_CODES_INV[_code]

	def _address_of(self, trace_name:str):
		''' (channel, trace number) for a trace name, or None (with an error logged). '''

		if trace_name not in self._trace_addr:
			self._ensure_traces_discovered() # a first call needs no refresh_state() beforehand

		if trace_name not in self._trace_addr:
			self.error(f"Trace >'{trace_name}'< does not exist!")
			return None
		return self._trace_addr[trace_name]

	def _channel_numbers(self):
		''' Returns (channel numbers, from_layout). On this family a channel is a display window, so
		the window layout from `DISP:SPL?` (e.g. "D12_34") names every channel that exists: the
		highest channel number is the highest digit/letter in it (1-9, then A=10 ... G=16; manual
		p.465-467). One fast query, versus a ~4 s timeout per absent channel when probing.

		If the reply can't be understood, falls back to every possible channel with
		from_layout=False, and the caller probes them (stopping at the first absent one). '''

		layout = self.query("DISP:SPL?")
		try:
			layout = layout.strip().strip('"').upper()
			if not layout.startswith("D"):
				raise ValueError(layout)
			tokens = [c for c in layout[1:] if c != "_"]
			last = max("123456789ABCDEFG".index(c) + 1 for c in tokens)
		except (ValueError, AttributeError):
			self.warning(f"Could not interpret window layout >{layout}<; probing channels one by one.")
			return list(range(self.first_channel, self.first_channel + self.max_channels)), False

		last = min(last, self.max_channels)
		return list(range(self.first_channel, self.first_channel + last)), True

	def refresh_channels_and_traces(self):
		''' Rebuilds channel and trace state from the instrument.

		The channels that exist come from the window layout (`DISP:SPL?`, see _channel_numbers()),
		and each one's trace count from `CALC<ch>:PAR:COUN?`. If the layout can't be read, falls
		back to probing `CALC<ch>:PAR:COUN?` for every channel, which this family answers with a
		timeout (not 0) for an absent channel; channels are numbered consecutively from 1, so the
		first failure ends the search.
		'''

		self.state.channels.clear()
		self.state.traces.clear()
		trc_idx = self.first_trace
		
		num_ports = self.get_num_ports() or 0

		known_names = {addr: name for name, addr in self._trace_addr.items()}
		self._trace_addr = {}

		channels, from_layout = self._channel_numbers()

		for ch in channels:

			count = self._parse_int(self.query(f"CALC{ch}:PAR:COUN?"))
			self.lowdebug(f"Read channel #{ch} trace count:{count}")
			if not count:
				if from_layout:
					self.warning(f"Channel {ch} is in the window layout but reported no traces.")
					continue
				break

			self.state.channels[ch] = VNAChannelState(log=self.log)
			self.state.channels[ch].enabled = True

			# Reading a trace's format means selecting it (below), which moves the highlighted
			# trace on the front panel. A GUI polls this every few seconds, so note which trace
			# the user had selected (`SERV:CHAN<ch>:TRAC:ACT?`, manual p.697) and put it back.
			active_trace = self._parse_int(self.query(f"SERV:CHAN{ch}:TRAC:ACT?"))

			for n in range(1, count+1):

				name = known_names.get((ch, n), f"Ch{ch}_Tr{n}")
				self._trace_addr[name] = (ch, n)

				trace = VNATraceState(log=self.log)
				trace.enabled = True
				trace.channel = ch
				trace.id_str = name
				trace.measurement = self._from_meas_code(self.query(f"CALC{ch}:PAR{n}:DEF?"))

				# The format is only queryable for the selected trace
				self.write(f"CALC{ch}:PAR{n}:SEL")
				trace.format = self._from_format_code(self.query(f"CALC{ch}:SEL:FORM?"))

				self.state.traces[trc_idx] = trace
				trc_idx += 1

			if active_trace and 1 <= active_trace <= count:
				self.write(f"CALC{ch}:PAR{active_trace}:SEL")

			self.get_freq_start(ch)
			self.get_freq_end(ch)
			self.get_res_bandwidth(ch)
			self.get_num_points(ch)
			self.get_rf_power(ch)
			self.get_couple_port_power(ch)
			for port in range(1, num_ports + 1):
				self.get_rf_power(ch, port)
			self.get_cal_enabled(ch)

		# A fallback probe of an absent channel leaves an error in the instrument queue.
		self.write("*CLS")

	@superreturn
	def set_freq_start(self, f_Hz:float, channel:int=1):
		self.write(f"SENS{channel}:FREQ:STAR {f_Hz}")

	@superreturn
	def get_freq_start(self, channel:int=1):
		return float(self.query(f"SENS{channel}:FREQ:STAR?"))

	@superreturn
	def set_freq_end(self, f_Hz:float, channel:int=1):
		self.write(f"SENS{channel}:FREQ:STOP {f_Hz}")

	@superreturn
	def get_freq_end(self, channel:int=1):
		return float(self.query(f"SENS{channel}:FREQ:STOP?"))

	@superreturn
	def set_num_points(self, points:int, channel:int=1):
		self.write(f"SENS{channel}:SWE:POIN {int(points)}")

	@superreturn
	def get_num_points(self, channel:int=1):
		return self._parse_int(self.query(f"SENS{channel}:SWE:POIN?"))

	@superreturn
	def set_res_bandwidth(self, rbw_Hz:float, channel:int=1):
		self.write(f"SENS{channel}:BAND {rbw_Hz}")

	@superreturn
	def get_res_bandwidth(self, channel:int=1):
		return float(self.query(f"SENS{channel}:BAND?"))

	@superreturn
	def set_cal_enabled(self, enable:bool, channel:int=1):
		self.write(f"SENS{channel}:CORR:STAT {bool_to_ONOFF(enable)}")

	@superreturn
	def get_cal_enabled(self, channel:int=1):
		return str_to_bool(self.query(f"SENS{channel}:CORR:STAT?"))

	@superreturn
	def set_rf_enable(self, enable:bool):
		self.write(f"OUTP {bool_to_ONOFF(enable)}")

	@superreturn
	def get_rf_enable(self):
		return str_to_bool(self.query("OUTP?"))

	@superreturn
	def get_num_ports(self):
		return self._parse_int(self.query("SERV:PORT:COUN?"))
	
	@superreturn
	def set_rf_power(self, power_dBm:float, channel:int=1, port:int=None):
		if port is None:
			# Global: re-couple the ports first, so the one write below reaches all of them.
			self.write(f"SOUR{channel}:POW:PORT:COUP ON")
			self.write(f"SOUR{channel}:POW {power_dBm}")
		else:
			# Per-port levels only exist while decoupled (manual p.709-710).
			self.write(f"SOUR{channel}:POW:PORT:COUP OFF")
			self.write(f"SOUR{channel}:POW:PORT{port} {power_dBm}")
	
	@superreturn
	def get_rf_power(self, channel:int=1, port:int=None):
		if port is None:
			return float(self.query(f"SOUR{channel}:POW?"))
		return float(self.query(f"SOUR{channel}:POW:PORT{port}?"))
	
	@superreturn
	def set_couple_port_power(self, couple:bool, channel:int=1):
		self.write(f"SOUR{channel}:POW:PORT:COUP {bool_to_ONOFF(couple)}")
	
	@superreturn
	def get_couple_port_power(self, channel:int=1):
		return str_to_bool(self.query(f"SOUR{channel}:POW:PORT:COUP?"))
	
	def clear_traces(self):
		''' Resets every existing channel to a single trace. The instrument has no way to delete
		the last trace of a channel, so this cannot leave a channel empty - the survivor is
		picked up by refresh_channels_and_traces() under its default name. '''

		if self.dummy:
			self.state.traces.clear()
			self._trace_addr.clear()
			return

		for ch, _ in self.state.channels.populated_items():
			self.write(f"CALC{ch}:PAR:COUN 1")

		self.refresh_channels_and_traces()

	def add_trace(self, channel:int, trace_name:str, measurement:str) -> bool:
		''' Adds a trace measuring `measurement` to an existing channel. Returns True on success.
		Creating a new channel is not supported. '''

		self._ensure_traces_discovered()

		if measurement not in MEASUREMENT_CODES:
			self.error(f"Unrecognized measurement >{measurement}<. Aborting add_trace.")
			return False

		if trace_name in self._trace_addr:
			self.error(f"Trace name >'{trace_name}'< already exists. Aborting add_trace.")
			return False

		if not self.valid_trace_name(trace_name):
			self.error(f"Trace name >'{trace_name}'< invalid. Aborting add_trace.")
			return False

		if not self.state.channels.idx_is_populated(channel):
			self.error(f"Channel {channel} does not exist (or state is stale - try refresh_channels_and_traces()). Aborting add_trace.")
			return False

		# A channel starts with one trace, so a lone default trace is reused for the first
		# add_trace() after a preset/clear; any later one grows the channel.
		on_channel = [n for ch, n in self._trace_addr.values() if ch == channel]
		n = max(on_channel, default=0) + 1
		if n > self.MAX_TRACES_PER_CHANNEL:
			self.error(f"Channel {channel} already has {self.MAX_TRACES_PER_CHANNEL} traces. Aborting add_trace.")
			return False

		self.write(f"CALC{channel}:PAR:COUN {n}")
		self.write(f"CALC{channel}:PAR{n}:DEF {MEASUREMENT_CODES[measurement]}")

		self._trace_addr[trace_name] = (channel, n)

		# Keep state in step without a full refresh
		trace = VNATraceState(log=self.log)
		trace.enabled = True
		trace.channel = channel
		trace.id_str = trace_name
		trace.measurement = measurement
		trace.format = VectorNetworkAnalyzerCtg.FORM_LOG_MAG # Instrument default for a new trace

		slot = max([idx for idx, _ in self.state.traces.populated_items()], default=self.first_trace-1) + 1
		self.state.traces[slot] = trace

		return True

	@superreturn
	def get_trace_data(self, trace_name:str):
		''' Returns the complex (corrected, unformatted) S-parameter data of a trace.

		Channel Data:
			* x: X data list, frequency (Hz) (float)
			* y: Y data list, complex S-parameter (complex)
			* x_units: Units of x-axis
			* y_units: Units of y-axis

		Returns None if the trace doesn't exist or the transfer fails.
		'''

		addr = self._address_of(trace_name)
		if addr is None:
			return None
		channel, n = addr

		self.write(f"CALC{channel}:PAR{n}:SEL")

		# 64-bit floats, little-endian: the byte order query_binary()'s pyvisa default expects
		self.write("FORM:DATA REAL")
		self.write("FORM:BORD SWAP")

		# SDAT is real/imaginary pairs, one per point, regardless of the display format
		raw = self.query_binary(f"CALC{channel}:SEL:DATA:SDAT?", datatype='d')
		if not raw:
			self.error(f"No data returned for trace >'{trace_name}'<.")
			return None

		y_data = np.array(raw[0::2]) + 1j * np.array(raw[1::2])

		# The stimulus axis comes from the instrument so that log and segment sweeps are right.
		# Fall back to linear only if that read fails.
		freqs_Hz = self.query_binary(f"SENS{channel}:FREQ:DATA?", datatype='d')
		if len(freqs_Hz) != len(y_data):
			self.warning(f"Stimulus axis has {len(freqs_Hz)} points for {len(y_data)} data points, assuming a linear sweep.")
			freqs_Hz = list(np.linspace(self.get_freq_start(channel), self.get_freq_end(channel), len(y_data)))

		return {'x': list(freqs_Hz), 'y': y_data, 'x_units': 'Hz', 'y_units': 'S-parameter, complex, unitless'}

	def refresh_data(self):
		pass
	
	def has_tdr_option(self) -> bool:
		''' Whether `*OPT?` lists 010, which other Keysight material gives as the time-domain option (the
		manual itself names no option).
		Unverified against a real option string, so False means "not reported", not proof it's
		missing. Always True in dummy mode. '''
		
		if self.dummy:
			return True
		
		options = [o.strip().strip('"') for o in self.query("*OPT?").split(",")]
		return "010" in options
	
	def _tdr_select(self, trace_name:str):
		''' Makes the named trace the selected one on its channel, since the transform
		commands act on the selected trace. Returns (channel, trace number), or None. '''
		
		addr = self._address_of(trace_name)
		if addr is None:
			return None
		
		channel, n = addr
		self.write(f"CALC{channel}:PAR{n}:SEL")
		return addr
	
	@superreturn
	def set_tdr_enable(self, enable:bool, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			self.write(f"CALC{addr[0]}:TRAN:TIME:STAT {bool_to_ONOFF(enable)}")
	
	@superreturn
	def get_tdr_enable(self, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			return str_to_bool(self.query(f"CALC{addr[0]}:TRAN:TIME:STAT?"))
	
	@superreturn
	def set_tdr_mode(self, mode:str, trace_name:str):
		if mode not in TDR_MODE_CODES:
			self.error(f"Unrecognized TDR mode >{mode}<.")
			return
		addr = self._tdr_select(trace_name)
		if addr:
			self.write(f"CALC{addr[0]}:TRAN:TIME:TYPE {TDR_MODE_CODES[mode]}")
	
	@superreturn
	def get_tdr_mode(self, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			return TDR_MODE_CODES_INV.get(self.query(f"CALC{addr[0]}:TRAN:TIME:TYPE?").strip().upper())
	
	@superreturn
	def set_tdr_stimulus(self, stimulus:str, trace_name:str):
		if stimulus not in TDR_STIM_CODES:
			self.error(f"Unrecognized TDR stimulus >{stimulus}<.")
			return
		addr = self._tdr_select(trace_name)
		if addr:
			self.write(f"CALC{addr[0]}:TRAN:TIME:STIM {TDR_STIM_CODES[stimulus]}")
	
	@superreturn
	def get_tdr_stimulus(self, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			return TDR_STIM_CODES_INV.get(self.query(f"CALC{addr[0]}:TRAN:TIME:STIM?").strip().upper())
	
	@superreturn
	def set_tdr_time_start(self, time_s:float, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			self.write(f"CALC{addr[0]}:TRAN:TIME:STAR {time_s}")
	
	@superreturn
	def get_tdr_time_start(self, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			return float(self.query(f"CALC{addr[0]}:TRAN:TIME:STAR?"))
	
	@superreturn
	def set_tdr_time_stop(self, time_s:float, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			self.write(f"CALC{addr[0]}:TRAN:TIME:STOP {time_s}")
	
	@superreturn
	def get_tdr_time_stop(self, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			return float(self.query(f"CALC{addr[0]}:TRAN:TIME:STOP?"))
	
	@superreturn
	def set_tdr_window(self, window:str, trace_name:str):
		if window not in TDR_WINDOW_BETA:
			self.error(f"Unrecognized TDR window >{window}<.")
			return
		addr = self._tdr_select(trace_name)
		if addr:
			self.write(f"CALC{addr[0]}:TRAN:TIME:KBES {TDR_WINDOW_BETA[window]}")
			self._tdr_refresh_window_group(trace_name)
	
	@superreturn
	def get_tdr_window(self, trace_name:str):
		addr = self._tdr_select(trace_name)
		if not addr:
			return None
		
		beta = float(self.query(f"CALC{addr[0]}:TRAN:TIME:KBES?"))
		nearest = min(TDR_WINDOW_BETA, key=lambda w: abs(TDR_WINDOW_BETA[w] - beta))
		if abs(TDR_WINDOW_BETA[nearest] - beta) > 0.01:
			self.warning(f"Kaiser-Bessel beta of >{beta}< is not one of the window presets, reporting nearest (>{nearest}<).")
		return nearest
	
	def _tdr_edge_command(self, channel:int) -> str:
		''' Command (without argument or '?') for the edge-speed setting that applies right now.
		The instrument keeps two: step rise time for a low-pass step, impulse width for
		everything else. Band-pass mode can only produce an impulse, and the STIM setting is
		ignored there. '''
		
		mode = self.query(f"CALC{channel}:TRAN:TIME:TYPE?").strip().upper()
		if mode != "BPAS":
			if self.query(f"CALC{channel}:TRAN:TIME:STIM?").strip().upper() == "STEP":
				return f"CALC{channel}:TRAN:TIME:STEP:RTIM"
		return f"CALC{channel}:TRAN:TIME:IMP:WIDT"
	
	@superreturn
	def set_tdr_edge_time(self, time_s:float, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			self.write(f"{self._tdr_edge_command(addr[0])} {time_s}")
			self._tdr_refresh_window_group(trace_name)
	
	@superreturn
	def get_tdr_edge_time(self, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			return float(self.query(f"{self._tdr_edge_command(addr[0])}?"))
	
	def _tdr_refresh_window_group(self, trace_name:str):
		''' Window beta, impulse width and step rise time are linked on the instrument (changing
		one rewrites the other two, manual p.158), so after setting any of them re-read all of
		what we track, not just the one set. '''
		
		self.get_tdr_window(trace_name)
		self.get_tdr_window_beta(trace_name)
		self.get_tdr_edge_time(trace_name)
	
	@superreturn
	def set_tdr_window_beta(self, beta:float, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			self.write(f"CALC{addr[0]}:TRAN:TIME:KBES {beta}")
			self._tdr_refresh_window_group(trace_name)
	
	@superreturn
	def get_tdr_window_beta(self, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			return float(self.query(f"CALC{addr[0]}:TRAN:TIME:KBES?"))
	
	@superreturn
	def set_tdr_gate_enable(self, enable:bool, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			self.write(f"CALC{addr[0]}:FILT:TIME:STAT {bool_to_ONOFF(enable)}")
	
	@superreturn
	def get_tdr_gate_enable(self, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			return str_to_bool(self.query(f"CALC{addr[0]}:FILT:TIME:STAT?"))
	
	@superreturn
	def set_tdr_gate_type(self, gate_type:str, trace_name:str):
		if gate_type not in TDR_GATE_TYPE_CODES:
			self.error(f"Unrecognized TDR gate type >{gate_type}<.")
			return
		addr = self._tdr_select(trace_name)
		if addr:
			self.write(f"CALC{addr[0]}:FILT:TIME:TYPE {TDR_GATE_TYPE_CODES[gate_type]}")
	
	@superreturn
	def get_tdr_gate_type(self, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			return TDR_GATE_TYPE_CODES_INV.get(self.query(f"CALC{addr[0]}:FILT:TIME:TYPE?").strip().upper())
	
	@superreturn
	def set_tdr_gate_shape(self, shape:str, trace_name:str):
		if shape not in TDR_GATE_SHAPE_CODES:
			self.error(f"Unrecognized TDR gate shape >{shape}<.")
			return
		addr = self._tdr_select(trace_name)
		if addr:
			self.write(f"CALC{addr[0]}:FILT:TIME:SHAP {TDR_GATE_SHAPE_CODES[shape]}")
	
	@superreturn
	def get_tdr_gate_shape(self, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			return TDR_GATE_SHAPE_CODES_INV.get(self.query(f"CALC{addr[0]}:FILT:TIME:SHAP?").strip().upper())
	
	def _tdr_refresh_gate_range(self, trace_name:str):
		''' Gate start/stop and center/span describe the same gate, so setting any one moves the
		others. Re-reads all four. '''
		
		self.get_tdr_gate_start(trace_name)
		self.get_tdr_gate_stop(trace_name)
		self.get_tdr_gate_center(trace_name)
		self.get_tdr_gate_span(trace_name)
	
	@superreturn
	def set_tdr_gate_start(self, time_s:float, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			self.write(f"CALC{addr[0]}:FILT:TIME:STAR {time_s}")
			self._tdr_refresh_gate_range(trace_name)
	
	@superreturn
	def get_tdr_gate_start(self, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			return float(self.query(f"CALC{addr[0]}:FILT:TIME:STAR?"))
	
	@superreturn
	def set_tdr_gate_stop(self, time_s:float, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			self.write(f"CALC{addr[0]}:FILT:TIME:STOP {time_s}")
			self._tdr_refresh_gate_range(trace_name)
	
	@superreturn
	def get_tdr_gate_stop(self, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			return float(self.query(f"CALC{addr[0]}:FILT:TIME:STOP?"))
	
	@superreturn
	def set_tdr_gate_center(self, time_s:float, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			self.write(f"CALC{addr[0]}:FILT:TIME:CENT {time_s}")
			self._tdr_refresh_gate_range(trace_name)
	
	@superreturn
	def get_tdr_gate_center(self, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			return float(self.query(f"CALC{addr[0]}:FILT:TIME:CENT?"))
	
	@superreturn
	def set_tdr_gate_span(self, time_s:float, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			self.write(f"CALC{addr[0]}:FILT:TIME:SPAN {time_s}")
			self._tdr_refresh_gate_range(trace_name)
	
	@superreturn
	def get_tdr_gate_span(self, trace_name:str):
		addr = self._tdr_select(trace_name)
		if addr:
			return float(self.query(f"CALC{addr[0]}:FILT:TIME:SPAN?"))
	
	def apply_tdr_lowpass_grid(self, trace_name:str):
		addr = self._tdr_select(trace_name)
		if not addr:
			return
		
		channel = addr[0]
		self.write(f"CALC{channel}:TRAN:TIME:LPFR")
		
		# The instrument just rewrote the channel's frequency axis; bring state back in step.
		self.get_freq_start(channel)
		self.get_freq_end(channel)
		self.get_num_points(channel)
	
	@superreturn
	def get_tdr_data(self, trace_name:str):
		addr = self._tdr_select(trace_name)
		if not addr:
			return None
		channel, n = addr
		
		# 64-bit floats, little-endian - see get_trace_data()
		self.write("FORM:DATA REAL")
		self.write("FORM:BORD SWAP")
		
		# FDAT is the trace as displayed (so the transform and format are applied), as a
		# (value, 0) pair per point
		raw = self.query_binary(f"CALC{channel}:SEL:DATA:FDAT?", datatype='d')
		if not raw:
			self.error(f"No data returned for trace >'{trace_name}'<.")
			return None
		y_data = list(raw[0::2])
		
		# Time axis from the configured span rather than the stimulus-axis read, so it doesn't
		# depend on how the instrument reports stimulus in the time domain.
		t0 = float(self.query(f"CALC{channel}:TRAN:TIME:STAR?"))
		t1 = float(self.query(f"CALC{channel}:TRAN:TIME:STOP?"))
		times_s = list(np.linspace(t0, t1, len(y_data)))
		
		fmt = self.query(f"CALC{channel}:SEL:FORM?").strip().upper()
		
		return {'x': times_s, 'y': y_data, 'x_units': 's', 'y_units': TDR_FORMAT_UNITS.get(fmt, fmt)}
