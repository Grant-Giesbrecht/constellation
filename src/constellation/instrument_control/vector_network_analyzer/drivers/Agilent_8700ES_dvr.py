''' Driver for the Agilent / HP 8719ET/ES, 8720ET/ES, 8722ET/ES and 8753ET/ES network analyzers.

Written against the "8719ET/ES, 8720ET/ES, 8722ET/ES, 8753ET/ES Programmer's Guide"
(part no. 08753-90475, June 2002), which covers all four as one command set. Nothing here has been
run against hardware. This is the older HP-IB generation: not SCPI, but short mnemonics
(`STAR`, `POIN`, `OUTPDATA`) with `*IDN?` and `*RST` added for IEEE 488.2.

What is different about this instrument, and how the driver absorbs it:

- **Everything acts on the ACTIVE channel.** There is no channel suffix on any command. The driver
  makes a channel active (`OPC?;CHAN<n>;`) before every operation on it. The `OPC?` matters: the
  guide warns that channel changes need it to avoid timing errors with the next command. Reading
  every channel in `refresh_channels_and_traces()` therefore changes the active channel on the
  front panel, so it is restored afterward (`OUTPCHAN` reports it).
- **A channel has ONE measurement, so a channel is a trace.** Traces are named `Ch<n>` unless
  `add_trace()` gave them a name; `add_trace()` on a channel REPLACES its measurement.
- **Stimulus is coupled between channels by default (`COUC`).** With it on, changing the start
  frequency on channel 2 also changes channel 1. The driver does not change that setting, so a
  channel's state can be stale until the next refresh. Turn it off on the instrument for
  independent channels.
- **Port power coupling exists, per-port levels are not documented.** `PORTP CPLD|UNCPLD` couples
  the port powers of the active channel, but the guide has no command for the level of port 2 on
  its own (port 1 is `POWE`; ports are attenuated with `ATTP1`/`ATTP2` on some options). So
  `set_rf_power(port=n)` is refused with an error rather than guessed at.
- **Array data is read as ASCII, one point per line.** The guide's number pairs are terminated by a
  line feed, which is also the relay's read terminator, so `OUTPDATA` is read one point at a time.
  The binary formats would be much faster but use HP's `#A`+2-byte header, not the IEEE 488.2 block
  `query_binary()` parses.
- **Frequency axis assumes a linear sweep** (`LINFREQ`); log and list sweeps are not handled.
- **Time domain (Option 010) is not implemented**, so there is no `TDRMixin`.
'''

from decimal import Decimal

from constellation.base import *
from constellation.instrument_control.vector_network_analyzer.vector_network_analyzer_ctg import *

# Category constant <-> the mnemonic that selects that measurement. The instrument can also
# measure A/R, B/R, A, B, R and the like, which the category has no constants for; those read back
# as None rather than being mislabeled. The S12/S22 pair does not exist on ET models.
MEASUREMENT_CODES = {
	VectorNetworkAnalyzerCtg.MEAS_S11: "S11",
	VectorNetworkAnalyzerCtg.MEAS_S12: "S12",
	VectorNetworkAnalyzerCtg.MEAS_S21: "S21",
	VectorNetworkAnalyzerCtg.MEAS_S22: "S22",
}

# Display formats. Each is a command that is also a query: `LOGM?` answers 1 if it is the active
# format, so reading the format means asking each in turn. DELA (group delay) and the Smith-chart
# variants have no category constant and read back as FORM_OTHER.
FORMAT_CODES = {
	VectorNetworkAnalyzerCtg.FORM_LOG_MAG: "LOGM",
	VectorNetworkAnalyzerCtg.FORM_PHASE: "PHAS",
	VectorNetworkAnalyzerCtg.FORM_SMITH: "SMIC",
	VectorNetworkAnalyzerCtg.FORM_POLAR: "POLA",
	VectorNetworkAnalyzerCtg.FORM_SWR: "SWR",
	VectorNetworkAnalyzerCtg.FORM_LIN_MAG: "LINM",
	VectorNetworkAnalyzerCtg.FORM_REAL: "REAL",
	VectorNetworkAnalyzerCtg.FORM_IMAG: "IMAG",
}

