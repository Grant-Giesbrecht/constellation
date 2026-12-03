''' Driver for the Lake Shore Model 218 Temperature Monitor (8 sensor inputs).

* Read-only: the 218 is a monitor. It has no heater or setpoint, so only readings exist.
* Interfaces: IEEE-488 (GPIB, address 4 by default) and RS-232. There is no Ethernet port.
  Over RS-232 the instrument's factory settings are 9600 baud, 7 data bits, odd parity, 1 stop bit,
  CR LF terminated - the default `DirectSCPIRelay` terminations (LF only) and serial parameters
  are not configured for that here, so use GPIB, or configure the relay for serial yourself.

Command set: Lake Shore Model 218 User's Manual, remote-operation chapter.

**Confirmed on a MODEL218S (firmware 042109): the input argument is ignored.** `KRDG? 2`, `KRDG? 0`,
`KRDG?2` and `SRDG? 2` all return only input 1's value, whatever the argument. A bare `KRDG?`
returns all eight inputs, comma separated, in input order, e.g.
`+150.38,+65.185,+505.00,+480.00,+00.000,+00.000,+00.000,+480.00\r`. So this driver always sends the
bare query and picks the channel out of the reply, and refuses (returns None, logs an error)
rather than ever hand back the wrong input's value. Inputs with no sensor read placeholder values
(480, 505, 0 were seen); they are returned as-is.

The bare `SRDG?` form has not itself been seen on hardware - it is assumed to behave like `KRDG?`.
The reply of a command that produces none (an invalid command) was seen to repeat the previous
reply instead of timing out, so don't query an unrecognised command and trust the result.

Not covered: Celsius/Fahrenheit from the instrument (`CRDG?` - conversion is done in software),
curves, alarms and input setup.
'''

from constellation.base import *
from constellation.instrument_control.temperature_controller.thermometer_ctg import *

class LakeShore218(Thermometer):
	
	def __init__(self, address:str, log:plf.LogPile, relay:CommandRelay=None, **kwargs):
		kwargs.setdefault("max_channels", 8) # The 218 has 8 sensor inputs
		super().__init__(address, log, relay=relay, expected_idn="MODEL218", **kwargs) # Example 'LSCI,MODEL218S,1234567,010101'
	
	def _read_input(self, command:str, channel:int):
		''' Sends a bare all-inputs query (`KRDG?` / `SRDG?`) and returns the one value belonging
		to `channel` (the instrument's input number, 1-8). Returns None, with an error logged, if
		the channel is out of range, there was no reply, the reply isn't numbers, or it holds fewer
		values than the channel needs. The last case is the important one: a reply with a single
		value must never be taken as the answer for some other input. '''
		
		if not (self.first_channel <= channel < self.first_channel + self.max_channels):
			self.error(f"Channel {channel} is out of range; the instrument has inputs {self.first_channel}-{self.first_channel + self.max_channels - 1}.")
			return None
		
		reply = self.query(command).strip()
		if reply == "":
			self.error(f"No reply to {command}.")
			return None
		
		try:
			values = [float(field) for field in reply.split(",")]
		except ValueError:
			self.error(f"Could not read the reply to {command} as numbers: >{reply}<.")
			return None
		
		index = channel - 1
		if not (0 <= index < len(values)):
			self.error(f"{command} returned {len(values)} value(s), so channel {channel} cannot be read from it.")
			return None
		
		return values[index]
	
	@superreturn
	def get_temperature(self, channel:int=1, unit:str=None):
		# `unit` is accepted because @superreturn forwards identical arguments to the category,
		# which does the conversion. The instrument is always asked for kelvin.
		return self._read_input("KRDG?", channel)
	
	@superreturn
	def get_sensor_reading(self, channel:int=1):
		return self._read_input("SRDG?", channel)
