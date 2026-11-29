# twincat-project-mcp design and architecture

This design records the original milestones of 28 November 2026. For the shipped tool contract and current qualification scope, see the [README](../README.md) and [1.0 release notes](release-notes.md).

The product goal is to make everyday Beckhoff engineering work easier through whichever MCP-capable agent an engineer uses. Codex, Claude Code and other clients should be able to discover the same tools and follow the same evidence from a question to the source. An engineer should be able to ask in the language of the project without knowing our tool names, internal IDs or TwinCAT’s XML layout.

Keep the name **twincat-project-mcp**. It pairs naturally with `logix-project-mcp` and tells an engineer what they can hand the server on day one: a saved project. The first release should answer three questions well. What PLC code belongs to this project? Where is a particular declaration or piece of logic? Which saved files support the answer?

Ship a Python stdio server and a doctor command. Give the server one engineer-selected project at launch. Follow its declared file references, build a read-only snapshot, and return source locations that another engineer can check on a different machine. A PLC, an ADS route, a Beckhoff license and an XAE installation should all be optional for someone reviewing a checkout.

For example, an engineer reviewing Beckhoff’s ADS sample should be able to start at `NotificationTest.tsproj`, select the `Untitled1` PLC, find the declaration of `byByte` and read the loop in `MAIN` that updates it. The result should identify the POU file, its hash and the relevant lines within each source section. Its declared memory location belongs in the answer. Its current value would require a separate runtime observation. [System project](https://github.com/Beckhoff/ADS/blob/master/PLC-TestProject/NotificationTest.tsproj) · [PLC project](https://github.com/Beckhoff/ADS/blob/master/PLC-TestProject/Untitled1/Untitled1.plcproj) · [MAIN source](https://github.com/Beckhoff/ADS/blob/master/PLC-TestProject/Untitled1/POUs/MAIN.TcPOU)

## First implementation phase

The server accepts one saved entry at launch and optionally a second for comparison. For system and PLC projects, it captures a bounded graph of explicit PLC source references. The engineering index reads those captured bytes and qualifies each object by owning PLC, relative file and structural locator. Search results and section reads cite the same file hash and snapshot.

A bare PLC `Project/@File` in a system project resolves under `_Config/PLC`. A supported `TcSmItem/Project/@PrjFilePath` then resolves relative to that XTI. Capture applies the same root checks to both edges. The reader recognizes this PLC descriptor layout and leaves I/O XTI interpretation to a later milestone. [Example system project](https://github.com/chris-k84/Xts_Library/blob/HEAD/XtsOpenProject/XtsOpenProject.tsproj) · [Corresponding PLC descriptor](https://github.com/chris-k84/Xts_Library/blob/HEAD/XtsOpenProject/_Config/PLC/XtsControl.xti)

When both inputs are projects, comparison uses the two verified manifests and their engineering indexes. It aligns paths relative to each entry directory and preserves the original capture-relative paths and hashes in citations. Source objects match by owning PLC, file and named object ancestry. I/O links match by their endpoint pairs. Generated symbols match within their PLC and artifact by module, data area and symbol name. Manifest references and remaining inventory declarations match at their saved structural locators. The response pages file, reference and member differences alongside each revision’s coverage. Formatting-only XML changes can change a byte hash while preserving the extracted content. A selection containing a standalone object uses the entry-file preview. [Comparison contract](../README.md#compare-two-saved-revisions)

Future change proposals would bind the expected snapshot, operation and exact before/after preview to an independent local confirmation before writing a new artifact.

The only live milestone in this phase is an optional read-only Windows bench command using pyads and the existing router. Read the single named CartonPLC status block on the engineer-specified CX twice, validate its layout and signature, and report state, heartbeat and host observation times. The bench acceptance requires a physical read. A synthetic pass provides decoder evidence only. XAE, permissive tracing (TC-024) and event history (TC-025) remain outside this milestone.

## What to carry over from Logix

The reference checkout for these decisions is `4ffd69c`. Its most valuable pattern is the engineer’s ability to reproduce a tool answer starting from the installed package and a saved input.

| Logix design choice | TwinCAT decision |
| --- | --- |
| The engineer supplies a project or publishes a selection using a local helper. The server captures that selection for each request. | Start with a fixed launch selection. A future XAE menu can hand off a saved path using the same boundary. A chat request cannot change the selected project. [Selection and reader architecture](https://github.com/sergiogallegos/logix-project-mcp/blob/4ffd69c/docs/architecture.md) |
| L5X has a portable reader. Other formats can use a disposable copy and an isolated vendor SDK worker with cancellation and cleanup. | Read native TwinCAT XML directly. Reserve a worker boundary for operations that genuinely need XAE. A source parser should accept captured bytes and have no dependency on COM. [Project reader](https://github.com/sergiogallegos/logix-project-mcp/blob/4ffd69c/src/logix_project_mcp/project.py) |
| An inspection exposes the saved file’s SHA-256. Scoped inventories, paged searches, structured errors and comparison all use the same source identity. | Preserve per-file hashes and add a manifest digest for the selected project’s file graph. Bind object lookup and paging to that snapshot. [MCP contract](https://github.com/sergiogallegos/logix-project-mcp/blob/4ffd69c/docs/mcp-contract.md) |
| Later Logix workflows can preview edits, bind before/after values to a digest, verify again during local review and publish a distinct artifact. | Keep these as a precedent for a separately approved offline change workflow. TwinCAT adds a harder preservation problem across several interdependent files. [Review and publication flow](https://github.com/sergiogallegos/logix-project-mcp/blob/4ffd69c/docs/architecture.md) |
| A small `src/` package splits transport, project reading, search and diagnostics. Console scripts come from `pyproject.toml`. The README starts with an installable wheel, a sample and a verifiable read. | Keep those seams, that packaging and that onboarding sequence. Give the synthetic example its expected search result and file hash. [Packaging](https://github.com/sergiogallegos/logix-project-mcp/blob/4ffd69c/pyproject.toml) · [Quick start](https://github.com/sergiogallegos/logix-project-mcp#quick-start) |
| CI builds a wheel once and tests its installation on Windows and Linux. Doctor can launch a real MCP child. Acceptance walks an engineer through an actual artifact, and AGENTS.md sets rules for stdout, fixtures and vendor dependencies. | Test the distributed wheel with no TwinCAT software installed. Require a real stdio read, a clean uninstall, synthetic fixtures and a dated compatibility record for vendor-observed behavior. [CI](https://github.com/sergiogallegos/logix-project-mcp/blob/4ffd69c/.github/workflows/ci.yml) · [Wheel verification](https://github.com/sergiogallegos/logix-project-mcp/blob/4ffd69c/scripts/verify_wheel.py) · [Engineer acceptance](https://github.com/sergiogallegos/logix-project-mcp/blob/4ffd69c/docs/engineer-acceptance.md) · [Agent guide](https://github.com/sergiogallegos/logix-project-mcp/blob/4ffd69c/AGENTS.md) |

One deliberate change is freshness. Logix verifies its selected file for each read. For a TwinCAT project with hundreds of source files, pin one verified snapshot for the session. An engineer can then page through a review while XAE is saving another revision. Restarting the session captures the next saved revision. Show this behavior in the first tool response and in the quick start.

## What the TwinCAT projects contribute

The [feature inventory](feature-inventory.md) maps seven pinned repositories to concrete roadmap decisions and includes supplemental reviews of Disectron and idomp.

These comparisons use the maintainers’ published interfaces and safety documentation. They describe architectural fit and documented controls. Hardware behavior and enforcement would require separate qualification.

| Project | What it does well and how it handles authority | Decision for this project |
| --- | --- | --- |
| **malcolm-mill/beckhoff_mcp** | A focused pyads interface for device state, paged symbols, named reads, batch results and EtherCAT observations. Its discovery tool can also accept credentials and create a route. Complex value decoding has documented limits. | Adopt typed, bounded reads and per-symbol failures for a later ADS adapter. Route provisioning changes the environment, so leave it with the engineer. [Tool descriptions](https://github.com/malcolm-mill/beckhoff_mcp#available-tools) |
| **Pneutronic/ptc-xae-mcp** | Combines authoring, I/O linking, build, runtime, Scope and HMI around a Windows XAE session. Tool profiles control visibility. A separate host policy controls permissions. Selected commissioning operations require a person in the host UI. It documents the exact XAE and user-mode runtime versions tested. | Adopt external policy, explicit unknown findings and build-specific qualification records. Its installed engineering environment and broad commissioning workflow serve a different user from a reviewer opening a checkout. [Host and safety model](https://github.com/Pneutronic/ptc-xae-mcp) |
| **Edge-JB/TwinCAT-XAE-MCP** | A Node MCP front talks to a persistent C# daemon. A single STA thread serializes COM work. Tree-oriented operations preserve engineering context. Runtime and destructive actions use operation-specific confirmation arguments. | Adopt the serialized worker if XAE becomes necessary. A token supplied in a tool argument can prevent an accidental call, but a human decision needs an independent channel. Omit raw DTE dispatch from the proposed worker. [Architecture and guards](https://github.com/Edge-JB/TwinCAT-XAE-MCP#how-it-works) |
| **eponce00/twincat-mcp** | Search, describe and execute expose a large catalog spanning builds, deployment, ADS and TcUnit. Jobs have receipts, request keys and explicit contexts. Grants expire and are scoped to a context or target. The caller owns user consent. | Adopt context identity, deadlines and recovery semantics for future long-running checks. Direct tools keep inputs, outputs and permissions individually discoverable in v0.1. A generic executor adds little at that size. [Catalog, contexts and grants](https://github.com/eponce00/twincat-mcp) |
| **ThorstenBrach/TcAgent** | Pairs MCP and CLI workflows with a Visual Studio bridge for editor context, IDE cross-references and library interfaces. Build checkpoints, allowed targets, confirmation and audit support engineering workflows. The bridge can add editor-only information. | Adopt explicit evidence levels. A later IDE lookup can identify a compiler-resolved reference where the portable reader can only report a text occurrence. Keep editor selection, saved source and build results distinguishable. [IDE bridge and workflow](https://github.com/ThorstenBrach/TcAgent) |
| **TechIndustryX/twincat-agent** | Combines TwinCAT coding rules, local XAE automation and a remote InfoSys documentation and symbol service. Its guided validation sequence gives an agent domain context. Rules in an agent guide depend on the client following them. The project uses PolyForm Noncommercial. | Treat documentation lookup as an independent, explicitly connected service. Keep project queries and source local by default. Independently author rules and examples for the proposed MIT project. [Workflow, services and license](https://github.com/TechIndustryX/twincat-agent) |
| **Adonuu TwinCatMcp** | Its source, runtime and automation scopes are the closest product precedent. The file reader is portable in concept, while the documented NuGet distribution targets Windows x64. The server audits changes. Its three runtime toggles are adjustable through MCP, and source edits and builds fall outside those gates. | Retain the three scopes as dependency and process boundaries. Ship the portable scope independently. Give the launcher sole authority over enabled capabilities and targets. [Repository and package information](https://github.com/Adonuu/TwinCAT-MCP) · [Safety policy](https://github.com/Adonuu/TwinCAT-MCP/blob/main/docs/SAFETY.md) |

## Original v0.1 release boundary

| Input or operation | v0.1 behavior |
| --- | --- |
| Selected `.plcproj` | Read a standalone PLC project, its explicit unconditional compile items, folder metadata and declared library references. Preserve requested versions, placeholders, namespaces and default resolutions as saved. Installed library versions remain unknown. |
| Selected `.tsproj` | Enumerate explicitly referenced PLC projects, instances and declared system task names when present. Keep multiple PLC projects separate, including objects with identical names. Resolve recognized PLC references split into local `.xti` files. Record other independent project sections as outside current coverage. |
| `.TcPOU`, `.TcGVL`, `.TcDUT` | Index names, object kinds, visible declaration text and saved ST implementations. Recognize nested methods, actions and property accessors when their XML layout is covered by a fixture. Preserve parentage. A GVL or DUT may consist solely of a declaration. |
| Task objects and other languages | Read identity and explicitly declared program names from supported `.TcTTO` layouts. Distinguish PLC task objects from system scheduling tasks. For graphical bodies, protected objects and unsupported layouts, return the available metadata, coverage reason and any independently readable declaration. |
| Solutions, libraries and generated files | Start from a named project. A `.sln` picker, archive extraction, compiled libraries, TMC symbol interpretation and dependency installation are deferred. Record declared dependencies and generated-file references without visiting arbitrary paths. |
| Search | Literal, case-insensitive text search within captured object names, declarations and supported bodies, with matched text and locations. Comments can match. Semantic cross-references, inferred call graphs, type checking, compilation and exhaustive impact analysis require later work. |

TwinCAT’s source-control guide distinguishes system projects, PLC projects, split project files, PLC objects and generated TMC descriptions. Its independent-file setting can move PLC links into an XTI. An absent split file can therefore hide a whole branch. Report the missing branch wherever coverage matters, including an empty search result. [Project file types](https://infosys.beckhoff.com/content/1033/tc3_sourcecontrol/406303499.html) · [Independent project files](https://infosys.beckhoff.com/content/1033/tc3_sourcecontrol/767894795.html)

## Architecture and dependencies

```mermaid
flowchart LR
    Engineer[Engineer selects a project] --> Policy[Fixed launch configuration]
    Policy --> Capture[Reference resolver and snapshot capture]
    Files[Saved project files] --> Capture
    Capture --> Manifest[Verified bytes and manifest]
    Manifest --> Readers[System and PLC readers]
    Readers --> Index[Scoped inventory and text index]
    Client[MCP client] <-->|stdio| Server[Typed tool handlers]
    Server --> Index
    Server --> Manifest
    Doctor[Doctor CLI] -->|launch and probe| Server
```

**Launch and capture.** Accept `--project` and an optional engineer-selected `--root` for repositories with shared sibling folders. The default root is the selected file’s parent. Capture and verify each project before starting the stdio session. A fatal entry error exits the launcher with a diagnostic on stderr. A missing member appears as a diagnostic in the resulting manifest. All clients of the session see the same captured bytes.

**Readers.** The resolver follows a small allowlist of documented or fixture-backed reference forms. It reads literal project paths relative to their declaring file, handles Windows separators on both platforms and preserves original spelling for display. Support known XML namespaces and specific element contexts. For a PLC compile item, its physical include path and its logical folder or link name have distinct fields. Conditional includes, wildcards, property expressions, imports and unknown schemas produce coverage diagnostics. Never evaluate a project as MSBuild input.

**Index and query.** Build a session-local, read-only index of objects, sections and explicit relationships. Keep project membership in the index, so a spare POU beside the project cannot enter a search by accident. Resolve qualified IDs and paginate in a stable order. Format MCP responses from domain records. The doctor exercises the same public tools an agent uses.

**Stack.** Use Python 3.12 as the initial minimum, the official Python MCP SDK, Pydantic for public schemas, hardened XML parsing with `defusedxml`, and the standard library for hashing, paths, indexing and CLI parsing. Use a setuptools wheel, uv for local development, Ruff for lint and formatting at 100 columns, Pyright, and pytest. Use Pydantic v2 for domain records and tool boundaries, absolute imports, typed public APIs and Google-style docstrings. Qualify and constrain the SDK major against the installed-wheel stdio tests before release. Defer a database, ST grammar and plugin loader until a measured workload or a specific semantic query justifies the dependency. [Logix package choices](https://github.com/sergiogallegos/logix-project-mcp/blob/4ffd69c/pyproject.toml) · [MCP tool contract](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)

**Extension seam.** Each file reader declares its recognized formats, reference forms and coverage. It consumes captured bytes and emits records with evidence. Registration is explicit in the package. A later TMC reader can use this seam with a distinct evidence kind. ADS and XAE each get a separately launched companion with its own dependencies and narrow request schema. Installing a companion grants the core server no additional authority.

### Language decision

Use **Python** for the source server and the first ADS observer. The initial workload is parsing saved XML, hashing files, serving small MCP responses and sampling a few symbols. Python also lets the maintainers reuse the Logix wheel, doctor and stdio testing patterns. Qualify pyads on the CX with the existing C# demo as an independent reference. Compare the 424-byte status read, error reporting and reconnect behavior. Keep one implementation language if those checks pass. [pyads](https://github.com/stlehmann/pyads)

**C#** is the first choice for a future XAE worker and the alternative for ADS if a required operation or deployment environment fails qualification with pyads. The demo already uses Beckhoff’s .NET ADS client, and Beckhoff documents .NET access to XAE’s COM interfaces. A companion process allows that choice without rewriting the offline tools or changing the agent-facing schema. [Beckhoff Automation Interface](https://infosys.beckhoff.com/content/1033/tcautomationinterface/12425780235.html)

**Rust** is a viable choice if distributing a standalone native executable becomes a requirement, or profiling identifies a specific CPU or memory limit on representative projects. A Rust ADS crate exists. For the planned short watches, measure end-to-end sampling and cleanup on the CX before adding another toolchain. [Rust ADS client](https://github.com/birkenfeld/ads-rs)

## Snapshot identity and provenance

1. Traverse from the selected entry file. Open only supported local regular files within the authorized root. Validate containment on opened file identities, reject symlinks and Windows reparse-point traversal, and reject UNC, device, drive-relative and alternate-stream paths. An ordinary relative path containing `..` is acceptable if it resolves inside the authorized root. Refuse ambiguous case-folded path matches on any host. Limit file count, depth, total bytes and time. Deduplicate visited files and report reference cycles.
2. Capture each included file’s raw bytes once for parsing and compute its lowercase SHA-256. Preserve BOMs, whitespace and line endings in that digest. Validate identity and length during capture. Before publishing, recheck the traversed inputs against the captured digests and recheck the resolution of missing edges. A detected change invalidates the attempt. Return retryable `source_changed` after one bounded retry. This establishes which bytes the reader used. An ordinary working directory cannot prove that XAE saved all files in a single transaction. A stationary checkout gives a reproducible review baseline.
3. Define `snapshot_sha256` over a versioned manifest. Hash UTF-8 canonical JSON with sorted keys, no optional whitespace and no BOM. Use root-relative, slash-separated paths with preserved case. Sort file rows by path and reference rows by referring path, locator and target. Include the entry path, manifest format version, each included file’s path, role, byte length and SHA-256, and each reference’s source locator, declared target and resolution status. Represent denied external targets by a digest of the original reference in public manifest rows. Exclude timestamps, host paths, transient OS error messages and computed search results. Publish a fixture with canonical bytes and expected digest to settle escaping and ordering across implementations.
4. Bind each source result to the manifest digest, reader version and coverage. Give each excerpt a relative file path, file hash, object locator, section and one-based inclusive section line range. Number decoded ST lines independently within declaration and body. Keep TwinCAT `LineIds` and physical XML line numbers distinct from section coordinates. An engineer can compare the file hash with `Get-FileHash` or `sha256sum`.

Changing a referenced POU, renaming a member file, or making a previously missing reference available changes the next snapshot. Copying the same subtree to another machine under the same relative layout preserves the digest. Unreferenced files and out-of-scope generated file **contents** do not contribute. Coverage and the included file list define exactly what a hash comparison establishes.

Manifest v1 uses zero-based structural locators. Both separators are accepted in declarations. The original declaration spelling is part of each reference row, and the resolved path uses the spelling on disk. The synthetic three-file acceptance fixture hashes to `bde9320f4130bc2e8d686a66375d9c35cf94b90d5c703e3a853a411d28588da4`. The checked-in JSON displays the canonical payload followed by a newline. Only the payload enters the digest. [Manifest fixture](../tests/fixtures/cell-manifest-v1.json)

## Data and MCP contract

| Record | Identity and evidence |
| --- | --- |
| Project and PLC instance | Project ID derived from root-relative project path. Keep saved GUID, display name, version field and originating file when available. A configured PLC instance has a separate ID and an explicit edge to its project. |
| Source file and reference | A manifest row describes bytes. An edge records who referred to the file, where, why, and whether it resolved. Repeated references can share a file row. |
| PLC object and section | An object ID is scoped by owning project, physical file and structural locator. Preserve vendor GUID when present. Parent IDs distinguish a property accessor from a POU body. Duplicate names or GUIDs remain visible. IDs are valid with the snapshot that issued them. |
| Library, task and relationship | Keep requested library identity, declared task assignment or project membership as written. Each relationship carries its evidence location and resolution status. A textual search hit has its own result type. |
| Diagnostic and coverage | Provide stable code, severity, affected scope, relative locator and a recovery hint. Record `complete` or `partial` against a named coverage area such as PLC membership or searchable ST. Scope counts to accepted members. Use `unknown` for unavailable facts. |

Target seven named tools, including optional comparison. All except capability discovery read the session snapshot. Provide versioned input and output schemas, bounded `structuredContent` and a compatible text representation. Reject unknown argument fields. Return expected domain failures as MCP tool errors with `isError`, a machine-readable code, retryability and a short hint. Reserve protocol errors for protocol failures. [MCP tools specification](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)

The implemented search cursor identifies the next matching object, section and one-based line in capture order. Its version, source revision, filter digest and checksum let the reader validate it without retaining per-client state. Page size can change between calls. A project response reports the eligible object count and retains whole-manifest coverage counts. Tool error payloads accompany the MCP error flag and use the same source identity as successful inspection. The README documents the shipped tools and their request fields. [Current contract](../README.md#inspect-a-project)

| Tool | Inputs | What an engineer gets |
| --- | --- | --- |
| `get_capabilities` | None | Contract and reader versions, source mode, selected entry basename, capture policy, supported formats, configured limits and available tools. |
| `get_project` | None | Snapshot hash, entry, declared versions, PLC project and instance summaries, counts and coverage. Oversized lists continue through inventory. |
| `list_inventory` | Kind, optional project or parent ID, page size and cursor | Objects, tasks, projects, instances, library declarations, manifest files or reference edges. A caller can reconstruct the manifest from the header and its paged rows. |
| `read_object` | Snapshot hash, object ID, section and line window | Identified declaration or body, source location, language, availability, total lines and continuation. Metadata-only objects explain which section is unavailable. |
| `search_project` | Literal query, optional project, kind and section filters, page size and cursor | Matched text with project, object, section and line evidence. An empty page includes searched coverage and any omitted scope. |
| `compare_projects` | Two files selected at launch | Read-only preview with both identities, coverage and changes in the supported projection. |
| `list_diagnostics` | Optional project, severity, page size and cursor | Missing references, unsupported layouts and other findings, with the referring file and an actionable explanation. |

Bind each cursor to its snapshot, query and ordering. Reject a cursor reused after a save and session restart if its snapshot changed. Distinguish `invalid_cursor`, `snapshot_mismatch`, `unknown_object` and `unsupported_section`. For malformed entry XML return `invalid_project` with a parser location when available. For a missing child POU, keep the project readable and issue `missing_reference` at the compile item. A caller must be able to distinguish “no matches in all supported files” from “this file could not be searched.”

## Safety and operations

The engineer controls the launch configuration. Project contents, XML attributes, comments and ST strings are data, including text that resembles agent instructions. The only v0.1 transport is local stdio. Stdout carries MCP frames and stderr carries bounded diagnostics. Project queries return requested excerpts to the configured MCP client, which may itself use a hosted model. The server performs no outbound lookup, route discovery, project execution or source write. Keep project text, raw XML, absolute paths, credentials and environment dumps out of routine logs.

Reject DTDs, external entities, external schema loading and XInclude expansion. Apply limits before large allocations and enforce independent limits on parsed elements, nesting, source windows and response bytes. Exceeding the capture budget fails with `limit_exceeded` and a suggestion to select a narrower PLC project. A malformed child may reduce coverage, but permission failures must never trigger a broader filesystem search. Recognized TwinSAFE, encrypted and unsupported binary contents receive explicit coverage statuses. The source reader provides no safety validation or safety-signature interpretation.

**Doctor.** Proposed commands are `twincat-project-mcp --project <entry>` and `twincat-project-mcp-doctor --project <entry> [--json]`. With no project, doctor checks package versions and executable resolution and performs a stdio handshake and read against a tiny bundled synthetic sample. With a project, it also checks selection, reads its summary through the installed child process and reports coverage and snapshot identity. Return 0 for a working requested probe, 1 for a failed probe, and 2 for invalid CLI usage. Flag partial coverage in both human and JSON output. Diagnose the failing layer, such as executable resolution, protocol initialization or project parsing. The offline probe never contacts a PLC.

## ADS and XAE after the offline release

**ADS protocol boundary.** An AMS address identifies a service by a six-byte Net ID and an AMS port. For example, 851 usually selects the first TwinCAT 3 PLC runtime. Classic ADS over TCP uses transport port 48898. A route associates a logical peer with a transport address, and the remote target must permit the client. The library supports standalone clients and local-router configurations. A target Net ID stored in a project is configuration evidence only. It grants no permission to contact that system. [Beckhoff address and command definitions](https://github.com/Beckhoff/ADS/blob/master/AdsLib/standalone/AdsDef.h) · [Beckhoff routing and client configurations](https://github.com/Beckhoff/ADS)

Beckhoff’s API includes device information, state, reads, writes, combined read/write requests, state control and notifications. Its example separates device lifetime, typed variables and notification handles. Symbol lookup can require a combined request, and handle release can use a write-form service. Define read-only by permitted **operations and their effects**, with narrowly allowed library housekeeping. A filter on ADS command names alone would misclassify some symbol reads. [AdsLib interface](https://github.com/Beckhoff/ADS/blob/master/AdsLib/AdsLib.h) · [Beckhoff client example](https://github.com/Beckhoff/ADS/blob/master/example/example.cpp) · [Symbol services](https://github.com/Beckhoff/ADS/blob/master/AdsLib/standalone/AdsDef.h)

**v0.2 ADS observer.** The separately launched observer binds one Net ID and AMS port to an existing Windows router endpoint. The engineer supplies exact permitted symbol names at launch. Discovery reads local configuration. An explicit type lookup opens a short-lived pyads connection and returns the runtime’s declared type and a host timestamp. [Observer setup](../README.md#optional-ads-observer)

Device-info and state tools read the selected ADS service. The observer’s explicit live-doctor mode runs both checks and reports their results independently. Setup errors, timeouts and native errors carry the failed operation, stage and timestamp. A missing state reply leaves the state unknown.

For a named read, the observer authorizes the entire request before dispatch. Each symbol uses a short-lived connection and a name-bound handle. A fixed-size ADS metadata lookup supplies the declared type and byte size. The observer checks scalar widths and the product of all fixed array dimensions against the reported storage size and the per-symbol byte limit before allocating the value buffer. It requests an exact-length transfer and releases the handle on success and failure. Separate timestamps and errors preserve partial evidence across a batch. Matching a name in the offline snapshot establishes a candidate correspondence. Establishing deployment identity needs separate build evidence. [pyads connection and handle lifecycle](https://pyads.readthedocs.io/en/latest/documentation/connection.html)

The finite watch polls one allowed symbol through that same read path. It uses a monotonic clock for spacing and deadlines, and UTC timestamps for evidence. Comparison history lives only for the current watch. A failed poll can cite the time of a prior good sample. Symbol removal, invalidation and incompatible layouts clear that reference. A successful poll after a gap starts a new comparison. Cancellation or transport closure interrupts the polling loop, and the blocking ADS worker retains its lock through handle and connection cleanup. [Watch limits and results](../README.md#optional-ads-observer) · [ADS symbol return codes](https://infosys.beckhoff.com/content/1033/tcadscommon/374277003.html)

**Optional XAE verifier.** A Windows-only companion could return compiler diagnostics for a disposable copy of an explicitly selected, trusted project. Build steps and project hooks can execute locally. Require operator launch, isolate its workspace and credentials, disable target connectivity, and bind results to the input manifest, XAE build, selected configuration and build log identity. Consider a small .NET worker for native COM interop and a serialized STA thread after a compatibility spike. Give it a bounded lifetime and typed messages. A timeout or lost worker leaves the outcome unknown until checked. Keep attach-to-editor, downloads, activation, PLC state changes, ADS writes, automatic route creation and TwinSAFE modifications outside this roadmap.

## Proposed repository layout

```text
twincat-project-mcp/
  README.md                       # wheel, doctor, first question and how to verify it
  AGENTS.md                       # source map, fixture and safety agreements
  BUILD.md  CONTRIBUTING.md  LICENSE  pyproject.toml
  src/twincat_project_mcp/
    server.py                     # launch selection, stdio and tool registration
    project.py                    # capture orchestration and session lifetime
    snapshot.py                   # path policy, manifest and hashes
    readers/                      # tsproj/xti, plcproj and TcPlcObject readers
    models.py  inventory.py  search.py  doctor.py
    samples/                      # minimal redistributable doctor input
  tests/
    fixtures/                     # small synthetic format and failure cases
    test_snapshot.py  test_readers.py  test_search.py
    test_contract.py  test_stdio.py  test_doctor.py
  examples/                       # engineer walkthrough and expected results
  docs/
    architecture.md  mcp-contract.md  safety.md  compatibility.md
    engineer-acceptance.md  support.md  release-notes.md
    agents/board.md               # delivery order and hardware qualification
  scripts/verify_wheel.py
  .github/workflows/ci.yml
```

The scaffold uses MIT, following the Logix repository. Keep vendor binaries, credentials, customer projects and build outputs out of the distribution. Record origin and redistribution terms for any third-party fixture. Use original synthetic fixtures by default. Track implementation dependencies and acceptance evidence on the [product task board](agents/board.md).

## Delivery phases and acceptance

| Phase | Deliverable | Evidence required before release |
| --- | --- | --- |
| **v0.1 · saved project inspection** | Portable wheel, offline CLIs, seven target tools, one example and published coverage matrix. | From a clean Windows or Linux environment without XAE or ADS, install the same wheel, run doctor, select a system project, find a POU and verify its returned file hash. Repeat using a standalone PLC project. |
| **Offline extensions** | Extend offline comparison to fixture-backed I/O mappings, split XTI coverage and TMC metadata. Add a conservative ST reference finder only when its resolution rules can be tested. | Diff must distinguish content changes, membership changes and uninspectable sections. Generated metadata has its own hash and production evidence. A missing or stale TMC cannot override saved source. |
| **v0.2 · direct ADS monitoring and diagnostics** | Independently installed observation companion with a fixed target, bounded symbol reads and a finite watch. | Qualify the installed companion on the designated CX. Compare its observations against an independent read and demonstrate the combined source and ADS workflow in Codex and Claude Code. [Delivery tasks and bench criteria](agents/board.md) |
| **Optional XAE release** | Isolated build diagnostics, with an optional later import of existing TcUnit results. | Manual qualification on recorded Windows/XAE versions. Demonstrate source preservation, bounded worker shutdown and a build with no reachable target. Running a TcUnit test that needs a runtime requires a separate authorization design. |

For v0.1, build the wheel once, install it in fresh environments on Windows and Linux for Python 3.12 and 3.13, and run tests through the installed entry points. Include path spaces, Unicode, Windows separators, XML namespaces, BOM/CRLF, nested objects, same-named POUs in two PLCs, missing XTI/POU files, case collisions, unsupported bodies, conditional includes, source changes during capture, path escapes and bounded responses. Verify zero outbound sockets from the server, identical fixture digests across platforms, a changed digest for a one-byte POU edit, and byte-for-byte preservation of the input tree. Run doctor, exercise error recovery, then uninstall and check both commands are removed.

Publish observed TwinCAT build and schema versions alongside each accepted layout. Use Beckhoff’s public ADS project as a manual compatibility example alongside synthetic tests. Before tagging, an engineer should follow the quick start, reproduce an excerpt from the original POU and see a missing reference reported after removing a file from a disposable copy. Keep build qualification, live runtime qualification and portable parser coverage as separate entries in the compatibility record. [Beckhoff sample project](https://github.com/Beckhoff/ADS/tree/master/PLC-TestProject)

**Agent acceptance.** Give Codex and Claude Code the same installed wheel, synthetic two-PLC project and question: “In the packaging PLC, where is the start permissive declared, and which condition sets it?” Include a same-named object in the other PLC. Give each agent access to the project only through MCP and let it discover the tools. Check the answer against the expected PLC, declaration, assignment and section lines. Repeat with the referenced implementation file missing. A passing answer identifies the missing evidence and leaves the condition unknown. Record client versions and outcomes with the release so engineers can see which combinations have been exercised.

**Design baseline.** Build toward a Python inspection and comparison core for saved `.tsproj` and `.plcproj` inspection, with one manifest identity per review session. Follow with direct ADS monitoring and runtime diagnostics, qualified against the designated CX. The task board schedules initial bench work alongside the offline core. XAE build integration remains a later decision.
