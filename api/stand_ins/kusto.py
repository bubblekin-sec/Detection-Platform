"""A small client for the Azure Data Explorer Kusto emulator (kustainer), used only by the fake security API and the
tests that run hunting queries on it. Its REST API: POST /v1/rest/mgmt for `.` commands and /v1/rest/query for
queries, with `{"db", "csl", "properties"}`; answers are `{"Tables": [{"Columns", "Rows"}]}`."""

import csv
import io
import json
from datetime import datetime
from typing import Any

import httpx

DATABASE = "NetDefaultDB"  # the emulator's default database


class KustoError(Exception):
    """The emulator refused a query; the message is its own (a syntax or semantic error)."""


class Kusto:
    def __init__(self, url: str, *, http_client: httpx.Client | None = None, timeout: float = 60):
        self._url = url.rstrip("/")
        self._http = http_client or httpx.Client(timeout=timeout)

    @property
    def url(self) -> str:
        return self._url

    def query(self, csl: str, *, now: datetime | None = None) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
        """Columns `{name, type}` and rows of the first result table. `now` freezes now() and ago()."""
        properties = {"Options": {"query_now": now.strftime("%Y-%m-%dT%H:%M:%SZ")}} if now else {"Options": {}}
        table = self._post("query", csl, properties)
        names = [column["ColumnName"] for column in table["Columns"]]
        columns = [{"name": column["ColumnName"], "type": column.get("ColumnType") or column.get("DataType", "")}
                   for column in table["Columns"]]
        return columns, [dict(zip(names, row, strict=True)) for row in table["Rows"]]

    def command(self, csl: str) -> list[list[Any]]:
        return self._post("mgmt", csl, None)["Rows"]

    def reachable(self) -> bool:
        try:
            self.command(".show version")
        except (httpx.HTTPError, KustoError):
            return False
        return True

    def load(self, tables: dict[str, list[dict[str, Any]]], schemas: dict[str, list[tuple[str, str]]]) -> None:
        """Replace each table with exactly these rows."""
        for name, rows in tables.items():
            columns = schemas[name]
            self.command(f".drop table ['{name}'] ifexists")
            self.command(f".create table ['{name}'] ({', '.join(f"['{column}']:{kind}" for column, kind in columns)})")
            if rows:
                self.command(f'.ingest inline into table {name} with (format="csv") <|\n{_csv(rows, columns)}')

    def _post(self, kind: str, csl: str, properties: dict | None) -> dict[str, Any]:
        body: dict[str, Any] = {"db": DATABASE, "csl": csl}
        if properties is not None:
            body["properties"] = json.dumps(properties)
        response = self._http.post(f"{self._url}/v1/rest/{kind}", json=body, headers={"Accept": "application/json"})
        if response.status_code != 200:
            try:
                error = response.json()["error"]
                message = error.get("@message") or error.get("message") or ""
            except (ValueError, KeyError, TypeError):
                message = response.text[:500]
            raise KustoError(message.removeprefix("Request is invalid and cannot be processed: "))
        return response.json()["Tables"][0]


def _csv(rows: list[dict[str, Any]], columns: list[tuple[str, str]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    for row in rows:
        writer.writerow([_cell(row.get(column), kind) for column, kind in columns])
    return out.getvalue().rstrip("\n")


def _cell(value: Any, kind: str) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%dT%H:%M:%SZ")
    if kind == "dynamic":
        return json.dumps(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)
