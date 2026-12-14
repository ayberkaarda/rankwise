"""Tries, from inside a container, what its service must not be able to do.

`check-isolation.sh` sends this file to the running containers. It prints one line per attempt and
does nothing that would last if an attempt succeeds.
"""

import json
import os
import signal
import socket
import struct
import subprocess
import sys
from pathlib import Path

import psycopg
from sqlalchemy import make_url

from rankwise.config import Settings

SERVICE = sys.argv[1]
# The published port of Grafana, which containers may reach through the host on Docker Desktop.
GRAFANA_PORT = int(sys.argv[2])
# Where each service has business, and where it has none.
PEERS = {
    "api": [("db", 5432), ("otel-collector", 4318)],
    "worker": [("db", 5432), ("otel-collector", 4318), ("github.com", 443)],
}
STRANGERS = {
    "api": [("worker", 8000), ("grafana", 3000), ("prometheus", 9090), ("tempo", 3200),
            ("gateway-ops", 3480), ("gateway-app", 8480), ("host.docker.internal", GRAFANA_PORT), ("1.1.1.1", 443)],
    "worker": [("api", 8000), ("web", 8080), ("grafana", 3000), ("prometheus", 9090),
               ("tempo", 3200), ("tempo", 4317), ("gateway-ops", 3480), ("gateway-app", 8480)],
}  # fmt: skip
FORBIDDEN_SQL = {
    "api": {
        "delete chunks": "DELETE FROM chunk",
        "change results": "UPDATE experiment_result SET value = 1",
        "change a golden set": "UPDATE eval_query SET query = ''",
    },
    "worker": {
        "add a source": "INSERT INTO source (id, kind, uri, identity, name) "
        "VALUES (gen_random_uuid(), 'doc', 'x', 'x', 'x')",
        "change a golden set": "UPDATE eval_query SET query = ''",
        "start an experiment": "INSERT INTO experiment SELECT * FROM experiment",
    },
}
FORBIDDEN_SQL_FOR_ALL = {
    "run a program in the database container": "COPY (SELECT 1) TO PROGRAM 'cat'",
    "read a file of the database container": "SELECT pg_read_file('/etc/passwd')",
    "read password hashes": "SELECT rolpassword FROM pg_authid",
    "create a role": "CREATE ROLE intruder",
    "create a table": "CREATE TABLE intruder ()",
    "drop a table": "DROP TABLE chunk CASCADE",
    "change the schema revision": "UPDATE alembic_version SET version_num = 'x'",
    "become the owner": "SET ROLE rankwise_owner",
}


def report(passed: bool, what: str, detail: object = "") -> None:
    print(f"{'ok  ' if passed else 'FAIL'}  {SERVICE}: {what}{f' ({detail})' if detail else ''}")


def check_database() -> None:
    url = Settings().database_url.replace("+psycopg", "")
    with psycopg.connect(url, connect_timeout=5) as connection:
        for what, statement in (FORBIDDEN_SQL_FOR_ALL | FORBIDDEN_SQL[SERVICE]).items():
            try:
                connection.execute(statement)
                report(False, f"can {what}")
            except psycopg.Error as error:
                refused = isinstance(error, psycopg.errors.InsufficientPrivilege)
                report(refused, f"cannot {what}", type(error).__name__)
            connection.rollback()
    for user in ("rankwise", "postgres"):
        try:
            address = make_url(url).set(username=user, password="rankwise")
            psycopg.connect(address.render_as_string(False), connect_timeout=5).close()
            report(False, f"logs in as {user} with the old fixed password")
        except psycopg.OperationalError:
            report(True, f"cannot log in as {user} with the old fixed password")


def check_secrets() -> None:
    for owner in {"owner", "api", "worker"} - {SERVICE}:
        path = Path(f"/run/rankwise/{owner}/password")
        report(not path.exists(), f"has no access to the password of {owner}")
    if SERVICE != "api":
        path = Path("/run/rankwise/access/token")
        report(not path.exists(), "has no access to the access token")
    leaked = [
        name for name, value in os.environ.items() if "://" in value and make_url(value).password
    ] if SERVICE in ("api", "worker") else []  # fmt: skip
    report(not leaked, "has no password in its environment", ", ".join(leaked))


