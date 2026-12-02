''' Driver for the Lake Shore Model 218 Temperature Monitor (8 sensor inputs).

* Read-only: the 218 is a monitor. It has no heater or setpoint, so only readings exist.
* Interfaces: IEEE-488 (GPIB, address 4 by default) and RS-232. There is no Ethernet port.
  Over RS-232 the instrument's factory settings are 9600 baud, 7 data bits, odd parity, 1 stop bit,
  CR LF terminated - the default `DirectSCPIRelay` terminations (LF only) and serial parameters
  are not configured for that here, so use GPIB, or configure the relay for serial yourself.

Command set: Lake Shore Model 218 User's Manual, remote-operation chapter. Cross-checked against a
colleague's untested MATLAB class, which corroborates `KRDG?` and `SRDG?`.

None of the SCPI below has been checked against hardware yet. Not covered: Celsius/Fahrenheit
from the instrument (`CRDG?` - conversion is done in software), curves, alarms, input setup, and the all-channels form
`KRDG? 0`, which would read all eight inputs in one transaction.
'''

from constellation.base import *
from constellation.instrument_control.temperature_controller.thermometer_ctg import *

class LakeShore218(Thermometer):
	
	def __init__(self, address:str, log:plf.LogPile, relay:CommandRelay=None, **kwargs):
		kwargs.setdefault("max_channels", 8) # The 218 has 8 sensor inputs
		super().__init__(address, log, relay=relay, expected_idn="MODEL218", **kwargs) # Example 'LSCI,MODEL218S,1234567,010101'
	
	@superreturn
	def get_temperature(self, channel:int=1, unit:str=None):
		# `unit` is accepted because @superreturn forwards identical arguments to the category,
		# which does the conversion. The instrument is always asked for kelvin.
		if not (self.first_channel <= channel < self.first_channel + self.max_channels):
			self.error(f"Channel {channel} is out of range; the instrument has inputs {self.first_channel}-{self.first_channel + self.max_channels - 1}.")
			return None
		
		return float(self.query(f"KRDG? {channel}"))
	
	@superreturn
	def get_sensor_reading(self, channel:int=1):
		if not (self.first_channel <= channel < self.first_channel + self.max_channels):
			self.error(f"Channel {channel} is out of range; the instrument has inputs {self.first_channel}-{self.first_channel + self.max_channels - 1}.")
			return None
		
		return float(self.query(f"SRDG? {channel}"))
