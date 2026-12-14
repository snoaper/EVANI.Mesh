"""Compare every runtime and weight pin against upstream metadata, plus the two source tarballs.

No model weights are fetched. Run with Python 3.12 from a reviewed working tree.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT / "plugins/evani-mesh/backend"))
from emesh.setup_gpu import PINS, fetch


def metadata(url):
    with urllib.request.urlopen(url,timeout=60) as response:
        return json.load(response)


def compare(label, expected, actual):
    for name, spec in expected.items():
        if actual.get(name) != spec:
            raise ValueError(f"{label} mismatch: {name}")
    print(f"Verified {len(expected)} {label} pins.")


def check():
    info = metadata(f'https://api.github.com/repos/{PINS["repository"]}/releases/tags/{PINS["release"]}')
    runtimes = {f["name"]: {"sha256":str(f.get("digest")).removeprefix("sha256:"), "size":f["size"]}
                for f in info["assets"]}
    compare("runtime", PINS["runtimes"], runtimes)
    repo, rev = PINS["weights_repo"], PINS["weights_commit"]
    model = metadata(f"https://huggingface.co/api/models/{repo}/revision/{rev}?blobs=true")
    if model["sha"] != rev:
        raise ValueError("Unexpected model revision.")
    weights = {f["rfilename"]:{"sha256":f["lfs"]["sha256"], "size":f["size"]}
               for f in model["siblings"] if f["rfilename"].endswith(".gguf")}
    compare("GGUF", PINS["weights"], weights)
    with tempfile.TemporaryDirectory() as tmp:
        for repo, rev in (("trellis.cpp", PINS["source_commit"]), ("ggml", PINS["ggml_commit"])):
            p = fetch(f"https://codeload.github.com/pwilkin/{repo}/tar.gz/{rev}",
                      Path(tmp) / (repo + ".tar.gz"), PINS["sources"][repo])
            with tarfile.open(p, "r:gz") as t:
                entries = t.getnames()
                if not all(name.startswith(repo+"-"+rev) for name in entries):
                    raise ValueError("Source archive revision mismatch.")
                if f"{repo}-{rev}/CMakeLists.txt" not in entries:
                    raise ValueError("Source build inputs are missing.")
                if repo == "ggml" and not any("ggml-metal" in n for n in entries):
                    raise ValueError("No Metal source in ggml.")
            print(f"Verified {repo} source package and build inputs.")


if __name__ == "__main__":
    check()
