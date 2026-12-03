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

def eight(*values):
	""" A bare KRDG?/SRDG? reply: all eight inputs, padded with placeholders, CR-terminated as the
	instrument's replies are. """
	vals = list(values) + [0.0]*(8 - len(values))
	return ",".join(f"{v:+.3f}" for v in vals) + "\r"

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
	t = make_canned({"KRDG?": eight(1.0, 2.0, 3.0, 4.21)})
	assert t.get_temperature(4) == pytest.approx(4.21)
	assert t.relay.sent[-1] == "KRDG?" # the argument is ignored by the instrument, so never sent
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
	t = make_canned({"SRDG?": eight(100.0, 109.877)})
	assert t.get_sensor_reading(2) == pytest.approx(109.877)
	assert t.relay.sent[-1] == "SRDG?"
	assert t.state.channels[2].sensor_reading == pytest.approx(109.877)

def test_sensor_reading_out_of_range_channel_sends_nothing():
	t = make_canned()
	n = len(t.relay.sent)
	assert t.get_sensor_reading(0) is None
	assert t.relay.sent[n:] == []

@pytest.mark.parametrize("unit,expected", [("K", 77.0), ("C", 77.0-273.15), ("F", (77.0-273.15)*9/5+32), ("c", 77.0-273.15)])
def test_per_call_unit_converts_return_but_state_stays_kelvin(unit, expected):
	t = make_canned({"KRDG?": eight(77.0)})
	assert t.get_temperature(1, unit=unit) == pytest.approx(expected)
	assert t.state.channels[1].temperature == pytest.approx(77.0)
	assert t.relay.sent[-1] == "KRDG?" # The instrument is always asked for kelvin

def test_default_unit_applies_and_per_call_unit_overrides_it():
	t = make_canned({"KRDG?": eight(300.0)})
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
	t = make_canned({"KRDG?": eight(50.0)})
	assert t.get_temperature(1, unit="X") is None
	assert t.state.channels[1].temperature == pytest.approx(50.0)

def test_unit_is_never_sent_to_the_instrument():
	t = make_canned({"KRDG?": eight(50.0)})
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


# --- the 218 ignores the input argument; the driver must pick the channel out itself ----------

# What a real MODEL218S answered to a bare KRDG? (channels 3-8 have no sensor).
REAL_KRDG = "+150.38,+65.185,+505.00,+480.00,+00.000,+00.000,+00.000,+480.00\r"

def test_each_channel_gets_its_own_value_from_one_reply():
	""" Regression: every channel used to come back as channel 1's value, because the instrument
	ignores `KRDG? n` and answers with input 1 only. """
	t = make_canned({"KRDG?": REAL_KRDG})
	assert t.get_temperature(1) == pytest.approx(150.38)
	assert t.get_temperature(2) == pytest.approx(65.185)
	assert t.get_temperature(3) == pytest.approx(505.00)
	assert t.get_temperature(8) == pytest.approx(480.00)
	assert t.state.channels[2].temperature == pytest.approx(65.185)

def test_the_channel_number_is_never_sent_to_the_instrument():
	t = make_canned({"KRDG?": REAL_KRDG, "SRDG?": REAL_KRDG})
	t.get_temperature(5); t.get_sensor_reading(5)
	assert [c for c in t.relay.sent if c != "*IDN?"] == ["KRDG?", "SRDG?"]

def test_a_single_value_reply_is_never_taken_as_another_channels_answer():
	""" If the instrument (or a firmware) answers with one value, channel 1 may use it, but
	channel 2 must get None - not channel 1's number. """
	t = make_canned({"KRDG?": "+150.38\r"})
	assert t.get_temperature(1) == pytest.approx(150.38)
	assert t.get_temperature(2) is None

def test_junk_and_empty_replies_give_none():
	assert make_canned({"KRDG?": "garbage\r"}).get_temperature(1) is None
	assert make_canned({"KRDG?": ""}).get_temperature(1) is None

def test_sensor_readings_are_also_picked_per_channel():
	t = make_canned({"SRDG?": "+0.8883,+1.0521,+0.0000,+0.0000,+0.0000,+0.0000,+0.0000,+0.0000\r"})
	assert t.get_sensor_reading(2) == pytest.approx(1.0521)
