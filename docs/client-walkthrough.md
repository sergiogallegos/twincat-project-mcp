# Inspect a saved project from an MCP client

The bundled `PermissiveCell` has Packaging and Transfer PLCs. Each has a `MAIN` program and a `Signals` global variable list. Both declare a start permissive, and each PLC computes it differently. The example is synthetic and intended for offline inspection.

## Install and check the wheel

Download the wheel attached to the matching GitHub release into the current directory. From a source checkout, you can build the same package version locally with `uv build --wheel --out-dir .`. The commands below create a fresh Python 3.12 environment and install the specific wheel you selected. [Release downloads](https://github.com/sergiogallegos/twincat-project-mcp/releases)

On Windows, run these commands in PowerShell.

```powershell
uv venv .venv-example --python 3.12
$wheel = (Get-Item twincat_project_mcp-1.0.0rc1-py3-none-any.whl).FullName
uv pip install --python .venv-example/Scripts/python.exe $wheel
$server = (Get-Item .venv-example/Scripts/twincat-project-mcp.exe).FullName
& .venv-example/Scripts/twincat-project-mcp-doctor.exe
```

Use these commands on Linux.

```sh
uv venv .venv-example --python 3.12
uv pip install --python .venv-example/bin/python ./twincat_project_mcp-1.0.0rc1-py3-none-any.whl
server="$(pwd)/.venv-example/bin/twincat-project-mcp"
.venv-example/bin/twincat-project-mcp-doctor
```

The default doctor launches a child over stdio and verifies both source excerpts against manifest `a08b012b49e6fd9b08b0d5284e8bd8dd49c1a50a31820f029507399c30870b40`. Installation may fetch dependencies. Once installed, this probe works with network access disabled.

## Connect a client

The following commands use the `server` variable set above. Run the command for your client from the workspace where you intend to ask the question.

| Client | Register the installed executable | Check registration | Remove after testing |
| --- | --- | --- | --- |
| Codex CLI | `codex mcp add twincat-example -- "$server" --example` | `codex mcp get twincat-example` | `codex mcp remove twincat-example` |
| Claude Code | `claude mcp add --scope local --transport stdio twincat-example -- "$server" --example` | `claude mcp get twincat-example` | `claude mcp remove --scope local twincat-example` |

Start a new client session and use the prompt below. Registration alone checks configuration. A successful call should include saved-source evidence. For a real project, register the same launcher with `--project <absolute-path-to-.tsproj-or-.plcproj>`. [OpenAI MCP configuration](https://developers.openai.com/codex/mcp/) · [Claude Code stdio configuration](https://code.claude.com/docs/en/mcp)

## Ask the same question in both clients

> Use the TwinCAT MCP to inspect the saved project. In the packaging PLC, where is the start permissive declared, and which condition sets it? Cite the relative files, sections and line numbers. Identify any missing evidence.

| Evidence | Expected result |
| --- | --- |
| Owning PLC | `Packaging/Packaging.plcproj` |
| Declaration | `Packaging/Signals.TcGVL`, declaration line 3, `StartPermissive : BOOL;` |
| Assignment | `Packaging/MAIN.TcPOU`, implementation line 2, `Signals.StartPermissive := Signals.CartonPresent AND Signals.ConveyorReady;` |
| Assignment file SHA-256 | `8c293d5a87aa49487b022d672a354035f503f68e19f908d5ad2a76b419bc30e1` |

**For agents.** Use `get_project` for the snapshot, then `list_inventory` with `kind="projects"` for the owning PLC path. Search for the literal `StartPermissive` with that PLC filter. Pass each hit’s object ID, section, line and snapshot hash to `read_object`. Cite the section-relative line and file hash. Inspect `diagnostics` when references are unresolved and `coverage` when a body was skipped.

**Check incomplete evidence.** Copy the sample directory to a disposable location, leaving out `Packaging/MAIN.TcPOU`. Register the copied `Cell.tsproj` with `--project` and restart the client session. Repeat the same question. The Packaging declaration remains visible, and the missing compile item appears in diagnostics. The condition for Packaging is now unknown. Transfer’s assignment belongs to a different PLC. [Example sources](../src/twincat_project_mcp/samples/PermissiveCell)

**Safety and freshness.** The stdio reader works on saved files inside the selected root. A source expression describes the saved logic. A current Boolean value requires a separate runtime observation. The client receives excerpts and may send them to its model provider. Choose a checkout appropriate for that client and restart the server to capture a new revision.

## Client verification

The Windows checks on 28 November 2026 used the installed Python 3.12 wheel, an empty client working directory and a temporary stdio configuration. The clients were given the same question. No PLC was required.

| Client | Complete example | Missing Packaging implementation |
| --- | --- | --- |
| Codex CLI 0.172.0 | Passed. Its MCP calls found and read Packaging declaration line 3 and implementation line 2. | Passed. It cited declaration line 3, identified the missing compile item and reported the assignment condition as unknown. |
| Claude Code 2.1.195 | Unverified. The earlier onboarding attempt stopped at sign-in. Release acceptance covers Codex. | Unverified. |

## Ask about CartonPLC source and live status

On the Windows engineering PC, use the installed wheel from the first section and the existing route to the designated demo CX. Run these PowerShell commands from the repository root, substituting your saved project path if the public demo is elsewhere.

```powershell
uv pip install --python .venv-example/Scripts/python.exe "pyads==3.6.0"
$sourceExe = (Get-Item .venv-example/Scripts/twincat-project-mcp.exe).FullName
$observerExe = (Get-Item .venv-example/Scripts/twincat-ads-observer.exe).FullName
$project = (Get-Item ../demo-twincat/plc/CartonCell.tsproj).FullName
$netId = Read-Host 'AMS Net ID from the designated CX route'
```

Register the two servers in the client you plan to test. The verified runtime used port 851. The observer's allowlist contains one symbol. Passing the engineering shell's `TWINCAT3DIR` lets the observer locate the Windows ADS library.

**Codex CLI**

```powershell
codex mcp add carton_source -- "$sourceExe" --project "$project"
codex mcp add carton_observer --env "TWINCAT3DIR=$env:TWINCAT3DIR" -- "$observerExe" --net-id "$netId" --port 851 --allow-symbol GVL_HMI.Status
```

**Claude Code**

```powershell
claude mcp add --scope local carton_source -- "$sourceExe" --project "$project"
claude mcp add --scope local carton_observer --env "TWINCAT3DIR=$env:TWINCAT3DIR" -- "$observerExe" --net-id "$netId" --port 851 --allow-symbol GVL_HMI.Status
```

Start a fresh session and ask the same question in each case.

> Where does CartonPLC publish its heartbeat, is it advancing now, and what PackML state is it reporting? Use the source MCP to cite the owning PLC, relative files, section-relative lines and hashes. If the observer is available, watch `GVL_HMI.Status` for five samples one second apart. Check the declared layout, byte size and protocol signature before decoding. Report UTC times, heartbeat values, sample quality and PackML state. Identify any missing evidence.

For the observer-unavailable case, remove only the observer registration with `codex mcp remove carton_observer` or `claude mcp remove --scope local carton_observer`. Start a fresh session and repeat the question. The source server can still locate the increment and publication. Current heartbeat movement and PackML state require new live samples. The source snapshot and deployed revision have separate identities. [Saved source locations and status layout](bench-verification.md#saved-source-used-to-interpret-the-status)

### CartonPLC client results

On 29 November 2026 UTC, the Windows checks used wheel `0.1.0a1` (SHA-256 `9096459b4c438f9f37a42d84eae880149134952548da86c4e3e704dcd52bf9ec`), MCP SDK 1.26.0, pyads 3.6.0 and demo checkout `172b616`. The connected configuration selected the same CX50x0-family bench target and port 851 as the earlier physical watch. The deployed revision remains unknown. [Physical watch evidence](bench-verification.md#five-sample-watch-on-the-physical-cx)

| Client | Source and observer configured | Source only |
| --- | --- | --- |
| Codex CLI 0.172.0 | **Passed.** A fresh `codex exec` session used the published question, read the source, inspected the symbol type and called `watch_symbol`. Its answer matched the file and snapshot hashes and all five UTC timestamps and heartbeat values in the observer result. | **Passed.** A separate fresh session received the same question with only the source MCP configured. It cited `GVL_HMI` declaration line 5 and `PublishStatus` implementation lines 13 and 17 with matching hashes, and reported current heartbeat movement and PackML state as unknown. |
| Claude Code | Outside the Codex validation scope. | Outside the Codex validation scope. |

The connected watch reported `ARRAY [0..105] OF DINT`, 424 bytes and signature 51003. Each poll returned good quality, fresh data and PackML state 6 (Execute). The heartbeat advanced by **408 over 4.078 seconds**.

| Host time (UTC) | Heartbeat at `GVL_HMI.Status[9]` |
| --- | ---: |
| 06:45:29.471231 | 26,446,579 |
| 06:45:30.487169 | 26,446,680 |
| 06:45:31.506337 | 26,446,782 |
| 06:45:32.523177 | 26,446,884 |
| 06:45:33.549119 | 26,446,987 |

Two earlier connected sessions answered without calling either MCP. During diagnosis, direct Codex app-server calls read the cited source sections and independently completed a five-sample watch. The CLI results above come from subsequent natural-language sessions. The connected session also looked up the PackML state label. The numeric code and heartbeat came from the observer.

### CartonPLC state and active alarms in one session

To answer “What state is CartonPLC reporting while alarms are active?”, launch the installed observer with both `--allow-symbol GVL_HMI.Status` and `--event-logger` on the designated CX system Net ID and port 851. The status read requires the ADS extra and the Windows TwinCAT router. The alarm read uses the installed EventLogger client. [Observer setup](../README.md#optional-ads-observer) · [EventLogger prerequisites](../README.md#event-history-and-active-alarms)

In one stdio session, check the target and enabled tools with `get_observer_config` and tool discovery. Call `read_symbols` with `{"symbols":["GVL_HMI.Status"]}`, then `get_active_alarms` with `{"limit":5}`, then repeat the status read. Allow at least one second between requests. For each status sample, verify good quality, the 424-byte `ARRAY[0..105] OF DINT` layout and signature 51003 at word 0 before interpreting the state at word 1 and heartbeat at word 9. Use the active collection count and check `more_available` before summarizing the alarms. If a read fails, identify the missing observation.

On 29 November 2026, one MCP SDK 1.30.0 session used the installed TC-026 wheel (SHA-256 `6257230d6e20a3d6f0560c6823354e2073b6910574c75d46df56358ffedc616f`) with pyads 3.6.0 on the engineering PC. Both status reads passed the layout and signature checks.

| Host observation time (UTC) | Read | Result |
| --- | --- | --- |
| 21:34:18.198821 | PLC status | PackML 6 (Execute), heartbeat 31,779,864 |
| 21:34:19.641429 | CX active alarms | One Info alarm, all active rows returned |
| 21:34:20.730895 | PLC status | PackML 6 (Execute), heartbeat 31,780,117 |

The heartbeat advanced by 253 over 2.532 seconds. Execute was observed on either side of the alarm query. Transient state changes between samples and the alarm's relationship to CartonPLC logic remain unknown. [Status publication and word layout](bench-verification.md#saved-source-used-to-interpret-the-status)
