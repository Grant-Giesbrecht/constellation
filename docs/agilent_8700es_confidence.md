# Agilent 8700ES driver: confidence notes

*Written 2026-12-04. Nothing here has been run against an instrument.* The driver is
`Agilent_8700ES_dvr.py` (class `Agilent8700ES`), written from the 8719ET/ES, 8720ET/ES, 8722ET/ES and
8753ET/ES Programmer's Guide (part no. 08753-90475). `tests/test_agilent_8700es.py` uses a fake
instrument that follows the guide's active-channel model, so it shows the driver is internally
consistent, not that a real analyzer agrees.

| Area | Confidence | Notes |
|---|---|---|
| Start/stop/points/IFBW/power (`STAR`, `STOP`, `POIN`, `IFBW`, `POWE`) | High (*guide*) | Numbers are sent as plain decimals with no exponent and no units (Hz and dBm are the defaults). `POIN` snaps to the instrument's own counts. |
| Correction, source power (`CORRON\|OFF`, `SOUPON\|OFF`) | High (*guide*) | Queries answer 1/0. |
| Channel selection (`OPC?;CHAN<n>;`) | High (*guide*) | Every command acts on the active channel. `OPC?` is what the guide says to use. |
| Active channel read-back (`OUTPCHAN`) | Medium-high (*guide*) | Used to put the user's channel back after a refresh. |
| Measurement and format read-back (`S11?`, `LOGM?`, ...) | Medium-high (*guide*) | Each mnemonic doubles as a query that answers 1 when active, so the driver asks each in turn. The format list (LOGM, PHAS, SMIC, POLA, SWR, LINM, REAL, IMAG) is from the guide's format entries; group delay reads back as `FORM_OTHER`. |
| Port power coupling (`PORTPCPLD\|UNCPLD`, `PORTP?`) | Medium-high (*guide* p.1-176) | `PORTP?` answers 1 = coupled. |
| **Single-port power** | **Not implemented** | The guide has no command for port 2's level on its own, so `set_rf_power(port=n)` logs an error and sends nothing. |
| **Trace data (`OUTPDATA`, ASCII)** | **Medium** | The guide says number pairs are LF-terminated, so the driver reads one point per `read()`. If the relay delivers more than one line per read the parse will fail with a clear error. Slow for 1601 points; binary would be faster but uses HP's `#A` header, which `query_binary()` can't parse. |
| Frequency axis | Medium | Built as a linear sweep from `STAR?`/`STOP?`. Wrong for log or list sweeps. |
| `get_num_ports()` | Low | Constant 2; the guide gives no query. |
| `*IDN?` match on `"87"` | Medium | The guide says the reply is `HEWLETT PACKARD,87NNEX,serial,firmware`. Matches any 87xx. |
| **Stimulus coupling between channels (`COUC`)** | **Known limitation** | On by default: setting a channel's start frequency also moves the other channels', but their state is stale until the next refresh. |
| Refresh cost | Known | Visits all four channels (switching the active channel and restoring it), so each poll is slow and may flicker the front panel. |
| Time domain (Option 010) | Not implemented | No `TDRMixin`. |

## First hardware session

1. `*IDN?`, then `refresh_channels_and_traces()`; check which channel is active afterward.
2. `get_trace_data("Ch1")` on a known load: confirms the one-point-per-read assumption.
3. `set_couple_port_power()` and a global `set_rf_power()`, comparing the front panel.
4. Whether channels 3 and 4 respond on your model (the guide lists CHAN1-4, but not every model/option uses them).
