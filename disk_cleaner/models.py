"""Locally stored AI models.

Sources:
* Hugging Face cache (``models--org--name`` folders, also datasets/spaces)
* Ollama (models are manifests pointing to shared blobs; deleting goes
  through ``ollama rm`` when available so Ollama stays consistent)
* LM Studio model folders
* Other model caches (Whisper, PyTorch hub, Keras, ...)
* Model files stored elsewhere (.safetensors, .gguf, .pt, .onnx ...)
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess

from .store import Store

HOME = os.path.expanduser("~")


def ollama_roots() -> list[str]:
    roots = []
    env = os.environ.get("OLLAMA_MODELS")
    if env:
        roots.append(env)
    roots += [os.path.join(HOME, ".ollama", "models"), "/usr/share/ollama/.ollama/models",
              "/var/lib/ollama/.ollama/models"]
    out = []
    for r in roots:
        if os.path.isdir(os.path.join(r, "manifests")) and r not in out:
            out.append(r)
    return out


def _manifests(root: str):
    base = os.path.join(root, "manifests")
    for dirpath, _, files in os.walk(base):
        for f in files:
            path = os.path.join(dirpath, f)
            rel = os.path.relpath(path, base).split(os.sep)
            # registry.ollama.ai/library/llama3/8b  ->  llama3:8b
            if len(rel) >= 4:
                registry, namespace, model, tag = rel[0], rel[1], "/".join(rel[2:-1]), rel[-1]
                name = f"{model}:{tag}" if namespace == "library" and registry == "registry.ollama.ai" \
                    else f"{registry}/{namespace}/{model}:{tag}"
            else:
                name = ":".join(rel)
            try:
                with open(path, encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, ValueError):
                continue
            layers = list(data.get("layers") or [])
            if data.get("config"):
                layers.append(data["config"])
            yield name, path, layers


def ollama_models() -> list[dict]:
    models = []
    for root in ollama_roots():
        entries = list(_manifests(root))
        refs: dict[str, int] = {}
        for _, _, layers in entries:
            for layer in layers:
                refs[layer.get("digest", "")] = refs.get(layer.get("digest", ""), 0) + 1
        for name, path, layers in entries:
            size = sum(int(layer.get("size") or 0) for layer in layers)
            unique = sum(int(layer.get("size") or 0) for layer in layers if refs.get(layer.get("digest", "")) == 1)
            models.append({
                "source": "Ollama", "name": name, "path": path, "size": size, "freed_if_deleted": unique,
                "detail": f"{len(layers)} layers" + (" · shares layers with other models" if unique < size else ""),
                "delete": {"kind": "ollama", "id": name, "root": root},
                "mtime": os.path.getmtime(path),
            })
    models.sort(key=lambda m: -m["size"])
    return models


def delete_ollama_model(name: str, root: str) -> str:
    """Remove an Ollama model. Uses the ollama CLI when installed."""
    if root not in ollama_roots():
        raise ValueError("Unknown Ollama folder.")
    if shutil.which("ollama"):
        res = subprocess.run(["ollama", "rm", name], capture_output=True, text=True, timeout=120)
        if res.returncode == 0:
            return "ollama rm"
        # Fall through when the server isn't running and the files are ours.
    entries = list(_manifests(root))
    target = next((e for e in entries if e[0] == name), None)
    if target is None:
        raise ValueError(f"Ollama model {name} not found.")
    keep = {layer.get("digest") for n, _, layers in entries if n != name for layer in layers}
    os.unlink(target[1])
    for layer in target[2]:
        digest = layer.get("digest", "")
        if digest and digest not in keep:
            blob = os.path.join(root, "blobs", digest.replace(":", "-"))
            if os.path.exists(blob):
                os.unlink(blob)
    return "removed files"


def hf_repos(store: Store) -> list[dict]:
    out = []
    for r in store.query(
            "SELECT u.label, u.detail, d.path, d.size, d.newest FROM units u JOIN dirs d ON d.id=u.dir_id "
            "WHERE u.kind='model' AND d.path LIKE '%/huggingface/%' AND u.owner_dir = u.dir_id "
            "AND (u.label LIKE '%/%' OR u.detail IN ('model', 'dataset', 'space'))"):
        snaps = os.path.join(r["path"], "snapshots")
        try:
            revisions = len(os.listdir(snaps))
        except OSError:
            revisions = 0
        kind = r["detail"] or "model"
        out.append({"source": "Hugging Face", "name": r["label"], "path": r["path"], "size": r["size"],
                    "detail": kind + (f" · {revisions} revisions" if revisions > 1 else ""),
                    "mtime": r["newest"], "delete": {"kind": "path", "id": r["path"]}})
    return out


def lmstudio_models(store: Store) -> list[dict]:
    out = []
    for base in (os.path.join(HOME, ".lmstudio", "models"), os.path.join(HOME, ".cache", "lm-studio", "models")):
        top = store.dir_by_path(base)
        if top is None:
            continue
        for pub in store.query("SELECT id, path FROM dirs WHERE parent=?", (top["id"],)):
            for m in store.query("SELECT path, size, newest FROM dirs WHERE parent=?", (pub["id"],)):
                out.append({"source": "LM Studio", "name": os.path.relpath(m["path"], base), "path": m["path"],
                            "size": m["size"], "detail": "", "mtime": m["newest"],
                            "delete": {"kind": "path", "id": m["path"]}})
    return out


def other_caches(store: Store, exclude_paths: list[str]) -> list[dict]:
    out = []
    for r in store.query(
            "SELECT u.label, d.path, d.size, d.newest FROM units u JOIN dirs d ON d.id=u.dir_id "
            "WHERE u.kind='model' AND u.owner_dir = u.dir_id AND u.label NOT LIKE '%/%' ORDER BY d.size DESC"):
        if any(r["path"] == p or r["path"].startswith(p + "/") or p.startswith(r["path"] + "/") for p in exclude_paths):
            continue
        out.append({"source": "Model caches", "name": r["label"], "path": r["path"], "size": r["size"],
                    "detail": "", "mtime": r["newest"], "delete": {"kind": "path", "id": r["path"]}})
    return out


def loose_files(store: Store) -> list[dict]:
    rows = store.query(
        "SELECT d.path || '/' || f.name AS path, f.name, f.disk, f.mtime, f.owner FROM files f "
        "JOIN dirs d ON d.id=f.dir_id WHERE f.category='models' ORDER BY f.disk DESC LIMIT 500")
    out = []
    for r in rows:
        p = r["path"]
        if "/huggingface/" in p or "/.ollama/" in p or "/lm-studio/" in p or "/.lmstudio/" in p:
            continue
        out.append({"source": "Model files elsewhere", "name": r["name"], "path": p, "size": r["disk"],
                    "detail": os.path.dirname(p), "mtime": r["mtime"], "owner": r["owner"],
                    "delete": {"kind": "path", "id": p}})
    return out


def all_models(store: Store) -> dict:
    groups = {
        "Hugging Face": hf_repos(store),
        "Ollama": ollama_models(),
        "LM Studio": lmstudio_models(store),
    }
    listed = [os.path.join(HOME, ".cache", "huggingface"), os.path.join(HOME, ".ollama"),
              os.path.join(HOME, ".lmstudio"), os.path.join(HOME, ".cache", "lm-studio"),
              "/usr/share/ollama", "/var/lib/ollama"]
    # Ollama folders are already listed model by model above.
    listed += [os.path.dirname(os.path.dirname(r)) for r in ollama_roots()]
    groups["Model caches"] = other_caches(store, listed)
    groups["Model files elsewhere"] = loose_files(store)
    total = sum(m["size"] for items in groups.values() for m in items)
    return {"groups": [{"source": k, "items": v, "size": sum(m["size"] for m in v)} for k, v in groups.items()],
            "total": total}
