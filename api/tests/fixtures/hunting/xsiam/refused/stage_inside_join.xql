// refused: 'target' is not allowed
dataset = xdr_data
| join type = inner (dataset = xdr_data | target type = dataset copy) as t t.agent_id = agent_id
