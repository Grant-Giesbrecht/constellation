""" Tests for the Keysight E5071C VNA driver: dummy mode, the SCPI it emits, and trace handling.
Nothing here touches hardware - the SCPI strings are checked against the programmer's guide
from memory, not against an instrument. """

import numpy as np
import pytest
import pylogfile.base as plf

from constellation.relay import CommandRelay
from constellation.all import KeysightE5070, VNAChannelState, VectorNetworkAnalyzerCtg as Ctg

def make_log():
	log = plf.LogPile()
	log.terminal_level = plf.CRITICAL
	return log

class _CannedRelay(CommandRelay):
	""" Replays canned replies matched by command prefix (longest wins); unlisted queries answer "0". """

	def __init__(self, table=None, binary=None):
		super().__init__()
		self.table = {"*IDN?": "Agilent Technologies,E5071C,MY46000000,A.11.01"}
		self.table.update(table or {})
		self.binary = binary or {}
		self.sent = []

	def connect(self): return True
	def close(self): pass
	def write(self, cmd): self.sent.append(cmd); return True
	def read(self): return True, ""

	def query(self, cmd):
		self.sent.append(cmd)
		for prefix in sorted(self.table, key=len, reverse=True):
			if cmd.startswith(prefix):
				return True, self.table[prefix]
		return True, "0"

	def query_binary(self, cmd, datatype='B'):
		self.sent.append(cmd)
		return True, list(self.binary.get(cmd, []))

def make_canned(table=None, binary=None):
	vna = KeysightE5070("canned", make_log(), relay=_CannedRelay(table, binary))
	vna.online = True
	return vna

def writes(vna):
	return [c for c in vna.relay.sent if "?" not in c]

# A 2-channel instrument: Ch1 has S21 + S11, Ch2 has one S22 trace.
TWO_CHANNELS = {
	"CALC1:PAR:COUN?": "+2", "CALC2:PAR:COUN?": "+1",
	"CALC1:PAR1:DEF?": "S21", "CALC1:PAR2:DEF?": "S11", "CALC2:PAR1:DEF?": "S22",
	"CALC1:SEL:FORM?": "MLOG", "CALC2:SEL:FORM?": "GDEL",
	"SENS1:FREQ:STAR?": "+1.0E+6", "SENS1:FREQ:STOP?": "+2.0E+9",
}

def test_set_freq_end_reads_back_the_end_frequency_not_the_start():
	""" Category bug: set_freq_end() used get_freq_start as its readback, so with real hardware
	the end-frequency state was filled with the START frequency. """
	vna = make_canned({"SENS1:FREQ:STAR?": "+1.0E+6", "SENS1:FREQ:STOP?": "+2.0E+9"})
	vna.state.channels[1] = VNAChannelState(log=vna.log)
	vna.set_freq_end(2e9)
	assert vna.state.get(["channels", "freq_end"], indices=[1]) == pytest.approx(2e9)

def test_every_vna_driver_has_one_get_rf_power():
	""" ZVA defined get_rf_power twice; the second (an OUTP:STAT query) silently won. """
	import inspect
	from constellation.all import RohdeSchwarzZVA
	src = inspect.getsource(RohdeSchwarzZVA)
	assert src.count("def get_rf_power") == 1

def test_constructs_and_reads_in_dummy():
	vna = KeysightE5070("DUMMY", make_log(), dummy=True)
	assert vna.get_freq_start() == pytest.approx(1e9)
	assert vna.get_rf_enable() is True
	data = vna.get_trace_data(vna.state.traces[vna.first_trace].id_str)
	assert len(data["x"]) == len(data["y"]) > 0

def test_scpi_for_channel_settings():
	vna = make_canned()
	vna.set_freq_start(1e6, channel=2)
	vna.set_num_points(401, channel=2)
	vna.set_res_bandwidth(1e3, channel=2)
	vna.set_rf_power(-10, channel=2)
	vna.set_cal_enabled(True, channel=2)
	vna.set_rf_enable(False)
	
	sent = writes(vna)
	for cmd in ("SENS2:FREQ:STAR 1000000.0", "SENS2:SWE:POIN 401", "SENS2:BAND 1000.0",
			"SOUR2:POW:PORT:COUP ON", "SOUR2:POW -10", "SENS2:CORR:STAT ON", "OUTP OFF"):
		assert cmd in sent

