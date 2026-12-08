// datasets: xdr_data
dataset in (xdr_data)
| filter event_type = NETWORK and action_remote_port in (4444, 8443)
| dedup agent_hostname, action_remote_ip
| sort desc _time
| limit 50
