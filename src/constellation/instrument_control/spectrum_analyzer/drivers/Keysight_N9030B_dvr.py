''' Driver for the Keysight PXA N9030B Signal Analyzer (X-Series, 3 Hz - 8.4/26.5/44/50 GHz).

* Only supports a single window / screen.
* Controls the instrument in **Spectrum Analyzer mode** (`INST:SEL SA`). The PXA is a
  multi-application instrument; if it is sitting in another mode (Phase Noise, Noise Figure, ...)
  the `SENS:`/`DISP:` commands below address that mode instead. Select the mode on the front panel
  or with `write("INST:SEL SA")` before use.
* Trace data is the displayed trace in the current amplitude unit. `set_ref_level` forces the unit
  to dBm first so the category's dBm contract holds, and trace readback does the same.
* The PXA has six traces (1-6). The category currently tracks only the first.

None of the SCPI below has been checked against hardware yet. It was written from the X-Series
SCPI command reference (N9030B Spectrum Analyzer Mode, `SENSe`/`DISPlay`/`TRACe`/`FORMat`).
'''

from constellation.base import *
from constellation.instrument_control.spectrum_analyzer.spectrum_analyzer_ctg import *

# Documented limits of the SA-mode commands used below.
N9030B_REF_LEVEL_RANGE_DBM = (-170.0, 30.0)
N9030B_Y_DIV_RANGE_DB = (0.1, 20.0)
N9030B_NUM_TRACES = 6

class KeysightN9030B(SpectrumAnalyzer):

	def __init__(self, address:str, log:plf.LogPile, relay:CommandRelay=None, **kwargs):
		# The PXA's screen is 10 divisions in each direction.
		kwargs.setdefault("ndiv_horiz", 10)
		kwargs.setdefault("ndiv_vert", 10)
		super().__init__(address, log, relay=relay, expected_idn="N9030B", **kwargs) # Example 'Keysight Technologies,N9030B,MY55400001,A.26.06'

	@superreturn
	def set_freq_start(self, f_Hz:float):
		self.write(f":SENS:FREQ:STAR {f_Hz} Hz")

	@superreturn
	def get_freq_start(self):
		return float(self.query(":SENS:FREQ:STAR?"))

	@superreturn
	def set_freq_end(self, f_Hz:float):
		self.write(f":SENS:FREQ:STOP {f_Hz} Hz")

	@superreturn
	def get_freq_end(self):
		return float(self.query(":SENS:FREQ:STOP?"))

	@superreturn
	def set_res_bandwidth(self, rbw_Hz:float):
		self.write(f":SENS:BAND:RES {rbw_Hz} Hz")

	@superreturn
	def get_res_bandwidth(self):
		return float(self.query(":SENS:BAND:RES?"))

	@superreturn
	def set_continuous_trigger(self, enable:bool):
		self.write(f":INIT:CONT {bool_to_ONOFF(enable)}")

	@superreturn
	def get_continuous_trigger(self):
		return str_to_bool(self.query(":INIT:CONT?"))

	def send_manual_trigger(self, send_cls:bool=True, wait:bool=True):
		''' Starts a sweep.
		
		Args:
			send_cls (bool): Send *CLS first.
			wait (bool): Block until the sweep has finished (`*OPC?`), so a trace read straight
				afterwards sees the finished sweep rather than the previous one or a half-drawn
				one. A sweep can take many seconds (narrow RBW, wide span, averaging), so this
				uses the relay's long timeout instead of the 3 s one ordinary commands get.
				Pass False to return immediately and synchronize yourself.
		'''
		if send_cls:
			self.write("*CLS")
		self.write(":INIT:IMM")
		if wait:
			with self.long_operation():
				self.query("*OPC?")

	@superreturn
	def set_ref_level(self, ref_dBm:float):
		lo, hi = N9030B_REF_LEVEL_RANGE_DBM
		if not (lo <= ref_dBm <= hi):
			self.warning(f"Reference level {ref_dBm} dBm is outside the instrument's {lo} to {hi} dBm range; clamping.")
			ref_dBm = max(lo, min(ref_dBm, hi))

		self.write(":UNIT:POW DBM") # The reference level is interpreted in the current power unit
		self.write(f":DISP:WIND:TRAC:Y:RLEV {ref_dBm} DBM")

	@superreturn
	def get_ref_level(self):
		return float(self.query(":DISP:WIND:TRAC:Y:RLEV?"))

	@superreturn
	def set_y_div(self, step_dB:float):
		lo, hi = N9030B_Y_DIV_RANGE_DB
		if not (lo <= step_dB <= hi):
			self.warning(f"Scale of {step_dB} dB/div is outside the instrument's {lo} to {hi} dB range; clamping.")
			step_dB = max(lo, min(step_dB, hi))

		self.write(f":DISP:WIND:TRAC:Y:PDIV {step_dB} DB")

	@superreturn
	def get_y_div(self):
		return float(self.query(":DISP:WIND:TRAC:Y:PDIV?"))

	@superreturn
	def get_trace_data(self, trace:int, use_ascii_transfer:bool=False):
		''' Returns the data of the trace in a standard spectrum dict, which

		has keys:
			* x: X data list (float) - frequency, linearly spaced from start to stop
			* y: Y data list (float) - amplitude
			* x_units: Units of x-axis ("Hz")
			* y_units: Units of y-axis ("dBm")

		Args:
			trace (int): Trace number, 1-6.
			use_ascii_transfer (bool): Transfer as comma-separated text instead of a binary block.
				Much slower; useful for debugging a relay that can't carry binary.

		Returns:
			dict, or None if the trace number is out of range or the read returned nothing.
		'''

		if not (1 <= trace <= N9030B_NUM_TRACES):
			self.error(f"Trace {trace} is out of range; the instrument has traces 1-{N9030B_NUM_TRACES}.")
			return None

		self.write(":UNIT:POW DBM") # So y_units below is true

		if use_ascii_transfer:
			self.write(":FORM:DATA ASC")
			raw = self.query(f":TRAC:DATA? TRACE{trace}")
			float_data = [float(x) for x in raw.strip().split(",") if x.strip() != ""]
		else:
			# 32-bit floats. The instrument sends big-endian by default, but query_binary()
			# decodes little-endian, so ask for the swapped byte order.
			self.write(":FORM:BORD SWAP")
			self.write(":FORM:DATA REAL,32")
			float_data = list(self.query_binary(f":TRAC:DATA? TRACE{trace}", datatype='f'))

		if len(float_data) == 0:
			self.error(f"No data returned for trace {trace}.")
			return None

		# The instrument returns only amplitudes; the x-axis is a linear sweep over start..stop.
		f_list = [float(f) for f in np.linspace(self.get_freq_start(), self.get_freq_end(), len(float_data))]

		return {'x':f_list, 'y':float_data, 'x_units':'Hz', 'y_units':'dBm'}
