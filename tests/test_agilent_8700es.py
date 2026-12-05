""" Agilent / HP 8700ES driver, against a small FAKE INSTRUMENT that tracks the active channel and
per-channel settings the way the guide describes. It proves the driver addresses the right channel,
restores the one the user had, and speaks the documented mnemonics; it says nothing about what a real
8720ES does, which is unverified. """

import re

import numpy as np
import pytest
import pylogfile.base as plf

from constellation.relay import CommandRelay
from constellation.all import Agilent8700ES, VectorNetworkAnalyzerCtg as Ctg

class _Fake8700(CommandRelay):
	""" Interprets the commands the driver uses. `active` is the channel commands act on. """

	def __init__(self, active=2):
		super().__init__()
		self.active = active
		self.meas = {1: "S11", 2: "S21", 3: "S11", 4: "S22"}
		self.fmt = {1: "LOGM", 2: "PHAS", 3: "DELA", 4: "LOGM"}
		self.s = {c: {"STAR": 3e5, "STOP": 3e9, "POIN": 201, "IFBW": 3000, "POWE": 0.0, "CORR": 0, "PORTP": 1} for c in (1, 2, 3, 4)}
		self.souce = 1
		self.sent, self.queue = [], []

	def connect(self): return True
	def close(self): pass
	def query_binary(self, cmd, datatype='B'): return True, []

	def _do(self, part):
		part = part.strip()
		if part == "OPC?": return "1"
		if part == "*IDN?": return "HEWLETT PACKARD,8720ES,US123,7.74"
		if part == "OUTPCHAN": return str(self.active)
		if m := re.fullmatch(r"CHAN(\d)", part): self.active = int(m.group(1)); return None
		if part.endswith("?"):
			name = part[:-1]
			if name in ("S11", "S12", "S21", "S22"): return "1" if self.meas[self.active] == name else "0"
			if name in ("LOGM", "PHAS", "SMIC", "POLA", "SWR", "LINM", "REAL", "IMAG", "DELA"): return "1" if self.fmt[self.active] == name else "0"
			if name == "SOUP": return str(self.souce)
			return f"{self.s[self.active][name]}"
		if part in ("S11", "S12", "S21", "S22"): self.meas[self.active] = part; return None
		if part == "PORTPCPLD": self.s[self.active]["PORTP"] = 1; return None
		if part == "PORTPUNCPLD": self.s[self.active]["PORTP"] = 0; return None
		if part in ("CORRON", "CORROFF"): self.s[self.active]["CORR"] = int(part == "CORRON"); return None
		if part in ("SOUPON", "SOUPOFF"): self.souce = int(part == "SOUPON"); return None
		if part == "OUTPDATA":
			n = int(self.s[self.active]["POIN"])
			self.queue = [f"{0.5*i/n:+.6E},{-0.25*i/n:+.6E}" for i in range(n)]
			return None
		if m := re.fullmatch(r"(STAR|STOP|POIN|IFBW|POWE)(-?[0-9.]+)", part): self.s[self.active][m.group(1)] = float(m.group(2)); return None
		return None

	def write(self, cmd):
		self.sent.append(cmd)
		for part in cmd.split(";"):
			if part.strip(): self._do(part)
		return True

	def query(self, cmd):
		self.sent.append(cmd)
		reply = None
		for part in cmd.split(";"):
			if part.strip():
				r = self._do(part)
				reply = r if r is not None else reply
		return True, reply if reply is not None else ""

	def read(self):
		return True, (self.queue.pop(0) if self.queue else "")

def _vna(active=2, **kwargs):
	log = plf.LogPile()
	log.terminal_level = plf.CRITICAL
	relay = _Fake8700(active)
	vna = Agilent8700ES("fake", log, relay=relay, **kwargs)
	vna.online = True
	return vna, relay

def _writes(relay):
	return [c for c in relay.sent if not c.endswith("?") and "?;" not in c]

def test_constructs_with_every_abstract_method_implemented():
	vna, _ = _vna()
	assert vna.max_channels == 4

