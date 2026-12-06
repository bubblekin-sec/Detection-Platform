"""The shape of a tool name. Saved data queries and saved hunting queries are tools, so they share it and one
namespace with the tools built into the platform."""

NAME_PATTERN = r"^[a-z][a-z0-9_]{2,62}$"  # as the engine's request_tool checks a proposed tool's name
