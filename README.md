# twincat-project-mcp

Inspect a saved Beckhoff TwinCAT 3 project from Codex, Claude Code or another local stdio MCP client. Open a system or PLC project to see which files it includes, which references could be resolved and the SHA-256 of each file and of the project manifest. The Python 3.12+ reader runs without XAE, an ADS route or a PLC.

The 1.0 release candidate includes the offline source server and an optional read-only ADS observer for Windows. The release notes describe supported platforms, client verification and hardware qualification. [Release notes](docs/release-notes.md) · [Install the release wheel](docs/client-walkthrough.md#install-and-check-the-wheel)

## Quick start for coding agents

Use Python 3.12+ and uv. Clone the repository if needed, then run these commands from its root. The default installation is sufficient for offline work.

```sh
git clone https://github.com/sergiogallegos/twincat-project-mcp.git
cd twincat-project-mcp
```

```sh
uv sync --locked --no-dev
uv run --no-sync twincat-project-mcp-doctor --json
```

Exit code zero with `ok: true` and `example_verified: true` means the installed server found and read both Packaging source lines. The result includes the package version and the seven-file snapshot’s hash. Omit `--json` for human-readable output. To verify a real input, pass `--project <absolute-path>` and inspect the reference counts.

Configure your client's stdio launcher with the absolute path to `.venv/Scripts/twincat-project-mcp.exe` on Windows or `.venv/bin/twincat-project-mcp` on Linux. The server captures its inputs at startup. Restart it to inspect a new saved revision.

```json
{
  "mcpServers": {
    "twincat-project": {
      "command": "C:/path/to/twincat-project-mcp/.venv/Scripts/twincat-project-mcp.exe",
      "args": ["--example"]
    }
  }
}
```

Ask **“In the packaging PLC, where is the start permissive declared, and which condition sets it?”** For your own checkout, replace `--example` with `--project` and the absolute entry path. The walkthrough covers wheel installation, Codex and Claude Code registration, expected evidence, and how to recognize an incomplete answer. [Client and agent walkthrough](docs/client-walkthrough.md)

## Inspect a project

Pass a saved system or PLC project to the same launcher. To verify a project before opening your MCP client, run the doctor against it.

```sh
uv run twincat-project-mcp-doctor --project /checkout/plc/Cell.tsproj
```

By default, capture stays inside the entry file’s directory. If the project includes a sibling folder, pass `--root /checkout` to authorize the common parent. The doctor reports the entry hash, manifest hash, captured file count and unresolved reference count.

| Tool | Result |
| --- | --- |
| `get_capabilities` | Supported formats, scope and whether a comparison input was selected. |
| `get_project` | Entry identity, object kind, visible sections and direct references. For project entries, includes the manifest hash and counts of captured files and unresolved references. |
| `list_inventory` | Page through files, references, diagnostics, projects, instances, tasks, libraries, objects, I/O mappings, generated TMC metadata or coverage notes. Each page identifies its manifest. |
| `compare_symbol_layout` | Compare one saved PLC symbol with caller-supplied `inspect_symbol_type` metadata. Available for project entries. |
| `read_object` | For project entries, pass the object ID from a search or inventory result. Returns the requested section lines, owning PLC, file hash and locator. For a single source file, select its top-level section directly. |
| `search_project` | Paged literal search in captured declarations and ST bodies. Filter by PLC path, object kind or section. Each project hit identifies its owner, object, file hash and one-based section line. |
| `compare_projects` | Compares the two inputs selected at launch. For two projects, reports file hashes, membership changes, source differences and coverage for each revision. Single-file comparisons return the entry hashes and changed fields. |

From a `.tsproj`, capture follows explicit PLC project paths and recognized split PLC descriptors. For example, a PLC project with `File="Cell.xti"` resolves under `_Config/PLC`. Its `PrjFilePath` resolves relative to that XTI. From each `.plcproj`, capture follows literal, unconditional compile items for POUs, GVLs, DUTs, PLC tasks and interfaces. Task inventory distinguishes system tasks, PLC tasks and their saved program calls. Library rows show saved references and placeholder resolutions.

For example, from the demo system project, call `search_project` with the following arguments to find uses of the status buffer in method bodies.

```json
{"request":{"query":"StatusBuffer[","plc":"CartonPLC/CartonPLC.plcproj","kind":"Method","section":"implementation","limit":5}}
```

To continue, repeat the request with the returned `next_cursor` in `request.cursor`. The query and filters must match. You can change the page size (1–100). A null cursor marks the last page. On an empty project search, `searched_objects` counts objects eligible under the filters. The unresolved-reference and coverage counts describe the entire capture. Use `list_inventory` with `diagnostics` or `coverage` to inspect those gaps.

### Look up a generated symbol layout

On a saved project, call `list_inventory` with the owning PLC path from the `projects` inventory and the exact, case-sensitive generated symbol name.

```json
{"request":{"kind":"tmc_metadata","plc":"CartonPLC/CartonPLC.plcproj","symbol":"GVL_HMI.Status"}}
```

Each match identifies its module, data area, XML locator, TMC file hash and project snapshot hash. Either filter can be omitted. Paging applies to the matches, including duplicate names in different areas or PLCs. Zero matches means the captured inventory contains no matching row. Check `diagnostics` and `coverage` for unavailable evidence.

`array_dimensions` lists each direct `ArrayInfo` in file order with its recorded `lower_bound` and `elements`. Missing values remain null. An empty list means the symbol has no direct `ArrayInfo`; named base types can carry their own type definitions. Above 16 dimensions or 1,024 characters of dimension text, the field is null and `coverage` includes a `tmc_dimension_limit` note. For a running PLC, `inspect_symbol_type` provides a separate observation of the declared type and byte size.

### Compare a saved layout with an observation

Call the observer's `inspect_symbol_type`, then pass its `structuredContent` as `request.observation` to the source server's `compare_symbol_layout`. Select the owning PLC with `request.plc`. An optional `request.snapshot_sha256` pins the comparison to the selected capture. This example uses a synthetic target and observation time.

```json
{"request":{"plc":"CartonPLC/CartonPLC.plcproj","observation":{"target":{"net_id":"192.0.2.7.1.1","port":851},"symbol":"GVL_HMI.Status","declared_type":"ARRAY [0..105] OF DINT","size_bytes":424,"host_observed_at":"2026-01-01T12:00:00Z"}}}
```

`match` means the primitive base type, inclusive bounds and storage size agree for the exact symbol name. `different` lists the differing fields. `inconclusive` gives a reason, such as an ambiguous saved name, a lookup error or an unsupported type. The comparison supports unqualified built-in scalar types and fixed arrays with up to 16 dimensions and byte-aligned sizes. For example, `ARRAY [0..1, 1..12] OF WORD` occupies 48 bytes. Swapping the two dimensions produces a `bounds` difference even though the storage size stays the same. The tool runs offline and returns the supplied target and timestamp alongside the saved evidence. Observation freshness and deployed revision identity require independent verification.

For `STRING` and `WSTRING`, the layout comparison also reports a `string_capacity` difference when both sides specify different capacities after applying defaults. The default capacity is 80. Storage includes one terminating unit per string, including each element of an array. For example, `STRING(36)` occupies 37 bytes and `WSTRING(36)` occupies 74 bytes. This comparison uses type metadata only. [Beckhoff STRING](https://infosys.beckhoff.com/content/1033/tc3_plc_intro/2529410443.html) · [Beckhoff WSTRING](https://infosys.beckhoff.com/content/1033/tc3_plc_intro/2529437323.html)

Check `isError` before interpreting a tool response. An inspection failure carries `error.code`, `hint`, `retryable` and the selected source identity in both structured content and JSON text. After `invalid_cursor`, reuse the original query or start a new search. After `snapshot_mismatch`, repeat the lookup on the current snapshot. For a project `read_object`, pass the hit’s `object_id` and optional `snapshot_sha256` to verify the revision.

### Compare two saved revisions

Launch the server with `--project /baseline/Cell.tsproj --compare-project /candidate/Cell.tsproj` and call `compare_projects` with `{}`. Both inputs can also be PLC projects. Check `same_snapshot` for manifest equality. The existing `same_bytes` and `changed_fields` fields describe the entry files, which can stay identical after a POU edit.

Each changed declaration cites its owning PLC, relative file, XML locator and source hash. Source objects match by PLC, file and the sequence of enclosing object kinds and names. Reordering uniquely named methods preserves the match. Renames and moves can appear as one-sided observations. Duplicate identities in changed files carry `ambiguous_identity`. Check each side’s coverage for missing references and unsupported bodies before interpreting a one-sided result as a removal.

For each changed declaration or ST section of a matched object, the preview trims identical leading and trailing lines and returns the one-based start and full span length on each side. Separate edits can share a span. Each excerpt includes up to six lines of 256 characters each. A zero-length span marks an insertion point. Each evidence list reports its total. To continue, pass the returned `next_offset` in `request.offset`, optionally setting `request.limit` from 1 to 20.

The `members` page also reports two kinds of engineering evidence. Use the same category names with `list_inventory` to inspect the baseline.

- **`io_mappings`** shows inline `Mappings/OwnerA/OwnerB/Link` declarations in the system project or a supported PLC descriptor. Each row cites its saved XML locator and file hash. Links match on both owner and variable names. A bit-range edit changes a matched link’s `OffsA`, `OffsB` or `Size`. Retargeting an endpoint produces two one-sided rows. Check coverage for incomplete links and external mapping tables.
- **`tmc_metadata`** shows the generated artifact’s declared producer and hash, plus named symbols under `Modules/Module/DataAreas/DataArea`. Each symbol reports its generated base type, type namespace, bit size and bit offset as recorded. Capture follows explicit `TmcFilePath` attributes on PLC descriptors and literal, unconditional `None Include="…tmc"` items in PLC projects. Rows cite the actual TMC file’s SHA-256. The relationship between generated metadata and the saved source revision is unverified. Use `search_project` or `read_object` for saved declarations. Missing, malformed and oversized TMC files appear in the affected revision’s reference diagnostics.

### Try the public CartonPLC demo

Open `plc/CartonCell.tsproj` and ask **“Where is the status array declared, where does the heartbeat advance, and where is the array published?”** In revision `172b616`, the declaration is on line 5 of the `GVL_HMI` declaration. In the `PublishStatus` method, implementation line 13 advances word 9 and line 17 publishes the array. These are section-relative lines. The links open the corresponding XML lines. Starting at `plc/CartonPLC/CartonPLC.plcproj` yields the same three source locations. [Public demo repository](https://github.com/sergiogallegos/demo-twincat) · [Status declaration](https://github.com/sergiogallegos/demo-twincat/blob/172b616/plc/CartonPLC/GVL_HMI.TcGVL#L8) · [Heartbeat and publication](https://github.com/sergiogallegos/demo-twincat/blob/172b616/plc/CartonPLC/FB_CartonCell.TcPOU#L308-L312)

Capture accepts local regular files up to 2 MiB each, 32 MiB and 2,048 files in total. It rejects DTDs and links, and compares two captures before serving a session. Restart the server after a save to inspect the new revision. Requested source excerpts are visible to the MCP client you choose.

## Optional ADS observer

On a Windows engineering PC with an existing TwinCAT route, run `uv sync --locked --extra ads`. Add `.venv/Scripts/twincat-ads-observer.exe` as a separate stdio server in your MCP client. Use the executable’s absolute path and replace the example Net ID, runtime port and symbol with the ones you intend to inspect.

```json
{
  "command": "C:/checkout/twincat-project-mcp/.venv/Scripts/twincat-ads-observer.exe",
  "args": ["--net-id", "192.0.2.9.1.1", "--port", "851", "--allow-symbol", "MAIN.Status"]
}
```

If a Windows stdio client reports `local_setup` at `load_library` and pyads imports in the engineering shell, check `$env:TWINCAT3DIR` in that shell. Pass its value as `TWINCAT3DIR` in the observer's launch environment. On the tested host, pyads 3.6.0 used this path to locate the native ADS library.

Call `get_observer_config` with `{}` to check the target and allowlist locally. Repeat `--allow-symbol` at launch for each permitted ASCII name, up to 64. Omit it for device diagnostics alone. Call `inspect_symbol_type` with `{"symbol":"MAIN.Status"}` to request its declared type and storage size in bytes. The lookup uses the configured route and returns the target, symbol and UTC observation time. Names match exactly, including case. The live MCP tools share a limit of one active tool call and one start per second, with a five-second timeout per ADS service request.

If an authorized `inspect_symbol_type` lookup fails, MCP sets `isError`. Its structured result includes the target, symbol, observation time and an `error` with the failure stage, kind and native code when available. Type and size are null when the lookup obtains no layout. If closing the connection fails after a valid reply, the result retains the observed type and size alongside the cleanup error.

Call `read_symbols` with `{"symbols":["MAIN.Status"]}` to read one to four allowed names in order. The observer checks every name before contacting ADS. For each symbol it fetches fresh metadata, then checks the layout and reported byte size before requesting the value. Supported Boolean and numeric types are BOOL, SINT, USINT, BYTE, INT, UINT, WORD, DINT, UDINT, DWORD, LINT, ULINT, LWORD, REAL and LREAL. For LINT, ULINT and LWORD, the client’s JSON parser must preserve 64-bit integers to display the full range. [ADS symbol metadata fields](https://pyads.readthedocs.io/en/latest/_modules/pyads/structs.html#SAdsSymbolEntry)

`read_symbols` and `watch_symbol` also accept fixed arrays of those types with up to 16 dimensions. Each sample returns a flat list in ADS storage order and preserves the declared type with its bounds. For `ARRAY[-2..1] OF REAL`, the first value is at index −2. For the tested `ARRAY[0..1,1..12] OF WORD`, the first 12 values correspond to `[0,1]` through `[0,12]`, followed by `[1,1]` through `[1,12]`. The 1,024-byte limit allows up to 1,024 BOOLs, 256 DINTs or 128 LREALs per symbol. The product of the dimension lengths and the element width must agree with the reported storage size. A nonfinite floating-point element makes that symbol's sample unavailable.

For `STRING` and `WSTRING`, reads and watches return the text up to the first terminator in each fixed storage slot. The default `string_encoding` is `ascii`, which covers the common subset of Latin-1 and UTF-8. For non-ASCII `STRING` text, supply the encoding used by the PLC variable, for example `{"symbols":["MAIN.Label"],"string_encoding":"utf-8"}`. The option also accepts `latin-1` and applies to every narrow string in the request. Use separate requests for symbols with different encodings. Wide strings use little-endian UCS-2. Each string sample identifies its `text_encoding`. A missing terminator or invalid encoding in any element makes the symbol's value unavailable. [Beckhoff STRING](https://infosys.beckhoff.com/content/1033/tc3_plc_intro/2529410443.html) · [Beckhoff WSTRING](https://infosys.beckhoff.com/content/1033/tc3_plc_intro/2529437323.html)

For `TIME` and `LTIME`, reads and watches return unsigned integer durations. The sample's `duration_unit` is `ms` for `TIME` and `ns` for `LTIME`, including each element of a fixed array. For example, a `TIME` value of 5000 represents five seconds. Use a JSON parser that preserves 64-bit integers for the full `LTIME` range. The layout comparison checks the declared duration type as well as its storage size. [Beckhoff TIME and LTIME](https://infosys.beckhoff.com/content/1033/tc3_plc_intro/12189021579.html)

Each `samples` entry carries the target, name, type and size when available, UTC observation time, value, quality and any error. A successful read has `good` quality. A failed read returns `unavailable` with a null value. A valid value followed by a cleanup failure returns `uncertain` with the error. These sequential reads have individual timestamps. Inspect every entry for partial failures. When every entry has an error, MCP sets `isError` and preserves the entries in the structured result.

For a named read or watch, `error.kind` reports `symbol_not_found` when ADS cannot resolve the name (0x710), or `symbol_version_invalid` when ADS reports an invalid symbol version (0x711). The original number is retained in `native_code`, including when the client returns an HRESULT. Either error clears a watch's `last_good_at` reference. A later successful poll uses a newly acquired handle and establishes a fresh observation. [Beckhoff ADS return codes](https://infosys.beckhoff.com/content/1033/tcadscommon/374277003.html)

Call `watch_symbol` with `{"symbol":"MAIN.Status","sample_count":5,"interval_ms":1000}` for five timestamped polls of one allowed name. These are the default count and interval. The server allows 1–10 polls, waits at least 1,000 ms after each completed poll, and enforces a 30-second deadline. Set `duration_ms` for a shorter deadline. The requested intervals must fit within it. The watch returns one report at completion. Check `stop_reason` for `sample_count`, `duration_limit` or `response_limit`. The serialized MCP tool result is capped at 32 KiB across its text and structured representations. If a poll would exceed that budget, `omitted_poll_started_at` identifies it.

Each poll records its UTC start time and the named-read evidence. `fresh` marks a successful first, changed or recovered reading. `unchanged` means two consecutive successful polls returned the same layout and value. A failed read leaves the current value null. `stale` points to an earlier reliable reading via `last_good_at`. A poll marked `missing` has no applicable reading. An invalidated symbol or incompatible layout clears the comparison history. `uncertain` preserves a value whose cleanup failed. Cancellation, stdin closure and the deadline stop subsequent reads. An in-flight native call can finish and release its handle while the observer keeps other ADS work blocked.

Call `get_device_info` with `{}` for the addressed ADS service’s name, version, revision and build. Call `get_device_state` with `{}` for the ADS state code, its label when recognized, and the device-specific state word. Each result carries the configured target and UTC observation time. A missing reply leaves `value` null. Diagnostic failures return `isError` and include the operation, failing stage, error kind and native ADS code when available. [ADS state definitions](https://github.com/Beckhoff/ADS/blob/master/AdsLib/standalone/AdsDef.h) · [Beckhoff return codes](https://infosys.beckhoff.com/content/1033/tcadscommon/374277003.html)

To check both services from the command line, explicitly select the live probe and target.

```sh
twincat-ads-observer --live-doctor --net-id <six-octet-net-id> --port <runtime-port>
```

The live doctor makes one device-info request and one state request and prints a single JSON report. Exit code 0 means both checks succeeded, including when the service reports STOP. Exit code 1 means a check failed and the report retains any successful observation. Exit code 2 indicates invalid CLI usage. Use `twincat-project-mcp-doctor --json` for the offline project check.

### Read selected structure fields

When the PLC publishes structure members as individually addressable ADS symbols, add each full member name to the launch allowlist. For example, configure `--allow-symbol GVL_Diag.Cell.Ready --allow-symbol GVL_Diag.Cell.Conveyor.Counts` and pass the following arguments to `read_symbols`.

```json
{"symbols":["GVL_Diag.Cell.Ready","GVL_Diag.Cell.Conveyor.Counts"]}
```

The observer looks up each member's current type and byte size before reading its value. The four-name request limit and the 1,024-byte per-symbol limit apply to the selected members. Each member has its own host timestamp. A parent or sibling needs its own exact allowlist entry. If any requested name is outside the allowlist, the whole request is rejected before ADS access.

In the synthetic qualification, a single batch returned a false BOOL and a nested two-DINT array, alongside errors for a missing field and a field declared as UDINT with a reported size of two bytes. A member that the target cannot resolve by name has an unknown value. [Qualification test](tests/test_ads_symbols.py)

On the CartonPLC CX, the same tool read `MAIN.Cell.ActiveStation` and `MAIN.Cell.Line.Enabled` as individual function-block members. Their values matched status words 3 and 20 in both surrounding reads. [Physical member-read qualification](docs/bench-verification.md#named-function-block-members-on-the-cx)

### Event history and active alarms

Add `--event-logger` to the observer launch on the engineering PC. Use the CX system's AMS Net ID and its existing route. The EventLogger client uses that Net ID directly. The observer's `--port` still selects the service for PLC diagnostics. EventLogger reads require 64-bit Windows, PowerShell 7 and Beckhoff's TwinCAT 3 EventLogger native client with its v170 interop assembly. The source server and observer discovery work offline.

```powershell
twincat-ads-observer --net-id 192.0.2.7.1.1 --port 851 --event-logger
```

The example Net ID is synthetic. Both tools accept `{}` for five rows or `{"limit":2}` for two. The allowed range is 1–10.

| Tool | What the result establishes |
| --- | --- |
| `get_event_history` | Reads cached EventLogger records, requesting one extra to determine `more_available`. The total cache size remains unknown. |
| `get_active_alarms` | Returns the collection's `active_count` and up to the requested number of rows. A connected empty read returns zero. The native API obtains the active collection before the observer applies its row limit. |

Each row carries the reported event class, ID, type, severity, target raised time in UTC and available source identifiers. Active rows also include the raised flag and confirmation state. Localized text uses English (US) when available. Source names and text are limited to 128 and 256 UTF-16 code units respectively, with an ellipsis when shortened. Treat both fields as target-provided data. The report includes a separate host UTC observation time. Disconnection, a missing local client or a 15-second worker timeout returns a structured error with `value: null` and an unknown count. [Bench verification](docs/bench-verification.md#event-history-and-active-alarms) · [Beckhoff EventLogger API](https://infosys.beckhoff.com/content/1033/tc3_eventlogger/6230589835.html)

Alarm rows in both tools include `cleared_at` and `confirmed_at` when the CX supplies those transition times. Like `raised_at`, these are UTC timestamps from the event record. A null value means the corresponding time was unavailable or unset. Message rows have null alarm transition times. Use `get_active_alarms` for current state. [Beckhoff logged event properties](https://infosys.beckhoff.com/content/1033/tc3_eventlogger/6230611211.html) · [Alarm properties](https://infosys.beckhoff.com/content/1033/tc3_eventlogger/6230439819.html)

### EtherCAT diagnostics

Launch a separate observer with the EtherCAT **device’s AMS Net ID**, shown on the master’s EtherCAT tab in XAE or in its `InfoData.AmsNetId`. Supply the fixed station addresses from the configured topology. For example, this synthetic configuration selects two stations on the master’s ADS service, port 65535. [Beckhoff EtherCAT ADS interface](https://infosys.beckhoff.com/content/1033/tcsystemmanager/1089026187.html)

```sh
twincat-ads-observer --net-id 192.0.2.7.2.1 --ethercat-master --ethercat-slave 1001 --ethercat-slave 1002
```

| Tool | Evidence |
| --- | --- |
| `get_ethercat_master` with `{}` | Current EtherCAT master state, projected slave count, cyclic and acyclic frames sent and lost. The count describes the configured topology. |
| `get_ethercat_slave` with `{"fixed_address":1001}` | Master-reported station state and flags, raw link status, vendor ID, product code, revision, serial number and CRC counters for ports A–D. The address must appear in the launch configuration. |

Each call makes three fixed-length ADS reads. Each result has its own UTC observation time and error details. An unsupported service leaves the affected value null and preserves the native ADS code when supplied. A successful zero counter is reported as zero. When all three reads fail, the MCP error includes the structured report. To inspect a master alone, omit the station arguments. The installed-wheel test uses a synthetic two-station topology. Physical qualification is pending. [Qualification record](docs/bench-verification.md#ethercat-diagnostics)

## Optional physical CX check

On a Windows engineering PC with the TwinCAT ADS library and an existing route to a CX running the CartonPLC demo, install the extra and explicitly select the target. In XAE, **SYSTEM → Routes** lists remote AMS Net IDs. Use the PLC instance’s AMS port. The demo uses 851.

```sh
uv sync --locked --extra ads
uv run --no-sync twincat-carton-probe --net-id <six-octet-net-id> --port 851
```

This separate CLI reads only `GVL_HMI.Status`. It checks the declared 106-DINT array, transfer length and signature 51003 before reporting two host-timestamped state and heartbeat samples. An unchanged heartbeat is reported as observed. PLC writes, subscriptions and route creation are outside the probe. [Physical bench result](docs/bench-verification.md)

## Development

```sh
uv run ruff format --check .
uv run ruff check .
uv run pyright
uv run pytest
uv build --wheel
```

CI tests the built wheel on Windows and Linux with Python 3.12 and 3.13. The automated tests use synthetic data and local stdio. [Architecture and design](docs/architecture.md) · [Peer feature analysis](docs/feature-inventory.md) · [Contributor rules](AGENTS.md)
