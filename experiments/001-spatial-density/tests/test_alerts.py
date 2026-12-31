"""scripts/ce-alert (a Todoist task when a cron job fails) and scripts/cert-check.sh (no network)."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

EXP = Path(__file__).resolve().parents[1]
ALERT = EXP.parents[1] / "scripts" / "ce-alert"
CERT = EXP / "scripts" / "cert-check.sh"
pytestmark = pytest.mark.skipif(not shutil.which("bash") or not shutil.which("python3"), reason="needs bash")


def alert(tmp_path, *cmd, **env):
    e = {**os.environ, "HOME": str(tmp_path), "CE_ALERT_ENV": str(tmp_path / "none.env"), **env}
    e.pop("TODOIST_TOKEN", None)
    return subprocess.run(["bash", str(ALERT), "--name", "test job", "--log", str(tmp_path / "logs" / "job.log"),
                           "--", *cmd], capture_output=True, text=True, env=e)


def test_a_job_that_passes_raises_nothing(tmp_path):
    r = alert(tmp_path, "bash", "-c", "echo fine")
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""
    assert (tmp_path / "logs" / "job.log").read_text() == "fine\n"
    assert not (tmp_path / "ce-alerts.log").exists()


def test_a_failure_becomes_one_task_with_the_reason_and_keeps_the_exit_code(tmp_path):
    r = alert(tmp_path, "bash", "-c", "for i in $(seq 1 50); do echo line $i; done; echo boom >&2; exit 3",
              CE_ALERT_DRY_RUN="1")
    assert r.returncode == 3
    sent = json.loads(r.stdout)
    assert sent["url"] == "https://api.todoist.com/api/v1/sync"
    (cmd,) = sent["commands"]
    assert cmd["type"] == "item_add"
    args = cmd["args"]
    assert args["content"].startswith("Failed: test job on ") and args["content"].endswith("(exit 3)")
    assert args["priority"] == 4 and args["due"] == {"string": "today"}
    assert "boom" in args["description"] and "line 50" in args["description"]
    assert "line 1\n" not in args["description"]  # only the last 40 lines
    assert str(tmp_path / "logs" / "job.log") in args["description"]


def test_without_a_token_the_alert_goes_to_a_local_file(tmp_path):
    r = alert(tmp_path, "bash", "-c", "echo nope; exit 1")
    assert r.returncode == 1
    assert "no TODOIST_TOKEN" in r.stderr
    assert "Failed: test job" in (tmp_path / "ce-alerts.log").read_text()


def test_labels_and_project_come_from_the_settings_file(tmp_path):
    env = tmp_path / "todoist.env"
    env.write_text("TODOIST_PROJECT_ID=6j5cG37RG2f5jw3x\nTODOIST_LABELS='operational, lobster'\n")
    r = alert(tmp_path, "false", CE_ALERT_ENV=str(env), CE_ALERT_DRY_RUN="1")
    args = json.loads(r.stdout)["commands"][0]["args"]
    assert args["project_id"] == "6j5cG37RG2f5jw3x" and args["labels"] == ["operational", "lobster"]


def test_parent_and_labels_flags_override_the_settings_file_for_one_job(tmp_path):
    """One settings file serves several experiments; each job names its own parent task (Experiment 002)."""
    env = tmp_path / "todoist.env"
    env.write_text("TODOIST_PARENT_ID=fccparent\nTODOIST_LABELS=operational\n")
    base = ["bash", str(ALERT), "--name", "ndc weekly refresh"]
    e = {**os.environ, "HOME": str(tmp_path), "CE_ALERT_ENV": str(env), "CE_ALERT_DRY_RUN": "1"}
    r = subprocess.run([*base, "--parent", "ndcparent", "--labels", "operational,ndc", "--", "false"],
                       capture_output=True, text=True, env=e)
    args = json.loads(r.stdout)["commands"][0]["args"]
    assert r.returncode == 1
    assert args["parent_id"] == "ndcparent" and args["labels"] == ["operational", "ndc"]
    r = subprocess.run([*base, "--", "false"], capture_output=True, text=True, env=e)
    args = json.loads(r.stdout)["commands"][0]["args"]
    assert args["parent_id"] == "fccparent" and args["labels"] == ["operational"]
    r = subprocess.run([*base, "--labels", "", "--", "false"], capture_output=True, text=True, env=e)
    assert "labels" not in json.loads(r.stdout)["commands"][0]["args"]


def test_needs_a_look_exit_2_is_a_failure(tmp_path):
    """Experiment 002's weekly refresh exits 2 when a week needs a look; that must raise an alert."""
    r = alert(tmp_path, "bash", "-c", "echo '{\"status\": \"needs-a-look\"}'; exit 2", CE_ALERT_DRY_RUN="1")
    assert r.returncode == 2
    assert "needs-a-look" in json.loads(r.stdout)["commands"][0]["args"]["description"]


@pytest.mark.skipif(not shutil.which("openssl"), reason="needs openssl")
def test_cert_check_fails_when_it_cannot_read_a_certificate():
    r = subprocess.run(["bash", str(CERT), "127.0.0.1"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 1 and "could not read the certificate" in r.stdout
    r = subprocess.run(["bash", str(CERT), "--min-days", "x"], capture_output=True, text=True)
    assert r.returncode == 2


@pytest.mark.skipif(not shutil.which("openssl") or not shutil.which("timeout"), reason="needs openssl and timeout")
def test_cert_check_gives_up_on_a_host_that_stalls_the_handshake(tmp_path):
    """Codex, PR 155: a listener that accepts TCP and never answers must not hang the daily check."""
    import socket
    import threading
    import time

    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.bind(("127.0.0.1", 443))
    except OSError:
        pytest.skip("port 443 not bindable here")
    srv.listen()
    held = []
    threading.Thread(target=lambda: held.append(srv.accept()), daemon=True).start()
    start = time.monotonic()
    r = subprocess.run(["bash", str(CERT), "127.0.0.1"], capture_output=True, text=True, timeout=90)
    assert r.returncode == 1 and "could not read the certificate" in r.stdout
    assert time.monotonic() - start < 60
    srv.close()


def test_a_parent_task_makes_the_alert_a_subtask_and_wins_over_the_project(tmp_path):
    env = tmp_path / "todoist.env"
    env.write_text("TODOIST_PARENT_ID=6j939gxqvcjwp82x\nTODOIST_PROJECT_ID=6j5cG37RG2f5jw3x\n")
    r = alert(tmp_path, "false", CE_ALERT_ENV=str(env), CE_ALERT_DRY_RUN="1")
    args = json.loads(r.stdout)["commands"][0]["args"]
    assert args["parent_id"] == "6j939gxqvcjwp82x" and "project_id" not in args
