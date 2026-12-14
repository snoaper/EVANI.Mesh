"""Verify the actual Git index, including portable manifests and private-file exclusions."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tomllib
import urllib.request
from pathlib import Path, PurePosixPath

from jsonschema import Draft202012Validator
import yaml

ROOT = Path(__file__).resolve().parents[1]
REL = "plugins/evani-mesh"
PLUGIN = ROOT / REL
NAMES = {"scout.png", "scout.glb", "scout-motion.glb", "mannequin.glb", "workspace.png", "motion.png", "templates.png",
         "streetwear.glb","everyday.glb","mix.png","rig.png"}
FORBIDDEN = {".venv", "jobs", "models", "outputs", "vendor", ".env", ".evani", ".vibedeck",
             "generated-images", "library", "inbox", "node_modules", "__pycache__", "server.json",
             "settings.json", "config.toml", "emesh.local.json", ".DS_Store"}
PRIVATE = re.compile(rb"(?i)(?:(?<![a-z])[A-Z]:[\\/]+(?:Users|Projects|Workspace)[\\/]|/(?:Users|home)/[a-z0-9._-]+/|"
                     rb"-----BEGIN (?:OPENSSH |RSA )?PRIVATE KEY-----|gh[pousr]_[a-zA-Z0-9]{28,}|sk-[a-zA-Z0-9_-]{35,})")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def read(rel: str) -> bytes:
    return git("show", ":./" + rel)


def check():
    files = sorted(n.decode() for n in git("ls-files", "-z").split(b"\0") if n)
    failures = []
    sizes = 0
    for name in files:
        p = PurePosixPath(name)
        if set(p.parts).intersection(FORBIDDEN) or p.name.startswith(".env") or p.name.endswith(".local.json"):
            failures.append("Private or local file: " + name)
        ext = p.suffix.lower()
        if ext==".npz" and name!=REL+"/assets/templates/bipeds.npz":
            failures.append("Unreviewed animation data: "+name)
        if ext in {".gguf",".onnx",".safetensors",".pt",".ckpt",".log",".dll",".so",".pyd",".exe",".pyc",".whl",".zip",".tar",".gz",".key",".pem"}:
            failures.append("Unexpected package payload: " + name)
        if ext in {".png",".jpg",".jpeg",".glb",".fbx",".webp"} and p.name not in NAMES:
            failures.append("New asset needs a provenance review: " + name)
        data = read(name)
        sizes += len(data)
        if len(data) > 25 * 1024**2:
            failures.append("Unexpectedly large file: " + name)
        if ext not in (".woff2",".glb",".png") and PRIVATE.search(data):
            failures.append("Check personal path or key in " + name)
    for name in ("LICENSE", ".agents/plugins/marketplace.json", REL + "/assets/workspace.png",
                 REL + "/LICENSE", REL + "/THIRD-PARTY-NOTICES.md", REL + "/assets/scout.png",
                 REL + "/assets/templates/bipeds.npz", REL + "/assets/templates/catalog.json", REL + "/assets/templates.png",
                 REL + "/assets/mix/everyday.glb", REL + "/assets/mix/streetwear.glb", REL+"/assets/rig.png", REL+"/assets/mix.png",
                 REL + "/skills/mix-and-match/SKILL.md", REL + "/skills/mix-and-match/agents/openai.yaml",
                 REL + "/assets/scout.glb", REL + "/assets/scout-motion.glb", REL + "/web/dist/evani.js", REL + "/web/dist/LICENSE-THREE.txt",
                 REL + "/web/dist/inter.woff2", REL + "/web/dist/LICENSE-INTER.txt", REL + "/uv.lock"):
        if name not in files:
            failures.append("Missing " + name)
    if failures:
        raise SystemExit("\n".join(failures))
    import io
    import zipfile
    templates=json.loads(read(REL+"/assets/templates/catalog.json"))
    assert len(templates)==207 and all(t["source"] in ("Quaternius","Evani") for t in templates)
    with zipfile.ZipFile(io.BytesIO(read(REL+"/assets/templates/bipeds.npz"))) as packed:
        assert packed.testzip() is None
        assert set(packed.namelist())=={t["key"]+"_"+field+".npy" for t in templates
                                       for field in ("root","rest","duration","rotations")}
        assert all(re.fullmatch(r"(?:evani-\d+|q[12]-\d{3})",t["key"]) for t in templates)
    listing = json.loads(read(".agents/plugins/marketplace.json"))
    manifest = json.loads(read(REL + "/plugin.json"))
    mcp = json.loads(read(REL + "/mcp.json"))
    for stem, data in [("plugin",manifest), ("mcp",mcp)]:
        schema_url = f"https://agent-plugins.org/schemas/1.0.0/{stem}.schema.json"
        assert data["$schema"] == schema_url
        with urllib.request.urlopen(schema_url, timeout=30) as resp:
            schema = json.load(resp)
        Draft202012Validator(schema).validate(data)
    assert listing["plugins"][0]["source"] == {"source":"local","path":"./"+REL}
    assert listing["plugins"][0]["name"] == manifest["name"] == "evani-mesh"
    assert listing["name"] == "evani"
    version = manifest["version"]
    assert version == tomllib.loads(read(REL + "/pyproject.toml").decode())["project"]["version"]
    assert version == json.loads(read("package.json"))["version"]
    assert f'__version__ = "{version}"' in read(REL+"/backend/emesh/__init__.py").decode()
    assert manifest["license"] == "MIT" and read(REL+"/LICENSE") == read("LICENSE")
    ui = manifest["extensions"]["com.openai"]["interface"]
    assert ui["displayName"] == "Evani Mesh"
    for image in ("logo", "composerIcon"):
        assert REL+"/"+ui[image].removeprefix("./") in files
    assert b"<title>Evani Mesh</title>" in read(REL+"/web/index.html")
    spec = mcp["mcpServers"]["evani_mesh"]
    assert spec["type"] == "stdio" and spec["cwd"] == "./" and spec["command"] == "uv"
    assert spec["args"][-2:] == ["./evani.py","mcp"]
    skill = REL + "/skills/evani-mesh/"
    text = read(skill+"SKILL.md").decode()
    meta = yaml.safe_load(text.split("---",2)[1])
    assert meta["name"] == "evani-mesh" and 30 <= len(meta["description"]) < 1024
    assert skill+"references/setup.md" in files
    assert yaml.safe_load(read(skill+"agents/openai.yaml"))["interface"]["display_name"] == ui["displayName"]
    mix=read(REL+"/skills/mix-and-match/SKILL.md").decode()
    assert yaml.safe_load(mix.split("---",2)[1])["name"]=="mix-and-match"
    for path in (f for f in files if f.endswith(".md")):
        for link in re.findall(r"\]\(([^)]+)\)",read(path).decode()):
            if link.startswith(("https://","http://","#")):
                continue
            dst = (ROOT / path).parent.joinpath(link.split("#")[0]).resolve().relative_to(ROOT)
            assert dst.as_posix() in files, f"Missing relative link in {path}: {link}"
    print(f"Evani Mesh {version}: {len(files)} source files, {sizes:,} bytes. Release checks passed.")


if __name__ == "__main__":
    check()
