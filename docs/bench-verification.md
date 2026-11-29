# CartonPLC status and heartbeat verification

## Five-sample watch on the physical CX

On 29 November 2026 UTC, the installed observer watched `GVL_HMI.Status` on port 851 of the CX identified in the bench record below. It requested five samples at a minimum interval of 1,000 ms and returned all five with stop reason `sample_count`. Each poll reported good quality, fresh data and the expected 424-byte `ARRAY [0..105] OF DINT`. All five had protocol signature 51003 at word 0.

| Poll | PC observation time (UTC) | PackML state (word 1) | Scan heartbeat (word 9) |
| ---: | --- | --- | ---: |
| 1 | 06:30:30.206354 | 6 (Execute) | 26,356,649 |
| 2 | 06:30:31.236330 | 6 (Execute) | 26,356,752 |
| 3 | 06:30:32.266926 | 6 (Execute) | 26,356,855 |
| 4 | 06:30:33.283000 | 6 (Execute) | 26,356,957 |
| 5 | 06:30:34.301209 | 6 (Execute) | 26,357,059 |

The heartbeat advanced at every poll, gaining **410 in 4.095 seconds**. Beckhoff.TwinCAT.Ads 7.0.389 independently read the same symbol before, during and after the watch. Its heartbeat values were 26,356,533 at 06:30:29.040662 UTC, 26,356,805 at 06:30:31.762444, 26,356,967 at 06:30:33.379902 and 26,357,072 at 06:30:34.432592. Both clients' values increased in observation order. All four independent reads also reported signature 51003, PackML Execute, ADS RUN (5) and device state 0.

The watch used the TC-015 wheel and client versions recorded below. The addressed ADS service again reported version 3.1.1950. The deployed application revision remains unknown. The installed-wheel suite exercised client disconnect, cancellation and deadline handling against a synthetic adapter and verified handle release, connection closure and that polling stopped. The suite passed 90 tests with two Windows filesystem skips. [Disconnect tests](../tests/test_watch_transport.py)

## Installed observer and independent ADS client

On 29 November 2026 UTC (28 November in Denver), the installed observer and Beckhoff.TwinCAT.Ads 7.0.389 read the same physical CX on runtime port 851. The local CartonCell deployment backup identified the CX by name and matched the existing Windows route. The commissioning record identifies the CX50x0 family. The exact model variant, current TwinCAT system build and deployed application revision remain unverified.

| Check | Result |
| --- | --- |
| ADS device information | At 06:22:51.130 UTC, port 851 identified its service as `Plc30 App`, version 3.1.1950. |
| Runtime state | At 06:22:52.252 UTC, the observer reported ADS RUN (5) and device state 0. Both independent reads reported the same pair. |
| Named symbol | The observer reported `ARRAY [0..105] OF DINT`, 424 bytes, for `GVL_HMI.Status`. Its single named read returned 106 words with good quality. The independent client obtained a handle by name and transferred 424 bytes on each read. |

| Status read | Host time (UTC) | Signature (word 0) | PackML state (word 1) | Heartbeat (word 9) |
| --- | --- | ---: | --- | ---: |
| Independent client | 06:22:52.376636 | 51003 | 6 (Execute) | 26,310,865 |
| Installed observer | 06:22:54.653261 | 51003 | 6 (Execute) | 26,311,092 |
| Independent client | 06:22:54.795532 | 51003 | 6 (Execute) | 26,311,107 |

The independent reads bracketed the observer sample. All three returned the CartonPLC protocol signature and state. The heartbeat advanced by 242 over 2.419 seconds. Each timestamp comes from the engineering PC after its read.

The host ran Python 3.12.10, MCP SDK 1.26.0, pyads 3.6.0 and observer wheel `0.1.0a1` (SHA-256 `9096459b4c438f9f37a42d84eae880149134952548da86c4e3e704dcd52bf9ec`). The first observer launch returned `local_setup` at `load_library`. Passing the engineering shell's `TWINCAT3DIR` to the stdio process allowed the same wheel to complete the reads. The offline doctor also verified the packaged example.

### Saved source used to interpret the status

The installed source server inspected `plc/CartonCell.tsproj` in demo checkout `172b616`. It captured 16 files with zero unresolved references and snapshot SHA-256 `479567e21d0fc63909c6e186299f4a0b5f7e240801fbc48831f5c32c8890a386`. Paths below are relative to the system project. Lines are relative to the named section.

| File | Section and evidence | File SHA-256 |
| --- | --- | --- |
| `CartonPLC/GVL_HMI.TcGVL` | `GVL_HMI` declaration line 5 declares the status array. | `98f8b26a4b59ecf8ae5d9759dd054c33a2c7e2c2a72bf82d34781c93e898731d` |
| `CartonPLC/FB_CartonCell.TcPOU` | `PublishStatus` implementation lines 1 and 2 set the signature and state. Line 13 advances the heartbeat. Line 17 publishes the buffer to `GVL_HMI.Status`. | `cf9894825017ee1d128a72fed34d149ab90f11fc740a037a8defb1e0c70b7257` |

## Earlier standalone probe

On 28 November 2026 in Denver (29 November UTC), the Windows Python 3.12 probe read the published CartonPLC status block over the existing route to the designated physical CX on runtime port 851. The probe used pyads 3.6.0. The declared type matched `ARRAY[0..105] OF DINT`, and both 424-byte reads returned protocol signature 51003.

| Host time (UTC) | PackML state code | Scan heartbeat |
| --- | --- | --- |
| 02:12:27.390115 | 6 (Execute) | 24,809,270 |
| 02:12:28.400965 | 6 (Execute) | 24,809,371 |

The heartbeat advanced by 101 across 1.011 seconds. An initial request timed out at 1.5 seconds (ADS error 1861). The recorded run used a five-second request timeout. These timestamps come from the PC after each read. The signature identifies the demo protocol. The deployed source revision, CX runtime build and agreement with an independent engineering watch remain unverified for this run.

The [task board](agents/board.md) tracks the wider observer and hardware acceptance workflow. This check exercised one named symbol and did not change PLC state.
