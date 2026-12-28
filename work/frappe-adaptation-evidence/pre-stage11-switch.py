"""Rebind the synthetic B01 app only, without schema changes. Run in SAURES-CRM-frappe."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys

sys.path.insert(0, str(Path("infra").resolve()))
import b01
import local


def switch(old, new):
    prior = b01.Docker(local.STATE/"b01")
    record = local.read_json(prior.directory/"owner.json")
    if record["kind"]!="b01" or record["image_id"]!=old or record["stage"]!="ready":
        local.refuse("Expected the exact synthetic B01")
    services = prior.ownership(record)["container"]
    original = {x["Config"]["Labels"]["com.docker.compose.service"]:x for x in services}
    db = ("db","redis-cache","redis-queue")
    if (set(original)!=set(db).union(b01.SERVICES) or len(services)!=8
            or any(x["State"]["Running"]!=(name in db) for name,x in original.items())
            or any(original[s]["Image"]!=old for s in b01.SERVICES)):
        local.refuse("Only B01 with app stopped and data services active")
    local.port_free(b01.PORT)
    if prior.image(new)["Id"] != new:
        local.refuse("Available image ID differs")
    engine = b01.Docker(local.STATE/("b01-"+new[7:19]))
    folder = engine.directory
    folder.mkdir(mode=0o700)
    for f in ("admin","server.crt","server.key"):
        shutil.copyfile(local.checked(prior.directory/f), folder/f)
    updated = dict(record, image_id=new)
    lock = {"app_id":new}
    local.save_new(folder/"owner.json",dict(updated, stage="provisioning"))
    check = b01.CHECK + "\nfrappe=ops.connect()\nfrappe.clear_cache()\nfrappe.destroy()\n"
    engine.compose(updated,lock,"run","--rm","-T","--no-deps","--entrypoint",
                   "/home/frappe/frappe-bench/env/bin/python","ops","-",payload=check.encode(),timeout=240)
    print("Profile verified, cache cleared",flush=True)
    engine.compose(updated,lock,"up","-d","--no-build","--pull","never",*b01.SERVICES,timeout=240)
    ids = b01.verify_inventory(engine.ownership(updated),updated)
    if any(ids[s]!=original[s]["Id"] for s in db):
        local.refuse("Database or Redis was replaced")
    local.mark_ready(folder/"owner.json",updated)
    os.rename(prior.directory/"owner.json",prior.directory/"previous.json")
    print(json.dumps(dict(project=record["project"],old=old,image=new,containers=ids)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old",required=True)
    parser.add_argument("--image",required=True)
    args = parser.parse_args()
    if args.old==args.image or not all(re.fullmatch("sha256:[a-f0-9]{64}",x) for x in (args.old,args.image)):
        parser.error("Use two distinct immutable image IDs")
    os.umask(0o077)
    with local.operation_lock():
        switch(args.old,args.image)
