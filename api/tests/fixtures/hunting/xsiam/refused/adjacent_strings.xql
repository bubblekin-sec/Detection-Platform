// refused: two strings side by side
dataset = xdr_data
| filter agent_id = "a""b"
