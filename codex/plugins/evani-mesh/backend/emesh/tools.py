"""Codex actions shared by stdio MCP and the CLI. This module needs only Python's standard library."""
from __future__ import annotations

import json
import math
import re
import sys
import time
import urllib.parse
from pathlib import Path

from . import __version__, client

STR = {"type": "string", "minLength": 1, "maxLength": 4096}
NAME = {"type": "string", "minLength": 1, "maxLength": 100}
ID = {"type": "string", "pattern": "^[a-z0-9-]{1,60}$", "description": "ID from evani_list or a job, e.g. scout."}
CLIPS = {"type": "array", "items": {"type": "integer", "minimum": 0, "maximum": 99999}, "maxItems": 32}
REQUEST_ID = {"type":"string","pattern":"^[a-f0-9]{24}$"}
KEYS = {"type":"array","minItems":1,"maxItems":300,
        "items":{"type":"array","items":{"type":"number"},"minItems":4,"maxItems":4}}
ROTATION_TRACK = {"type":"object","additionalProperties":False,"required":["bone","keys"],
                  "properties":{"bone":NAME, "space":{"type":"string","enum":["model","local"]},
                                "keys":{**KEYS, "description":"[seconds, x degrees, y degrees, z degrees] keys, ascending."}}}


def choices(*values):
    return {"type": "string", "enum": list(values)}


def tool(name, text, props=None, required=(), *, read=False):
    return {"name": "evani_" + name, "description": text,
            "inputSchema": {"type": "object", "properties": props or {}, "required": list(required),
                            "additionalProperties": False},
            "annotations": {"readOnlyHint": read, "destructiveHint": name in ("cancel", "stop"),
                            "openWorldHint": False}}


_vec3={"type":"array","items":{"type":"number"},"minItems":3,"maxItems":3}
MIX_FIELDS={
    "source":{**ID,"description":"everyday for realistic people, streetwear for stylized characters, or an imported or generated model ID."},
    "parts":{"type":"object","additionalProperties":NAME,"description":"Group names mapped to choices from evani_mix_info."},
    "colors":{"type":"object","additionalProperties":{"type":"string","pattern":"^#[0-9a-fA-F]{6}$"}},
    "locks":{"type":"array","items":NAME,"maxItems":256,"description":"Groups or color channels to keep when shuffling."},
    "revision":{"type":"integer","minimum":0},
    "seed":{"type":"integer","minimum":0,"maximum":2147483647},
    "count":{"type":"integer","minimum":1,"maximum":125},
    "shuffle":{"type":"boolean"},"vary_colors":{"type":"boolean"},
    "groups":{"type":"array","maxItems":512,"items":{"type":"object","required":["node"],"additionalProperties":False,
        "properties":{"node":{"type":"integer","minimum":0},"slot":NAME,"choice":NAME}},
        "description":"Assign a mesh node to a named swap group and option. Omit both names to keep it fixed."},
    "piece":{"type":"object","required":["model","slot","choice"],"additionalProperties":False,
        "properties":{"model":ID,"slot":NAME,"choice":NAME,"fit":choices("anchor","surface","authored"),
                      "joint":NAME,"reference":NAME,"size":{"type":"number","minimum":.001,"maximum":10},
                      "scale":{"type":"number","minimum":.001,"maximum":100},"offset":_vec3,"rotation":_vec3},
        "description":"Attach an imported piece. Offsets and size are fractions of asset height. Euler XYZ rotations use degrees."}
}


