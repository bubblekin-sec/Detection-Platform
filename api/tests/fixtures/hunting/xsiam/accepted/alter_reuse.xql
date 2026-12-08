// datasets: xdr_data
dataset = xdr_data
| filter event_type = FILE
| alter name_lower = lowercase(action_file_path), size_bucket = 1
| filter name_lower contains "\appdata\roaming\\"
| fields _time, agent_hostname, name_lower, action_file_sha256
