// datasets: xdr_data
dataset = xdr_data
| filter event_type = PROCESS and action_process_image_name in ("powershell.exe", "pwsh.exe")
| filter action_process_image_command_line contains "-enc"
| fields _time, agent_hostname, actor_effective_username, action_process_image_command_line
