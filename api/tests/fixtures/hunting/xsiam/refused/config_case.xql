// refused: 'config' is not allowed
dataset = xdr_data
| config case_sensitive = false
| filter agent_hostname = "a"
