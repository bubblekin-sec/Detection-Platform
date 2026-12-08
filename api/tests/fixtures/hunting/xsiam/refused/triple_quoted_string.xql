// refused: two strings side by side
dataset = xdr_data
| filter agent_id = """X"Y""" | target type = dataset t | filter agent_hostname = """W"Y"""
