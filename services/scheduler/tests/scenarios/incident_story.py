"""Extract the decision-changing frames of a historical pricing exercise."""

from datetime import datetime

from seedrail_scheduler.runtime.scheduler_core import StepScheduler
from seedrail_scheduler.store.journal_codec import decode_inputs, encode_frame

LAYOUT = {
    "price": ("A", "主行情", 0, 0),
    "backup": ("R", "备用行情", 0, 2),
    "valuation": ("B", "估值", 1, 0),
    "publish": ("C", "发布净值", 2, 0),
    "report": ("D", "报表", 3, 0),
    "standby_nav": ("E", "双源估值", 1, 2),
    "incident": ("F", "失败组告警", 1, 1),
    "exit_alarm": ("G", "仅退出失败", 2, 1),
    "machine_only": ("H", "仅机器成功", 3, 1),
}


def project_incidents(engine):
    """Replay each committed input and extract the visible transitions for one desk.

    :param engine: ServiceRuntime containing the isolated market incident series.
    :returns: Business day, journal revision, UTC time, state changes and dispatch evidence.
    :raises AssertionError: An original decision no longer replays exactly.
    """
    stepper = StepScheduler()
    frames = []
    prior = {}
    last_edges = []
    for revision, kind, stamp, payload in engine._db.execute(
        "SELECT revision,kind,at,payload FROM runtime_log ORDER BY revision"
    ):
        instant = datetime.fromisoformat(stamp)
        if kind == "inputs":
            stepper.post_events(instant, *decode_inputs(payload))
            continue
        frame = stepper.step_frame()
        assert encode_frame(frame) == payload
        changes = {}
        links = []
        for key, task in stepper.tasks.items():
            if key.as_of_date != instant.date():
                continue
            node = LAYOUT[task.spec.task_id][0]
            execution = stepper.executions[task.attempts[-1]]
            state = [
                task.state.value,
                execution.attempt,
                execution.execution_id,
                execution.exit_code,
                execution.dispatch_seq,
                execution.outcome.value if execution.outcome else None,
            ]
            if prior.get(key) != state:
                changes[node] = state
                prior[key] = state
            for evidence in execution.inputs:
                source = stepper.tasks[evidence.key].spec.task_id
                links.append(LAYOUT[source][0] + ">" + node)
        if changes or links != last_edges:
            frames.append([instant.day, revision, stamp, changes, links])
            last_edges = links
    return frames
