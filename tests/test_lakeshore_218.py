""" Tests for the Thermometer category and the Lake Shore 218 driver: dummy mode and the SCPI it
emits. Nothing here touches hardware - the SCPI is checked against the manual from memory. """

import pytest
import pylogfile.base as plf

from constellation.relay import CommandRelay
from constellation.all import LakeShore218, Thermometer

def make_log():
	log = plf.LogPile()
	log.terminal_level = plf.CRITICAL
	return log

class _CannedRelay(CommandRelay):
	def __init__(self, table=None):
		super().__init__()
		self.table = {"*IDN?": "LSCI,MODEL218S,1234567,010101"}
		self.table.update(table or {})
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

def make_canned(table=None):
	t = LakeShore218("canned", make_log(), relay=_CannedRelay(table))
	t.online = True
	return t

def test_has_eight_channels_starting_at_one():
	t = LakeShore218("DUMMY", make_log(), dummy=True)
	assert t.state.num_channels == 8 and t.state.first_channel == 1

def test_dummy_reads_are_plausible_and_tracked():
	t = LakeShore218("DUMMY", make_log(), dummy=True)
	v = t.get_temperature(3)
	assert 290 < v < 300
	assert t.state.channels[3].temperature == v

def test_dummy_refresh_and_apply_complete():
	t = LakeShore218("DUMMY", make_log(), dummy=True)
	t.refresh_state(); t.refresh_data(); t.apply_state()

def test_default_relay_is_not_shared():
	assert LakeShore218("A", make_log(), dummy=True).relay is not LakeShore218("B", make_log(), dummy=True).relay

def test_get_temperature_queries_kelvin_reading_of_that_channel():
	t = make_canned({"KRDG? 4": "+4.2100"})
	assert t.get_temperature(4) == pytest.approx(4.21)
	assert t.relay.sent[-1] == "KRDG? 4"
	assert t.state.channels[4].temperature == pytest.approx(4.21)

def test_out_of_range_channel_sends_nothing():
	t = make_canned()
	n = len(t.relay.sent)
	assert t.get_temperature(9) is None
	assert t.relay.sent[n:] == []

def test_idn_is_verified():
	t = LakeShore218("canned", make_log(), relay=_CannedRelay())
	t.connect()
	assert t.verified_hardware is True

def test_wrong_idn_is_not_verified():
	t = LakeShore218("canned", make_log(), relay=_CannedRelay({"*IDN?": "LSCI,MODEL336,1,1"}))
	t.connect()
	assert t.verified_hardware is False

def test_category_is_importable_standalone():
	assert issubclass(LakeShore218, Thermometer)

# --- sensor readings and units ---------------------------------------------------------------

def test_get_sensor_reading_queries_srdg_and_tracks_it():
	t = make_canned({"SRDG? 2": "+109.8765"})
	assert t.get_sensor_reading(2) == pytest.approx(109.8765)
	assert t.relay.sent[-1] == "SRDG? 2"
	assert t.state.channels[2].sensor_reading == pytest.approx(109.8765)

def test_sensor_reading_out_of_range_channel_sends_nothing():
	t = make_canned()
	n = len(t.relay.sent)
	assert t.get_sensor_reading(0) is None
	assert t.relay.sent[n:] == []

@pytest.mark.parametrize("unit,expected", [("K", 77.0), ("C", 77.0-273.15), ("F", (77.0-273.15)*9/5+32), ("c", 77.0-273.15)])
def test_per_call_unit_converts_return_but_state_stays_kelvin(unit, expected):
	t = make_canned({"KRDG? 1": "77.0"})
	assert t.get_temperature(1, unit=unit) == pytest.approx(expected)
	assert t.state.channels[1].temperature == pytest.approx(77.0)
	assert t.relay.sent[-1] == "KRDG? 1" # The instrument is always asked for kelvin

def test_default_unit_applies_and_per_call_unit_overrides_it():
	t = make_canned({"KRDG? 1": "300.0"})
	assert t.get_default_unit() == "K"
	t.set_default_unit("f")
	assert t.get_default_unit() == "F"
	assert t.get_temperature(1) == pytest.approx((300-273.15)*9/5+32)
	assert t.get_temperature(1, unit="K") == pytest.approx(300.0)
	assert t.state.channels[1].temperature == pytest.approx(300.0)

def test_invalid_default_unit_is_rejected_and_nothing_changes():
	t = make_canned()
	t.set_default_unit("C")
	t.set_default_unit("rankine")
	assert t.get_default_unit() == "C"

def test_invalid_per_call_unit_returns_none_but_still_records_kelvin():
	t = make_canned({"KRDG? 1": "50.0"})
	assert t.get_temperature(1, unit="X") is None
	assert t.state.channels[1].temperature == pytest.approx(50.0)

def test_unit_is_never_sent_to_the_instrument():
	t = make_canned({"KRDG? 1": "50.0"})
	n = len(t.relay.sent)
	t.set_default_unit("C")
	assert t.relay.sent[n:] == []

def test_dummy_honours_units_and_default_unit():
	t = LakeShore218("DUMMY", make_log(), dummy=True)
	assert 290 < t.get_temperature(1) < 300
	assert 15 < t.get_temperature(1, unit="C") < 25
	t.set_default_unit("F")
	assert 60 < t.get_temperature(1) < 80
	assert 100 < t.get_sensor_reading(1) < 120
	assert 290 < t.state.channels[1].temperature < 300 # state remains kelvin
