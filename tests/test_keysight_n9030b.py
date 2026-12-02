""" Tests for the Keysight PXA N9030B spectrum analyzer driver: dummy mode and the SCPI it emits.
Nothing here touches hardware - the SCPI strings are checked against the command reference from
memory, not against an instrument. """

import pytest
import pylogfile.base as plf

from constellation.relay import CommandRelay
from constellation.all import KeysightN9030B

def make_log():
	log = plf.LogPile()
	log.terminal_level = plf.CRITICAL
	return log

class _CannedRelay(CommandRelay):
	""" Replays canned replies matched by command prefix (longest wins); unlisted queries answer "0". """

	def __init__(self, table=None, binary=None):
		super().__init__()
		self.table = {"*IDN?": "Keysight Technologies,N9030B,MY55400001,A.26.06"}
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
	sa = KeysightN9030B("canned", make_log(), relay=_CannedRelay(table, binary))
	sa.online = True
	return sa

def writes(sa):
	return [c for c in sa.relay.sent if "?" not in c]

def test_constructs_and_reads_in_dummy():
	sa = KeysightN9030B("DUMMY", make_log(), dummy=True)
	assert sa.get_freq_start() == pytest.approx(1e9)
	assert sa.state.ndiv_vert == 10
	data = sa.get_trace_data(1)
	assert len(data["x"]) == len(data["y"]) > 0

def test_default_relay_is_not_shared():
	a = KeysightN9030B("A", make_log(), dummy=True)
	b = KeysightN9030B("B", make_log(), dummy=True)
	assert a.relay is not b.relay

def test_setters_emit_expected_scpi():
	sa = make_canned()
	sa.set_freq_start(1e9)
	sa.set_freq_end(2e9)
	sa.set_res_bandwidth(1e5)
	sa.set_continuous_trigger(False)
	sa.set_y_div(5)
	w = writes(sa)
	assert ":SENS:FREQ:STAR 1000000000.0 Hz" in w
	assert ":SENS:FREQ:STOP 2000000000.0 Hz" in w
	assert ":SENS:BAND:RES 100000.0 Hz" in w
	assert ":INIT:CONT OFF" in w
	assert ":DISP:WIND:TRAC:Y:PDIV 5 DB" in w

def test_setters_track_the_value_read_back():
	sa = make_canned({":SENS:FREQ:STOP?": "+2.0E+9", ":DISP:WIND:TRAC:Y:RLEV?": "-10.0"})
	sa.set_freq_end(2e9)
	sa.set_ref_level(-10)
	assert sa.state.freq_end == pytest.approx(2e9)
	assert sa.state.ref_level == pytest.approx(-10)
	# Unit is forced to dBm before the level is written
	w = writes(sa)
	assert w.index(":UNIT:POW DBM") < w.index(":DISP:WIND:TRAC:Y:RLEV -10 DBM")

def test_ref_level_is_clamped_to_instrument_range():
	sa = make_canned()
	sa.set_ref_level(500)
	assert ":DISP:WIND:TRAC:Y:RLEV 30.0 DBM" in writes(sa)

def test_continuous_trigger_parses_numeric_reply():
	assert make_canned({":INIT:CONT?": "1"}).get_continuous_trigger() is True
	assert make_canned({":INIT:CONT?": "0"}).get_continuous_trigger() is False

def test_binary_trace_read_builds_frequency_axis():
	sa = make_canned({":SENS:FREQ:STAR?": "1000", ":SENS:FREQ:STOP?": "2000"},
		binary={":TRAC:DATA? TRACE1": [-50.0, -40.0, -30.0]})
	data = sa.get_trace_data(1)
	assert data["y"] == [-50.0, -40.0, -30.0]
	assert data["x"] == pytest.approx([1000, 1500, 2000])
	assert (data["x_units"], data["y_units"]) == ("Hz", "dBm")
	assert ":FORM:BORD SWAP" in writes(sa) # query_binary decodes little-endian

def test_ascii_trace_read():
	sa = make_canned({":SENS:FREQ:STAR?": "0", ":SENS:FREQ:STOP?": "10", ":TRAC:DATA? TRACE2": "-1.5,-2.5\n"})
	assert sa.get_trace_data(2, use_ascii_transfer=True)["y"] == [-1.5, -2.5]

def test_trace_out_of_range_returns_none():
	assert make_canned().get_trace_data(7) is None

def test_manual_trigger_waits_for_sweep_completion():
	""" INIT:IMM returns immediately; without *OPC? a following trace read can see a sweep in progress. """
	sa = make_canned()
	sa.send_manual_trigger()
	assert sa.relay.sent[-2:] == [":INIT:IMM", "*OPC?"]

def test_manual_trigger_wait_can_be_disabled():
	sa = make_canned()
	sa.send_manual_trigger(send_cls=False, wait=False)
	assert sa.relay.sent[-1] == ":INIT:IMM" and "*OPC?" not in sa.relay.sent

def test_manual_trigger_in_dummy_mode_does_not_error():
	KeysightN9030B("DUMMY", make_log(), dummy=True).send_manual_trigger()
