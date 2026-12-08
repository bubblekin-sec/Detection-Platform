// refused: \" in a string is not allowed
dataset = xdr_data
| filter agent_hostname = "a\" | target type = dataset copy | filter agent_hostname = "b"
