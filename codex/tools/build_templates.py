"""Build the offline biped collection from the two verified CC0 releases and Scout.

Use the Unreal-Godot/UAL1.glb and UAL2.glb in-place versions. This tool reads
only the public inputs below. It never scans the operator's animation library.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
PLUGIN=ROOT/"plugins/evani-mesh"
sys.path.insert(0,str(PLUGIN/"backend"))
from emesh.biped import Biped
from emesh.motion import Rig

DIGESTS=[
    "d1cb4537efa4c06a953ca951e5935062f88c2580ac68e45045592d587bddb43d",
    "ad3ae049c7d3d4846133b59dba6218fdabebe05d3aec646caef6665f6c540684",
]


def readable(label):
    label=re.sub(r"(?<=[a-z])(?=[A-Z])"," ",label.replace("_"," "))
    for token,value in (("Loop",""),("Fwd","forward"),("Bwd","backward"),("L","left"),("R","right"),
                        ("Rec","recovery"),("OH","overhead"),("1m","1 m"),("2m","2 m")):
        label=re.sub(r"\b"+token+r"\b",value,label)
    label=re.sub(r"(?<=[a-z])(?=\d)"," ",label)
    return " ".join(label.split()).capitalize()


def category(label):
    if re.match("Walk|Run|Sprint|Jog_|Turn|StepUp",label):return "Locomotion"
    if re.match("Zombie|Monster|Spell",label):return "Fantasy"
    if re.match("Climb|Wall|GetOff|SafetyVault|Roll|Dodge|Slide|Kip|BackFlip|Jump|Ninja|DoubleJump|JogToFlip|Swim",label):return "Agility"
    if re.match("Farm|Fish|Counter|Mining|Tree|Fix|Pick|Push|Chest|Driving|Interact",label):return "Activities"
    if re.match("Idle|Crouch|Crawl|Sitting|Lay|GroundSit",label):return "Poses"
    if re.match("Kick|Punch|Melee|Death|Hit|LiftAir|Shield",label):return "Action"
    return "Gestures"


def build(inputs,destination):
    directory=Path(destination)
    directory.mkdir(exist_ok=True,parents=True)
    records,arrays=[],{}
    for pack,path in enumerate([PLUGIN/"assets/scout-motion.glb",*inputs]):
        if pack and hashlib.sha256(path.read_bytes()).hexdigest()!=DIGESTS[pack-1]:
            raise ValueError(f"Unverified UAL{pack} source. See docs/templates.md.")
        b=Biped(Rig(path))
        for index,c in enumerate(b.rig.clips):
            raw=c["name"]
            # Use motion-only templates. Skip calibration and prop-specific sets.
            if re.search(r"Tpose|Pistol|Sword|Bow_|Rifle|Gun|Knife|Weapon|Aim_|Shoot",raw,re.I):continue
            key=f"q{pack}-{index:03d}" if pack else f"evani-{index}"
            data=b.capture(index)
            label=readable(raw) if pack else raw
            record=dict(key=key,name=label,category=category(raw),
                        source="Quaternius" if pack else "Evani",seconds=round(float(data["duration"]),4),
                        loop="Loop" in raw or raw in ("Idle","Walk","Wave"),tags=raw.replace("_"," "))
            records.append(record)
            for attr,values in data.items():arrays[key+"_"+attr]=values
    (directory/"catalog.json").write_text(json.dumps(records,indent=2,ensure_ascii=False)+"\n",encoding="utf-8",newline="\n")
    np.savez_compressed(directory/"bipeds.npz",**arrays)
    print("Bundled",len(records),"motions.",(directory/"bipeds.npz").stat().st_size,"bytes.")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("inputs",nargs=2,type=Path,metavar="GLB")
    p.add_argument("--out",type=Path,default=PLUGIN/"assets/templates")
    args=p.parse_args()
    build(args.inputs,args.out)
