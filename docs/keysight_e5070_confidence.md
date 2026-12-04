# Keysight E5070B/E5071B/C driver and TDR mixin: confidence notes

*Written 2026-10-01 by the assistant that wrote the code. Nothing here has been run against an
instrument.*

Every SCPI string in `Keysight_E5070_dvr.py` comes from memory of the E5071C Programmer's Guide,
not from the manual open in front of me and not from hardware. The tests in
`tests/test_keysight_e5070.py` use a canned relay, so they show the driver sends the commands
*I intended* and parses the replies *I expected*. They say nothing about whether those commands
and replies are right. This is the "unverified" state in `docs/hardware_verification.md`, and
the driver is deliberately not in `TRACKED_DRIVERS` and has no `verification.yaml`.

Confidence is my own estimate of "this works unchanged on a real E5071C":

- **High**: standard SCPI I'm sure of, or a command that appears the same in many VNAs.
- **Medium**: I know the command exists and roughly how it behaves, but not a detail.
- **Low**: a guess, or knowingly uncertain. Check these first.

## Core VNA driver

| Area | Confidence | Notes |
|---|---|---|
| Frequency start/stop, point count, IFBW, source power, RF on/off, cal on/off (`SENS<ch>:FREQ:STAR`, `:STOP`, `SENS<ch>:SWE:POIN`, `SENS<ch>:BAND`, `SOUR<ch>:POW`, `OUTP`, `SENS<ch>:CORR:STAT`) | High | Plain commands. Replies come back like `+1.0E+6` and `+201`, which the parsers accept. |
| `*IDN?` match on `"E507"` | Medium | Assumes the model number appears in the IDN string, which it does on the E5071C. The E5070B and E5071B are *assumed* to behave the same; only the E5071C was the reference. |
| Trace definition and readback (`CALC<ch>:PAR:COUN`, `CALC<ch>:PAR<n>:DEF`, `:SEL`) | Medium-high | The numbered-trace model (as opposed to named traces) is something I'm confident of. Whether `PAR:COUN` accepts 1 as a minimum and 9 as a maximum is from memory. |
| Trace format readback (`CALC<ch>:SEL:FORM?`) and the format token table | Medium-high | Tokens `MLOG PHAS SMIT POL SWR MLIN REAL IMAG UPH` are standard. `SADM` for the admittance Smith chart is from memory. |
| Trace data (`CALC<ch>:SEL:DATA:SDAT?`, `FORM:DATA REAL`) | Medium | The command and the real/imaginary pair layout are right as far as I remember. |
| **Byte order (`FORM:BORD SWAP`)** | **Low-medium** | I'm assuming SWAP gives the little-endian order that pyvisa's `query_binary_values` expects by default. Getting this backwards would return garbage floats. Check this early: a sensible trace of S-parameter magnitudes proves it. |
| **Channel discovery** (`CALC<ch>:PAR:COUN?` as an existence probe) | **Low** | A guess. If an absent channel gives an error rather than a count of 0, discovery still works but the instrument's error queue fills up. If the probe doesn't fail for absent channels, they would be reported as existing. |
| `MAX_CHANNELS = 9`, `MAX_TRACES_PER_CHANNEL = 9` | Medium | Right for the E5071C as far as I recall, and may be wrong for the other models. Wrong values would just make state slots too few or too many. |
| `add_trace` (grow the count, then `DEF`) | Medium | Follows from the above. It cannot create a channel, so a channel must already exist and have been refreshed. |
| `clear_traces` (count back to 1) | Medium | Assumes a channel can't go below one trace. |
| `preset` (`SYST:PRES`) | High | |
| Name-to-trace table | n/a | Pure driver logic, tested. Names aren't stored on the instrument, so after the driver object is gone they come back as `Ch<ch>_Tr<n>`. |

## TDR mixin: category side

| Area | Confidence | Notes |
|---|---|---|
| API shape (per-trace settings, one parameter per setter, state fragment keyed by trace name) | Medium | Follows the oscilloscope mixin pattern and is exercised by the dummy-mode tests. The *design* is a judgement call, not a verified fact. It rests on my belief that the instrument's transform settings are per trace, not per channel. If they're per channel, the API would still work but would be clumsier than it needs to be. |
| `WINDOW_MINIMUM/NORMAL/MAXIMUM` abstraction | Medium-low | Meant to keep Kaiser-Bessel out of the category. Other vendors window differently, so these three constants may not map well to them. This is the part of the mixin most likely to need rework when a second driver uses it. |
| Single "edge time" setting (step rise time or impulse width) | Medium | Hides a real distinction between two instrument settings. Reasonable for a first driver; another instrument might not fit. |
| Dummy-mode TDR data | n/a | Invented data. It follows the configured span, point count and edge time but models nothing real. |

## TDR mixin: E5070 driver side

Checked against the programming manual's "Analysis in Time Domain" section (ch. 6) and the
`:CALC{1-16}:TRAN:TIME...` entries (pp. 435-444) on 2026-12-04. The manual never uses the word
"TDR" and names no option the time-domain function depends on, so the earlier claim here that it
needs Option 010 came from memory and is **unconfirmed**. Rows marked *manual* below were read
there; the rest are still unchecked.

