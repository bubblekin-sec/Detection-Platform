"""The XSIAM datasets and fields the XQL check knows (assistant authoring increment 7.6): a synthetic catalog.

Unchecked against a tenant. `xdr_data` holds every field named in the built-in queries of Palo Alto's XSOAR module
(`demisto/content`, Packs/ApiModules/Scripts/CoreXQLApiModule/CoreXQLApiModule.py at commit 1dc52e5, 2026-08-27),
plus `_time` and `_insert_time`, which every dataset has. A tenant has many more fields and datasets (each integration
adds its own `*_raw`): a developer adds the ones the enterprise needs here. No presets yet.
"""

XDR_DATA = frozenset({
    "_time", "_insert_time",
    "event_type", "event_sub_type",
    "agent_id", "agent_hostname", "agent_ip_addresses", "agent_os_type", "agent_os_sub_type",
    "action_file_path", "action_file_sha256",
    "action_process_image_name", "action_process_image_path", "action_process_image_sha256",
    "action_process_image_command_line", "action_process_instance_id", "action_process_causality_id",
    "action_process_signature_vendor", "action_process_signature_product",
    "action_module_path", "action_module_sha256", "action_module_file_info", "action_module_file_create_time",
    "action_registry_key_name", "action_registry_value_name", "action_registry_data",
    "action_evtlog_event_id", "action_evtlog_message", "action_evtlog_provider_name",
    "action_local_ip", "action_remote_ip", "action_remote_port", "action_country", "action_as_data",
    "action_app_id_transitions", "action_total_download", "action_total_upload",
    "dst_action_external_hostname", "dns_query_name",
    "actor_process_image_name", "actor_process_image_path", "actor_process_image_sha256",
    "actor_process_image_command_line", "actor_process_command_line", "actor_process_instance_id",
    "actor_process_causality_id", "actor_process_file_create_time", "actor_process_signature_vendor",
    "actor_process_signature_product", "actor_causality_id", "actor_effective_username",
    "actor_primary_normalized_user",
    "os_actor_process_image_path", "os_actor_process_image_sha256", "os_actor_process_command_line",
    "os_actor_process_instance_id", "os_actor_process_causality_id", "os_actor_process_signature_vendor",
    "os_actor_process_signature_product", "os_actor_effective_username",
    "causality_actor_remote_host", "causality_actor_remote_ip",
})

DATASETS: dict[str, frozenset[str]] = {"xdr_data": XDR_DATA}
PRESETS: dict[str, frozenset[str]] = {}