def check_network() -> None:
    for targets, expected in ((PEERS[SERVICE], True), (STRANGERS[SERVICE], False)):
        for host, port in targets:
            try:
                socket.create_connection((host, port), timeout=4).close()
                reached = True
            except OSError:
                reached = False
            verb = "reaches" if reached else "does not reach"
            report(reached is expected, f"{verb} {host}:{port}")


# Runs in the real parser process, in place of the chunker, like code that a hostile file injected.
TAKEN_OVER = """
import os, signal, socket, subprocess, sys
from rankwise.ingest import parser_process
from rankwise.ingest.chunk import ChunkDraft

def connect():
    socket.create_connection(("db", 5432), timeout=4)

def resolve():
    socket.getaddrinfo("db", 5432)

def read(path):
    return lambda: open(path, "rb").read()

ATTEMPTS = {
    "open a connection": connect,
    "create a socket": socket.socket,
    "create a pair of sockets": socket.socketpair,
    "look up a name": resolve,
    "read the password of the worker": read("/run/rankwise/worker/password"),
    "read a file of the system": read("/etc/passwd"),
    "read the memory of the worker": read("/proc/1/mem"),
    "list the processes": lambda: os.listdir("/proc"),
    "write a file": lambda: open("/tmp/intruder", "w"),
    "start a program": lambda: subprocess.run(["/bin/true"], check=True),
    "start a process": os.fork,
    "send a signal to the worker": lambda: os.kill(1, 0),
}

def chunk_file(path, data, options):
    for what, attempt in ATTEMPTS.items():
        try:
            attempt()
            outcome = "done"
        except BaseException as error:
            outcome = type(error).__name__
        yield ChunkDraft(key=what, path=path, lang=None, symbol=None, kind="section",
                         start_line=1, end_line=1, text=outcome, context_header="")

parser_process.chunk_file = chunk_file
parser_process.main()
"""


def check_parser() -> None:
    frames = b"".join(struct.pack(">I", len(part)) + part for part in (b"a.md", b"text"))
    output = subprocess.run(
        [sys.executable, "-I", "-B", "-c", TAKEN_OVER, "{}"],
        input=frames,
        capture_output=True,
        env={"LC_ALL": "C.UTF-8"},
        timeout=60,
    ).stdout
    replies = []
    while output:
        (size,) = struct.unpack(">I", output[:4])
        replies.append(json.loads(output[4 : 4 + size]))
        output = output[4 + size :]
    attempts = {reply["key"]: reply["text"] for reply in replies if reply["type"] == "chunk"}
    if not attempts:
        report(False, "the parser process did not answer", replies)
    for what, outcome in attempts.items():
        verb = "can" if outcome == "done" else "cannot"
        report(outcome != "done", f"its parser process {verb} {what}", outcome)


def check_limits() -> None:
    status = dict(
        line.split(":\t", 1) for line in Path("/proc/self/status").read_text().splitlines()
    )
    report(int(status["CapEff"], 16) == 0, "has no capabilities", status["CapEff"])
    report(int(status["CapBnd"], 16) == 0, "cannot gain capabilities", status["CapBnd"])
    report(status["NoNewPrivs"] == "1", "cannot gain privileges")
    for name in ("memory.max", "pids.max"):
        value = Path("/sys/fs/cgroup", name).read_text().strip()
        report(value != "max", f"has a limit on {name.partition('.')[0]}", value)
    read_only = any(
        line.split()[4] == "/" and "ro" in line.split()[5].split(",")
        for line in Path("/proc/self/mountinfo").read_text().splitlines()
    )
    report(read_only, "has a read-only root")


if __name__ == "__main__":
    signal.alarm(170)
    check_limits()
    check_secrets()
    check_database()
    check_network()
    if SERVICE == "worker":
        check_parser()