def test_setters_make_the_channel_active_first_and_use_the_documented_mnemonics():
	vna, relay = _vna(active=1)
	relay.sent.clear()

	vna.set_freq_start(1e9, channel=3)
	vna.set_freq_end(2e9, channel=3)
	vna.set_num_points(401, channel=3)
	vna.set_res_bandwidth(1000, channel=3)
	vna.set_cal_enabled(True, channel=3)
	vna.set_rf_enable(False)

	assert relay.sent[0] == "OPC?;CHAN3;"            # selected, and waited on, before the first set
	for cmd in ("STAR1000000000.0", "STOP2000000000.0", "POIN401", "IFBW1000.0", "CORRON", "SOUPOFF"):
		assert cmd in relay.sent
	assert relay.s[3]["STAR"] == 1e9 and relay.s[1]["STAR"] == 3e5   # channel 1 was not touched
	assert vna.state.get(["channels", "freq_start"], indices=[3]) == 1e9   # and channel 3's state follows

def test_numbers_are_sent_without_exponents():
	from constellation.instrument_control.vector_network_analyzer.drivers.Agilent_8700ES_dvr import _num
	assert _num(1e9) == "1000000000.0" and _num(1e-5) == "0.00001" and _num(-12.5) == "-12.5"

def test_getters_parse_replies_for_the_requested_channel():
	vna, relay = _vna()
	relay.s[4]["POIN"] = 801
	relay.s[4]["STAR"] = 5e6
	assert vna.get_num_points(4) == 801
	assert vna.get_freq_start(4) == 5e6
	assert vna.state.get(["channels", "num_points"], indices=[4]) == 801

def test_refresh_reads_every_channel_and_restores_the_one_the_user_had_active():
	vna, relay = _vna(active=3)
	vna.refresh_channels_and_traces()

	assert relay.active == 3
	assert [c for c, _ in vna.state.channels.populated_items()] == [1, 2, 3, 4]
	traces = list(vna.state.traces)
	assert [t.id_str for t in traces] == ["Ch1", "Ch2", "Ch3", "Ch4"]
	assert [t.measurement for t in traces] == [Ctg.MEAS_S11, Ctg.MEAS_S21, Ctg.MEAS_S11, Ctg.MEAS_S22]
	assert [t.format for t in traces] == [Ctg.FORM_LOG_MAG, Ctg.FORM_PHASE, Ctg.FORM_OTHER, Ctg.FORM_LOG_MAG]  # DELA -> other
	assert vna.state.get(["channels", "freq_start"], indices=[2]) == 3e5
	assert vna.state.get(["channels", "couple_port_power"], indices=[1]) is True

def test_refresh_selects_each_channel_once_not_once_per_parameter():
	vna, relay = _vna(active=1)
	relay.sent.clear()
	vna.refresh_channels_and_traces()
	selects = [c for c in relay.sent if c.startswith("OPC?;CHAN")]
	# one per channel, then the original (channel 1) put back
	assert selects == ["OPC?;CHAN1;", "OPC?;CHAN2;", "OPC?;CHAN3;", "OPC?;CHAN4;", "OPC?;CHAN1;"]

def test_global_power_recouples_the_ports_then_sets_the_level():
	vna, relay = _vna(active=1)
	relay.s[2]["PORTP"] = 0
	relay.sent.clear()
	vna.set_rf_power(-20, channel=2)
	assert _writes(relay) == ["PORTPCPLD", "POWE-20.0"]
	assert vna.get_couple_port_power(2) is True

def test_decoupling_and_coupling_commands():
	vna, relay = _vna()
	vna.set_couple_port_power(False, channel=1)
	assert relay.s[1]["PORTP"] == 0 and vna.get_couple_port_power(1) is False
	vna.set_couple_port_power(True, channel=1)
	assert relay.s[1]["PORTP"] == 1

def test_single_port_power_is_refused_rather_than_guessed():
	vna, relay = _vna()
	relay.sent.clear()
	vna.set_rf_power(-30, channel=1, port=2)
	assert not any(c.startswith(("POWE", "PORTP")) for c in _writes(relay))   # nothing written to the instrument

def test_port_count_is_two():
	vna, _ = _vna()
	assert vna.get_num_ports() == 2

def test_trace_data_is_complex_and_has_a_frequency_axis_from_the_sweep():
	vna, relay = _vna()
	relay.s[1]["POIN"], relay.s[1]["STAR"], relay.s[1]["STOP"] = 11, 1e6, 11e6
	vna.refresh_channels_and_traces()

	data = vna.get_trace_data("Ch1")

	assert len(data["y"]) == 11 and np.iscomplexobj(data["y"])
	assert data["y"][5] == pytest.approx(complex(0.5*5/11, -0.25*5/11))
	assert data["x"][0] == 1e6 and data["x"][-1] == 11e6 and len(data["x"]) == 11
	assert "FORM4" in relay.sent and "OUTPDATA" in relay.sent

