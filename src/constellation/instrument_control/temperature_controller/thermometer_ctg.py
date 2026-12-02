from constellation.base import *

class ThermometerChannelState(InstrumentState):
	
	__state_fields__ = ("temperature")
	
	def __init__(self, log.plf.LogPile=None):
		super().__init__(log=log)
		
		self.add_param("temperature", unit="K", is_data=True)

class ThermometerState(InstrumentState):
	
	__state_fields__ = ("channels", "num_channels", "first_channel")
	
	def __init__(self, first_channel:int, num_channels:int, log:plf.LogPile=None):
		super().__init__(log=log)
		
		self.add_param("first_channel", unit="1", value=first_channel)
		self.add_param("num_channels", unit="1", value=num_channels)
		
		self.add_param("channels", unit="", value=IndexedList(self.first_channel, self.num_channels, validate_type=ThermometerChannelState, log=log))
		
		for ch_no in self.channels.get_range():
			self.channels[ch_no] = ThermometerChannelState(log=log)

class Thermometer(Driver):
	
	def __init__(self, address:str, log:plf.LogPile, relay:CommandRelay=None, expected_idn:str="", max_channels:int=1, dummy:bool=False, first_channel:int=1, **kwargs):
		
		# Create state object
		_state = ThermometerState(first_channel, max_channels, log=log)
		
		# Run super init
		super().__init__(address, log, relay, _state, expected_idn=expected_idn, dummy=dummy, first_channel_num=first_channel, **kwargs)
		
		
		self.max_channels = max_channels
		
		if self.dummy():
			self.init_dummy_state()
	
	def get_temperature(self, channel:int=1):
		'''
		Returns the temperature from the instrument.
		'''
		return self.modify_state(None, ["channels", "temperature"], self._super_hint, indices=[channel])