""" Port power on the Rohde & Schwarz ZVA. The ZVA has no "couple ports" switch, so the driver builds
the same coupled/decoupled behaviour out of per-port offsets (manual p.1005-1008). These tests use a
canned relay, so they show what the driver sends and how it reads replies, not what a ZVA does. """

import pytest
import pylogfile.base as plf

from constellation.relay import CommandRelay
from constellation.instrument_control.vector_network_analyzer.drivers.RohdeSchwarz_ZVA_dvr import RohdeSchwarzZVA

class _Relay(CommandRelay):
	def __init__(self, table):
		super().__init__()
		self.table, self.sent = {"*IDN?": "Rohde-Schwarz,ZVA24,1,1", "INST:PORT:COUN?": "2", **table}, []
	def connect(self): return True
	def close(self): pass
	def write(self, cmd): self.sent.append(cmd); return True
	def read(self): return True, ""
	def query_binary(self, cmd, datatype='B'): return True, []
	def query(self, cmd):
		self.sent.append(cmd)
		return True, self.table.get(cmd, "0")

def _zva(table=None):
	log = plf.LogPile()
	log.terminal_level = plf.CRITICAL
	vna = RohdeSchwarzZVA("canned", log, relay=_Relay(table or {}))
	vna.online = True
	return vna

def _writes(vna):
	return [c for c in vna.relay.sent if "?" not in c]

def test_global_power_clears_every_port_override_then_sets_the_channel_level():
	vna = _zva()
	vna.set_rf_power(-20, channel=1)
	assert _writes(vna)[:3] == ["SOUR1:POW1:OFFS 0, CPAD", "SOUR1:POW2:OFFS 0, CPAD", "SOUR1:POW -20"]

def test_port_power_is_an_absolute_override_for_that_port_only():
	vna = _zva()
	vna.set_rf_power(-35, channel=1, port=2)
	assert _writes(vna)[0] == "SOUR1:POW2:OFFS -35, ONLY"
	assert not any(c.startswith("SOUR1:POW1") for c in _writes(vna))

def test_reading_a_port_adds_its_offset_to_the_channel_power_unless_it_is_absolute():
	vna = _zva({"SOUR1:POW?": "-10", "SOUR1:POW1:OFFS?": "3,CPAD", "SOUR1:POW2:OFFS?": "-40,ONLY"})
	assert vna.get_rf_power(1, 1) == -7.0
	assert vna.get_rf_power(1, 2) == -40.0
	assert vna.get_rf_power(1) == -10.0

def test_coupled_means_no_port_has_an_override():
	assert _zva({"SOUR1:POW1:OFFS?": "0,CPAD", "SOUR1:POW2:OFFS?": "0,CPAD"}).get_couple_port_power(1) is True
	assert _zva({"SOUR1:POW1:OFFS?": "0,CPAD", "SOUR1:POW2:OFFS?": "-40,ONLY"}).get_couple_port_power(1) is False
	assert _zva({"SOUR1:POW1:OFFS?": "2,CPAD", "SOUR1:POW2:OFFS?": "0,CPAD"}).get_couple_port_power(1) is False

def test_decoupling_pins_each_port_at_its_current_level_and_coupling_clears_the_overrides():
	vna = _zva({"SOUR1:POW?": "-10", "SOUR1:POW1:OFFS?": "0,CPAD", "SOUR1:POW2:OFFS?": "0,CPAD"})
	vna.set_couple_port_power(False, channel=1)
	assert "SOUR1:POW1:OFFS -10.0, ONLY" in _writes(vna) and "SOUR1:POW2:OFFS -10.0, ONLY" in _writes(vna)
	
	vna.relay.sent.clear()
	vna.set_couple_port_power(True, channel=1)
	assert _writes(vna)[:2] == ["SOUR1:POW1:OFFS 0, CPAD", "SOUR1:POW2:OFFS 0, CPAD"]

def test_an_unreadable_offset_reply_is_reported_as_unknown_not_guessed():
	vna = _zva({"SOUR1:POW?": "-10", "SOUR1:POW1:OFFS?": "garbage"})
	assert vna.get_rf_power(1, 1) is None
	assert vna.get_couple_port_power(1) is None
