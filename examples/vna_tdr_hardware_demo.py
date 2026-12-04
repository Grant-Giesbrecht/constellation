''' TDR on a Keysight E5071C with the time-domain analysis option: S11 step response of whatever
is connected to port 1. Swap the address for your instrument, or pass dummy=True to run without one.
'''

from constellation.all import *

vna = KeysightE5070("TCPIP0::192.168.1.50::INSTR", log)
print("TDR option reported:", vna.has_tdr_option())

vna.refresh_channels_and_traces()
vna.add_trace(1, "tdr", BasicVectorNetworkAnalyzerCtg.MEAS_S11)

# Low-pass step mode needs a harmonic frequency grid; this retunes channel 1 to one.
vna.set_tdr_mode(TDRMixin.MODE_LOWPASS, "tdr")
vna.set_tdr_stimulus(TDRMixin.STIM_STEP, "tdr")
vna.apply_tdr_lowpass_grid("tdr")

vna.set_tdr_edge_time(100e-12, "tdr")
vna.set_tdr_window(TDRMixin.WINDOW_NORMAL, "tdr")
vna.set_tdr_time_start(0, "tdr")
vna.set_tdr_time_stop(10e-9, "tdr")
vna.set_tdr_enable(True, "tdr")

# TDR is read as reflection coefficient, so the display format must be REAL. (The category has no
# format setter yet, so this one is raw SCPI.)
vna.write("CALC1:SEL:FORM REAL")

data = vna.get_tdr_data("tdr")
for t, rho in zip(data["x"], data["y"]):
	print(f"{t*1e9:6.2f} ns  ({tdr_time_to_distance(t, 0.66)*100:6.1f} cm @ vf=0.66)  rho={rho:+.3f}")
