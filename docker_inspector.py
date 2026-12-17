#!/usr/bin/env python3
"""
Standalone Docker filesystem inspector.

Requirements:
    - Python 3.10+ on your host
    - Docker Desktop / Docker Engine running
    - Docker CLI available in PATH
    - Target container already running
    - Python 3 installed inside the target container

Usage:
    python docker_inspector.py
    python docker_inspector.py --container <container_name_or_id>
    python docker_inspector.py --path /home/user --path /tmp
    python docker_inspector.py --max-bytes 8192
"""

import argparse
import json
import subprocess
import sys
from datetime import datetime


def run_docker(container: str, command: list[str]) -> subprocess.CompletedProcess:
    """Run a command inside an already-running Docker container."""
    return subprocess.run(
        ["docker", "exec", container, *command],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def inspect_container_files(
    container: str, roots: list[str], max_bytes: int, stage: str
) -> dict[str, str | None]:
    """Print files and their contents, returning path -> SHA-256."""
    # This script runs INSIDE the Docker container.
    container_script = """
import hashlib
import json
import os
import sys

max_bytes = int(sys.argv[-1])
roots = sys.argv[1:-1]

for root in roots:
    if not os.path.exists(root):
        print(f"WARNING: Path does not exist: {root}", file=sys.stderr)
        continue

    for folder, dirs, files in os.walk(root):
        dirs.sort()
        files.sort()

        for filename in files:
            path = os.path.join(folder, filename)
            try:
                with open(path, "rb") as f:
                    content = f.read()

                record = {
                    "path": path,
                    "size": len(content),
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "is_binary": b"\\\\x00" in content[:4096],
                    "preview": content[:max_bytes].decode(
                        "utf-8", errors="replace"
                    ),
                }
                print(json.dumps(record))
            except Exception as exc:
                print(json.dumps({
                    "path": path,
                    "error": str(exc),
                    "sha256": None
                }))
"""

    result = run_docker(
        container,
        ["python3", "-c", container_script, *roots, str(max_bytes)],
    )

    if result.returncode != 0:
        raise RuntimeError(
            "Could not inspect files inside the container.\n"
            f"Docker stderr: {result.stderr.strip()}\n"
            "Check that Python 3 is installed in the container and that "
            "the requested directories exist."
        )

    print("\n" + "=" * 76)
    print(f"{stage} — {datetime.now().astimezone().isoformat(timespec='seconds')}")
    print("=" * 76)

    snapshot: dict[str, str | None] = {}
    records = []

    for line in result.stdout.splitlines():
        if line.strip():
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                print("Could not parse container output:", line)

    if not records:
        print("No files found under the selected directories.")

    for record in records:
        path = record["path"]
        snapshot[path] = record.get("sha256")

        print("\n" + "-" * 76)
        print(f"FILE: {path}")

        if record.get("error"):
            print("Could not read file:", record["error"])
            continue

        print(f"SIZE: {record['size']} bytes")
        print(f"SHA256: {record['sha256']}")

        if record["is_binary"]:
            print("CONTENT: Binary file detected; text preview not displayed.")
        else:
            print("CONTENT:")
            print(record["preview"] if record["preview"] else "[Empty file]")

        if record["size"] > max_bytes:
            print(
                f"[Only the first {max_bytes} bytes are displayed. "
                "The SHA-256 hash covers the complete file.]"
            )

    print("\n" + "=" * 76)
    print(f"Inspection complete: {len(records)} file(s) found.")
    print("=" * 76)
    return snapshot


def compare_snapshots(
    before: dict[str, str | None], after: dict[str, str | None]
) -> None:
    """Print files created, deleted, or changed between inspections."""
    before_paths = set(before)
    after_paths = set(after)

    created = sorted(after_paths - before_paths)
    deleted = sorted(before_paths - after_paths)
    modified = sorted(
        path for path in before_paths & after_paths
        if before[path] is not None
        and after[path] is not None
        and before[path] != after[path]
    )
    unreadable = sorted(
        path for path in before_paths & after_paths
        if before[path] is None or after[path] is None
    )

    print("\n" + "=" * 76)
    print("BEFORE / AFTER COMPARISON")
    print("=" * 76)

    for label, paths in (
        ("CREATED", created),
        ("DELETED", deleted),
        ("MODIFIED (file contents changed)", modified),
        ("UNREADABLE (could not compare reliably)", unreadable),
    ):
        print(f"\n{label}: {len(paths)}")
        for path in paths:
            print(f"  - {path}")
        if not paths:
            print("  None")

    if not created and not deleted and not modified and not unreadable:
        print("\nNo file creation, deletion, or content changes detected.")

    print(
        "\nNote: This compares file presence and content. It does not detect "
        "permission, ownership, or timestamp changes."
    )


def select_container(requested: str | None) -> str:
    """Validate a requested container or let the user select a running one."""
    if requested:
        result = subprocess.run(
            ["docker", "inspect", "-f", "{{.State.Running}}", requested],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0 or result.stdout.strip().lower() != "true":
            raise RuntimeError(
                f"Container '{requested}' was not found or is not running."
            )
        return requested

    result = subprocess.run(
        ["docker", "ps", "--format", "{{.ID}}\t{{.Names}}\t{{.Image}}"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "Could not execute docker ps.")

    containers = [line for line in result.stdout.splitlines() if line.strip()]
    if not containers:
        raise RuntimeError(
            "No running Docker containers found. Start your container first."
        )

    print("\nRunning Docker containers:")
    for index, row in enumerate(containers, start=1):
        print(f"  {index}. {row}")

    while True:
        choice = input("\nEnter the number of the container to inspect: ").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(containers):
            return containers[int(choice) - 1].split("\t", 1)[0]
        print("Invalid selection. Please try again.")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Inspect a running Docker container before and after a task."
    )
    parser.add_argument(
        "--container",
        help="Container name or ID. If omitted, select from running containers.",
    )
    parser.add_argument(
        "--path",
        action="append",
        dest="paths",
        help="Directory inside the container to inspect. Repeat for multiple paths. "
             "Default: /home/user",
    )
    parser.add_argument(
        "--max-bytes",
        type=int,
        default=4096,
        help="Maximum number of bytes printed per text file (default: 4096).",
    )
    args = parser.parse_args()

    if args.max_bytes < 1:
        parser.error("--max-bytes must be greater than zero")

    roots = args.paths or ["/home/user"]

    try:
        container = select_container(args.container)
        print(f"\nSelected container: {container}")
        print(f"Directories to inspect: {', '.join(roots)}")

        version = run_docker(container, ["python3", "--version"])
        if version.returncode != 0:
            raise RuntimeError(
                "Python 3 was not found inside this container. "
                "This inspector uses Python 3 inside Docker to list files "
                "and calculate hashes."
            )
        print("Container:", version.stdout.strip() or version.stderr.strip())

        before = inspect_container_files(
            container, roots, args.max_bytes, "BEFORE YOUR TASK"
        )

        input(
            "\nNow execute your LLM task separately. When it has finished, "
            "return here and press ENTER to inspect the container again..."
        )

        after = inspect_container_files(
            container, roots, args.max_bytes, "AFTER YOUR TASK"
        )
        compare_snapshots(before, after)

    except KeyboardInterrupt:
        print("\nInspection cancelled.")
        return 130
    except Exception as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
