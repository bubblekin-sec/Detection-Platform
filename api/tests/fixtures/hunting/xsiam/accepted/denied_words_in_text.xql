// datasets: xdr_data
// Text that mentions | target, call, config, datamodel; a /* or a ' is only text here.
dataset = xdr_data
| filter action_process_image_command_line contains "| target type = dataset; config timeframe = 30d"
| filter action_process_image_path contains "C:\Users\\" or action_process_image_command_line contains "it's // /* `"
| fields agent_hostname, action_process_image_command_line
