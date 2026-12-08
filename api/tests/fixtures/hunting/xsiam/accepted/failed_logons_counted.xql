// datasets: xdr_data
dataset = xdr_data
| filter event_type = EVENT_LOG and action_evtlog_event_id = 4625
| comp count() as attempts by agent_hostname
| filter attempts > 20
| sort desc attempts