def test_getters_parse_instrument_notation():
	vna = make_canned({"SENS1:SWE:POIN?": "+201", "SENS1:BAND?": "+1.0E+3", "OUTP?": "+1", "SENS1:CORR:STAT?": "+0"})
	assert vna.get_num_points() == 201
	assert vna.get_res_bandwidth() == pytest.approx(1e3)
	assert vna.get_rf_enable() is True
	assert vna.get_cal_enabled() is False

def test_refresh_discovers_channels_traces_formats():
	vna = make_canned(TWO_CHANNELS)
	vna.refresh_channels_and_traces()
	
	assert [i for i, _ in vna.state.channels.populated_items()] == [1, 2]
	traces = [t for t in vna.state.traces]
	assert [t.id_str for t in traces] == ["Ch1_Tr1", "Ch1_Tr2", "Ch2_Tr1"]
	assert [t.measurement for t in traces] == [Ctg.MEAS_S21, Ctg.MEAS_S11, Ctg.MEAS_S22]
	assert traces[0].format == Ctg.FORM_LOG_MAG
	assert traces[2].format == Ctg.FORM_OTHER # group delay has no category constant
	assert vna.state.get(["channels", "freq_start"], indices=[1]) == pytest.approx(1e6)

def test_refresh_reads_channels_from_the_window_layout_without_probing():
	vna = make_canned({**TWO_CHANNELS, "DISP:SPL?": "D12"})
	vna.refresh_channels_and_traces()
	
	assert [i for i, _ in vna.state.channels.populated_items()] == [1, 2]
	# An absent channel times out on the real instrument, so it must never be asked about.
	assert not any(c.startswith("CALC3:") for c in vna.relay.sent)

def test_channel_numbers_from_layout_names():
	vna = make_canned()
	for layout, last in (("D1", 1), ("D12_34", 4), ('"D123_456_789"', 9), ("D1234__9ABC", 9)):
		vna.relay.table["DISP:SPL?"] = layout
		chans, from_layout = vna._channel_numbers()
		assert from_layout and chans[-1] == last
	
	vna.relay.table["DISP:SPL?"] = "garbage"
	assert vna._channel_numbers()[1] is False # falls back to probing

def test_add_trace_defines_the_next_trace_number():
	vna = make_canned(TWO_CHANNELS)
	vna.refresh_channels_and_traces()
	
	assert vna.add_trace(1, "mine", Ctg.MEAS_S12)
	sent = writes(vna)
	assert "CALC1:PAR:COUN 3" in sent
	assert "CALC1:PAR3:DEF S12" in sent
	assert vna._get_trace_idx("mine") is not None

def test_add_trace_rejections():
	vna = make_canned(TWO_CHANNELS)
	vna.refresh_channels_and_traces()
	before = len(vna.relay.sent)
	
	assert not vna.add_trace(1, "Ch1_Tr1", Ctg.MEAS_S11)  # duplicate name
	assert not vna.add_trace(1, "", Ctg.MEAS_S11)         # invalid name
	assert not vna.add_trace(5, "x", Ctg.MEAS_S11)        # no such channel
	assert not vna.add_trace(1, "x", "meas-bogus")        # unknown measurement
	assert len(vna.relay.sent) == before                  # nothing reached the instrument

def test_user_trace_names_survive_a_refresh():
	vna = make_canned(TWO_CHANNELS)
	vna.refresh_channels_and_traces()
	vna.add_trace(1, "mine", Ctg.MEAS_S12) # becomes Ch1 trace 3
	
	vna.relay.table.update({"CALC1:PAR:COUN?": "+3", "CALC1:PAR3:DEF?": "S12"}) # instrument now reports it
	vna.refresh_channels_and_traces()
	
	assert "mine" in [t.id_str for t in vna.state.traces]
	assert vna._trace_addr["mine"] == (1, 3)

