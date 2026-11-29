# CartonPLC status and heartbeat verification

On 28 November 2026 in Denver (29 November UTC), the Windows Python 3.12 probe read the published CartonPLC status block over the existing route to the designated physical CX on runtime port 851. The probe used pyads 3.6.0. The declared type matched `ARRAY[0..105] OF DINT`, and both 424-byte reads returned protocol signature 51003.

| Host time (UTC) | PackML state code | Scan heartbeat |
| --- | --- | --- |
| 02:12:27.390115 | 6 (Execute) | 24,809,270 |
| 02:12:28.400965 | 6 (Execute) | 24,809,371 |

The heartbeat advanced by 101 across 1.011 seconds. An initial request timed out at 1.5 seconds (ADS error 1861). The recorded run used a five-second request timeout. These timestamps come from the PC after each read. The signature identifies the demo protocol. The deployed source revision, CX runtime build and agreement with an independent engineering watch remain unverified for this run.

The [task board](agents/board.md) tracks the wider observer and hardware acceptance workflow. This check exercised one named symbol and did not change PLC state.
