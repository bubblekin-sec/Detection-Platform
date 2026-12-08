// refused: a backslash at the end of a line
dataset = xdr_data
| filter agent_id = "a\
| target type = dataset t | filter agent_id = "