def test_trace_data_is_complex_and_uses_the_instrument_stimulus_axis():
	raw = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0] # (re, im) x 3
	vna = make_canned(TWO_CHANNELS, binary={
		"CALC1:SEL:DATA:SDAT?": raw,
		"SENS1:FREQ:DATA?": [1e6, 5e8, 1e9],
	})
	vna.refresh_channels_and_traces()
	data = vna.get_trace_data("Ch1_Tr2")
	
	assert list(data["y"]) == [1+2j, 3+4j, 5+6j]
	assert data["x"] == [1e6, 5e8, 1e9]
	sent = vna.relay.sent
	assert sent.index("CALC1:PAR2:SEL") < sent.index("CALC1:SEL:DATA:SDAT?")
	assert "FORM:DATA REAL" in sent and "FORM:BORD SWAP" in sent

def test_trace_data_for_missing_trace_is_none():
	vna = make_canned(TWO_CHANNELS)
	vna.refresh_channels_and_traces()
	assert vna.get_trace_data("nope") is None

def test_clear_traces_resets_each_channel_to_one_trace():
	vna = make_canned(TWO_CHANNELS)
	vna.refresh_channels_and_traces()
	vna.clear_traces()
	
	sent = writes(vna)
	assert "CALC1:PAR:COUN 1" in sent and "CALC2:PAR:COUN 1" in sent

# ---------------------------------------------------------------------------
# TDR (TDRMixin)
# ---------------------------------------------------------------------------

from constellation.all import TDRMixin, tdr_time_to_distance

def tdr_vna(table=None, binary=None):
	vna = make_canned({**TWO_CHANNELS, **(table or {})}, binary)
	vna.refresh_channels_and_traces()
	return vna

def test_mixin_is_discovered_and_gets_a_state_fragment():
	vna = KeysightE5070("DUMMY", make_log(), dummy=True)
	assert "tdr" in vna.state.state_fragments

def test_dummy_tdr_settings_round_trip():
	vna = KeysightE5070("DUMMY", make_log(), dummy=True)
	name = vna.state.traces[vna.first_trace].id_str
	
	assert vna.get_tdr_enable(name) is False
	vna.set_tdr_enable(True, name)
	vna.set_tdr_mode(TDRMixin.MODE_BANDPASS, name)
	vna.set_tdr_stimulus(TDRMixin.STIM_IMPULSE, name)
	vna.set_tdr_time_stop(25e-9, name)
	vna.set_tdr_window(TDRMixin.WINDOW_MAXIMUM, name)
	vna.set_tdr_edge_time(50e-12, name)
	
	assert vna.get_tdr_enable(name) is True
	assert vna.get_tdr_mode(name) == TDRMixin.MODE_BANDPASS
	assert vna.get_tdr_stimulus(name) == TDRMixin.STIM_IMPULSE
	assert vna.get_tdr_time_stop(name) == pytest.approx(25e-9)
	assert vna.get_tdr_window(name) == TDRMixin.WINDOW_MAXIMUM
	assert vna.get_tdr_edge_time(name) == pytest.approx(50e-12)

def test_dummy_tdr_data_follows_the_configured_span_and_has_structure():
	vna = KeysightE5070("DUMMY", make_log(), dummy=True)
	name = vna.state.traces[vna.first_trace].id_str
	vna.set_tdr_time_start(0.0, name)
	vna.set_tdr_time_stop(20e-9, name)
	
	data = vna.get_tdr_data(name)
	assert data["x_units"] == "s"
	assert data["x"][0] == pytest.approx(0.0) and data["x"][-1] == pytest.approx(20e-9)
	assert len(data["x"]) == len(data["y"]) == vna.get_num_points()
	assert not any(isinstance(v, complex) for v in data["y"])
	assert data["y"][0] == pytest.approx(0.0, abs=1e-6)    # matched line before the first discontinuity
	assert data["y"][-1] == pytest.approx(1.0, abs=1e-3)   # open circuit at the end