| Area | Confidence | Notes |
|---|---|---|
| Enable (`CALC<ch>:TRAN:TIME:STAT`) | High (*manual*) | The instrument errors and ignores it unless the sweep is linear with 3+ points, and refuses it in a power sweep. |
| Type (`CALC<ch>:TRAN:TIME:TYPE LPAS\|BPAS`) | High (*manual*) | |
| Stimulus (`CALC<ch>:TRAN:TIME:STIM STEP\|IMP`) | High (*manual*) | Setting STEP selects low-pass by itself; band-pass always gives an impulse. |
| Time start/stop (`CALC<ch>:TRAN:TIME:STAR`, `:STOP`) | High (*manual*) | |
| Window (`CALC<ch>:TRAN:TIME:KBES`, with beta 0 / 6 / 13) | High (*manual*) | Range 0-13; the manual gives minimum / normal / maximum as 0 / 6 / 13. Beta, impulse width and step rise time are linked: changing one rewrites the other two. |
| Edge time (`...:STEP:RTIM`, `...:IMP:WIDT`) | Medium-high (*manual*) | Both commands exist. Choosing between them from the mode and stimulus is my own logic, consistent with the manual's notes on STIM/TYPE. |
| Window beta (`CALC<ch>:TRAN:TIME:KBES`, read/written directly) | High (*manual*) | Range 0-13. After setting beta, window preset or edge time the driver re-reads all three, since the instrument rewrites the others. |
| Gating (`CALC<ch>:FILT:TIME:STAT\|TYPE\|SHAP\|STAR\|STOP\|CENT\|SPAN`) | High (*manual*, p.314-320) | Type BPAS\|NOTC, shape MAX\|WIDE\|NORM\|MIN. Start/stop and center/span are one gate, so setting any of the four re-reads all four. Untested: whether gating is only valid with the transform on (the manual's gating page doesn't say). |
| Port power (`SOUR<ch>:POW:PORT<n>`) and coupling (`SOUR<ch>:POW:PORT:COUP`) | High (*manual*, p.709-710) | Global `set_rf_power()` sends COUP ON then `POW`; `set_rf_power(port=n)` sends COUP OFF then `POW:PORT<n>`. Port count from `SERV:PORT:COUN?` (p.697). Not checked: what `POW?` reports while decoupled. |
| Low-pass grid (`CALC<ch>:TRAN:TIME:LPFR`) | High (*manual*) | No argument, no query: an action. |
| Data (`CALC<ch>:SEL:DATA:FDAT?`) | Medium | I chose FDAT (formatted) over SDAT because TDR is normally viewed as real-valued formatted data. If the instrument returns the time-domain data differently, `get_tdr_data` is the first thing to break. |
| **Time axis for TDR data** | **Medium (by design)** | Built from `TRAN:TIME:STAR`/`:STOP` with the right number of points, because I wasn't sure what `SENS:FREQ:DATA?` returns in the time domain. If the instrument's actual axis isn't linear, this will be slightly off. |
| **`has_tdr_option()`** (looks for `"010"` in `*OPT?`) | **Low** | The manual says `*OPT?` returns the installed options' identification numbers (0 if none), but not their format or that 010 is time domain. A False means "not reported", not proof the feature is missing. |
| Selecting the trace before every transform command | High (*manual*) | The commands act on the *selected* trace of the channel. (Original note:) | Based on my belief that the transform commands act on the selected trace. If they don't need the select, it's harmless. If they need something more, it will show up as commands acting on the wrong trace. |

## TDR signal power

There is no TDR power setting, by design. The instrument sweeps frequency and computes the time
trace from that measurement, so the only real signal is the swept stimulus, whose level is the
channel's source power (`set_rf_power(dBm, channel)`, `SOUR<ch>:POW`; the VNA GUI has it in each
channel box). It is shared by every trace on that channel, and by every port while the ports are coupled (the default; `set_rf_power(..., port=n)` decouples one). Lowering it (say to -50 dBm) makes the
time-domain trace noisier but does not change its scale, since a reflection coefficient is a
ratio; IF bandwidth is the other noise control. This is also in the `TDRMixin` docstring.

## Which option?

The manual doesn't say. It documents the time-domain transform and gating as ordinary analysis
functions with no option required, so `has_tdr_option()` should be read as a hint, and the
reliable test is whether `set_tdr_enable()` succeeds. Keysight's separate *Enhanced Time Domain
Analysis* (E5071C-TDR) software is not in this manual and is not implemented.

## Suggested order for the first hardware session

1. `*IDN?` and `has_tdr_option()`, to see what the instrument actually answers.
2. `refresh_channels_and_traces()`, then check the instrument's error queue for noise from the
   channel probe.
3. Frequency, power and point-count round trips (the high-confidence block).
4. `get_trace_data()` on a known S21: plausible magnitudes confirm the byte order.
5. TDR on a known load (an open or short on port 1) with the example in
   `examples/vna_tdr_hardware_demo.py`: step response to about +1 for an open, about -1 for a
   short.
6. `pytest tests/hardware --address ...` to start building `verification.yaml`, once the
   driver is added to `TRACKED_DRIVERS`.
