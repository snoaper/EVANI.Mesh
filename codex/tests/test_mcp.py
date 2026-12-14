"""Use a real MCP client and a fresh home. Set MESH_PLUGIN to exercise an installed cache copy."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import shutil
import sys
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import pytest

from emesh import client, config, export
from emesh.tools import INDEX

ROOT = Path(os.environ.get("MESH_PLUGIN") or config.PLUGIN).resolve()
MCP = json.loads((ROOT / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]["evani_mesh"]
MANNEQUIN = Path(__file__).parent.resolve() / "data/mannequin.glb"


async def exercise(home: Path):
    # Reuse the locked developer interpreter for tests unless explicitly checking first run.
    if not os.environ.get("MESH_COLD_START"):
        import hashlib
        stamp = hashlib.sha256((ROOT / "uv.lock").read_bytes()).hexdigest()[:16]
        base = home / "python" / stamp
        base.parent.mkdir()
        # A small independent venv avoids writing into a developer's real install.
        import subprocess
        env = {**os.environ, "UV_PROJECT_ENVIRONMENT":str(base)}
        subprocess.run(["uv","sync","--no-dev","--frozen","--no-build","--python","3.12"],
                       cwd=ROOT,env=env,check=True)
        (base / ".complete").touch()

    params = StdioServerParameters(command=MCP["command"],args=MCP["args"],cwd=ROOT / MCP["cwd"],
                                   env={**os.environ, "EVANI_MESH_HOME":str(home), "EVANI_MESH_PORT":"0"})
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write) as connection:
            hello = await connection.initialize()
            assert hello.serverInfo.name == "evani-mesh"
            listing = await connection.list_tools()
            assert {t.name for t in listing.tools} == set(INDEX)

            async def tool(action, expect_error=False, **args):
                result = await connection.call_tool("evani_"+action, args)
                assert result.isError is expect_error, result.content[0].text
                return result.content[0].text if expect_error else json.loads(result.content[0].text)

            assert not (await tool("status"))["running"]
            start = await tool("open",id="scout")
            assert start["url"].startswith("http://127.0.0.1:") and start["url"].endswith("/app/#model=scout")
            assert (await tool("open",id="scout")) == start
            editor=await tool("open",id="scout",view="motion",clip="Double greeting")
            assert editor["url"].endswith("/app/?view=motion&clip=Double+greeting#model=scout")
            assert (await tool("open",id="scout",view="templates"))["url"].endswith("/app/?view=templates#model=scout")
            assert (await tool("open",view="mix"))["url"].endswith("/app/?view=mix&kit=everyday#model=scout")
            kit=await tool("mix_info",source="streetwear")
            assert kit["combinations"]==3750
            data=dict(source="streetwear",count=3,parts={"Shoes":"Boots"},locks=["Shoes"],seed=79)
            plan=await tool("mix_plan",**data)
            assert all(p["parts"]["Shoes"]=="Boots" for p in plan["looks"])
            mixed=await tool("mix",**data)
            assert mixed["sizes"]["variations"]>1000
            rig=await tool("skeleton",id=mixed["id"])
            elbow=next(x for x in rig["joints"] if x["name"]=="RightForeArm")
            elbow["rest"][2]+=.01
            shifted=await tool("rig_edit",id=mixed["id"],revision=0,joints=[dict(node=elbow["node"],position=elbow["rest"])])
            assert len(shifted["result"]["rig_edit"]["clips"])==3
            assert (await tool("status"))["running"]
            assert (await tool("library"))["clips"] == []
            found=await tool("templates",query="Dance",source="Quaternius",limit=4)
            assert found["matches"]>=1 and any(t["name"]=="Dance" for t in found["items"])
            wave=await tool("save_template",id="scout",source="Wave",name="A saved wave",revision=0)
            assert wave["key"].startswith("mine-")
            saved=await tool("template",id="scout",key=wave["key"],name="Test wave",revision=0)
            assert saved["revision"]==1 and saved["active_glb"]=="edited"
            assert saved["result"]["latest_edit"]["details"]["name"]=="Test wave"
            await tool("template",id="scout",key=wave["key"],revision=0,expect_error=True)
            result = await tool("import", path=str(MANNEQUIN), name="Prøve · 模型")
            mid = result["id"]
            assert result["name"] == "Prøve · 模型"
            assert (await tool("list"))["models"][0]["id"] == mid
            assert "GLB" in await tool("import",path=str(ROOT/"plugin.json"),expect_error=True)
            await tool("generate",image=str(MANNEQUIN),expect_error=True)
            await tool("rig",id=mid,expect_error=True)
            await tool("animate",id=mid,add=[21],expect_error=True)
            assert not (await tool("cancel",id=mid))["cancel_requested"]
            await tool("export",id=mid,format="obj")
            job = await tool("model",id=mid,wait=20)
            assert job["state"] == "done" and job["sizes"]["obj"] > 1000, job
            copied = await tool("save",id=mid,key="glb",destination=str(home/"out dir"/"demo.glb"))
            assert Path(copied["path"]).read_bytes() == MANNEQUIN.read_bytes()
            await tool("save", id=mid, key="glb", destination=copied["path"], expect_error=True)
            await tool("code", id=mid, tier="low", seed=3)
            for _ in range(6):
                job = await tool("model",id=mid,wait=20)
                if job["state"] not in ("queued","running"):
                    break
            assert job["state"] == "done" and job["sizes"]["code_low"] > 20000, job
            assert (await tool("stop"))["stopped"]
            assert not (await tool("status"))["running"]


@pytest.mark.timeout(300)
def test_stdio_roundtrip(home):
    try:
        asyncio.run(exercise(home))
    finally:
        if client.running():
            client.stop()