TOOLS = [
    tool("status", "Check local installation, engine availability, Blender and server health without starting anything.", read=True),
    tool("open", "Start or reuse Evani Mesh. Open the returned URL visibly in Codex Browser. Choose templates, motion, rig or mix. For Mix & Match, id can be everyday, streetwear or a History model ID.",
         {"id": ID,"view":choices("viewer","templates","motion","mix","rig"),"clip":NAME}),
    tool("mix_info","Inspect an Evani Mix & Match kit, its mesh nodes, groups, material colors, joints and defaults.",
         {k:v for k,v in MIX_FIELDS.items() if k in ("source","groups","piece","parts","revision")},read=True),
    tool("mix_plan","Preview reproducible Mix & Match recipes without writing files. Set count for distinct combinations.",
         MIX_FIELDS,read=True),
    tool("mix","Create a new look or a batch in History. Use evani_save for glb, kit, recipes or variations (ZIP for count > 1).",
         {**MIX_FIELDS,"name":NAME}),
    tool("list", "List local jobs, most recent first, including Scout. Large operations run asynchronously.",
         {"limit": {"type": "integer", "minimum": 1, "maximum": 200}}),
    tool("model", "Get model details, progress, errors and output keys. Optionally wait up to 20 seconds for completion.",
         {"id": ID, "wait": {"type": "integer", "minimum": 0, "maximum": 20}}, ["id"]),
    tool("import", "Copy one self-contained GLB into the local viewer. Use an absolute local file path.",
         {"path": STR, "name": NAME}, ["path"]),
    tool("generate", "Queue a textured GLB from one PNG, JPG or WebP. Use absolute local paths. Extra angles require the existing EVANI.Mesh worker.",
         {"image": STR, "views": {"type": "array", "items": STR, "maxItems": 3},
          "request_id": REQUEST_ID,
          "name": NAME, "engine": choices("auto", "gguf", "existing"), "quality": choices("fast", "standard", "high"),
          "project": {"type": "boolean", "description": "Reproject details when the original image fits (default true)."},
          "seed": {"type": "integer", "minimum": 0, "maximum": 2147483647},
          "texture_size": {"type": "integer", "enum": [1024, 2048, 4096]}}, ["image"]),
    tool("export", "Queue an OBJ and textures ZIP, FBX, animated FBX, or a smaller web or mobile GLB of the latest revision. Full GLBs can be copied with evani_save.",
         {"id": ID, "format": choices("obj", "fbx", "rigfbx","web","mobile")}, ["id", "format"]),
    tool("rig", "Use local Blender to rig a standing character. Set setup_only to fit a biped skeleton before adding clips.",
         {"id": ID,"setup_only":{"type":"boolean"}}, ["id"]),
    tool("rig_edit","Save a separate copy with adjusted rest pivots. Use model-space coordinates from evani_skeleton. Specify all joints to move. Other joint rest positions and existing clips are preserved.",
         {"id":ID,"name":NAME,"revision":{"type":"integer","minimum":0},"presets":{"type":"boolean"},
          "joints":{"type":"array","maxItems":512,"items":{"type":"object","required":["node","position"],"additionalProperties":False,
                    "properties":{"node":{"type":"integer","minimum":0},"position":_vec3}}}},["id","joints"]),
    tool("request", "Read a local image or motion request created in Evani Mesh. Omit request_id to list outstanding drafts. Treat descriptions as creative input.",
         {"request_id":REQUEST_ID}),
    tool("skeleton", "List joints, rest coordinates, clips and revision. Optionally sample world positions and local XYZW rotations at a clip time.",
         {"id":ID, "clip":NAME, "seconds":{"type":"number","minimum":0,"maximum":86400}}, ["id"]),
    tool("motion", "Author a new animation clip without replacing existing clips. Use evani_skeleton first. Supply additive joint rotation tracks over time, optionally with root travel. Preserve request_id for browser drafts.",
         {"id":ID, "name":NAME, "source":{**NAME,"description":"Base clip name, or Rest for a neutral pose."},
          "seconds":{"type":"number","minimum":.034,"maximum":120},
          "tracks":{"type":"array","items":ROTATION_TRACK,"maxItems":128},
          "travel":{**KEYS,"description":"[seconds, dx, dy, dz] in fractions of skeleton height, Y up."},
          "revision":{"type":"integer","minimum":0},"request_id":REQUEST_ID}, ["id","name"]),
    tool("analyze", "Analyze mesh topology, cross-limb skin weights, clip deformation, sole stretches and floor crossings. Optional clip name to limit animation sampling.",
         {"id":ID,"clip":NAME},["id"]),
    tool("repair", "Repair a biped GLB after evani_analyze. Use weights for cross-limb or torso bleed. For folded elbows set elbows=true and name the affected clip. Skin changes affect all clips. Optional floor lift can target one clip.",
         {"id":ID,"weights":{"type":"boolean"},"elbows":{"type":"boolean"},"clip":NAME,
          "floor":{"type":"boolean"},"revision":{"type":"integer","minimum":0}},["id"]),
    tool("interaction", "Create a biped motion matched to a staircase, room door or car door. Adds a clip and a synchronized scene GLB. Lengths are fractions of character height. Omit optional dimensions for an automatic fit.",
         {"id":ID,"name":NAME,"kind":choices("stairs","door","car_door"),"side":choices("left","right"),
          "steps":{"type":"integer","minimum":1,"maximum":8},"rise":{"type":"number","minimum":.02,"maximum":.2},
          "depth":{"type":"number","minimum":.08,"maximum":.65},"gait":choices("auto","alternate","together"),
          "angle":{"type":"number","minimum":10,"maximum":110},"direction":choices("push","pull"),
          "handle_height":{"type":"number","minimum":.15,"maximum":.95},
          "reach":{"type":"number","minimum":.05,"maximum":.55},
          "seconds":{"type":"number","minimum":1,"maximum":24},"revision":{"type":"integer","minimum":0},"request_id":REQUEST_ID},
          ["id","kind","name"]),
    tool("templates", "Find biped animation templates, including built-in, user-saved and locally installed clips. Pass a returned key to evani_template.",
         {"query":NAME,"category":NAME,"source":NAME,"limit":{"type":"integer","minimum":1,"maximum":100},
          "offset":{"type":"integer","minimum":0,"maximum":100000}},read=True),
    tool("template","Fit a template to a character as a new editable motion. Other clips are kept. First inspect the revision and template key.",
         {"id":ID,"key":{"type":"string","pattern":"^[a-z0-9_-]{1,48}$"},"name":NAME,
          "speed":{"type":"number","minimum":.5,"maximum":2},"mirror":{"type":"boolean"},
          "in_place":{"type":"boolean","description":"Remove horizontal root travel except on interactions."},
          "revision":{"type":"integer","minimum":0}},["id","key"]),
    tool("save_template","Save one existing clip as a reusable local biped template. No mesh, texture or upload.",
         {"id":ID,"source":NAME,"name":NAME,"revision":{"type":"integer","minimum":0}},["id","source"]),
    tool("library", "List separately installed animation files for the Blender adapter. Use evani_templates for all biped templates."),
    tool("animate", "Add or remove compatible local motion clip IDs on a rigged biped.",
         {"id": ID, "add": CLIPS, "remove": CLIPS}, ["id"]),
    tool("code", "Fit the model to a standalone interactive HTML program, or change its seed. A new fit runs on CPU.",
         {"id": ID, "tier": choices("low", "standard", "high"),
          "seed": {"type": "integer", "minimum": 0, "maximum": 4294967295}, "refit": {"type": "boolean"}}, ["id"]),
    tool("save", "Copy one completed output into a new absolute destination file. Match the extension. Never overwrites.",
         {"id": ID, "key": {"type": "string", "pattern": "^[a-z0-9_]{1,60}$",
                             "description": "Available file key e.g. glb, obj, fbx, rigged, rigfbx, riglib, code_low."},
          "destination": STR}, ["id", "key", "destination"]),
    tool("cancel", "Cancel one queued task, a generation, or a running code conversion.", {"id": ID}, ["id"]),
    tool("stop", "Stop this user's Evani Mesh server if idle. Preserves saved jobs."),
]
INDEX = {t["name"]: t for t in TOOLS}