def _num(value) -> str:
	''' A number as plain decimal text. The instrument parses ASCII numbers, and Python's `1e+09`
	form is not one it is documented to accept, so exponents are expanded. '''

	return format(Decimal(repr(float(value))), "f")

class Agilent8700ES(VectorNetworkAnalyzerCtg):

	# 8720E-series analyzers answer CHAN1..CHAN4 (guide p.1-33); each channel has one measurement.
	MAX_CHANNELS = 4
	MAX_PORTS = 2

	def __init__(self, address:str, log:plf.LogPile, relay:CommandRelay=None, expected_idn:str="87", sweep_on_read:bool=False, **kwargs):
		''' Args:
			expected_idn (str): Default "87" matches the model field of the instrument's reply
				("HEWLETT PACKARD,8720ES,serial,firmware" - the vendor reads HEWLETT PACKARD on
				older firmware and may read Agilent on newer, so only the model is checked). It
				also accepts any other 87xx, so pass your exact model for a stricter check.
			sweep_on_read (bool): If True, `get_trace_data()` first takes one fresh sweep
				(`SING`, waited on) so the data is a complete sweep, not one caught mid-update.
				Default False reads what is on screen. See `single_sweep()`.
		'''

		# name -> channel. Declared before super().__init__() because dummy mode runs
		# init_dummy_state() from inside it.
		self._trace_addr = {}
		# While refresh_channels_and_traces() is working through one channel, the channel it has
		# already made active, so the per-parameter getters don't re-select it each time.
		self._held_channel = None
		# True once refresh_channels_and_traces() has read each trace's measurement and format.
		# Until then traces are only placeholders (see _ensure_traces_discovered).
		self._described = False
		self.sweep_on_read = sweep_on_read

		super().__init__(address, log, relay=relay, expected_idn=expected_idn,
			max_channels=self.MAX_CHANNELS, max_traces=self.MAX_CHANNELS, **kwargs)

	def preset(self) -> None:
		''' Factory preset (`RST`, which unlike the front-panel Preset key ignores any user
		preset). Not waited on: the preset sweep can outlast the relay's read timeout. '''

		self.write("RST")
		self._trace_addr.clear()
		self.state.traces.clear()
		self._described = False

	def _ensure_traces_discovered(self) -> bool:
		''' Overrides the category's lookup with a free one. Traces here are fixed (one per
		channel, `Ch1`..`Ch4`), so they are created as placeholders with NO instrument traffic;
		reading a trace needs only its channel number. Measurement and format stay unknown until
		`refresh_channels_and_traces()` reads them. '''

		if self.dummy or self._discovering or any(True for _ in self.state.traces):
			return False

		self._trace_addr = {}
		idx = self.first_trace
		for ch in range(self.first_channel, self.first_channel + self.max_channels):
			trace = VNATraceState(log=self.log)
			trace.enabled = True
			trace.channel = ch
			trace.id_str = f"Ch{ch}"
			self.state.traces[idx] = trace
			self._trace_addr[trace.id_str] = ch
			idx += 1
		return True

	def find_trace(self, meas:str, format:str=VectorNetworkAnalyzerCtg.FORM_LOG_MAG) -> str:
		''' Name of a trace with this measurement and format. Needs each trace's measurement, which
		only a full refresh reads, so one is done first if it hasn't been. '''

		if not self._described and not self.dummy:
			self.refresh_channels_and_traces()
		return super().find_trace(meas, format)

	def _active_channel(self):
		''' The channel the front panel currently has active (`OUTPCHAN`), or None. '''
		return self._parse_int(self.query("OUTPCHAN"))

	def single_sweep(self) -> bool:
		''' Takes one fresh sweep on the active channel and waits for it (`HOLD`, `SING`, `OPC?`;
		the instrument then stays on hold). For repeatable captures, so that `get_trace_data()`
		never reads a sweep still being drawn. Returns True once the sweep finished. '''

		with self.long_operation():
			self.write("HOLD")
			ok = self.query("OPC?;SING;") != ""
		return ok

	def _trace_name(self, trace):
		''' A trace identifier as the name used in state. A channel has exactly one trace, so a
		channel NUMBER (1, 2, ...) is accepted as well as its name ("Ch1"), and None means the
		active channel. Anything unknown is returned unchanged for the caller to reject. '''

		if trace is None:
			trace = self._active_channel()

		if isinstance(trace, int) and not isinstance(trace, bool):
			self._ensure_traces_discovered() # a first call needs no refresh_state() beforehand
			for name, ch in self._trace_addr.items():
				if ch == trace:
					return name
		return trace

	def _get_trace_idx(self, trace_name) -> int:
		trace_name = self._trace_name(trace_name)
		self._ensure_traces_discovered()
		for idx, tr in self.state.traces.populated_items():
			if tr.id_str == trace_name:
				return idx
		return None

	def valid_trace_name(self, name:str) -> bool:
		''' The instrument never sees the name, so the only rule is that it can identify a trace. '''
		return isinstance(name, str) and name.strip() != ""

	def _address_of(self, trace_name):
		''' The channel a trace (name or channel number) belongs to, or None (with an error logged). '''

		resolved = self._trace_name(trace_name)
		if resolved not in self._trace_addr:
			self._ensure_traces_discovered()
			resolved = self._trace_name(trace_name)
		if resolved not in self._trace_addr:
			known = ", ".join(f"'{n}'" for n in self._trace_addr) or "none"
			self.error(f"Trace >'{trace_name}'< does not exist! Known traces: {known}.")
			return None
		return self._trace_addr[resolved]

	def _select(self, channel:int):
		''' Makes `channel` the active channel, which every other command here acts on. `OPC?`
		makes the instrument answer once the switch is done; without waiting, the next command can
		land on the old channel. '''

		if channel == self._held_channel:
			return

		# CHAN<n> is OPC-compatible, so the OPC? answer can wait for a whole sweep on the new
		# channel; a slow one (narrow IF bandwidth, many points) would outlast the short text timeout.
		with self.long_operation():
			self.query(f"OPC?;CHAN{channel};")

	def _flag(self, command:str) -> bool:
		''' Asks a `<COMMAND>?;`-style yes/no setting (answers 1 or 0). '''
		return self._parse_int(self.query(f"{command}?")) == 1

	def _read_choice(self, table:dict):
		''' Which entry of {constant: mnemonic} is active, asking each mnemonic in turn (each is
		its own query and answers 1 when it is the current choice). None if none is. '''

		for constant, code in table.items():
			if self._flag(code):
				return constant
		return None

	def refresh_channels_and_traces(self):
		''' Rebuilds channel and trace state from the instrument: every channel 1-4, each with its
		one trace. Visits each channel in turn, so it changes the active channel on the front
		panel; the original is put back at the end. '''

		self.state.channels.clear()
		self.state.traces.clear()
		trc_idx = self.first_trace

		known_names = {ch: name for name, ch in self._trace_addr.items()}
		self._trace_addr = {}

		original = self._parse_int(self.query("OUTPCHAN"))

		self._described = True
		try:
			for ch in range(self.first_channel, self.first_channel + self.max_channels):

				self._held_channel = None
				self._select(ch)
				self._held_channel = ch

				self.state.channels[ch] = VNAChannelState(log=self.log)
				self.state.channels[ch].enabled = True

				name = known_names.get(ch, f"Ch{ch}")
				self._trace_addr[name] = ch

				trace = VNATraceState(log=self.log)
				trace.enabled = True
				trace.channel = ch
				trace.id_str = name
				trace.measurement = self._read_choice(MEASUREMENT_CODES)
				fmt = self._read_choice(FORMAT_CODES)
				trace.format = fmt if fmt is not None else VectorNetworkAnalyzerCtg.FORM_OTHER

				self.state.traces[trc_idx] = trace
				trc_idx += 1

				self.get_freq_start(ch)
				self.get_freq_end(ch)
				self.get_res_bandwidth(ch)
				self.get_num_points(ch)
				self.get_rf_power(ch)
				self.get_couple_port_power(ch)
				self.get_cal_enabled(ch)
		finally:
			self._held_channel = None
			if original in range(self.first_channel, self.first_channel + self.max_channels):
				self._select(original)

	@superreturn
	def set_freq_start(self, f_Hz:float, channel:int=1):
		self._select(channel)
		self.write(f"STAR{_num(f_Hz)}")

	@superreturn
	def get_freq_start(self, channel:int=1):
		self._select(channel)
		return float(self.query("STAR?"))

	@superreturn
	def set_freq_end(self, f_Hz:float, channel:int=1):
		self._select(channel)
		self.write(f"STOP{_num(f_Hz)}")

	@superreturn
	def get_freq_end(self, channel:int=1):
		self._select(channel)
		return float(self.query("STOP?"))

	@superreturn
	def set_num_points(self, points:int, channel:int=1):
		''' The instrument snaps to one of its own point counts (3, 11, 21, 26, 51, 101, 201, 401, 801,
		1601); the category reads the value back, so the state shows what it accepted. '''
		self._select(channel)
		self.write(f"POIN{int(points)}")

	@superreturn
	def get_num_points(self, channel:int=1):
		self._select(channel)
		return self._parse_int(self.query("POIN?"))

	@superreturn
	def set_res_bandwidth(self, rbw_Hz:float, channel:int=1):
		self._select(channel)
		self.write(f"IFBW{_num(rbw_Hz)}")

	@superreturn
	def get_res_bandwidth(self, channel:int=1):
		self._select(channel)
		return float(self.query("IFBW?"))

	@superreturn
	def set_cal_enabled(self, enable:bool, channel:int=1):
		self._select(channel)
		self.write(f"CORR{bool_to_ONOFF(enable)}")

	@superreturn
	def get_cal_enabled(self, channel:int=1):
		self._select(channel)
		return self._flag("CORR")

	@superreturn
	def set_rf_enable(self, enable:bool):
		self.write(f"SOUP{bool_to_ONOFF(enable)}")

	@superreturn
	def get_rf_enable(self):
		return self._flag("SOUP")

	@superreturn
	def get_num_ports(self):
		''' Not queryable. Every model in this family has two test ports; the ET models can only
		measure in the forward direction (S11, S21) from the first. '''
		return self.MAX_PORTS

	@superreturn
	def set_rf_power(self, power_dBm:float, channel:int=1, port:int=None):
		if port is not None:
			self.error("The 8700ES programmer's guide has no command for one port's power on its "
				"own (only coupled/uncoupled via PORTP, and POWE for the channel level). Not setting "
				f"port {port}; use set_rf_power() without a port.")
			return

		self._select(channel)
		self.write("PORTPCPLD") # a global set re-couples the ports, as the category defines it
		self.write(f"POWE{_num(power_dBm)}")

	@superreturn
	def get_rf_power(self, channel:int=1, port:int=None):
		if port is not None:
			self.warning(f"The guide gives no way to read port {port}'s power separately.")
			return None

		self._select(channel)
		return float(self.query("POWE?"))

	@superreturn
	def set_couple_port_power(self, couple:bool, channel:int=1):
		self._select(channel)
		self.write("PORTPCPLD" if couple else "PORTPUNCPLD")

	@superreturn
	def get_couple_port_power(self, channel:int=1):
		self._select(channel)
		return self._flag("PORTP") # 1 = coupled, 0 = uncoupled (guide p.1-176)

	def clear_traces(self):
		''' A channel always has its one trace, so this can only forget names given by
		`add_trace()`: every trace goes back to its default `Ch<n>`. '''

		self._trace_addr.clear()

		if self.dummy:
			self.state.traces.clear()
			return

		self.refresh_channels_and_traces()

	def add_trace(self, channel:int, trace_name:str, measurement:str) -> bool:
		''' Sets `channel`'s measurement and names its trace. A channel has exactly one
		measurement, so this REPLACES whatever it was measuring (and its previous name). Returns
		True on success. '''

		self._ensure_traces_discovered() # so a name already in use is noticed

		if measurement not in MEASUREMENT_CODES:
			self.error(f"Unrecognized measurement >{measurement}<. Aborting add_trace.")
			return False

		if not self.valid_trace_name(trace_name):
			self.error(f"Trace name >'{trace_name}'< invalid. Aborting add_trace.")
			return False

		if not self.first_channel <= channel < self.first_channel + self.max_channels:
			self.error(f"Channel {channel} does not exist. Aborting add_trace.")
			return False

		owner = self._trace_addr.get(trace_name)
		if owner is not None and owner != channel:
			self.error(f"Trace name >'{trace_name}'< already belongs to channel {owner}. Aborting add_trace.")
			return False

		self._select(channel)
		self.write(MEASUREMENT_CODES[measurement])

		# One trace per channel: the new name replaces the old.
		for old in [n for n, ch in self._trace_addr.items() if ch == channel]:
			del self._trace_addr[old]
		self._trace_addr[trace_name] = channel

		self.refresh_channels_and_traces()
		return True

	@superreturn
	def get_trace_data(self, trace_name=None):
		''' Returns the trace as complex, error-corrected S-parameter data (`OUTPDATA`).

		Channel Data:
			* x: frequency (Hz), assuming a linear sweep
			* y: complex S-parameter
			* x_units / y_units

		Args:
			trace_name: A trace name ("Ch1"), a channel number (1), or None for whichever channel
				is active on the front panel.

		Reads the sweep as it is unless `sweep_on_read` is set, so on a continuously sweeping
		instrument it can catch a sweep in progress. Returns None if the trace doesn't exist or a
		point can't be read.
		'''

		channel = self._address_of(trace_name)
		if channel is None:
			return None

		self._select(channel)
		if self.sweep_on_read:
			self.single_sweep()

		points = self._parse_int(self.query("POIN?"))
		try:
			f_start = float(self.query("STAR?"))
			f_stop = float(self.query("STOP?"))
		except ValueError:
			f_start = f_stop = None
		if not points or f_start is None:
			self.error(f"Could not read the sweep settings for trace >'{trace_name}'<.")
			return None

		# ASCII, comma-delimited pairs, each terminated by a line feed - which is the relay's read
		# terminator, so it comes back one point per read. The first read can wait on a sweep that
		# is still running, hence the long timeout.
		y_data = []
		with self.long_operation():
			self.write("FORM4")
			self.write("OUTPDATA")

			for n in range(points):
				line = self.read()
				try:
					re, im = (float(v) for v in line.strip().split(","))
				except ValueError:
					self.error(f"Point {n+1} of {points} for trace >'{trace_name}'< was not a real/imaginary pair: >{line}<.")

					# The instrument is still holding the rest of the array. Left unread, the next
					# query would receive a stale data point as its answer, so drain it.
					for _ in range(points - n - 1):
						if not self.read():
							break
					return None
				y_data.append(complex(re, im))

		freqs_Hz = list(np.linspace(f_start, f_stop, points))
		return {'x': freqs_Hz, 'y': np.array(y_data), 'x_units': 'Hz', 'y_units': 'S-parameter, complex, unitless'}

	def refresh_data(self):
		pass
