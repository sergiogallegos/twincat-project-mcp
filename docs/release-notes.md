# TwinCAT Project MCP 1.0

**Release candidate `v1.0.0-rc.1`** uses Python package version `1.0.0rc1`. Install the wheel attached to the release, run the doctor and register the executable with your MCP client. [GitHub releases](https://github.com/sergiogallegos/twincat-project-mcp/releases) · [Installation and first session](client-walkthrough.md#install-and-check-the-wheel)

## Supported scope

- **Offline project inspection.** Open a saved TwinCAT system or PLC project, search by owning PLC, read source sections and compare saved revisions. Results cite captured file hashes and report unresolved references. The CI matrix exercises the installed wheel on Ubuntu and Windows with Python 3.12 and 3.13.
- **Read-only Windows ADS observation.** Use an existing TwinCAT route and explicit symbol names to inspect types, read values and run bounded watches. The observer also supports device information, state and optional EventLogger history and active alarms. Physical verification used the CartonPLC demo and a CX50x0-family controller. [Bench evidence](bench-verification.md)
- **Saved and observed layout comparison.** Compare captured TMC symbol metadata with an observer lookup. A match establishes agreement for the selected symbol. Identifying the deployed project revision requires independent evidence. [Tool contract](../README.md#compare-a-saved-layout-with-an-observation)

## Qualification limits

Codex passed the saved-source and connected CartonPLC walkthroughs. Claude Code registration instructions are available, and its end-to-end client acceptance is unverified. EtherCAT diagnostics are experimental and have synthetic two-station coverage. Physical qualification requires a configured network with known stations. The XAE build helper is a checkout-side rehearsal tool whose compiler qualification requires an isolated Windows worker. [Client results](client-walkthrough.md#client-verification) · [EtherCAT qualification](bench-verification.md#ethercat-diagnostics) · [XAE qualification](xae-qualification.md)
