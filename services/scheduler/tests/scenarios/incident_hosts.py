"""Run independent test-owned hosts and wait at explicit service boundaries."""

import json
import subprocess
import sys
from pathlib import Path

import httpx
from rpc_examples import make_configs
from seedrail_contracts.rpc_messages import ServiceAddress
from service_hosts import BOOT, await_condition, start_host

SCHEDULER = "seedrail_scheduler.rpc.service_command"
WORKER = "seedrail_worker.worker_commands"

# Hold the HTTP reply after acceptance. The Wrapper can start on either side of the barrier.
HOLD = """
import time
from pathlib import Path
from seedrail_worker.wrapper_pool import WrapperPool
launch = WrapperPool.launch_wrapper
def hold_receipt(self, report):
    if Path('start-first').exists():
        launch(self, report)
    Path('accepted').write_text(report.ticket)
    deadline = time.monotonic() + 90
    while not Path('deliver').exists():
        if time.monotonic() > deadline:
            raise TimeoutError('The test did not release the receipt.')
        time.sleep(.02)
    if not Path('start-first').exists():
        launch(self, report)
WrapperPool.launch_wrapper = hold_receipt
"""

PRICE_WRITER = """from pathlib import Path
import time
with open('starts','a') as trace: trace.write('Q')
deadline = time.monotonic()+90
while not Path('publish').exists():
    if time.monotonic()>deadline: raise RuntimeError('Missing release')
    time.sleep(.02)
print('published',flush=True)
"""


def prepare_hosts(stack, root, backup=False):
    """Configure isolated server and maintenance identities.

    :param stack: Bound the lifetime of both HTTP clients.
    :param root: Disposable runtime directory.
    :param backup: Add an independent spare Worker.
    :returns: Settings, publisher and maintenance clients.
    """
    config, worker, peer = make_configs(root)
    token = "local-test-maintenance"
    config = config.model_copy(update={"maintenance_token": token})
    if backup:
        _, spare, _ = make_configs(root)
        while spare.port in (config.port, worker.port):
            _, spare, _ = make_configs(root)
        spare = spare.model_copy(
            update={
                "name": "spare",
                "root": root / "spare",
                "scheduler_port": config.port,
                "token": "local-spare-credential",
            }
        )
        config.workers[spare.name] = ServiceAddress(port=spare.port, token=spare.token)
        (root / "spare.json").write_text(spare.model_dump_json())
    for name, settings in [
        (SCHEDULER, config),
        (WORKER, worker),
        ("maintenance", ServiceAddress(port=config.port, token=token)),
    ]:
        (root / (name + ".json")).write_text(settings.model_dump_json(), encoding="utf8")
    clients = [
        stack.enter_context(
            httpx.Client(
                base_url=f"http://127.0.0.1:{peer.port}/v1/",
                headers={
                    "Authorization": "Bearer " + credential,
                    "Content-Type": "application/json",
                },
                trust_env=False,
                timeout=15,
            )
        )
        for credential in (peer.token, token)
    ]
    return config, *clients


def start_worker(stack, root, hold=False):
    """Run a Worker with a test-controlled receipt or a separate spare directory.

    :param stack: Cleanup scope for the test process.
    :param root: Host settings.
    :param hold: Hold the original receipt instead of launching the spare.
    :returns: The owned child.
    """
    source = BOOT.replace("from importlib", (HOLD if hold else "") + "\nfrom importlib")
    child = subprocess.Popen(
        [
            sys.executable,
            "-IB",
            "-c",
            source,
            str(Path("src").absolute()),
            WORKER,
            "serve",
            "-o",
            "config",
            WORKER + ".json" if hold else "spare.json",
        ],
        cwd=root,
    )
    stack.callback(child.wait, 10)
    stack.callback(child.kill)
    return child


def start_scheduler(stack, root, maintenance):
    """Wait for the recovered Scheduler to serve authenticated snapshots.

    :param stack: Shutdown scope.
    :param root: Scheduler settings and journal.
    :param maintenance: Read-only probe client.
    :returns: Child process and first live observation.
    """
    process = start_host(stack, root, SCHEDULER)
    state = await_condition(lambda: maintenance.get("maintenance").raise_for_status().json())
    return process, state


def run_maintenance(root, action, *options, success=True):
    """Drive the real lclang entry and read its machine-readable inventory.

    :param root: Deployment directory.
    :param action: Maintenance command.
    :param options: Runtime and pause-frame guards.
    :param success: Whether the operation should succeed.
    :returns: Decoded inventory.
    """
    result = subprocess.run(
        [
            sys.executable,
            "-IB",
            "-c",
            BOOT,
            str(Path("src").absolute()),
            SCHEDULER,
            "maintenance",
            "-o",
            "config",
            "maintenance.json",
            "-o",
            "action",
            action,
            *options,
        ],
        cwd=root,
        capture_output=True,
        timeout=50,
    )
    assert (result.returncode == 0) == success, (result.stdout, result.stderr)
    return json.loads(next(line for line in result.stdout.splitlines() if line.startswith(b"{")))


def stop_host(child):
    """Interrupt a specific test-owned process and wait for lock release.

    :param child: Child started by this scenario.
    :returns: None.
    """
    child.kill()
    child.wait(10)
