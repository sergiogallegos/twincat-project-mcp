# CartonPLC status and heartbeat verification

## 1.0 release candidate heartbeat check

On 29 November 2026 the Windows engineering PC installed the wheel downloaded from the GitHub prerelease in a fresh Python 3.12.10 environment. Its SHA-256 matched the tested CI artifact, `eda807aabb533e91fafe9d3d8bcd7e39a425a6cd18a8b9daf1ff4784775171ae`. The offline doctor reported package version `1.0.0rc1`, `ok: true` and `example_verified: true`. The observer used MCP 1.30.0 and pyads 3.6.0. [Published candidate](https://github.com/sergiogallegos/twincat-project-mcp/releases/tag/v1.0.0-rc.1)

The source server inspected snapshot `b0996c9c9e36f7de6d636e141b0696bb64f3981be065bcff059af5ce32802895`. In `CartonPLC/GVL_HMI.TcGVL`, declaration line 5 defined the status array (SHA-256 `98f8b26a4b59ecf8ae5d9759dd054c33a2c7e2c2a72bf82d34781c93e898731d`). In `CartonPLC/FB_CartonCell.TcPOU`, `PublishStatus` implementation lines 13 and 17 advanced the heartbeat and published the buffer (SHA-256 `cf9894825017ee1d128a72fed34d149ab90f11fc740a037a8defb1e0c70b7257`).

The separately launched observer watched the single allowlisted name `GVL_HMI.Status` on the designated CX. All five polls reported good quality, a fresh `ARRAY [0..105] OF DINT`, 424 bytes, signature 51003 and PackML state 6 (Execute). The deployed project revision remains unknown.

| Host time (UTC) | Heartbeat |
| --- | ---: |
| 23:53:26.967281 | 32,614,766 |
| 23:53:27.982705 | 32,614,868 |
| 23:53:29.007075 | 32,614,970 |
| 23:53:30.034291 | 32,615,073 |
| 23:53:31.058741 | 32,615,175 |

## Event history and active alarms

**TC-025 verified read-only access to the TwinCAT 3 EventLogger on the physical CX.** The Windows engineering PC used its existing ADS route and Beckhoff's EventLogger native interop client, file version `2.9.4.1`. The client connected to the CX's explicit AMS Net ID. EventLogger covers events reported to that system service. Attributing an event to CartonPLC logic requires separate evidence of its producer. [Beckhoff connection interface](https://infosys.beckhoff.com/content/1033/tc3_eventlogger/6230312587.html)

| Read on 29 November 2026 (host UTC) | Result | Interpretation |
| --- | --- | --- |
| Cached history, 21:12, caps of 1 and 5 | 1 and 5 records respectively | Both requests reached their cap. The total cache size is unknown. |
| Cached history, 21:17:12, cap of 5 | Four Warning alarm records and one Info alarm record | All five supplied a raised timestamp, event class, event ID, source name and source ID. Each reported source GUID unsupported. |
| Active alarms, 21:17:12 | One Info alarm with `IsRaised = true` and confirmation state `NotSupported` | The CX reported a raised time of 26 November 2026 at 05:18:56.457 UTC. Current state came from the active collection. |
| Fresh disconnected native client | `IsConnected = false`, history read failed with HRESULT `0x9811000D`, active collection count was 0 | Both queries are unavailable. The zero is reproducible without a connection. |

**Reproducing the reads.** On this 64-bit Windows installation, the managed assembly was `TcEventloggerV2/v170/Beckhoff.TwinCAT.TcEventLoggerAdsProxy.Native.Interop.dll` with the native client under `TcEventloggerV2/x64`. Verify the intended CX against its existing route, instantiate `TcEventLoggerAdsProxyLib.TcEventLogger` and call `Connect` with that Net ID. Check `IsConnected` before and after each query. Use `GetLoggedEvents(1)` and `GetLoggedEvents(5)` for history. Read `ActiveAlarms.Count` independently, then inspect up to five rows with zero-based indexes. Dispose each row and collection, disconnect and dispose the client. A disconnected comparison requires a fresh client on which `Connect` has never been called. [EventLogger API](https://infosys.beckhoff.com/content/1033/tc3_eventlogger/6230589835.html)

Convert positive `FileTimeRaised` values with `DateTime.FromFileTimeUtc` and record host observation time separately. The five sampled target timestamps ranged from 05:18:56.457 to 05:50:18.857 UTC on 26 November. Target clock accuracy and history retention remain unverified. Check each source field with `IsSourceInfoTypeSupported` before reading it. The bench record reports field presence and omits source identifiers and event text. [Event fields](https://infosys.beckhoff.com/content/1033/tc3_eventlogger/6278175371.html)

**Limits for an observer.** History requests have a native row limit. Report when that limit is reached. The active collection accepts no limit parameter. A client can cap the number of rows it inspects and returns, while the cost of obtaining a large collection remains unqualified. Report each query's availability separately. A successful read with uninterrupted connection and a numeric zero count supports an empty result. A failed read or lost connection leaves the count unknown. [History limit](https://infosys.beckhoff.com/content/1033/tc3_eventlogger/6230316427.html) · [Active collection](https://infosys.beckhoff.com/content/1033/tc3_eventlogger/6230358923.html)

### Installed EventLogger observer tools

On 29 November 2026 the installed TC-026 wheel served both tools over MCP stdio on the verified CX route. At 21:29:31 UTC, `get_event_history` with a limit of two returned two Warning records with localized text and `more_available = true`. At 21:29:32 UTC, `get_active_alarms` with a limit of five returned one Info alarm with localized text, `active_count = 1` and `more_available = false`. The active count and severity agreed with the earlier native-client observation. These calls exercised the Windows EventLogger client independently of pyads.

The packaged worker also read a synthetic empty collection under three connection conditions. A connected read returned zero rows. Starting disconnected or losing the connection during the read produced an error. MCP contract tests exercised row limits, a native error, an inconsistent reply and a worker timeout. [Usage](../README.md#event-history-and-active-alarms) · [Tests](../tests/test_eventlogger.py)

### Alarm clear and confirmation times

On 29 November 2026 at 21:40:14 UTC, the installed TC-028 observer returned five cached CX records. Four had a `cleared_at` timestamp. One Warning record had a target `raised_at` of 26 November at 05:50:18.857 UTC and a `cleared_at` of 05:50:20.157 UTC, an interval of 1.300 seconds. None of the five supplied a confirmation time. The separate active query at 21:40:16 UTC returned one alarm with both transition times null.

A synthetic confirmed alarm verified UTC conversion for a populated `confirmed_at` in both tool results. The packaged worker also handled a zero clear time, a missing confirmation property and a message with inapplicable alarm fields. [Acceptance tests](../tests/test_eventlogger.py) · [Tool contract](../README.md#event-history-and-active-alarms)

## Saved and live layout of the reference array

TC-034 used the installed source server to select `CartonPLC/CartonPLC.plcproj` in snapshot `b0996c9c9e36f7de6d636e141b0696bb64f3981be065bcff059af5ce32802895`. Searching that PLC and reading declaration line 5 of `CartonPLC/GVL_HMI.TcGVL` returned `Status : ARRAY[0..105] OF DINT;` (file SHA-256 `98f8b26a4b59ecf8ae5d9759dd054c33a2c7e2c2a72bf82d34781c93e898731d`).

Filtering the TMC inventory by that PLC and `GVL_HMI.Status` returned one symbol in `CartonPLC/CartonPLC.tmc` (file SHA-256 `1a685ec77181ce9df8d1d9dce75bf74a236664f79a668b76981345643049d733`). At `Modules/Module[0]/DataAreas/DataArea[0]/Symbol[384]`, the file records base type DINT, 3,392 bits, lower bound 0 and 106 elements. At 22:26:52.955462 UTC on 29 November 2026, a separate `inspect_symbol_type` call on the designated CX returned `ARRAY [0..105] OF DINT`, 424 bytes. These observations agree on element type, bounds and storage size. The deployed revision remains unknown. [Lookup arguments](../README.md#look-up-a-generated-symbol-layout)

## Repeatable symbol layout comparison

On 29 November 2026 at 22:49:28.990970 UTC, the installed CX observer returned `ARRAY [0..105] OF DINT` and 424 bytes for `GVL_HMI.Status`. TC-035 passed that structured response to the installed source server's `compare_symbol_layout` with the PLC and snapshot recorded above. The tool returned `match` with one saved symbol and an empty differences list. The bench check verified the cited TMC file hash against its bytes and confirmed that the report preserved the observer's target and timestamp. The comparison covers this symbol's layout. The deployed project revision remains unknown. [Tool usage](../README.md#compare-a-saved-layout-with-an-observation)

## Multidimensional symbol layout on the CX

At 23:06:23.395774 UTC on 29 November 2026, the installed observer's metadata lookup for `Global_Variables.SYSTEMTIME_MAX_MONTHDAYS` returned `ARRAY [0..1,1..12] OF WORD`, 48 bytes. In the CartonPLC snapshot identified above, the installed source server found one matching TMC symbol. Its ordered dimensions have lower bounds 0 and 1 and element counts 2 and 12. The file records 384 bits. `compare_symbol_layout` returned `match` with an empty differences list.

The saved evidence is `CartonPLC/CartonPLC.tmc`, `Modules/Module[0]/DataAreas/DataArea[0]/Symbol[220]`, SHA-256 `1a685ec77181ce9df8d1d9dce75bf74a236664f79a668b76981345643049d733`. A literal search for `SYSTEMTIME_MAX_MONTHDAYS` in the selected PLC returned zero saved source hits. The comparison establishes this symbol's generated and observed layout. The deployed project revision remains unknown.

## Multidimensional array values on the CX

On 29 November 2026, the installed observer read `Global_Variables.SYSTEMTIME_MAX_MONTHDAYS` at 23:13:53.311581 UTC and watched it at 23:13:54.390518 and 23:13:55.420134 UTC. Each sample reported good quality, `ARRAY [0..1,1..12] OF WORD`, 48 bytes and 24 values. The watch classified the first poll as fresh and the second as unchanged.

All three samples agreed with all 24 indexed defaults under `Default/SubItem` in the TMC symbol cited above. The returned list traversed the twelve months of row 0, then the twelve months of row 1. For example, the second and fourteenth values were 28 and 29, corresponding to February at `[0,2]` and `[1,2]`. This check establishes the order for this symbol on the tested CX. [Array read contract](../README.md#optional-ads-observer)

## String layout on the CX

At 23:20:02.554078 UTC on 29 November 2026, the installed observer returned `STRING(36)` and 37 bytes for `Global_Variables.EMPTY_GUID_STRING`. The installed source server's `compare_symbol_layout` found one symbol and returned `match`. The TMC records `STRING(36)` and 296 bits, consistent with 36 payload bytes and one terminating byte.

The evidence is `CartonPLC/CartonPLC.tmc`, `Modules/Module[0]/DataAreas/DataArea[0]/Symbol[243]`, SHA-256 `1a685ec77181ce9df8d1d9dce75bf74a236664f79a668b76981345643049d733` in snapshot `b0996c9c9e36f7de6d636e141b0696bb64f3981be065bcff059af5ce32802895`. Searching the selected PLC's captured source for `EMPTY_GUID_STRING` returned zero hits. This physical check covered the symbol's layout. Default capacities, wide strings, arrays of strings and mismatches were exercised with synthetic fixtures. [Layout comparison](../README.md#compare-a-saved-layout-with-an-observation)

## String values on the CX

On 29 November 2026 the installed observer read `Global_Variables.EMPTY_GUID_STRING` at 23:24:29.344313 UTC. Two watch polls followed at 23:24:30.436748 and 23:24:31.451269 UTC. All three samples reported good quality, type `STRING(36)`, 37 storage bytes and ASCII text `00000000-0000-0000-0000-000000000000`. This matched `Default/String` under the TMC symbol identified above. The first watch poll was fresh and the second was unchanged. Synthetic tests cover Latin-1, UTF-8, wide strings, fixed arrays and malformed values. [Read and watch arguments](../README.md#optional-ads-observer)

## Duration values on the CX

On 29 November 2026, the installed observer read `Global_Variables.DEFAULT_ADS_TIMEOUT` at 23:30:30.096395 UTC and watched it at 23:30:31.177841 and 23:30:32.202528 UTC. Each sample reported `TIME`, four bytes, good quality and 5000 ms. The watch classified the first poll as fresh and the second as unchanged. The installed layout comparison returned `match`, and the live value agreed with the symbol's saved `Default/DateTime` value of 5000.

The saved evidence is `CartonPLC/CartonPLC.tmc`, `Modules/Module[0]/DataAreas/DataArea[0]/Symbol[159]`, SHA-256 `1a685ec77181ce9df8d1d9dce75bf74a236664f79a668b76981345643049d733`. Searching the selected PLC's captured source for `DEFAULT_ADS_TIMEOUT` returned zero hits. Synthetic tests cover `LTIME` nanoseconds through the maximum unsigned 64-bit value, fixed arrays, and a same-width integer with a different declared type. [Duration read contract](../README.md#optional-ads-observer)

## Named function-block members on the CX

TC-030 verified two individually addressable members on 29 November 2026. The installed TC-026 observer used pyads 3.6.0, port 851 and the existing CartonPLC route. Its launch allowlist contained exactly the three names in the table. A single `read_symbols` call requested the two members. Separate status-array reads bracketed that call and both passed the 106-DINT, 424-byte and signature 51003 checks.

| Host time (UTC) | Symbol | Observed value |
| --- | --- | --- |
| 21:45:50.146689 | `GVL_HMI.Status` | Word 3 = 0, word 20 = 1, heartbeat 31,849,061 |
| 21:45:51.227347 | `MAIN.Cell.ActiveStation` | DINT, 4 bytes, value 0 |
| 21:45:51.239815 | `MAIN.Cell.Line.Enabled` | BOOL, 1 byte, value true |
| 21:45:52.319630 | `GVL_HMI.Status` | Word 3 = 0, word 20 = 1, heartbeat 31,849,278 |

The installed source server followed the saved `CartonCell.tsproj` to `CartonPLC/CartonPLC.plcproj` in snapshot `b0996c9c9e36f7de6d636e141b0696bb64f3981be065bcff059af5ce32802895`. Line numbers below are relative to the named declaration or implementation.

| Relative file | Source evidence | File SHA-256 |
| --- | --- | --- |
| `CartonPLC/MAIN.TcPOU` | MAIN declaration line 3 instantiates Cell. | `3ee648f9c8f83d57ed9e10cb4a1f5e695ad0d270bc92315d5cf6b650298f0dd4` |
| `CartonPLC/FB_CartonCell.TcPOU` | Declaration lines 3 and 7 identify Line and ActiveStation. PublishStatus implementation line 4 assigns ActiveStation to word 3. Lines 16 and 17 pass the buffer to Line.Publish and copy it to GVL_HMI.Status. | `cf9894825017ee1d128a72fed34d149ab90f11fc740a037a8defb1e0c70b7257` |
| `CartonPLC/FB_ContinuousLine.TcPOU` | Declaration line 13 identifies Enabled as BOOL. Publish implementation line 1 converts Enabled to DINT at word 20. | `0e66e806cabeeed23a342592a3c597c7e93d5dbfbc9f2a46646836e43ca29dc8` |

Physical coverage is limited to these two function-block members. Availability of members in other PLC types depends on the target's published symbols. The four reads were sequential, and the deployed source revision remains unknown.

### Missing symbol in a mixed batch

On 29 November 2026, the installed TC-032 wheel requested two exact allowlisted names from the same CX in one `read_symbols` call. At 22:00:54.184546 UTC the intentionally absent `MAIN.Cell.TC032_MissingFixture` returned `unavailable`, a null value and `symbol_not_found` with native code 1808 (0x710). At 22:00:54.196054 UTC, `MAIN.Cell.ActiveStation` returned a four-byte DINT with value 0 and good quality. The MCP call preserved both results.

Synthetic watch trials covered invalid symbol versions, signed and unsigned ADS HRESULTs, and unrelated errors with matching low-order bits. Missing names and invalid versions cleared the last good timestamp. A timeout or unrelated error preserved the prior timestamp as stale evidence. [Acceptance tests](../tests/test_ads_symbols.py) · [Beckhoff return codes](https://infosys.beckhoff.com/content/1033/tcadscommon/374277003.html)

### Symbol type lookup failures

On 29 November 2026 the installed TC-033 wheel inspected the same two names on the CX using `inspect_symbol_type`. At 22:11:03.411372 UTC, the missing fixture returned `isError` with kind `symbol_not_found`, stage `read_reply`, native code 1808 and null type and size. At 22:11:04.483027 UTC the lookup for `MAIN.Cell.ActiveStation` succeeded and returned DINT, 4 bytes. Both calls requested metadata only.

Synthetic cases covered local setup failure, timeout, invalid symbol version and a connection-close failure after a valid reply. The close failure retained the layout and reported the cleanup stage. [Tests](../tests/test_observer.py)

## Longer ADS watches on CartonPLC

**TC-022 decision.** Keep bounded polling as the observer’s watch method. Both methods delivered 40 valid samples on this CX. A cyclic notification required fewer client requests and gave more regular spacing. The qualification covered orderly client exit. Recovery of a server-side registration after a broken route or a killed observer remains unverified. A longer-lived watch would also need to identify an invalidated symbol before reporting its next sample as fresh. [Beckhoff notification invalidation](https://infosys.beckhoff.com/content/1033/tc3_ads.net/12209122059.html)

The comparison started at 20:17:26 UTC on 29 November 2026. Both runs used the TC-015 wheel on the same engineering PC and the same CX runtime port 851, with pyads 3.6.0 and MCP 1.26.0. The installed watch and named-read modules matched the current source. Before sampling, the bench checked the existing route, the declared 424-byte layout of `GVL_HMI.Status` and signature 51003. It checked the length and signature on every sample.

| Measurement | Bounded polling | Cyclic notification |
| --- | ---: | ---: |
| Valid samples | 40 across five eight-poll watches | 40 from one registration |
| Time from first to last sample | 39.813 s | 39.000 s |
| Median host sample gap | 1.016 s | 1.000 s |
| Longest host sample gap | 1.032 s | 1.000 s |
| Heartbeat advance between consecutive samples | 101–103 scans | 100 scans |
| Client-initiated ADS service calls, excluding preflight | 160 | 5 |
| Connections opened | 40 | 1 |

**Sampling method.** The benchmark ran the installed `watch_symbol` and `read_symbol` functions in process, using a 1,000 ms interval and a one-second pause between watches. Each watch ended at its requested count. The notification used server-cycle mode, a 1,000 ms period, a 100 ms maximum delivery delay and a 42-second deadline. Host gaps use the same monotonic clock with 15.625 ms resolution. All 39 notification header timestamps were also exactly one second apart. Each run delivered 16,960 value bytes. These samples establish the observed cadence at 1 Hz. Faster transitions can fall between observations. [Beckhoff notification timing and buffering](https://infosys.beckhoff.com/content/1033/tc3_adsdll2/117553803.html)

**Request load.** The harness counted successful pyads method calls. Each poll acquired a symbol handle, inspected its layout, read its value and released the handle. The notification acquired one handle, inspected its layout, registered once, deleted once and released the handle. The 40 server-pushed samples are additional deliveries. Wire traffic and controller-wide CPU utilization were outside these measurements.

**PLC task execution time.** A separate run sampled `TwinCAT_SystemInfoVarList._TaskInfo[1].LastExecTime` through one held handle. Each condition used the same meter, one read per second for 20 seconds, in the order shown. The value measures the most recent PLC task cycle in units of 100 ns. Polling had the highest median in this run. These sparse observations from one bench do not establish a general CPU saving or a worst-case task time. [Beckhoff task timing definition](https://infosys.beckhoff.com/content/1033/tc3_plc_intro/714821259.html) · [Timing samples and heartbeat deltas](evidence/cartonplc-watch-timing.json)

| Concurrent status observation | Minimum | Median | Maximum |
| --- | ---: | ---: | ---: |
| Timing meter alone | 32.5 µs | 36.85 µs | 40.2 µs |
| Bounded polling at 1 Hz | 35.6 µs | 55.90 µs | 70.9 µs |
| Cyclic notification at 1 Hz | 33.7 µs | 36.15 µs | 65.8 µs |

**Cleanup.** At the end of the 40-sample run, ADS acknowledged deletion and the bench released the symbol handle. The connection stayed open for another 2.2 seconds and received zero further callbacks. A second bench-only handler used the installed observer’s stdio shutdown path. The client closed stdin after two live callbacks. Deletion, handle release and connection closure succeeded, with zero callbacks during the same post-deletion window. The process exited 2.256 seconds after EOF, including that window. For polling, the installed-wheel stdio suite exercised EOF, cancellation and deadline expiry during a blocked synthetic read. The worker released its handle and closed the connection when that read returned. [Polling teardown tests](../tests/test_watch_transport.py)

## EtherCAT diagnostics

TC-021 has a synthetic two-station fixture. The master reports OP and two projected stations. One station returns a product code and four CRC counters. The second reports SAFEOP with the error bit set and a missing link on port B. Its identity reply is absent and its CRC service returns an ADS error. A second fixture run makes the diagnostic service unavailable for every field. [Acceptance tests](../tests/test_ethercat.py)

The bench owner confirmed that the engineering PC connects directly to the CX and has no EtherCAT network. The saved CartonCell system project and its deployment backup also contain no I/O devices. The port 851 observations below cover the PLC runtime. Physical EtherCAT qualification is blocked on hardware.

When a bench with a known topology becomes available, record the expected station count, fixed addresses and product codes from its saved configuration. Compare those with the installed observer and the XAE online view on the same master, including state, link flags and available frame and CRC counters. Record observation times and any unavailable services. Keep target identifiers in the private bench record.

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