def test_tdr_on_unknown_trace_is_refused_and_creates_no_state():
	vna = KeysightE5070("DUMMY", make_log(), dummy=True)
	vna.set_tdr_enable(True, "nope")
	assert vna.get_tdr_enable("nope") is None
	assert vna.get_tdr_data("nope") is None
	assert len(list(vna.state.state_fragments["tdr"].traces)) == 0

def test_tdr_scpi_selects_the_trace_first_and_uses_its_channel():
	vna = tdr_vna()
	vna.relay.sent.clear()
	vna.set_tdr_enable(True, "Ch2_Tr1")
	vna.set_tdr_mode(TDRMixin.MODE_LOWPASS, "Ch1_Tr2")
	vna.set_tdr_stimulus(TDRMixin.STIM_STEP, "Ch1_Tr2")
	vna.set_tdr_time_start(-1e-9, "Ch1_Tr2")
	vna.set_tdr_time_stop(5e-9, "Ch1_Tr2")
	vna.set_tdr_window(TDRMixin.WINDOW_NORMAL, "Ch1_Tr2")
	
	# Setters read the value back, which selects the trace again - so compare the commands that
	# do something, and check the select that precedes the first one separately.
	assert writes(vna)[0] == "CALC2:PAR1:SEL"
	assert [c for c in writes(vna) if not c.endswith(":SEL")] == [
		"CALC2:TRAN:TIME:STAT ON", "CALC1:TRAN:TIME:TYPE LPAS", "CALC1:TRAN:TIME:STIM STEP",
		"CALC1:TRAN:TIME:STAR -1e-09", "CALC1:TRAN:TIME:STOP 5e-09", "CALC1:TRAN:TIME:KBES 6.0",
	]
	# ...and every write is preceded by a select of the right trace
	sent = writes(vna)
	assert sent.index("CALC1:TRAN:TIME:TYPE LPAS") > sent.index("CALC1:PAR2:SEL")

def test_tdr_getters_parse_replies_and_update_state():
	vna = tdr_vna({"CALC1:TRAN:TIME:STAT?": "+1", "CALC1:TRAN:TIME:TYPE?": "BPAS",
		"CALC1:TRAN:TIME:STIM?": "IMP", "CALC1:TRAN:TIME:STAR?": "-1.0E-9", "CALC1:TRAN:TIME:KBES?": "+13"})
	n = "Ch1_Tr1"
	
	assert vna.get_tdr_enable(n) is True
	assert vna.get_tdr_mode(n) == TDRMixin.MODE_BANDPASS
	assert vna.get_tdr_stimulus(n) == TDRMixin.STIM_IMPULSE
	assert vna.get_tdr_time_start(n) == pytest.approx(-1e-9)
	assert vna.get_tdr_window(n) == TDRMixin.WINDOW_MAXIMUM
	
	entry = list(vna.state.state_fragments["tdr"].traces)[0]
	assert entry.trace_name == n and entry.enabled is True and entry.mode == TDRMixin.MODE_BANDPASS

def test_tdr_settings_are_tracked_per_trace():
	vna = tdr_vna({"CALC1:TRAN:TIME:STAT?": "1"})
	vna.get_tdr_enable("Ch1_Tr1")
	vna.set_tdr_enable(False, "Ch1_Tr2")
	# set_ reads back through the (canned) getter, which answers "1" - what matters is two entries
	assert sorted(e.trace_name for e in vna.state.state_fragments["tdr"].traces) == ["Ch1_Tr1", "Ch1_Tr2"]

def test_edge_time_uses_rise_time_for_a_step_and_width_for_an_impulse():
	step = tdr_vna({"CALC1:TRAN:TIME:TYPE?": "LPAS", "CALC1:TRAN:TIME:STIM?": "STEP"})
	step.relay.sent.clear()
	step.set_tdr_edge_time(1e-10, "Ch1_Tr1")
	assert "CALC1:TRAN:TIME:STEP:RTIM 1e-10" in step.relay.sent
	
	imp = tdr_vna({"CALC1:TRAN:TIME:TYPE?": "LPAS", "CALC1:TRAN:TIME:STIM?": "IMP"})
	imp.relay.sent.clear()
	imp.set_tdr_edge_time(1e-10, "Ch1_Tr1")
	assert "CALC1:TRAN:TIME:IMP:WIDT 1e-10" in imp.relay.sent
	
	# Band-pass is impulse-only, whatever STIM says
	bp = tdr_vna({"CALC1:TRAN:TIME:TYPE?": "BPAS", "CALC1:TRAN:TIME:STIM?": "STEP"})
	bp.relay.sent.clear()
	bp.set_tdr_edge_time(1e-10, "Ch1_Tr1")
	assert "CALC1:TRAN:TIME:IMP:WIDT 1e-10" in bp.relay.sent

