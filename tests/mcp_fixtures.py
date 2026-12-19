"""In-process MCP fixtures for the catalog's private-project scenarios."""

import json
import os
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

import anyio
from mcp import ClientSession
from mcp.shared.memory import create_client_server_memory_streams

from pyxsd.mcp.config import Settings
from pyxsd.mcp.errors import ToolError
from pyxsd.mcp.pipeline_contracts import PipelineOutputRef


@asynccontextmanager
async def connected(tmp_path, **settings_kwargs):
    from pyxsd.mcp.server import Services, create_server

    settings = Settings(state_dir=tmp_path / "state", **settings_kwargs)
    services = Services(settings)
    server = create_server(settings, services)
    try:
        async with (
            create_client_server_memory_streams() as (client_streams, server_streams),
            ClientSession(*client_streams) as client,
            anyio.create_task_group() as tasks,
        ):
            tasks.start_soon(
                server._lowlevel_server.run,
                *server_streams,
                server._lowlevel_server.create_initialization_options(),
            )
            await client.initialize()
            try:
                yield client, services
            finally:
                tasks.cancel_scope.cancel()
    finally:
        await services.aclose()


def structured(result):
    assert result.structured_content is not None
    text = next(item for item in result.content if item.type == "text")
    assert json.loads(text.text) == result.structured_content
    return result.structured_content


async def create_workspace(client):
    result = await client.call_tool("pyxsd_manage_workspace", {"action": "create"})
    assert result.is_error is False
    return structured(result)["data"]["id"]


async def call(client, name, arguments):
    result = await client.call_tool(name, arguments)
    return result, structured(result)


async def upload_files(client, workspace, files):
    result = await client.call_tool(
        "pyxsd_put_files",
        {
            "workspace_id": workspace,
            "files": [{"path": path, "text": text} for path, text in files.items()],
        },
    )
    assert result.is_error is False
    return structured(result)


class InProcessCleanPool:
    """Run clean pipeline operations in-process over the fixture catalog."""

    def __init__(self, limits):
        self.limits = limits

    async def run(self, operation, *, deadline):
        from pyxsd.mcp.pipeline_worker import execute_pipeline
        from pyxsd.mcp.worker_protocol import WorkerReply

        del deadline
        try:
            result = execute_pipeline(operation, self.limits)
        except ToolError as exc:
            return WorkerReply(
                request_id=operation.request_id,
                role="clean",
                status="error",
                fault=exc.fault,
            )
        return WorkerReply(
            request_id=operation.request_id,
            role="clean",
            status="ok",
            result=result,
        )


class InProcessTrusted:
    """Run the trusted pipeline path in-process with the fake provider installed."""

    def __init__(self, limits):
        self.calls = []
        self._limits = limits

    async def run_pipeline(
        self,
        capture,
        config,
        *,
        route_id=None,
        transform_ids=(),
        outputs,
        deadline,
        catalog_grant=None,
        provider_environment=(),
    ):
        self.calls.append(
            {
                "route_id": route_id,
                "transform_ids": tuple(transform_ids),
                "outputs": tuple(outputs),
                "catalog_grant": catalog_grant,
                "provider_environment": tuple(provider_environment),
            }
        )
        from pyxsd.mcp.execution import (
            CapturedPipelineOutput,
            PipelineExecutionRequest,
            PipelineRunCapture,
            capture_pipeline_output,
        )
        from pyxsd.mcp.execution_main import execute_pipeline_request
        from pyxsd.mcp.workers import capture_to_wire

        wire = capture_to_wire(capture).model_copy(
            update={"root": str(Path(capture.root).resolve())}
        )
        with tempfile.TemporaryDirectory(prefix="fake-trusted-") as directory:
            request = PipelineExecutionRequest(
                request_id="execution",
                capture=wire,
                config=config,
                route_id=route_id,
                transform_ids=tuple(transform_ids),
                outputs=tuple(outputs),
                output_directory=directory,
                limits=self._limits,
                catalog_grant=catalog_grant,
                provider_environment=tuple(provider_environment),
            )
            payload = execute_pipeline_request(request)
            directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                captured = tuple(
                    CapturedPipelineOutput(
                        PipelineOutputRef.model_validate(item),
                        capture_pipeline_output(
                            directory_fd,
                            PipelineOutputRef.model_validate(item),
                            limit=None,
                        ),
                    )
                    for item in payload["outputs"]
                )
            finally:
                os.close(directory_fd)
            return PipelineRunCapture(payload["result"], captured)