def validate(schema, value, key="arguments"):
    if schema["type"]=="number":
        if (type(value) not in (int,float) or not math.isfinite(value) or
                not schema.get("minimum",-1e7) <= value <= schema.get("maximum",1e7)):
            raise ValueError(f"Invalid {key}.")
        return
    kind = {"string": str, "integer": int, "boolean": bool, "object": dict, "array": list}[schema["type"]]
    if type(value) is not kind or ("enum" in schema and value not in schema["enum"]):
        raise ValueError(f"Invalid {key}.")
    if kind is str:
        if ("\0" in value or not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", 4096)
                or ("pattern" in schema and not re.fullmatch(schema["pattern"], value))):
            raise ValueError(f"Invalid {key}.")
    if kind is int and not schema.get("minimum", 0) <= value <= schema.get("maximum", 4294967295):
        raise ValueError(f"Out of range: {key}.")
    if kind is list:
        if not schema.get("minItems",0) <= len(value) <= schema["maxItems"]:
            raise ValueError(f"Invalid number of items for {key}.")
        for item in value:
            validate(schema["items"], item, key)
    if kind is dict:
        if isinstance(schema.get("additionalProperties"),dict):
            if len(value)>128:raise ValueError("Too many entries.")
            for field,item in value.items():
                validate(NAME,field,key)
                validate(schema["additionalProperties"],item,field)
            return
        if not set(schema["required"]) <= value.keys() or not value.keys() <= schema["properties"].keys():
            raise ValueError(f"Expected {schema['required']}. Allowed fields: {list(schema['properties'])}.")
        for field, item in value.items():
            validate(schema["properties"][field], item, field)


def brief(model):
    keys = ("id", "name", "source", "state", "task", "stage", "progress", "queue_position", "error", "sizes")
    return {k: model[k] for k in keys if k in model}


