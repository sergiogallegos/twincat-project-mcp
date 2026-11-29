# Product task board

**Release outcome.** An engineer using Codex, Claude Code or another stdio MCP client can inspect a saved TwinCAT project, then ask the connected Beckhoff CX what it is doing. A useful first demonstration is “Where does CartonPLC publish its heartbeat, is it advancing now, and what PackML state is it reporting?” The answer cites the saved source and timestamps the live observations. Direct ADS monitoring and runtime diagnostics are planned deliverables. Offline inspection works independently. [Architecture](../architecture.md)

**Current position.** The installed wheel read the public CartonPLC demo from both project entry points. Each yielded 57 PLC object rows and the same source lines for the status declaration, heartbeat increment and publication. The system snapshot additionally identified the configured PLC instance and system task. TC-004 is next for paged search and the inspection error contract. [Public demo](https://github.com/sergiogallegos/demo-twincat) · [Reproduce the lookup](../../README.md#try-the-public-cartonplc-demo) · [Physical bench result](../bench-verification.md)

### v0.1 · Inspect the saved project

| ID | Status | Depends on | Deliverable and acceptance |
| --- | --- | --- | --- |
| TC-001 | Done | — | Package the Python stdio server and doctor. Install the wheel in a clean environment and complete a real MCP handshake with no TwinCAT installation. |
| TC-002 | Done | TC-001 | Capture a root-confined snapshot from a selected project. The wheel suite checks a fixed digest, relocation, one-byte edits, concurrent saves and missing members. [Acceptance tests](../../tests/test_snapshot.py) · [Manifest fixture](../../tests/fixtures/cell-manifest-v1.json) |
| TC-003 | Done | TC-002 | Indexed PLC membership, supported split XTI descriptors, tasks, library declarations and object sections. Verified the demo from both entry points through installed-wheel stdio. Synthetic fixtures cover a missing XTI, an out-of-root reference, a graphical action and two owners of shared PLC code. [Acceptance tests](../../tests/test_catalog.py) |
| TC-004 | Partial (project search and object lookup) | TC-003 | Finish paged, filtered search and structured inspection errors. Preserve PLC ownership, snapshot identity and section line evidence across requests. |
| TC-005 | Partial (wheel and CI configuration) | TC-004 | Ship the synthetic example, doctor read probe, client setup guides, safety notes, agent guide and wheel CI. Demonstrate the same source question in Codex and Claude Code. Verify a read from the installed wheel on Windows and Linux with network access disabled during the probe. |
| TC-006 | Partial (file preview) | TC-002, TC-003 | Compare two launch-selected captures. The scaffold reports both file hashes and changed fields. Finish graph comparison with stable object matches, missing members and bounded source diffs. |
| TC-009 | Done | TC-001 | Qualify the isolated, optional CartonPLC status command against the designated physical CX. The two reads agreed on signature and state and showed an advancing heartbeat. [Evidence](../bench-verification.md) |

### v0.2 · Observe and diagnose the running PLC over ADS

| ID | Status | Depends on | Deliverable and acceptance |
| --- | --- | --- | --- |
| TC-010 | Partial (CX identified) | — | Prepare the local bench record. Identify the designated CX, its actual runtime port, existing route and an observable test symbol from the installed application. Record which application and version can be established. If the demo is absent, qualify device/state reads first and track the CartonPLC scenario separately. |
| TC-011 | Planned | TC-001 | Package a separately launched pyads observer with one operator-configured target and symbol allowlist. Its tool schema accepts neither target overrides nor writes. A fake adapter verifies that core startup makes zero ADS calls and out-of-policy requests never reach the adapter. |
| TC-012 | Planned | TC-011 | Add device info, ADS/device state and an explicitly requested live doctor probe. Distinguish local setup failure, timeout, reported device state and native ADS errors. A missing reply leaves the state unknown. Offline doctor still works with no ADS dependencies. |
| TC-013 | Planned | TC-011 | Add bounded symbol inspection and named reads. Return type, quality, target, observation time and individual errors. Cover scalars and fixed-size DINT arrays with pre-read size limits. Test signed decoding and the demo’s 106-element status block against synthetic data. |
| TC-014 | Planned | TC-012, TC-013 | Add a finite watch with server-enforced sample count, minimum interval, duration and response size. Timestamp each poll and distinguish fresh, unchanged, missing and stale data. Simulate timeout, cancellation, client exit, symbol-table change and reconnect. Verify handles are released and old values are never reported as fresh. |
| TC-015 | Planned | TC-010, TC-012, TC-013 | Perform the first direct CX test from the installed observer over the existing route. Compare reported runtime state and a named read with an independent read-only view of the same target. Record time, versions and per-check results. This milestone can run before the watch or the offline release is complete. |
| TC-016 | Planned | TC-014, TC-015 | Qualify a short CartonPLC watch on the physical CX using the procedure below. Show the protocol signature, PackML state and whether the heartbeat advances. Keep demo-specific decoding in the acceptance example. Exercise disconnect handling with the fake adapter so the physical PLC can continue running. |
| TC-017 | Planned | TC-005, TC-016 | Run the release question above in Codex and Claude Code with both MCPs configured. Repeat with the observer unavailable. Each client must still answer the source question and identify which live evidence is missing. Publish setup examples and dated compatibility results for the tested wheel and CX. |

### After the first combined release

| ID | Status | Depends on | Deliverable and acceptance |
| --- | --- | --- | --- |
| TC-020 | Backlog | TC-005 | Extend the TC-006 comparison with fixture-backed I/O mapping and TMC metadata. Keep generated and saved-source evidence distinguishable. |
| TC-021 | Backlog | TC-017 | Extend diagnostics to configured EtherCAT master/slave state and available counters. Qualify against a bench with a known topology. Show unavailable fields explicitly on targets without that diagnostic service. |
| TC-022 | Backlog | TC-017 | Evaluate ADS notifications for longer watches. Compare load, sample gaps and cleanup with bounded polling before adding subscriptions. |
| TC-023 | Backlog | TC-005 | Evaluate a Windows XAE companion for isolated build diagnostics. Verify source preservation and bind compiler output to the selected snapshot and XAE version. |
| TC-024 | Backlog | TC-017 | Evaluate live permissive diagnostics using the saved Boolean expression and an explicitly selected FB instance. On a synthetic two-instance fixture, identify a false input with its timestamp and source location. Repeat with an unavailable input and a mismatched revision. Report uncertainty and compare the result with independent observations. |
| TC-025 | Backlog | TC-017 | Evaluate read-only PLC log and active-alarm access. Identify the target service and prerequisites. Qualify timestamps, severity, source, result limits and unavailable-service reporting. Keep alarm acknowledgement outside the observer. |

The [peer feature inventory](../feature-inventory.md) identifies the upstream tools behind these tasks and the capabilities outside the release scope.

### Local CartonPLC acceptance

The sibling checkout `demo-twincat` at `172b616` provides the initial engineering reference. Its `plc/CartonCell.tsproj` references `plc/CartonPLC/CartonPLC.plcproj`. Inside that PLC, `GVL_HMI.TcGVL` declares the status array and `FB_CartonCell.TcPOU` publishes its fields. The demo’s `docs/ads.md` defines the layout. Its `docs/commissioning.md` records a previous physical CX50x0 test on TwinCAT 3.1.4024.44. Verify the connected CX and installed application when TC-010 starts. The demo checkout remains an optional engineer-run fixture. Public CI uses synthetic inputs.

1. **Offline baseline.** Start at `plc/CartonCell.tsproj`. Locate `GVL_HMI.Status` and the assignments to `StatusBuffer`. Record the snapshot hash and section locations. An engineer should be able to reproduce this part with the CX disconnected.
2. **Direct ADS baseline.** Use the target and port established in TC-010. Record device info/state first. When the demo symbol is available, inspect its metadata and read `GVL_HMI.Status` as one block. Check for `ARRAY[0..105] OF DINT`, 424 bytes and signature 51003 at word 0 before interpreting this revision’s fields. A size or signature mismatch produces a layout diagnostic. A matching layout identifies the protocol only.
3. **Observe the machine.** As a proposed bench default, take five samples one second apart. Show word 1 (PackML state) and word 9 (scan heartbeat) with host observation times. Compare state and heartbeat movement against an independent ADS watch on the same target, allowing for different sample times. A stationary state is valid. A constant heartbeat warrants a freshness finding, and an ADS timeout is a communication finding. Neither alone establishes the cause of a machine stop.
4. **Retain evidence.** Record observer and client versions, CX model, reported runtime version or independently verified build, sample count, timing and outcome. Record local snapshot identity separately and label the deployed revision unknown unless independently verified. Exercise this workflow through reads of published status. The demo HMI owns its command word, `GVL_HMI.Request`. Deployment, route management and machine commands are outside this monitoring test.
