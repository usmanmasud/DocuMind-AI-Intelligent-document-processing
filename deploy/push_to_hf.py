"""Publish DocuMind AI to a free Hugging Face Space, or update an existing one.

    pip install huggingface_hub
    python deploy/push_to_hf.py                 # asks for your Hugging Face token the first time

What it does:
  * creates the Space <you>/documind (Docker) if it doesn't exist,
  * stores its settings: an API key that protects your data, and your token plus the name of a private
    dataset (<you>/documind-data) where DocuMind saves documents so they survive restarts,
  * uploads the app. Hugging Face then builds and starts it (about 5 to 10 minutes the first time).

Run it again after changing the code to deploy the update; the API key and saved data are kept.
"""

from __future__ import annotations

import argparse
import getpass
import os
import re
import secrets
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INCLUDE = ["Dockerfile", "requirements.txt", "run.py", "documind", "samples"]
SKIP_PARTS = {"__pycache__", ".pytest_cache"}
TEXT_SUFFIXES = {"", ".py", ".txt", ".md", ".html", ".js", ".css", ".csv", ".json", ".sh", ".yml", ".yaml"}


def upload_content(path: Path) -> bytes | str:
    """Text files are sent with Linux line endings (a Windows checkout may have converted them)."""
    if path.suffix.lower() in TEXT_SUFFIXES:
        return path.read_bytes().replace(b"\r\n", b"\n")
    return str(path)

SPACE_README = """---
title: DocuMind AI
emoji: 📄
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 8000
pinned: false
short_description: Read, extract, validate, classify, compare and route documents
---

# DocuMind AI

Intelligent document processing: upload invoices, contracts, claims, statements and receipts, and DocuMind
extracts the key fields, checks them, flags problems and routes each document to the right team queue.
Runs entirely on free, offline components (rule engine + Tesseract OCR).

The app asks for an API key on first visit.
"""


def space_url(space_id: str) -> str:
    return "https://" + re.sub(r"[^a-z0-9]+", "-", space_id.lower().replace("/", "-")).strip("-") + ".hf.space"


def files_to_upload() -> list[tuple[str, Path]]:
    out = []
    for name in INCLUDE:
        path = ROOT / name
        if path.is_file():
            out.append((name, path))
            continue
        for f in sorted(path.rglob("*")):
            if f.is_file() and not SKIP_PARTS.intersection(f.parts) and f.suffix != ".pyc":
                out.append((f.relative_to(ROOT).as_posix(), f))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--space", help="Space name, e.g. yourname/documind (default: <you>/documind)")
    ap.add_argument("--dataset", help="private dataset for saved data (default: <you>/documind-data)")
    ap.add_argument("--token", help="Hugging Face token with write access (default: HF_TOKEN or a prompt)")
    ap.add_argument("--api-key", help="set this API key instead of keeping/generating one")
    ap.add_argument("--new-api-key", action="store_true", help="generate a fresh API key")
    ap.add_argument("--private", action="store_true",
                    help="make the Space private (then only you, logged in to Hugging Face, can open it)")
    args = ap.parse_args(argv)

    try:
        from huggingface_hub import CommitOperationAdd, CommitOperationDelete, HfApi
    except ImportError:
        print("Install the Hugging Face library first:  pip install huggingface_hub", file=sys.stderr)
        return 1

    token = args.token or os.environ.get("HF_TOKEN") or ""
    if not token:
        print("Create a token at https://huggingface.co/settings/tokens (type: Write) and paste it here.")
        token = getpass.getpass("Hugging Face token (hidden): ").strip()
    if not token:
        print("No token given.", file=sys.stderr)
        return 1

    api = HfApi(token=token)
    user = None
    for attempt in range(1, 4):
        try:
            user = api.whoami()["name"]
            break
        except Exception as exc:
            text = str(exc)
            if "401" in text or "Invalid user token" in text:
                print("Hugging Face rejected the token. Create a new one of type Write and try again.",
                      file=sys.stderr)
                return 1
            print(f"Could not reach huggingface.co (attempt {attempt}/3): {text.splitlines()[0][:150]}",
                  file=sys.stderr)
            if attempt < 3:
                time.sleep(5)
    if user is None:
        print("\nCheck your internet connection: open https://huggingface.co in a browser. If you use a VPN,"
              "\nproxy or a firewall/antivirus that blocks Python, turn it off or allow Python, then run"
              "\nthis script again.", file=sys.stderr)
        return 1
    space = args.space or f"{user}/documind"
    dataset = args.dataset or f"{user}/documind-data"

    is_new = not api.repo_exists(space, repo_type="space")
    print(f"{'Creating' if is_new else 'Updating'} Space {space} ...")
    api.create_repo(space, repo_type="space", space_sdk="docker", private=args.private, exist_ok=True)
    api.create_repo(dataset, repo_type="dataset", private=True, exist_ok=True)

    api_key = args.api_key or (secrets.token_hex(16) if (is_new or args.new_api_key) else None)
    if api_key:
        api.add_space_secret(space, "DOCUMIND_API_KEY", api_key, description="Key users enter to open DocuMind")
    api.add_space_secret(space, "DOCUMIND_HF_TOKEN", token, description="Lets DocuMind save data to the dataset")
    api.add_space_variable(space, "DOCUMIND_HF_DATASET", dataset)
    api.add_space_variable(space, "DOCUMIND_ENGINE", "rules")

    local = files_to_upload()
    names = {n for n, _ in local} | {"README.md"}
    ops = [CommitOperationAdd(n, upload_content(p)) for n, p in local]
    ops.append(CommitOperationAdd("README.md", SPACE_README.encode("utf-8")))
    stale = [f for f in api.list_repo_files(space, repo_type="space") if f not in names and f != ".gitattributes"]
    ops += [CommitOperationDelete(f) for f in stale]
    print(f"Uploading {len(local)} files{f', removing {len(stale)} old ones' if stale else ''} ...")
    api.create_commit(space, ops, repo_type="space", commit_message="Deploy DocuMind AI")

    print(f"""
Done. Hugging Face is now building DocuMind (5 to 10 minutes the first time).

  App address : {space_url(space)}
  Build logs  : https://huggingface.co/spaces/{space}  (the "Logs" button)
  Saved data  : https://huggingface.co/datasets/{dataset}  (private)""")
    if api_key:
        print(f"  API key     : {api_key}   <- write this down; enter it when the app asks")
    else:
        print("  API key     : unchanged (use --new-api-key to replace it)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