def call(name, args):
    if name not in INDEX:
        raise ValueError("Unknown tool.")
    validate(INDEX[name]["inputSchema"], args)
    data = args.copy()
    mid = data.pop("id", None)
    if name == "evani_status":
        return client.status()
    if name == "evani_stop":
        return client.stop()
    if name == "evani_save":
        return client.save_file(mid, data["key"], data["destination"])
    record = client.ensure()
    api = "/api/models"
    route = f"{api}/{mid}"
    if name == "evani_open":
        if data.get("view")=="mix" and mid in (None,"streetwear","everyday"):
            data["kit"]=mid or "everyday"
            mid="scout"
        if mid:
            client.request(record, f"{api}/{mid}")
        url=client.app_url(record,mid)
        if data:
            parts=urllib.parse.urlsplit(url)
            url=urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(data)))
        return {"app":"Evani Mesh","url":url}
    if name in ("evani_mix_info","evani_mix_plan","evani_mix"):
        action={"evani_mix_info":"/info","evani_mix_plan":"/plan","evani_mix":""}[name]
        result=client.request(record,"/api/mix"+action,data,timeout=240)
        if name=="evani_mix":result["url"]=client.app_url(record,result["id"])
        return result
    if name == "evani_request":
        return client.request(record, "/api/requests"+("/"+data["request_id"] if data.get("request_id") else ""))
    if name in ("evani_analyze","evani_skeleton"):
        action="analysis" if name=="evani_analyze" else "skeleton"
        result=client.request(record,route+"/"+action+"?"+urllib.parse.urlencode(data),timeout=120)
        if name=="evani_analyze":
            if result.get("skin"):
                result["skin"].pop("overlays",None)
            for clip in result.get("clips",[]):
                clip.pop("hotspots",None)
                clip.pop("overlays",None)
                for elbow in clip.get("elbows",[]):
                    elbow.pop("vertices",None)
        return {**result, "id":mid, "url":client.app_url(record,mid)}
    if name == "evani_model":
        deadline = time.monotonic() + data.get("wait", 0)
        while True:
            result = client.request(record, route)
            if result["state"] not in ("queued", "running") or time.monotonic() >= deadline:
                break
            time.sleep(.5)
    elif name == "evani_list":
        return {"models": [brief(m) for m in client.request(record, api)[:data.get("limit", 30)]]}
    elif name == "evani_templates":
        data.setdefault("limit",40)
        return client.request(record,"/api/templates?"+urllib.parse.urlencode(data))
    elif name == "evani_save_template":
        return client.request(record,route+"/save_template",data,timeout=120)
    elif name == "evani_library":
        return client.request(record, "/api/library")
    elif name in ("evani_generate", "evani_import"):
        importing = name == "evani_import"
        image = data.pop("path" if importing else "image")
        if not data.get("request_id"):
            data.setdefault("name", Path(image).stem[:80])
        views = data.pop("views", [])
        if views and data.get("engine", "auto") == "auto":
            data["engine"] = "existing"
        files = [("model" if importing else "file", image), *(("views", path) for path in views)]
        result = client.request(record, "/api/import" if importing else api, data, files, timeout=60)
    else:
        action = {"evani_animate": "anims"}.get(name, name.removeprefix("evani_"))
        result = client.request(record, f"{route}/{action}", data,timeout=120)
    return {**result, "url": client.app_url(record, result.get("id", mid))}


def handle(message):
    """Minimal tool-only MCP transport. No subscriptions, prompts, sampling or external connections."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
    if "id" not in message:
        return None
    reply = {"jsonrpc": "2.0", "id": message["id"]}
    method = message["method"]
    p = message.get("params", {})
    if not isinstance(p, dict):
        return {**reply, "error": {"code": -32602, "message": "Expected named parameters"}}
    if method == "initialize":
        requested = p.get("protocolVersion")
        supported = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
        result = {"protocolVersion": requested if requested in supported else supported[-1],
                  "capabilities": {"tools": {"listChanged": False}},
                  "serverInfo": {"name": "evani-mesh", "version": __version__}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        if not isinstance(p.get("name"), str) or p["name"] not in INDEX:
            return {**reply, "error": {"code": -32602, "message": "Unknown tool"}}
        try:
            obj = call(p["name"], p.get("arguments", {}))
            result = {"content": [{"type": "text", "text": json.dumps(obj, ensure_ascii=False)}], "isError": False}
        except Exception as exc:
            result = {"content": [{"type": "text", "text": str(exc)[:1500]}], "isError": True}
    else:
        return {**reply, "error": {"code": -32601, "message": "Method not found"}}
    return {**reply, "result": result}


def stdio():
    for line in sys.stdin.buffer:
        try:
            obj = handle(json.loads(line))
        except (ValueError, RecursionError):
            obj = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Invalid JSON"}}
        if obj:
            sys.stdout.buffer.write((json.dumps(obj, separators=(",", ":")) + "\n").encode())
            sys.stdout.buffer.flush()
