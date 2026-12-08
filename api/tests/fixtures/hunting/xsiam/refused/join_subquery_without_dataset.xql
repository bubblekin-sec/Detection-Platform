// refused: a join or union subquery must start with
dataset = xdr_data
| join type = inner (okta_raw | fields agent_id) as o o.agent_id = agent_id
