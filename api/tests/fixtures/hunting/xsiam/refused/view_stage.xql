// refused: 'view' is not a stage these checks know
dataset = xdr_data
| comp count() as n by agent_hostname
| view graph type = column xaxis = agent_hostname yaxis = n