def test_lowpass_grid_action_refreshes_the_channel_frequencies():
	vna = tdr_vna()
	vna.relay.sent.clear()
	vna.relay.table["SENS1:FREQ:STAR?"] = "+3.0E+6"
	vna.apply_tdr_lowpass_grid("Ch1_Tr1")
	
	assert "CALC1:TRAN:TIME:LPFR" in vna.relay.sent
	assert vna.state.get(["channels", "freq_start"], indices=[1]) == pytest.approx(3e6)

def test_tdr_data_is_real_with_a_time_axis_from_the_configured_span():
	vna = tdr_vna({"CALC1:TRAN:TIME:STAR?": "0", "CALC1:TRAN:TIME:STOP?": "+4.0E-9", "CALC1:SEL:FORM?": "REAL"},
		binary={"CALC1:SEL:DATA:FDAT?": [0.0, 0, 0.5, 0, 1.0, 0, 1.0, 0, 0.9, 0]})
	data = vna.get_tdr_data("Ch1_Tr1")
	
	assert data["y"] == [0.0, 0.5, 1.0, 1.0, 0.9]
	assert data["x"] == pytest.approx([0, 1e-9, 2e-9, 3e-9, 4e-9])
	assert data["x_units"] == "s" and data["y_units"] == "unitless"
	sent = vna.relay.sent
	assert sent.index("CALC1:PAR1:SEL") < sent.index("CALC1:SEL:DATA:FDAT?")

def test_tdr_sweep_is_stored_in_the_tdr_state_and_kept_when_a_read_fails():
	vna = tdr_vna({"CALC1:TRAN:TIME:STAR?": "0", "CALC1:TRAN:TIME:STOP?": "+4.0E-9", "CALC1:SEL:FORM?": "REAL"},
		binary={"CALC1:SEL:DATA:FDAT?": [0.0, 0, 0.5, 0, 1.0, 0]})
	data = vna.get_tdr_data("Ch1_Tr1")
	
	slot = vna._tdr_slot("Ch1_Tr1")
	stored = vna.state.get(["traces", "data"], indices=[slot], fragment="tdr")
	assert stored == data and stored["y"] == [0.0, 0.5, 1.0]
	# The frequency-domain sweep on the core trace is a separate field and is not touched.
	assert vna.state.get(["traces", "data"], indices=[vna._get_trace_idx("Ch1_Tr1")]) != stored
	
	# A failed transfer must not wipe the last good sweep.
	vna.relay.binary["CALC1:SEL:DATA:FDAT?"] = []
	assert vna.get_tdr_data("Ch1_Tr1") is None
	assert vna.state.get(["traces", "data"], indices=[slot], fragment="tdr") == stored

def test_every_tdr_setting_has_a_field_in_the_tdr_state():
	from constellation.all import TDRMixin, VNATDRTraceState
	
	getters = {n for n in dir(TDRMixin) if n.startswith("get_tdr_")}
	by_field = {"get_tdr_window_beta": "window_beta", "get_tdr_gate_enable": "gate_enabled",
		"get_tdr_gate_type": "gate_type", "get_tdr_gate_shape": "gate_shape",
		"get_tdr_gate_start": "gate_start", "get_tdr_gate_stop": "gate_stop",
		"get_tdr_gate_center": "gate_center", "get_tdr_gate_span": "gate_span",
		"get_tdr_enable": "enabled", "get_tdr_mode": "mode", "get_tdr_stimulus": "stimulus",
		"get_tdr_time_start": "time_start", "get_tdr_time_stop": "time_stop", "get_tdr_window": "window",
		"get_tdr_edge_time": "edge_time", "get_tdr_data": "data"}
	
	assert getters == set(by_field), "a new TDR getter needs a state field (and an entry here)"
	assert set(by_field.values()) <= set(VNATDRTraceState.__state_fields__)