def test_trace_data_for_an_unknown_trace_or_a_short_read_is_none():
	vna, relay = _vna()
	vna.refresh_channels_and_traces()
	assert vna.get_trace_data("nope") is None

	relay.s[1]["POIN"] = 5
	orig = relay.read
	relay.read = lambda: (True, "garbage") if len(relay.queue) < 3 else orig()
	assert vna.get_trace_data("Ch1") is None

def test_add_trace_replaces_the_channels_measurement_and_name():
	vna, relay = _vna()
	vna.refresh_channels_and_traces()

	assert vna.add_trace(2, "through", Ctg.MEAS_S12)
	assert relay.meas[2] == "S12"
	assert [t.id_str for t in vna.state.traces] == ["Ch1", "through", "Ch3", "Ch4"]
	assert vna._get_trace_idx("Ch2") is None   # the old name is gone

	assert not vna.add_trace(1, "through", Ctg.MEAS_S11)   # name belongs to channel 2
	assert not vna.add_trace(9, "x", Ctg.MEAS_S11)         # no such channel
	assert not vna.add_trace(1, "x", "meas-bogus")
	assert not vna.add_trace(1, "", Ctg.MEAS_S11)

def test_clear_traces_forgets_custom_names():
	vna, relay = _vna()
	vna.refresh_channels_and_traces()
	vna.add_trace(2, "through", Ctg.MEAS_S12)
	vna.clear_traces()
	assert [t.id_str for t in vna.state.traces] == ["Ch1", "Ch2", "Ch3", "Ch4"]

def test_user_trace_names_survive_a_refresh():
	vna, _ = _vna()
	vna.refresh_channels_and_traces()
	vna.add_trace(3, "mine", Ctg.MEAS_S22)
	vna.refresh_channels_and_traces()
	assert "mine" in [t.id_str for t in vna.state.traces]

def test_dummy_mode_constructs_and_reads_back():
	log = plf.LogPile()
	log.terminal_level = plf.CRITICAL
	vna = Agilent8700ES("DUMMY", log, dummy=True, relay=_Fake8700())
	assert vna.get_freq_start() is not None and vna.get_couple_port_power(1) is True
	vna.set_rf_power(-30, channel=1, port=2)
	assert vna.get_rf_power(1, 2) == -30 and vna.get_couple_port_power(1) is False


# ---- Regressions from the first real-hardware session ----

def test_a_channel_number_is_accepted_as_the_trace_identifier():
	""" `vna.get_trace_data(1)` failed with "Trace '1' does not exist" because traces are addressed by
	name ("Ch1"). A channel has exactly one trace, so its number is accepted too. """
	vna, relay = _vna()
	relay.s[2]["POIN"] = 5
	vna.refresh_channels_and_traces()

	by_number = vna.get_trace_data(2)
	by_name = vna.get_trace_data("Ch2")

	assert by_number is not None and len(by_number["y"]) == 5
	assert list(by_number["y"]) == list(by_name["y"])
	assert vna.state.traces[vna._get_trace_idx(2)].data["y"] is not None

def test_a_channel_number_follows_a_renamed_trace():
	vna, _ = _vna()
	vna.refresh_channels_and_traces()
	vna.add_trace(3, "mine", Ctg.MEAS_S22)
	assert vna._get_trace_idx(3) == vna._get_trace_idx("mine") is not None
	assert vna._address_of(3) == 3

def test_an_unknown_trace_fails_once_with_the_known_names_and_no_state_error(capsys):
	""" The driver's real error used to be followed by "Cannot set state. Parameter traces is an
	IndexedList and requires indices[0]" from the category writing into state at index None. """
	log = plf.LogPile()
	log.terminal_level = plf.ERROR
	vna = Agilent8700ES("fake", log, relay=_Fake8700())
	vna.online = True
	vna.refresh_channels_and_traces()
	capsys.readouterr()

	assert vna.get_trace_data(9) is None
	assert vna.get_trace_data("nope") is None

	out = capsys.readouterr().out
	assert "Cannot set state" not in out and "requires indices" not in out
	assert out.count("does not exist") == 2 and "'Ch1'" in out   # says what the valid names are

def test_a_failed_read_does_not_overwrite_the_last_good_sweep():
	vna, relay = _vna()
	relay.s[1]["POIN"] = 4
	vna.refresh_channels_and_traces()
	good = vna.get_trace_data("Ch1")
	stored = vna.state.traces[vna._get_trace_idx("Ch1")].data

	orig = relay.read
	relay.read = lambda: (True, "garbage") if len(relay.queue) < 3 else orig()
	assert vna.get_trace_data("Ch1") is None
	assert vna.state.traces[vna._get_trace_idx("Ch1")].data is stored

