from constellation.base import *
import stardust.algorithm as stal

class ThermometerChannelState(InstrumentState):

	__state_fields__ = ("temperature", "sensor_reading") # Note: Require a comma if only one, so it is seen a tuple

	def __init__(self, log:plf.LogPile=None):
		super().__init__(log=log)

		self.add_param("temperature", unit="K", is_data=True) # Always kelvin, whatever default_unit is

		# The raw sensor value before any temperature curve is applied. Its unit depends on the
		# sensor type connected to the channel (ohms for resistive sensors, volts for diodes).
		self.add_param("sensor_reading", unit="sensor units", is_data=True)

class ThermometerState(InstrumentState):

	__state_fields__ = ("channels", "num_channels", "first_channel")

	def __init__(self, first_channel:int, num_channels:int, log:plf.LogPile=None):
		super().__init__(log=log)

		self.add_param("first_channel", unit="1", value=first_channel)
		self.add_param("num_channels", unit="1", value=num_channels)

		self.add_param("channels", unit="", value=IndexedList(self.first_channel, self.num_channels, validate_type=ThermometerChannelState, log=log))

		for ch_no in self.channels.get_range():
			self.channels[ch_no] = ThermometerChannelState(log=log)

# Temperature units a caller can ask for. State always tracks kelvin.
TEMPERATURE_UNITS = ("K", "C", "F")

def convert_from_kelvin(temp_K:float, unit:str) -> float:
	''' Converts a kelvin value to "K", "C" or "F" (case-insensitive). Raises ValueError for any
	other unit. A None temperature passes through, so a failed read stays a failed read. '''

	u = str(unit).strip().upper()
	if u not in TEMPERATURE_UNITS:
		raise ValueError(f"Unknown temperature unit >{unit}<. Use one of {TEMPERATURE_UNITS}.")
	if temp_K is None:
		return None
	if u == "K":
		return temp_K
	if u == "C":
		return temp_K - 273.15
	return (temp_K - 273.15)*9/5 + 32

class Thermometer(Driver):
	''' Category for instruments that only *read* temperature (cryogenic monitors, multi-channel
	thermometer readouts). Instruments that also drive a heater/setpoint belong in a
	temperature-controller category instead.

	Units: state tracking and every driver's hardware query are in kelvin. `default_unit` only
	changes what get_temperature() *returns*, and it is a property of this software object, not of
	the instrument - it is never sent to hardware and is not part of `state`.
	'''

	def __init__(self, address:str, log:plf.LogPile, relay:CommandRelay=None, expected_idn:str="", max_channels:int=1, dummy:bool=False, first_channel:int=1, **kwargs):

		# Create state object
		_state = ThermometerState(first_channel, max_channels, log=log)

		# Run super init
		super().__init__(address, log, relay, _state, expected_idn=expected_idn, dummy=dummy, first_channel_num=first_channel, **kwargs)

		self.max_channels = max_channels
		self.default_unit = "K"

		if self.dummy:
			self.init_dummy_state()

	def init_dummy_state(self) -> None:
		''' A thermometer has no settings to seed - its only state is readings - so this just
		takes one synthetic reading per channel, so a dummy instrument has something to read back. '''

		self.refresh_data()

	def dummy_responder(self, func_name:str, *args, **kwargs):
		''' Supplies SYNTHETIC dummy values only - see Oscilloscope.dummy_responder. '''

		# Put everything in a try-catch in case arguments are missing or similar
		try:

			match func_name:
				case "get_temperature":
					# A reading is measurement data, not a setting: invent one near room
					# temperature and record it (in kelvin), since the category method that
					# would is skipped. The caller still gets the unit they asked for.
					channel = args[0] if len(args) > 0 else kwargs.get("channel", self.first_channel)
					unit = args[1] if len(args) > 1 else kwargs.get("unit", None)
					temp_K = 295.0 + stal.randrange(-0.05, 0.05)
					self.state.set(["channels", "temperature"], temp_K, indices=[channel])
					rval = self._convert_for_return(temp_K, unit)
				case "get_sensor_reading":
					# Roughly a 100 ohm platinum RTD at room temperature.
					channel = args[0] if len(args) > 0 else kwargs.get("channel", self.first_channel)
					rval = 110.0 + stal.randrange(-0.02, 0.02)
					self.state.set(["channels", "sensor_reading"], rval, indices=[channel])
				case _:
					return super().dummy_responder(func_name, *args, **kwargs)

			self.debug(f"Dummy responder sending >{protect_str(rval)}< to synthetic function (>{func_name}<).")
			return rval
		except Exception as e:
			self.error(f"Failed to respond to dummy instruction. ({e})")
			return None

	def set_default_unit(self, unit:str):
		''' Sets the unit get_temperature() returns when not given one: "K", "C" or "F"
		(case-insensitive). Only the returned value changes - state and hardware queries stay in
		kelvin. An unrecognised unit is logged and ignored. '''

		try:
			convert_from_kelvin(0.0, unit)
		except ValueError as e:
			self.error(f"Default unit not changed. {e}")
			return
		self.default_unit = str(unit).strip().upper()

	def get_default_unit(self) -> str:
		return self.default_unit

	def _convert_for_return(self, temp_K:float, unit:str=None):
		''' Converts a kelvin reading to `unit`, or to default_unit when that is None. Returns
		None (after logging) for an unrecognised unit. '''

		try:
			return convert_from_kelvin(temp_K, self.default_unit if unit is None else unit)
		except ValueError as e:
			self.error(str(e))
			return None

	@abstractmethod
	@enabledummy
	def get_temperature(self, channel:int=1, unit:str=None):
		''' Returns the temperature of one channel.

		Args:
			channel (int): Channel number.
			unit (str): "K", "C" or "F" for this call only. None uses default_unit
				(see set_default_unit). Drivers accept this argument but ignore it - they always
				read kelvin - and the conversion happens here.

		Returns:
			The temperature in the requested unit. The state tracker is updated in kelvin
			regardless.
		'''
		temp_K = self.modify_state(None, ["channels", "temperature"], self._super_hint, indices=[channel])
		return self._convert_for_return(temp_K, unit)

	@abstractmethod
	@enabledummy
	def get_sensor_reading(self, channel:int=1):
		''' Returns the raw sensor value of one channel, before any temperature curve is applied.
		The unit depends on the sensor connected: ohms for resistive sensors, volts for diodes. '''
		return self.modify_state(None, ["channels", "sensor_reading"], self._super_hint, indices=[channel])

	def refresh_state(self):
		self.refresh_data()

	def refresh_data(self):
		for ch in range(self.first_channel, self.first_channel+self.max_channels):
			self.get_temperature(ch, unit="K")
			self.get_sensor_reading(ch)

	def apply_state(self):
		# Read-only instrument category: there is nothing settable to restore.
		pass