def _tdr_entry(vna, name="Ch1_Tr1"):
	return vna.state.state_fragments["tdr"].traces[vna._tdr_slot(name)]

def test_gate_scpi_selects_the_trace_and_uses_its_channel():
	vna = tdr_vna()
	vna.relay.sent.clear()
	vna.set_tdr_gate_enable(True, "Ch2_Tr1")
	vna.set_tdr_gate_type(TDRMixin.GATE_NOTCH, "Ch1_Tr2")
	vna.set_tdr_gate_shape(TDRMixin.GATE_SHAPE_WIDE, "Ch1_Tr2")
	vna.set_tdr_gate_start(-1e-9, "Ch1_Tr2")
	vna.set_tdr_gate_stop(3e-9, "Ch1_Tr2")
	vna.set_tdr_gate_center(1e-9, "Ch1_Tr2")
	vna.set_tdr_gate_span(2e-9, "Ch1_Tr2")
	
	assert writes(vna)[0] == "CALC2:PAR1:SEL"
	assert [c for c in writes(vna) if not c.endswith(":SEL")] == [
		"CALC2:FILT:TIME:STAT ON", "CALC1:FILT:TIME:TYPE NOTC", "CALC1:FILT:TIME:SHAP WIDE",
		"CALC1:FILT:TIME:STAR -1e-09", "CALC1:FILT:TIME:STOP 3e-09",
		"CALC1:FILT:TIME:CENT 1e-09", "CALC1:FILT:TIME:SPAN 2e-09",
	]

def test_gate_getters_parse_replies_into_state():
	vna = tdr_vna({"CALC1:FILT:TIME:STAT?": "1", "CALC1:FILT:TIME:TYPE?": "NOTC", "CALC1:FILT:TIME:SHAP?": "MAX",
		"CALC1:FILT:TIME:STAR?": "-1.0E-9", "CALC1:FILT:TIME:STOP?": "+3.0E-9",
		"CALC1:FILT:TIME:CENT?": "+1.0E-9", "CALC1:FILT:TIME:SPAN?": "+4.0E-9"})
	n = "Ch1_Tr1"
	
	assert vna.get_tdr_gate_enable(n) is True
	assert vna.get_tdr_gate_type(n) == TDRMixin.GATE_NOTCH
	assert vna.get_tdr_gate_shape(n) == TDRMixin.GATE_SHAPE_MAXIMUM
	assert vna.get_tdr_gate_start(n) == pytest.approx(-1e-9)
	assert vna.get_tdr_gate_span(n) == pytest.approx(4e-9)
	e = _tdr_entry(vna)
	assert (e.gate_enabled, e.gate_type, e.gate_shape) == (True, TDRMixin.GATE_NOTCH, TDRMixin.GATE_SHAPE_MAXIMUM)
	assert e.gate_stop is None  # never read, so never invented

def test_setting_a_gate_edge_rereads_the_whole_gate_because_the_instrument_moves_the_rest():
	vna = tdr_vna({"CALC1:FILT:TIME:STAR?": "0", "CALC1:FILT:TIME:STOP?": "+4.0E-9",
		"CALC1:FILT:TIME:CENT?": "+2.0E-9", "CALC1:FILT:TIME:SPAN?": "+4.0E-9"})
	vna.set_tdr_gate_start(0, "Ch1_Tr1")
	
	e = _tdr_entry(vna)
	assert (e.gate_start, e.gate_stop, e.gate_center, e.gate_span) == pytest.approx((0, 4e-9, 2e-9, 4e-9))

def test_window_beta_is_written_and_read_exactly_and_not_rounded_to_a_preset():
	vna = tdr_vna({"CALC1:TRAN:TIME:KBES?": "+9"})
	vna.relay.sent.clear()
	vna.set_tdr_window_beta(9, "Ch1_Tr1")
	
	assert "CALC1:TRAN:TIME:KBES 9" in writes(vna)
	e = _tdr_entry(vna)
	assert e.window_beta == 9.0                      # the exact value...
	assert e.window == TDRMixin.WINDOW_NORMAL        # ...while the preset field is still just the nearest

