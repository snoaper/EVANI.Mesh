#!/usr/bin/env python3
"""Evani Mesh for Codex. Run with uv run --no-project --python 3.12 python -I evani.py open."""
import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent / "backend"))
from emesh import client, config, setup_gpu, tools


def main():
    parser = argparse.ArgumentParser(description="Manage Evani Mesh locally.")
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("mcp", "status", "stop", "prepare", "verify", "setup-pose", "tools"):
        sub.add_parser(name)
    open_view=sub.add_parser("open")
    open_view.add_argument("--id")
    open_view.add_argument("--view",choices=["viewer","templates","motion","mix","rig"])
    open_view.add_argument("--clip")
    smoke = sub.add_parser("smoke", help="Run the real local pipeline on Scout and check the output")
    smoke.add_argument("--gpu", action="store_true", help="Generate from the bundled PNG instead of importing the GLB")
    smoke.add_argument("--rig", action="store_true", help="Also exercise Blender and check the animated GLB and FBX")
    smoke.add_argument("--engine", choices=["auto", "gguf", "existing"], default="auto")
    for action in ("setup", "doctor"):
        p = sub.add_parser(action)
        p.add_argument("--backend", choices=["auto", "cuda", "cuda12", "vulkan", "rocm", "metal"], default="auto")
        p.add_argument("--precision", choices=["q4", "q8", "f16"], default="q8")
        if action == "setup":
            p.add_argument("--runtime-only", action="store_true", help="Check the CLI without downloading model weights")
    sub.add_parser("use-existing", help="Use a trusted, complete EVANI.Mesh installation").add_argument("folder")
    sub.add_parser("engine").add_argument("key", choices=["gguf", "existing"])
    sub.add_parser("blender").add_argument("executable")
    sub.add_parser("library").add_argument("folder")
    p = sub.add_parser("tool")
    p.add_argument("name", choices=list(tools.INDEX))
    p.add_argument("arguments", nargs="?", default="{}", help="JSON object or - for stdin")
    args = parser.parse_args()
    action = args.action
    if action == "mcp":
        tools.stdio()
        return
    if action == "open":
        return tools.call("evani_open",{k:v for k,v in vars(args).items() if k!="action" and v})
    if action == "smoke":
        from emesh.smoke import test_workspace
        return test_workspace(args.gpu, args.rig, args.engine)
    if action == "stop":
        return client.stop()
    if action == "status":
        return client.status()
    if action == "prepare":
        with client.lock("startup"):
            return {"python": str(client.prepare_runtime())}
    if action == "doctor":
        return {**client.status(), "plan": setup_gpu.plan(args.backend, args.precision)}
    if action in ("setup", "setup-pose"):
        with client.lock("setup", seconds=2):
            if action == "setup-pose":
                return {"pose": str(setup_gpu.install_pose())}
            return setup_gpu.setup(args.backend, args.precision, args.runtime_only)
    if action == "verify":
        return setup_gpu.verify_setup()
    if action == "use-existing":
        config.use_existing(args.folder)
    elif action == "blender":
        source = Path(args.executable).expanduser().resolve()
        if not source.is_file():
            raise ValueError("Supply the full path to the Blender executable.")
        config.configure(blender=str(source))
    elif action == "library":
        folder = Path(args.folder).expanduser().resolve()
        if not (folder / "manifest.json").is_file():
            raise ValueError("The clip folder needs manifest.json.")
        config.configure(library=str(folder))
    elif action == "engine":
        if args.key not in config.load().available():
            raise ValueError("Configure this engine first.")
        config.configure(engine=args.key)
    elif action == "tools":
        return tools.TOOLS
    elif action == "tool":
        data = sys.stdin.read() if args.arguments == "-" else args.arguments
        return tools.call(args.name, json.loads(data))
    return client.status()


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["_serve"]:
            from emesh.server import serve
            with client.lock("workspace", seconds=0):
                serve()
        else:
            result = main()
            if result is not None:
                print(json.dumps(result, indent=2))
    except Exception as exc:
        print(f"Evani Mesh: {exc}", file=sys.stderr)
        sys.exit(1)