def test_a_bad_point_drains_the_rest_so_the_next_query_is_not_poisoned():
	vna, relay = _vna()
	relay.s[1]["POIN"] = 6
	vna.refresh_channels_and_traces()

	orig = relay.read
	def read():
		ok, line = orig()
		return (ok, "garbage") if len(relay.queue) == 4 else (ok, line)   # the 2nd point arrives corrupted
	relay.read = read
	assert vna.get_trace_data("Ch1") is None
	assert relay.queue == []                                                       # nothing left in the buffer

def test_channel_switches_and_data_reads_use_the_long_timeout():
	vna, relay = _vna()
	entered = []
	import contextlib

	@contextlib.contextmanager
	def spy():
		entered.append(True)
		yield
	relay.long_operation = spy
	vna.refresh_channels_and_traces()
	n_refresh = len(entered)

	vna.get_trace_data("Ch1")
	assert n_refresh >= 4          # each channel switch (OPC? can wait out a whole sweep)
	assert len(entered) > n_refresh  # and the array read


# ---- Discovery must not require refresh_state() ----

def test_first_call_on_a_trace_needs_no_refresh_state_and_visits_only_its_channel():
	""" get_trace_data() on a fresh driver failed with "does not exist" until refresh_state() ran. """
	vna, relay = _vna()
	relay.s[1]["POIN"] = 5
	assert not list(vna.state.traces)          # nothing discovered yet

	relay.sent.clear()
	by_number = vna.get_trace_data(1)
	assert by_number is not None and len(by_number["y"]) == 5
	assert [t.id_str for t in vna.state.traces] == ["Ch1", "Ch2", "Ch3", "Ch4"]
	assert [c for c in relay.sent if c.startswith("OPC?;CHAN")] == ["OPC?;CHAN1;"]   # no full scan

	vna2, relay2 = _vna()
	relay2.s[1]["POIN"] = 5
	assert vna2.get_trace_data("Ch1") is not None

def test_discovery_runs_once_and_an_unknown_name_afterwards_is_a_real_error():
	vna, relay = _vna()
	vna.get_trace_data("Ch1")
	relay.sent.clear()
	assert vna.get_trace_data("nope") is None
	assert not any(c.startswith("OPC?;CHAN") for c in relay.sent)   # no re-scan for a bad name

def test_add_trace_and_find_trace_discover_first():
	vna, relay = _vna()
	assert vna.add_trace(2, "through", Ctg.MEAS_S12)
	assert vna.find_trace(Ctg.MEAS_S11) == "Ch1"



# ---- Placeholder traces, active-channel reads, single sweep ----

def test_get_trace_data_none_reads_the_active_channel():
	vna, relay = _vna(active=3)
	relay.s[3]["POIN"] = 4
	data = vna.get_trace_data()
	assert data is not None and len(data["y"]) == 4
	assert relay.active == 3
	assert vna.state.traces[vna._get_trace_idx("Ch3")].data["y"] is not None

def test_find_trace_refreshes_first_because_placeholders_have_no_measurement():
	vna, relay = _vna()
	vna.get_trace_data(1)                      # placeholders only
	assert vna.find_trace(Ctg.MEAS_S22) == "Ch4"

def test_single_sweep_holds_triggers_and_waits():
	vna, relay = _vna()
	relay.sent.clear()
	assert vna.single_sweep()
	assert relay.sent == ["HOLD", "OPC?;SING;"]

def test_sweep_on_read_sweeps_before_reading_data():
	vna, relay = _vna(sweep_on_read=True)
	relay.s[1]["POIN"] = 3
	relay.sent.clear()
	vna.get_trace_data(1)
	assert relay.sent.index("OPC?;SING;") < relay.sent.index("OUTPDATA")

def test_default_does_not_trigger_a_sweep():
	vna, relay = _vna()
	relay.s[1]["POIN"] = 3
	relay.sent.clear()
	vna.get_trace_data(1)
	assert "OPC?;SING;" not in relay.sent

def test_preset_forgets_traces_so_they_are_recreated_not_orphaned():
	vna, relay = _vna()
	vna.get_trace_data(1)
	vna.preset()
	relay.s[1]["POIN"] = 3
	assert vna.get_trace_data("Ch1") is not None