def test_setting_the_window_rereads_beta_and_edge_time_which_the_instrument_changes_with_it():
	vna = tdr_vna({"CALC1:TRAN:TIME:KBES?": "+13", "CALC1:TRAN:TIME:TYPE?": "LPAS",
		"CALC1:TRAN:TIME:STIM?": "STEP", "CALC1:TRAN:TIME:STEP:RTIM?": "+2.5E-10"})
	vna.set_tdr_window(TDRMixin.WINDOW_MAXIMUM, "Ch1_Tr1")
	
	e = _tdr_entry(vna)
	assert e.window_beta == 13.0 and e.edge_time == pytest.approx(2.5e-10)

def test_dummy_gate_and_window_settings_stay_self_consistent():
	vna = KeysightE5070("DUMMY", make_log(), dummy=True, relay=_CannedRelay())
	name = vna.state.traces[vna.first_trace].id_str
	
	vna.set_tdr_gate_start(1e-9, name)
	vna.set_tdr_gate_stop(5e-9, name)
	assert vna.get_tdr_gate_center(name) == pytest.approx(3e-9)
	assert vna.get_tdr_gate_span(name) == pytest.approx(4e-9)
	vna.set_tdr_gate_center(10e-9, name)
	assert vna.get_tdr_gate_start(name) == pytest.approx(8e-9)
	
	vna.set_tdr_window(TDRMixin.WINDOW_MAXIMUM, name)
	assert vna.get_tdr_window_beta(name) == 13.0
	vna.set_tdr_window_beta(0.2, name)
	assert vna.get_tdr_window(name) == TDRMixin.WINDOW_MINIMUM
	
	vna.set_tdr_gate_enable(True, name)
	vna.set_tdr_gate_type(TDRMixin.GATE_NOTCH, name)
	assert vna.get_tdr_gate_enable(name) is True and vna.get_tdr_gate_type(name) == TDRMixin.GATE_NOTCH

def test_has_tdr_option_reads_the_option_list():
	assert make_canned({"*OPT?": '"245,010,SA1"'}).has_tdr_option() is True
	assert make_canned({"*OPT?": "245"}).has_tdr_option() is False

def test_tdr_time_to_distance_is_round_trip():
	assert tdr_time_to_distance(10e-9) == pytest.approx(1.499, abs=1e-3)       # 10 ns round trip ~ 1.5 m in free space
	assert tdr_time_to_distance(10e-9, velocity_factor=0.66) == pytest.approx(0.989, abs=1e-3)

def test_refresh_puts_back_the_trace_the_user_had_selected():
	# Reading a trace's format selects it; the front-panel selection must end where it started.
	vna = make_canned({**TWO_CHANNELS, "SERV:CHAN1:TRAC:ACT?": "+2", "SERV:CHAN2:TRAC:ACT?": "+1"})
	vna.refresh_channels_and_traces()
	
	sel = [c for c in writes(vna) if c.endswith(":SEL")]
	assert [c for c in sel if c.startswith("CALC1")][-1] == "CALC1:PAR2:SEL"
	assert [c for c in sel if c.startswith("CALC2")][-1] == "CALC2:PAR1:SEL"


# ---- Port power: global vs per-port, and coupling ----

PORTS = {**TWO_CHANNELS, "SERV:PORT:COUN?": "+4"}

def _port_vna(extra=None):
	vna = make_canned({**PORTS, **(extra or {})})
	vna.refresh_channels_and_traces()
	vna.relay.sent.clear()
	return vna

def test_global_rf_power_recouples_the_ports_before_setting_the_level():
	vna = _port_vna()
	vna.set_rf_power(-20, channel=1)
	assert [c for c in writes(vna) if not c.endswith(":SEL")][:2] == ["SOUR1:POW:PORT:COUP ON", "SOUR1:POW -20"]

