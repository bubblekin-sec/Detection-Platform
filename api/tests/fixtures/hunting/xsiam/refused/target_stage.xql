// refused: 'target' is not allowed
dataset = xdr_data
| filter event_type = PROCESS
| target type = dataset append = true stolen
