"""Newline-delimited MCP over the client's stdin and stdout pipes."""

import json
from pathlib import Path
from typing import BinaryIO

from .local_files import ReadError
from .snapshots import MODULE_FIELDS, Snapshots, decode_json, invalid_snapshot
from .tools import TOOLS, arguments_for, run_tool

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
_MAX_LINE_BYTES = 1024 * 1024
_JSON = "application/json"
_SERVER = {"name": "frontier-pulse", "version": "0.1.0"}
_RESOURCES = {"pulse://manifest": "manifest"} | {
    f"pulse://{name}/latest": name for name in MODULE_FIELDS
}


def _json(value: object) -> str:
    return json.dumps(value, allow_nan=False, separators=(",", ":"))


def _error(identifier, code: int, message: str, data: dict | None = None) -> dict:
    payload = {"code": code, "message": message}
    if data is not None:
        payload["data"] = data
    return {"jsonrpc": "2.0", "id": identifier, "error": payload}


def _invalid_request(identifier=None) -> dict:
    return _error(identifier, -32600, "Invalid JSON-RPC request.")


def _tool_result(payload: dict, *, failed: bool = False) -> dict:
    return {
        "content": [{"type": "text", "text": _json(payload)}],
        "structuredContent": payload,
        "isError": failed,
    }


class RPCError(ValueError):
    def __init__(self, code: int, message: str, data: dict | None = None):
        super().__init__(message)
        self.code = code
        self.data = data


class Session:
    def __init__(self, snapshots: Snapshots, arsenal: Path):
        self.snapshots = snapshots
        self.arsenal = arsenal
        self.version = None
        self.ready = False

    def handle(self, message: object) -> dict | list | None:
        if isinstance(message, list):
            if not message or self.version != "2025-03-26":
                return _invalid_request()
            responses = [
                response
                for item in message
                if (response := self._handle_request(item, in_batch=True)) is not None
            ]
            return responses or None
        return self._handle_request(message)

    def _handle_request(self, message: object, *, in_batch: bool = False) -> dict | None:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _invalid_request()
        identifier = message.get("id")
        method = message.get("method")
        if "id" in message and type(identifier) not in (int, str):
            return _invalid_request()
        if not isinstance(method, str) or not method:
            return _invalid_request(identifier)
        params = message.get("params", {})
        if identifier is None:
            if (
                method == "notifications/initialized"
                and self.version is not None
                and isinstance(params, dict)
            ):
                self.ready = True
            return None
        if not isinstance(params, dict):
            return _error(identifier, -32602, "Expected named parameters.")
        if method == "initialize" and in_batch:
            return _invalid_request(identifier)
        try:
            payload = self._dispatch(method, params)
        except RPCError as error:
            return _error(identifier, error.code, str(error), error.data)
        return {"jsonrpc": "2.0", "id": identifier, "result": payload}

    def _dispatch(self, method: str, params: dict) -> dict:
        if method == "initialize":
            return self._initialize(params)
        if method == "ping":
            return {}
        if not self.ready:
            raise RPCError(-32002, "The MCP session has not been initialized.")
        if method == "tools/list":
            return {"tools": [tool.definition(name) for name, tool in TOOLS.items()]}
        if method == "tools/call":
            return self._call_tool(params)
        if method == "resources/list":
            return {
                "resources": [
                    {
                        "uri": uri,
                        "name": name,
                        "mimeType": _JSON,
                        "description": f"Local Frontier Pulse {name}",
                    }
                    for uri, name in _RESOURCES.items()
                ]
            }
        if method == "resources/read":
            return self._read_resource(params.get("uri"))
        raise RPCError(-32601, "Method not found.")

    def _initialize(self, params: dict) -> dict:
        if self.version is not None:
            raise RPCError(-32600, "The MCP session was already initialized.")
        requested = params.get("protocolVersion")
        client_info = params.get("clientInfo")
        if (
            not isinstance(requested, str)
            or not requested
            or not isinstance(params.get("capabilities"), dict)
            or not isinstance(client_info, dict)
            or not all(
                isinstance(client_info.get(field), str) and client_info[field]
                for field in ("name", "version")
            )
        ):
            raise RPCError(-32602, "Initialization requires version, capabilities and clientInfo.")
        self.version = requested if requested in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        return {
            "protocolVersion": self.version,
            "capabilities": {"tools": {}, "resources": {}},
            "serverInfo": _SERVER,
        }

    def _call_tool(self, params: dict) -> dict:
        name = params.get("name")
        if not isinstance(name, str) or name not in TOOLS:
            raise RPCError(-32602, "Unknown tool.")
        tool = TOOLS[name]
        try:
            arguments = arguments_for(tool, params.get("arguments", {}))
        except ValueError as error:
            raise RPCError(-32602, str(error)) from None
        try:
            payload = run_tool(tool, self.snapshots, self.arsenal, arguments)
        except ReadError as error:
            return _tool_result({"error": error.as_dict()}, failed=True)
        except (LookupError, TypeError, ValueError, OverflowError, RecursionError):
            return _tool_result({"error": invalid_snapshot().as_dict()}, failed=True)
        return _tool_result(payload)

    def _read_resource(self, uri: object) -> dict:
        if not isinstance(uri, str):
            raise RPCError(-32602, "Expected a resource URI.")
        if uri not in _RESOURCES:
            raise RPCError(-32002, "Resource not found.")
        try:
            if uri == "pulse://manifest":
                text = self.snapshots.manifest_json()
            else:
                manifest = self.snapshots.manifest(readonly=True)
                entry = self.snapshots.domain(manifest)
                text = self.snapshots.module_json(entry, _RESOURCES[uri])
        except ReadError as error:
            raise RPCError(-32002, str(error), error.as_dict()) from None
        except RecursionError:
            error = invalid_snapshot()
            raise RPCError(-32002, str(error), error.as_dict()) from None
        return {"contents": [{"uri": uri, "mimeType": _JSON, "text": text}]}


def serve(session: Session, stdin: BinaryIO, stdout: BinaryIO) -> None:
    try:
        while line := stdin.readline(_MAX_LINE_BYTES + 1):
            if len(line) > _MAX_LINE_BYTES:
                while line and not line.endswith(b"\n"):
                    line = stdin.readline(_MAX_LINE_BYTES + 1)
                response = _error(None, -32700, "JSON-RPC message exceeds the line limit.")
            else:
                try:
                    message = decode_json(line)
                except (ValueError, RecursionError):
                    response = _error(None, -32700, "Invalid JSON.")
                else:
                    response = session.handle(message)
            if response is not None:
                stdout.write((_json(response) + "\n").encode("utf-8"))
                stdout.flush()
    except BrokenPipeError:
        return
