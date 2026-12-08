// datasets: xdr_data
DATASET = xdr_data
| FILTER event_type = PROCESS and action_as_data -> target = "x"
| Fields agent_hostname
