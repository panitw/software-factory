"""All generated-code execution happens in disposable, restricted containers."""
import os
import subprocess
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

from factory.common import Blocked


@dataclass
class ProcessResult:
    returncode: int
    output: str
    timed_out: bool = False


def docker(args, timeout=20):
    try:
        result = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Blocked("Docker is unavailable or not responding; no host execution fallback") from exc
    if result.returncode:
        raise Blocked(f"Docker operation failed: {result.stderr.strip()[-500:]}")
    return result.stdout.strip()


def image_id(image):
    return docker(["image", "inspect", "--format", "{{.Id}}", image])


def base_args(name, image, mounts, network="none", env=None):
    args = ["run", "--rm", "--pull=never", "--name", name, "--network", network,
            "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--pids-limit=64", "--memory=512m", "--cpus=1", "--user",
            f"{os.getuid() or 65534}:{os.getgid() or 65534}",
            "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m,mode=1777",
            "--ulimit", "fsize=10485760:10485760", "--workdir", "/workspace",
            "-e", "HOME=/tmp", "-e", "PYTHONDONTWRITEBYTECODE=1"]
    for source, target in mounts:
        if "," in str(source):
            raise Blocked("Docker bind paths containing commas are not supported")
        args += ["--mount", f"type=bind,source={Path(source).resolve()},target={target},readonly"]
    for key, value in (env or {}).items():
        args += ["-e", f"{key}={value}"]
    return args + ["-i", image]


def run_container(image, command, mounts, timeout, stdin="", network="none", env=None):
    name = "factory-" + uuid.uuid4().hex
    args = base_args(name, image, mounts, network, env) + command
    try:
        # Establish container identity before starting the timed execution. Killing
        # `docker run` during creation can otherwise race a late daemon create.
        docker(["create", *args[1:]])
        # Spool output to disk, not unbounded process memory; return at most 2 MiB.
        with tempfile.TemporaryFile() as log:
            process = subprocess.Popen(["docker", "start", "--attach", "--interactive", name], stdin=subprocess.PIPE,
                                       stdout=log, stderr=subprocess.STDOUT)
            timed_out = False
            try:
                process.communicate(stdin.encode(), timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                process.kill()
                process.communicate()
            log.seek(0, os.SEEK_END)
            size = log.tell()
            log.seek(0)
            output = log.read(2_000_001).decode("utf-8", errors="replace")
            if size > 2_000_000:
                raise Blocked("Container output exceeded the evidence budget")
            return ProcessResult(124 if timed_out else process.returncode, output, timed_out)
    except OSError as exc:
        raise Blocked("Docker executable is missing") from exc
    finally:
        # A killed docker client does not stop its container.
        try:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            pass