def test_port_rf_power_decouples_and_sets_only_that_port():
	vna = _port_vna()
	vna.set_rf_power(-35, channel=1, port=2)
	assert writes(vna) == ["SOUR1:POW:PORT:COUP OFF", "SOUR1:POW:PORT2 -35"]

def test_couple_port_power_scpi_and_getters():
	vna = _port_vna({"SOUR1:POW:PORT:COUP?": "0", "SOUR1:POW:PORT3?": "-42.5", "SOUR1:POW?": "-10"})
	vna.set_couple_port_power(False, channel=1)
	assert "SOUR1:POW:PORT:COUP OFF" in writes(vna)
	assert vna.get_couple_port_power(1) is False
	assert vna.get_rf_power(1, 3) == -42.5
	assert vna.get_rf_power(1) == -10.0   # the channel's global level, not a port's

def test_refresh_reads_the_port_count_and_each_ports_power():
	vna = make_canned({**PORTS, "SOUR1:POW:PORT:COUP?": "0", "SOUR1:POW:PORT1?": "-10", "SOUR1:POW:PORT4?": "-50"})
	vna.refresh_channels_and_traces()
	ch = vna.state.channels[1]
	assert vna.state.num_ports == 4
	assert [p for p, _ in ch.ports.populated_items()] == [1, 2, 3, 4]
	assert ch.ports[4].power == -50.0 and ch.couple_port_power is False

def test_dummy_ports_follow_the_channel_while_coupled_and_decouple_on_a_port_set():
	vna = KeysightE5070("DUMMY", make_log(), dummy=True, relay=_CannedRelay())
	assert vna.get_couple_port_power(1) is True
	
	vna.set_rf_power(-30, channel=1)
	assert vna.get_rf_power(1, 1) == vna.get_rf_power(1, 2) == -30
	
	vna.set_rf_power(-45, channel=1, port=2)
	assert vna.get_couple_port_power(1) is False
	assert (vna.get_rf_power(1, 1), vna.get_rf_power(1, 2), vna.get_rf_power(1)) == (-30, -45, -30)
	
	vna.set_couple_port_power(True, channel=1)   # re-coupling pulls the ports back to the channel level
	assert vna.get_couple_port_power(1) is True and vna.get_rf_power(1, 2) == -30
	
	vna.set_rf_power(-45, channel=1, port=2)
	vna.set_rf_power(-12, channel=1)            # a global set re-couples too
	assert vna.get_couple_port_power(1) is True and vna.get_rf_power(1, 2) == -12


def test_a_channel_setter_reads_back_and_updates_that_channel_not_channel_one():
	""" The category's setters passed `self.get_freq_start` etc. as the readback with no arguments,
	so every one of them read CHANNEL 1 whatever channel had been set - channel 2's state was never
	updated, and channel 1's was overwritten with its own value. """
	vna = make_canned({**TWO_CHANNELS, "SENS1:FREQ:STAR?": "+1.0E+6", "SENS2:FREQ:STAR?": "+7.0E+6",
		"SENS2:FREQ:STOP?": "+8.0E+6", "SENS2:SWE:POIN?": "+401", "SENS2:BAND?": "+5.0E+3", "SENS2:CORR:STAT?": "1"})
	vna.refresh_channels_and_traces()
	vna.relay.sent.clear()
	
	vna.set_freq_start(7e6, channel=2)
	vna.set_freq_end(8e6, channel=2)
	vna.set_num_points(401, channel=2)
	vna.set_res_bandwidth(5e3, channel=2)
	vna.set_cal_enabled(True, channel=2)
	
	queried = [c for c in vna.relay.sent if c.endswith("?")]
	assert queried == ["SENS2:FREQ:STAR?", "SENS2:FREQ:STOP?", "SENS2:SWE:POIN?", "SENS2:BAND?", "SENS2:CORR:STAT?"]
	ch2 = vna.state.channels[2]
	assert (ch2.freq_start, ch2.freq_end, ch2.num_points, ch2.res_bw, ch2.cal_enabled) == (7e6, 8e6, 401, 5e3, True)
	assert vna.state.channels[1].freq_start == 1e6
