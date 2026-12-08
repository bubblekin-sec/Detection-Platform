// refused: 'datamodel' is not allowed
datamodel dataset = xdr_data
| filter xdm.source.host.hostname = "a"
