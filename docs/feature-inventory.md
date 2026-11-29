# TwinCAT MCP feature inventory and roadmap decisions

**Source review · 28 November 2026.** Seven pinned inventories and two supplemental project reviews inform the design. Counts refer to public tool definitions, named actions or catalog operations, depending on the project. For example, eponce00 exposes three public tools that dispatch dozens of operations.

### Additional projects reviewed for the scaffold

**Disectron/twincat-mcp-server** is a direct precedent for inspecting project source, references, call graphs and library resolution, as well as comparing project and runtime symbols. Its recorder retains PLC timestamps. Its documented modes, ceiling and confirmations cover operations ranging from inspection to deployment and IPC control. Adopt its distinction between source, runtime and host observations, and disclose the timestamp origin. A smaller portable installation with two explicitly selected saved inputs and deterministic file hashes is still valuable for code review. This assessment uses the indexed upstream README. The direct repository URL returned HTTP 404 on review, so its current registrations and implementations could not be verified. [Upstream project](https://github.com/Disectron/twincat-mcp-server)

**idomp/twincat-index-mcp** unwraps TwinCAT XML into ST for semantic search, isolates projects and replaces a searchable index atomically. Its architecture requires Qdrant and an embedding provider, which can run locally. Adopt scope-aware indexing and traceable original locations. Use deterministic literal search in the portable core so an engineer can reproduce a hit using the saved file alone. [Upstream design](https://github.com/idomp/twincat-index-mcp)

The seven pinned inventories below predate this supplemental review. The Logix structural analysis and the comparison of Beckhoff AdsLib and pyads are in the [architecture](architecture.md).

## What changes for our MCP

| Engineering question | What peers contribute | Decision |
| --- | --- | --- |
| Where is this declared and where is it used? | TechIndustryX exposes batch signature and source reads. TcAgent distinguishes IDE-assisted navigation from text search. Edge-JB exposes graphical source and outlines. | TC-003/004 cover scoped inventory, declarations, ST and literal search. Use returned object IDs. Semantic references and graphical interpretation need their own evidence and fixtures. |
| What is this FB instance doing? | Pneutronic inspects instance values. Adonuu browses types and reads structured values. malcolm-mill exposes per-symbol results. | TC-029 qualified individual named structure members through TC-013's existing batch read using synthetic ADS replies. Use this path for published leaves with supported types. Decoding a packed parent structure would require separate layout evidence. [Member selection](../README.md#read-selected-structure-fields) |
| Which permissive currently prevents the machine from starting? | TcAgent's `tc_condition` models Boolean subexpressions and can resolve their values for a specific instance. | **TC-024, evaluate.** Link the saved expression to allowlisted ADS symbols. Carry source hash, instance, timestamps and unknown terms. This could answer a common service question without editing PLC logic. |
| Did a signal change during the observation window? | Pneutronic supports waits, expectations, recording and snapshot comparisons. Adonuu manages subscriptions. eponce00 returns bounded recordings and job receipts. | TC-014/022 cover finite polling followed by notification qualification. Report sample gaps, timeout and cancellation. A polling window cannot rule out a pulse between samples. |
| What happened before the stop? | Pneutronic distinguishes logged events, active alarms, alarm confirmation and core dump analysis. eponce00's bounded PLC log reader documents a TcEventLogger proxy prerequisite. | TC-025 verified capped history reads and a separate active-alarm query on the CX. Keep alarm acknowledgement outside the observer. [Qualification results](bench-verification.md#event-history-and-active-alarms) |
| Is the EtherCAT hardware healthy and does it match the project? | malcolm-mill reports master/slave state, identities and counters where available. Pneutronic exposes identities, CoE and configuration data. Edge-JB covers ESI-based configuration and mapping. | TC-020/021 can pair declared topology with observed identity. Qualify each diagnostic field. An unsupported CRC counter should be reported as unavailable. Retain configured and observed identities separately. |
| Can I trust this build or library version? | TcAgent supplies library locks and SBOMs. eponce00 uses build receipts and TMC verification. Pneutronic distinguishes static analysis, release checks, TcUnit and installed libraries. | TC-003 records declared references. TC-020/023 cover generated evidence and isolated build diagnostics. Installed resolution, static analysis, test execution and lockfile generation remain separate candidates. |
| Can the agent change source, runtime or configuration? | Peers offer source edits, import/export, login, online change, deployment, variable writes, RPC, routes and configuration activation. Their controls include host policy, UI approvals, scoped grants, client confirmation arguments and mutable toggles. | The planned releases inspect saved files and observe a fixed target. MCP tools cannot enable write privileges, redirect the observer, invoke PLC methods or acknowledge alarms. A future authoring proposal would need a separate review and preservation design. |
| Can it commission a machine or engineer an HMI? | Peers cover output commissioning, motion, HMI/visualization authoring and publishing, Scope, licensing, library installation, project variants, C++/TcCOM and third-party fieldbus configuration. | Keep these engineering suites outside the current roadmap. Evaluate individual read-only questions when a reproducible fixture or bench exists. |
| Can an agent use external documentation and IDE context? | TechIndustryX offers InfoSys page, code and symbol search. TcAgent includes a VS bridge, client integrations, project knowledge, skills, rules, formatter and advisor. Pneutronic supplies workflow prompts, resources and host approval UI. | Keep TC-005/017 client-neutral. Use the same source evidence in Codex and Claude. An external docs service can be configured independently. No external lookup is required to inspect a checkout. |

The task board records the outcome and limits of each trial, including the TC-024 permissive evaluation and TC-025 EventLogger qualification. The 1.0 release notes identify the capabilities covered by release acceptance. [Task board](agents/board.md) · [Release scope](release-notes.md)

## What was inspected

For TC-025, a disconnected Windows check found the registered `TcEventLoggerAdsProxy.TcEventLogger` client and Beckhoff interop assembly version 2.9.4.1. The documented target is the TwinCAT 3 EventLogger at an AMS Net ID. `GetLoggedEvents(n)` requests up to `n` cached events. `ActiveAlarms` returns the current collection with no count argument, so an output cap alone cannot guarantee bounded retrieval. The interface exposes event class and ID, source name, GUID and ID, event timestamps and five severity levels from Verbose through Critical. [Beckhoff EventLogger interface](https://infosys.beckhoff.com/content/1033/tc3_eventlogger/6230589835.html) · [History limit](https://infosys.beckhoff.com/content/1033/tc3_eventlogger/6230316427.html) · [Event fields](https://infosys.beckhoff.com/content/1033/tc3_eventlogger/6278175371.html)

With a newly created COM proxy and `IsConnected == false`, requesting five history entries returned HRESULT `0x98110748`. PowerShell obtained an active-alarm collection reference but read no numeric count. The subsequent native interop trial compared disconnected results with live reads on the CX and recorded field availability and row limits. [Physical EventLogger qualification](bench-verification.md#event-history-and-active-alarms)

| Project | Inventory basis and limits |
| --- | --- |
| malcolm-mill/beckhoff_mcp | 14 decorated Python handlers. The targeted discovery helper can provision a route. The slave-info handler treats some identity/counter reads as optional. [Tool decorators and handlers](https://github.com/malcolm-mill/beckhoff_mcp/blob/9b590f4f69fd8ce440b503403993a9de6e5a6852/src/beckhoff_mcp/server.py) |
| Pneutronic/ptc-xae-mcp | 244 named tools in the generated reference matched the names in the C# attributes. Includes host and diagnostics-only tools. Published profiles, access policy, installed components and host mode determine availability. [Generated reference](https://github.com/Pneutronic/ptc-xae-mcp/blob/b519c0dcfbbde66939ce97cdbd653c3f316ccede/docs/mcp-capabilities.md) · [Host, resources and approvals](https://github.com/Pneutronic/ptc-xae-mcp/blob/b519c0dcfbbde66939ce97cdbd653c3f316ccede/README.md) |
| Edge-JB/TwinCAT-XAE-MCP | 25 named schema entries. Many accept an action selector, including batches. The C# backend also has internal bridge operations. [Public tool and action schemas](https://github.com/Edge-JB/TwinCAT-XAE-MCP/blob/feaa3768aeec0e0d5ca4f60fac1d346db3150c07/toolSchemas.js) · [Action semantics](https://github.com/Edge-JB/TwinCAT-XAE-MCP/blob/feaa3768aeec0e0d5ca4f60fac1d346db3150c07/docs/tools.md) |
| eponce00/twincat-mcp | Three MCP entry points for search, describe and execute. Combined the static JSON and Python-added control/workflow definitions: 73 contracts, including four Scope operations marked unavailable. [Catalog builder](https://github.com/eponce00/twincat-mcp/blob/38848206aff28c4713af073183aad140c719d123/mcp-server/twincat_mcp/catalog.py) · [Static operations](https://github.com/eponce00/twincat-mcp/blob/38848206aff28c4713af073183aad140c719d123/mcp-server/twincat_mcp/operations.json) · [Availability and prerequisites](https://github.com/eponce00/twincat-mcp/blob/38848206aff28c4713af073183aad140c719d123/docs/operations.md) |
| ThorstenBrach/TcAgent | 100 literal built-in tool names in C# registration matched the tool reference. Selected modules affect visibility. The CLI, VS extension, skills, UI and user-installed plugins have additional surfaces. [Built-in tool reference](https://github.com/ThorstenBrach/TcAgent/blob/8200410cc12e0f077350cd0e2886897d9c9df2a4/docs/TOOLS.md) · [Registry and condition evaluation](https://github.com/ThorstenBrach/TcAgent/blob/8200410cc12e0f077350cd0e2886897d9c9df2a4/src/ToolRegistry.cs) · [IDE and CLI workflows](https://github.com/ThorstenBrach/TcAgent/blob/8200410cc12e0f077350cd0e2886897d9c9df2a4/README.md) |
| TechIndustryX/twincat-agent | Inspected the plugin configuration, agent guide, five skill directories and documented InfoSys tools. The local XAE server is distributed as an executable in this revision. Its complete runtime tool list and the live remote service remain unverified. [Agent guide](https://github.com/TechIndustryX/twincat-agent/blob/5f8ed8228f2b2e9c89bbd2e41d048af01bbf01e9/agents/twincat.agent.md) · [Configured servers](https://github.com/TechIndustryX/twincat-agent/blob/5f8ed8228f2b2e9c89bbd2e41d048af01bbf01e9/.mcp.json) · [Published InfoSys interface](https://github.com/TechIndustryX/twincat-agent/blob/5f8ed8228f2b2e9c89bbd2e41d048af01bbf01e9/README.md) |
| Adonuu/TwinCAT-MCP | 43 attributed methods across the source, runtime, automation and server assemblies, including echo and policy tools. The three runtime toggles are mutable from MCP; file edits and builds are audited. [Assembly registration](https://github.com/Adonuu/TwinCAT-MCP/blob/2ebd2b199d1baadc986e11544e55fe42e1654e97/src/TwinCatMcp.Server/Program.cs) · [Gate and audit behavior](https://github.com/Adonuu/TwinCAT-MCP/blob/2ebd2b199d1baadc986e11544e55fe42e1654e97/docs/SAFETY.md) |

This is a static inventory. No upstream server, bundled executable, CX connection or runtime operation was exercised. Logix remains the packaging and architecture reference. Beckhoff AdsLib remains the protocol reference. Both are covered in the [architecture proposal](architecture.md).

## Identifier inventory

Expand a project to see the reviewed identifiers. The pinned sources above describe arguments, prerequisites and return types. The group headings below are for navigation.

<details>
<summary>malcolm-mill · ADS tools</summary>

`beckhoff_get_device_info`, `beckhoff_get_device_state`, `beckhoff_list_symbols`, `beckhoff_get_symbol_info`, `beckhoff_read_variable`, `beckhoff_read_variables`, `beckhoff_discover_and_connect`, `beckhoff_connection_status`, `beckhoff_get_ethercat_master_state`, `beckhoff_get_ethercat_slave_count`, `beckhoff_get_ethercat_topology`, `beckhoff_get_ethercat_slave_info`, `beckhoff_query_ads_port`, `beckhoff_read_from_port`

</details>

<details>
<summary>Pneutronic · tools by source group</summary>

- **ActiveProject** (1) — `twincat_get_active_project`
- **AdsVariable** (4) — `twincat_read_ads_variable`, `twincat_read_ads_variables_batch`, `twincat_inspect_fb_instance`, `twincat_write_ads_variable`
- **Build** (14) — `twincat_get_error_list`, `twincat_clear_error_list`, `twincat_build_plc`, `twincat_plc_check_all_objects`, `twincat_build_solution`, `twincat_activate_config`, `twincat_get_license_info`, `twincat_list_required_licenses`, `twincat_add_required_license`, `twincat_remove_required_license`, `twincat_open_license_manager_and_request_trial`, `twincat_generate_trial_licenses`, `twincat_submit_security_code`, `twincat_dismiss_security_dialog`
- **ClientInfo** (1) — `twincat_get_client_info`
- **Coe** (4) — `twincat_read_coe_dictionary`, `twincat_read_coe_startup`, `twincat_read_ethercat_startup`, `twincat_read_soe_parameter`
- **CoreDump** (3) — `twincat_coredump_list`, `twincat_coredump_analyze`, `twincat_coredump_read_callstack`
- **Diagnostics** (9) — `ptc_test_marker`, `twincat_show_step`, `twincat_safety_recon`, `twincat_safety_probe_create_alias`, `twincat_scope_probe`, `twincat_dump_nc_tree`, `ptc_test_hold_xae_dialog`, `twincat_ibn_arm`, `twincat_persistent_snapshot_test_confirm`
- **Doctor** (1) — `twincat_doctor`
- **EditorNavigation** (2) — `twincat_locate_step`, `twincat_goto_line`
- **EtherCat** (7) — `twincat_add_ethercat_device`, `twincat_add_ethercat_box`, `twincat_list_ethercat_box_catalog`, `twincat_remove_ethercat_box`, `twincat_reload_device_descriptions`, `twincat_set_previous_port`, `twincat_ethercat_scan_compare`
- **EventClasses** (4) — `twincat_event_class_create`, `twincat_event_class_read`, `twincat_event_class_update`, `twincat_plc_add_global_data_type`
- **EventLogger** (2) — `twincat_read_event_logger`, `twincat_confirm_event_logger`
- **Fieldbus** (3) — `twincat_get_fieldbus_topology`, `twincat_get_device_xml`, `twincat_configure_ethercat_slave`
- **Hmi** (8) — `twincat_hmi_list_projects`, `twincat_hmi_get_project_info`, `twincat_hmi_list_mapped_symbols`, `twincat_hmi_read_symbols`, `twincat_hmi_server_control`, `twincat_hmi_map_symbol`, `twincat_hmi_unmap_symbol`, `twincat_hmi_write_symbol`
- **HmiAuthoring** (12) — `twincat_hmi_list_components`, `twincat_hmi_check_bindings`, `twincat_hmi_list_localization`, `twincat_hmi_set_localized_texts`, `twincat_hmi_place_user_control`, `twincat_hmi_check_liveview`, `twincat_hmi_describe_controls`, `twincat_hmi_place_control`, `twincat_hmi_check_access`, `twincat_hmi_server_diagnostics`, `twincat_hmi_publish`, `twincat_hmi_scaffold_symbol_view`
- **HmiInternalSymbols** (4) — `twincat_hmi_list_internal_symbols`, `twincat_hmi_add_internal_symbol`, `twincat_hmi_remove_internal_symbol`, `twincat_hmi_map_offline_symbol`
- **HmiTmc** (10) — `twincat_hmi_list_tmc_files`, `twincat_hmi_list_ads_runtimes`, `twincat_hmi_list_plc_tmc_candidates`, `twincat_hmi_list_project_datatypes`, `twincat_hmi_create_project_datatype`, `twincat_hmi_switch_mapping_to_plc`, `twincat_hmi_attach_tmc_file`, `twincat_hmi_detach_tmc_file`, `twincat_hmi_enable_runtime_tmc`, `twincat_hmi_disable_runtime_tmc`
- **HmiViews** (7) — `twincat_hmi_read_file`, `twincat_hmi_add_item`, `twincat_hmi_write_file`, `twincat_hmi_import_file`, `twincat_hmi_build`, `twincat_hmi_apply_bundle`, `twincat_hmi_delete_item`
- **HostSelection** (1) — `twincat_resolve_host`
- **IbnLive** (7) — `twincat_ibn_disarm`, `twincat_ibn_propose`, `twincat_ibn_get_proposal_status`, `twincat_list_active_chains`, `twincat_measure_signal_transition`, `twincat_ibn_abort`, `twincat_ibn_release_all`
- **IoLink** (3) — `twincat_get_iolink_config`, `twincat_import_iodd`, `twincat_check_iodd_present`
- **IoMapping** (4) — `twincat_link_variables`, `twincat_unlink_variables`, `twincat_get_mapping_info`, `twincat_set_device_disabled`
- **IoTasks** (4) — `twincat_task_list`, `twincat_task_configure`, `twincat_io_task_create`, `twincat_io_device_sync_task`
- **Libraries** (11) — `twincat_list_library_references`, `twincat_list_installed_libraries`, `twincat_check_libraries_installed`, `twincat_add_library_reference`, `twincat_remove_library_reference`, `twincat_install_library`, `twincat_save_as_library`, `twincat_library_signatures`, `twincat_get_library_parameters`, `twincat_set_library_parameter`, `twincat_set_library_version`
- **Lifecycle** (4) — `twincat_open_project`, `twincat_save_project`, `twincat_shutdown`, `twincat_close_project`
- **NcAxes** (5) — `twincat_list_nc_tasks_axes`, `twincat_create_nc_task`, `twincat_create_axis`, `twincat_configure_axis`, `twincat_read_axis_params`
- **PersistentSnapshot** (5) — `twincat_list_ads_symbols`, `twincat_persistent_snapshot_save`, `twincat_persistent_snapshot_compare`, `twincat_persistent_snapshot_restore`, `twincat_persistent_snapshot_restore_status`
- **PlcControl** (3) — `twincat_plc_start`, `twincat_plc_stop`, `twincat_activate_boot_project`
- **PlcEntries** (2) — `twincat_plc_list_entries`, `twincat_plc_edit_entries`
- **PlcInstanceSettings** (5) — `twincat_read_init_symbols`, `twincat_write_init_symbol`, `twincat_read_retain_config`, `twincat_get_type_file_generation`, `twincat_set_type_file_generation`
- **PlcObjects** (7) — `twincat_plc_list`, `twincat_plc_create`, `twincat_plc_read`, `twincat_plc_write`, `twincat_plc_delete`, `twincat_plc_rename`, `twincat_plc_move`
- **PlcOnlineStatus** (1) — `twincat_get_plc_online_state`
- **PlcProjectInfo** (1) — `twincat_plc_project_info`
- **PlcProjectLifecycle** (7) — `twincat_plc_project_create`, `twincat_plc_project_add_existing`, `twincat_plc_project_export`, `twincat_plc_project_import`, `twincat_solution_save_archive`, `twincat_solution_open_archive`, `twincat_plc_instance_from_tmc`
- **PlcSearch** (2) — `twincat_plc_search`, `twincat_plc_replace_text`
- **PlcTasks** (1) — `twincat_plc_task_create`
- **PouMembers** (2) — `twincat_plcopen_export`, `twincat_plcopen_import`
- **Profinet** (3) — `twincat_profinet_device_add`, `twincat_profinet_list_modules`, `twincat_profinet_module_add`
- **Receipts** (1) — `twincat_receipt_get`
- **Recovery** (6) — `twincat_login`, `twincat_logout`, `twincat_clean_solution`, `twincat_rebuild_solution`, `twincat_rebuild_plc`, `twincat_force_close_xae`
- **RuntimeControl** (9) — `twincat_broadcast_search`, `twincat_add_route`, `twincat_set_target`, `twincat_set_system_mode`, `twincat_restart_runtime`, `twincat_umr_list_instances`, `twincat_umr_start`, `twincat_umr_set_mode`, `twincat_umr_stop`
- **Safety** (5) — `twincat_safety_list`, `twincat_safety_read_io_map`, `twincat_safety_read_program`, `twincat_safety_add_alias_device`, `twincat_safety_link_alias_device`
- **Sbom** (3) — `twincat_ipc_read_inventory`, `twincat_ethercat_read_identities`, `twincat_list_library_repositories`
- **Schema** (5) — `twincat_get_status`, `twincat_get_log`, `twincat_stop`, `twincat_validate_schema`, `twincat_apply_schema`
- **Scope** (18) — `twincat_create_scope_project`, `twincat_remove_scope_project`, `twincat_add_scope_channel`, `twincat_read_scope_acquisition`, `twincat_set_scope_acquisition_symbol`, `twincat_set_scope_axis_mode`, `twincat_set_scope_labels`, `twincat_list_scope_channels`, `twincat_get_scope_status`, `twincat_export_scope_data`, `twincat_start_scope_record`, `twincat_stop_scope_record`, `twincat_get_scope_record_state`, `twincat_save_scope_data`, `twincat_set_scope_record_settings`, `twincat_create_scope_trigger_group`, `twincat_add_scope_trigger_set`, `twincat_list_scope_triggers`
- **ScopeFile** (2) — `twincat_read_scope_file`, `twincat_convert_scope_file`
- **SignalTestbench** (4) — `twincat_ads_wait_until`, `twincat_ads_expect`, `twincat_ads_record`, `twincat_ads_snapshot_compare`
- **StaticAnalysis** (1) — `twincat_plc_static_analysis`
- **TcUnit** (1) — `twincat_tcunit_results`
- **VariantManagement** (5) — `twincat_get_variant_status`, `twincat_set_active_variant`, `twincat_variant_create`, `twincat_variant_delete`, `twincat_variant_set_item`
- **VisibleEditor** (2) — `twincat_open_object`, `twincat_close_object`
- **Visu** (4) — `twincat_visu_list_element_types`, `twincat_visu_read`, `twincat_visu_apply`, `twincat_visu_edit_elements`
- **Workflow** (2) — `twincat_deploy`, `twincat_release_check`
- **XaeDialogs** (2) — `twincat_xae_dialogs`, `twincat_xae_dialog_answer`

</details>

<details>
<summary>Edge-JB · tools and named actions</summary>

- `xae` — `status`, `open_solution`, `save_all`, `active_document`, `selected_items`, `error_list`, `clear_error_list`, `list_commands`, `dialog_probe`, `dialog_resolve`
- `xae_build` — `clean`, `build`, `rebuild`
- `xae_command` — DTE command dispatch
- `tc_tree` — `get`, `children`, `exists`, `exists_batch`, `get_batch`, `get_xml`, `set_xml`, `set_xml_batch`, `rename`, `rename_batch`, `create`, `create_batch`, `delete`, `delete_batch`, `import`, `export`, `focus`
- `tc_ethercat` — native EtherCAT box creation
- `tc_link` — `link`, `unlink`, `resolve`, `link_batch`, `unlink_batch`, `links`
- `tc_system` — `get_netid`, `set_netid`, `errors`, `rescan_plc`, `scan_io_boxes`
- `tc_mapping` — `produce`, `consume`, `clear`
- `nc` — `tasks`, `axes`, `axis`
- `tc_task` — `list`, `get`, `create`, `set_params`, `add_image_var`, `get_rt_settings`, `set_rt_settings`, `bind_cpu`, `get_linked_task`, `set_linked_task`
- `plc_download` — download operation
- `plc_session` — `status`, `logout`
- `plc_project` — `create_from_template`, `open`, `info`, `set_boot_flags`, `generate_boot_project`, `online`, `plcopen_export`, `plcopen_import`, `save_as_library`
- `plc_pou` — `create`, `create_batch`, `create_folder`, `create_folder_batch`, `import_template`, `get_decl`, `get_impl`, `get_document`, `get_graphical`, `outline`, `set_decl`, `set_decl_batch`, `set_impl`, `set_impl_batch`, `set_document`, `check_objects`, `replace`, `replace_lines`, `insert`, `insert_in_var_block`, `append`, `tree`, `find`, `search`, `delete`, `rename`, `move`
- `plc_library` — `list`, `scan`, `repos`, `add_library`, `add_placeholder`, `set_resolution`, `freeze`, `remove_reference`, `install_library`, `uninstall_library`, `insert_repository`, `remove_repository`, `move_repository`
- `tc_route` — `list`, `broadcast_search`, `search_host`, `add_route`, `add_project_route`
- `tc_settings` — `get_silent_mode`, `set_silent_mode`, `get_target_platform`, `set_target_platform`, `save_solution_archive`, `save_plc_archive`, `get_independent_file`, `set_independent_file`, `get_disabled`, `set_disabled`
- `tc_fieldbus` — `create_device`, `create_batch`, `list_resources`, `claim_resources`, `create_gsd_box`, `add_netvar`, `set_station_address`, `import_dbc`, `get_xml`, `set_xml`
- `tc_module` — `list`, `create`, `get_xml`, `set_xml`, `enable_symbols`, `set_context`
- `tc_cpp` — `create_project`, `create_module`, `open`, `tmc_codegen`, `set_props`, `build`, `publish`
- `tc_measurement` — `scope_create`, `scope_add_child`, `scope_rename`, `scope_record`, `analytics_create`, `logger_create`, `logger_delete`, `stream_create`, `stream_delete`
- `tc_license` — `list`, `add`, `activate_response`
- `tc_variant` — `get_config`, `get_current`, `set_config`, `select`, `disable`, `enable`
- `twincat_activate_configuration` — activate configuration
- `twincat_restart_runtime` — restart runtime

</details>

<details>
<summary>eponce00 · tool wrappers and operations</summary>

Public MCP tools: `twincat_search`, `twincat_describe`, `twincat_execute`.

- **engineering** — `engineering.matching_login`, `engineering.read_plc_source`, `engineering.edit_plc_source`, `engineering.online_change`, `engineering.build`, `engineering.info`, `engineering.clean`, `engineering.set_target`, `engineering.activate`, `engineering.restart`, `engineering.list_plcs`, `engineering.set_boot_project`, `engineering.disable_io`, `engineering.set_variant`, `engineering.list_variants`, `engineering.list_tasks`, `engineering.configure_task`, `engineering.configure_rt`, `engineering.check_all_objects`, `engineering.static_analysis`, `engineering.generate_library`, `engineering.get_error_list`, `engineering.list_objects`, `engineering.read_object`, `engineering.create_folder`, `engineering.create_object`, `engineering.update_object`, `engineering.rename_object`, `engineering.delete_object`, `engineering.import_objects`, `engineering.export_objects`, `engineering.symbols`, `engineering.move_object`
- **workflow** — `workflow.deploy`, `workflow.test`, `workflow.build_verify`, `workflow.sequence`, `workflow.wait_state`
- **runtime** — `runtime.list_symbols`, `runtime.read_plc_log`, `runtime.ping_target`, `runtime.get_state`, `runtime.set_state`, `runtime.read_var`, `runtime.write_var`, `runtime.read_var_list`, `runtime.write_var_list`, `runtime.record`
- **system** — `system.routes`, `system.route_upsert`, `system.route_remove`, `system.status`, `system.reap_orphans`
- **scope** — `scope.create_config`, `scope.start`, `scope.stop`, `scope.status`, `scope.export`
- **hmi** — `hmi.inspect`, `hmi.preflight`, `hmi.build`, `hmi.publish`, `hmi.status`
- **context** — `context.open`, `context.open_hmi`, `context.close`, `context.status`
- **safety** — `safety.grant`, `safety.revoke`
- **job** — `job.get`, `job.wait`, `job.result`, `job.cancel`

The unavailable operations are `scope.start`, `scope.stop`, `scope.status`, `scope.export`.

</details>

<details>
<summary>TcAgent · built-in tool names</summary>

- `ads_read`, `ads_symbols`, `ads_write`, `tc_activate`, `tc_advisor`, `tc_archive`, `tc_ask_user`, `tc_attach`, `tc_backup`, `tc_boot_project`
- `tc_build`, `tc_chat_history`, `tc_check`, `tc_coding_rules`, `tc_coding_rules_add`, `tc_coe`, `tc_condition`, `tc_delete`, `tc_dialogs`, `tc_doc`
- `tc_docs`, `tc_docs_add`, `tc_editor_context`, `tc_editor_open`, `tc_errors`, `tc_export`, `tc_feedback`, `tc_find_references`, `tc_goto_definition`, `tc_hmi`
- `tc_hmi_control`, `tc_hmi_page`, `tc_hmi_symbol`, `tc_ide`, `tc_import`, `tc_improve`, `tc_instances`, `tc_io_add`, `tc_io_scan`, `tc_io_scan_add`
- `tc_io_vars`, `tc_knowledge`, `tc_lessons`, `tc_lib_signatures`, `tc_library`, `tc_library_lock`, `tc_library_save`, `tc_licenses`, `tc_link`, `tc_mapping_export`
- `tc_mapping_import`, `tc_motion`, `tc_motion_add`, `tc_new_solution`, `tc_open`, `tc_packages`, `tc_packages_change`, `tc_plaintext`, `tc_platform`, `tc_plc_create`
- `tc_plc_library_add`, `tc_plc_online`, `tc_plc_project_add`, `tc_plc_read`, `tc_plc_references`, `tc_plc_search`, `tc_plc_state`, `tc_plc_write`, `tc_policy`, `tc_realtime`
- `tc_refactor`, `tc_risk_rules`, `tc_route_add`, `tc_route_search`, `tc_runtime_mode`, `tc_runtime_startup`, `tc_safety`, `tc_save`, `tc_sbom`, `tc_scope`
- `tc_scope_new`, `tc_sfc`, `tc_skills`, `tc_sources`, `tc_static_analysis`, `tc_status`, `tc_task`, `tc_tccom`, `tc_test_results`, `tc_test_run`
- `tc_test_skeleton`, `tc_tree`, `tc_twincat_version`, `tc_unlink`, `tc_userdoc`, `tc_variant`, `tc_version`, `tc_workflow`, `tc_xml_get`, `tc_xml_set`

</details>

<details>
<summary>TechIndustryX · documented features</summary>

- **Local workflow** — project initialization, project and tree navigation, batched element discovery, source and signature reads, project and POU search, single and multi-object replacements, syntax checking, build and activation/login sequencing.
- **Documented local names** — `initialize`, `plc_list_projects`, `plc_find_elements`, `plc_find_elements_batch`, `plc_get_tree_children`, `plc_get_tree_children_batch`, `plc_grep_elements`, `plc_grep_pou`, `plc_get_pou_signature`, `plc_get_pou_signatures_batch`, `plc_read_pou_code`, `plc_read_pou_codes_batch`, `plc_replace_pou_code`, `plc_multi_replace_pou_code`, `plc_check_syntax`, `session_build`.
- **Remote InfoSys** — `infosys_get_page`, `infosys_search`, `infosys_search_symbols`, `infosys_search_code`.
- **Agent skills** — naming conventions, data types and memory, syntax and control flow, advanced ST patterns, troubleshooting. The workflow guidance and runtime enforcement have different evidence bases.

</details>

<details>
<summary>Adonuu · attributed C# method identifiers</summary>

- **AutomationTools** — `OpenXaeProject`, `CloseProject`, `SaveProject`, `GetProjectStatus`, `BuildProject`, `CleanProject`, `GetBuildErrors`, `ListIoDevices`, `ActivateConfiguration`, `RestartTwinCat`, `GetProjectTree`, `CreatePlcObject`, `ReadPlcObjectCode`, `WritePlcObjectDeclaration`, `WritePlcObjectImplementation`, `DeletePlcObject`, `ImportPlcObject`, `ExportPlcObject`
- **RuntimeTools** — `ConnectAds`, `GetRuntimeTarget`, `SetRuntimeTarget`, `ReadSymbol`, `ReadSymbolsBatch`, `WriteSymbol`, `WriteSymbolsBatch`, `BrowseSymbols`, `DescribeType`, `CallMethod`, `SubscribeToChanges`, `PollSubscription`, `ListSubscriptions`, `Unsubscribe`, `GetPlcState`, `SetPlcState`
- **EchoTool** — `Echo`
- **SafetyTools** — `GetSafetyToggles`, `SetSafetyToggles`
- **SourceTools** — `ListPlcObjects`, `ReadPouSource`, `SearchPlcSource`, `WritePouDeclaration`, `WritePouImplementation`, `GetProjectStructure`

</details>
