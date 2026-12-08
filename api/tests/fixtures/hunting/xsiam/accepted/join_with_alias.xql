// datasets: xdr_data
dataset = xdr_data
| filter event_type = PROCESS and action_process_image_name = "rundll32.exe"
| join type = inner (dataset = xdr_data | filter event_type = NETWORK | fields agent_id, action_remote_ip, action_remote_port) as net net.agent_id = agent_id
| fields agent_hostname, action_process_image_command_line, action_remote_ip, action_remote_port
