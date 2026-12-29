"""Classify backlog and reconcile Worker journals with actual Windows command starts."""

import json
from collections import Counter, defaultdict
from datetime import datetime
from time import perf_counter, sleep

from capacity.capacity_samples import print_results, read_processor, sample_resources
from capacity.native_services import NativeServices, read_rows


class NativeSamples:
    """Sample disjoint queues and resource counters throughout a native trial."""

    def __init__(self, services: NativeServices) -> None:
        """Start after warm-up, excluding the quote and first valuation from timings.

        :param services: Live native hosts with two acknowledged commands.
        :returns: None.
        """
        self.services = services
        self.start_cpu = read_processor()
        self.started = perf_counter()
        self.metrics = defaultdict(list)
        self.peaks = Counter()
        self.discarded = 0
        self.free = sample_resources()[0]

    def sample_queues(self) -> int:
        """Classify occupied and queued attempts from adjacent Scheduler and Worker snapshots.

        :returns: Number of schedulable, dispatched or physically unfinished attempts.
        """
        self.free = min(self.free, sample_resources()[0])
        active = read_rows(
            self.services.database,
            "SELECT execution_id, state, json_extract(payload,'$.worker') "
            "FROM task_executions WHERE json_extract(payload,'$.outcome') IS NULL",
        )
        physical = {}
        for name in self.services.workers:
            rows = read_rows(
                self.services.root / name / "worker.sqlite",
                "SELECT eid,done,json_extract(report,'$.started_at') FROM executions",
            )
            physical.update({eid: (done, started) for eid, done, started in rows})
        groups = Counter()
        for eid, state, worker in active:
            if not worker:
                groups["ready" if state == "Ready" else "waiting"] += 1
            elif eid not in physical:
                groups["reserved"] += 1
            else:
                done, started = physical[eid]
                groups["reporting" if done else "running" if started else "accepted"] += 1
        backlog = len(active) - groups["waiting"]
        groups["backlog"] = backlog
        self.peaks |= groups
        return backlog

    def wait_drain(self) -> None:
        """Wait for Scheduler successes and both sides of every report acknowledgement.

        :returns: None, retaining observations during drain.
        :raises AssertionError: The completion window elapsed.
        """
        limit = perf_counter() + 120
        while not self.services.is_drained():
            self.sample_queues()
            if perf_counter() >= limit:
                raise AssertionError(
                    f"Failed to drain {len(self.services.expected)} tasks in 120 seconds."
                )
            sleep(0.2)
        self.ended = perf_counter()
        assert self.sample_queues() == 0
        busy, total = read_processor()
        self.load = 100 * (busy - self.start_cpu[0]) / (total - self.start_cpu[1])

    def verify_results(self, label: str, **extra: float | int | str) -> None:
        """Check each attempt, business side effect, dispatch witness and committed result.

        :param label: Anonymous name of the trial.
        :param extra: Scenario measurements to include in the summary.
        :returns: None after printing checked aggregates.
        """
        host = self.services
        expected = host.expected
        trials = sum(expected.values())
        commands = trials - 2
        assert {p.stem: p.read_bytes() for p in host.root.glob("*.starts")} == {
            name: b"S" * attempts for name, attempts in expected.items()
        }
        assert not read_rows(host.database, "SELECT * FROM dispatch_intents")
        assignments = read_rows(host.database, "SELECT eid,seq,worker FROM assignments")
        assert len(assignments) == trials
        assert read_rows(host.database, "SELECT COUNT(*) FROM seed_results") == [(len(expected),)]
        done = {}
        observations = {}
        for (payload,) in read_rows(host.database, "SELECT payload FROM scheduler_frames"):
            frame = json.loads(payload)
            assert not frame["rejected"]
            assert all(0 <= used <= host.shape.slots for used in frame["occupied"].values())
            dispatched = {str(item["execution_id"]) for item in frame["dispatches"]}
            assert dispatched == frame["observations"].keys()
            for key, items in frame["observations"].items():
                assert int(key) not in observations
                observations[int(key)] = items
            for item in frame["completed"]:
                assert item["execution_id"] not in done
                done[item["execution_id"]] = datetime.fromisoformat(frame["at"])
        assert not any(frame["occupied"].values())
        facts = {}
        for name in host.workers:
            rows = read_rows(
                host.root / name / "worker.sqlite",
                "SELECT eid,ticket,report,revision FROM executions WHERE done AND revision=confirmed",
            )
            for eid, ticket, payload, revision in rows:
                assert eid not in facts
                facts[eid] = (name, ticket, json.loads(payload), revision)
                for channel, byte in [("stdout", b"O"), ("stderr", b"E")]:
                    path = host.root / name / "logs" / ticket / channel
                    assert path.read_bytes() == byte * host.shape.size
        assert len(done) == len(facts) == len(observations) == trials
        assert set(assignments) == {(eid, 1, row[0]) for eid, row in facts.items()}
        executions = read_rows(
            host.database, "SELECT execution_id,task_instance_id,payload FROM task_executions"
        )
        assert Counter(name for _, name, _ in executions) == expected
        (quote,) = [eid for eid, name, _ in executions if name == "quote"]
        for eid, name, payload in executions:
            record = json.loads(payload)
            owner, ticket, report, revision = facts[eid]
            assert report["source"] == host.source and report["execution_id"] == eid
            assert report["pid"] and report["started_at"] and report["finished_at"]
            assert record["worker"] == owner and report["ticket"] == ticket
            assert record["dispatch_seq"] == 1 and record["observation"] == {
                **report,
                "revision": revision,
            }
            failed = expected[name] == 2 and record["attempt"] == 1
            assert record["outcome"] == ("Failure" if failed else "Success")
            assert report["reason"] == "exit" and report["exit_code"] == int(failed)
            upstream = [] if name == "quote" else [quote]
            for links in (record["inputs"], observations[eid]):
                assert [item["execution_id"] for item in links] == upstream
                assert all(item["state"] == "Success" for item in links)
            if name in {"quote", "valuation"}:
                continue
            queued, dispatched, started, finished = (
                datetime.fromisoformat(record[key])
                for key in ("queued_at", "dispatched_at", "started_at", "finished_at")
            )
            assert done[quote] <= queued <= dispatched <= started <= finished <= done[eid]
            for key, delta in (
                ("slot_ms", dispatched - queued),
                ("launch_ms", started - dispatched),
                ("tree_ms", finished - started),
                ("report_ms", done[eid] - finished),
            ):
                self.metrics[key].append(delta.total_seconds() * 1000)
        seconds = self.ended - self.started
        files = sum(
            p.stat().st_size
            for p in host.root.rglob("*")
            if p.is_file() and not p.name.endswith("-journal")
        )
        print_results(
            label,
            **self.metrics,
            **extra,
            instances=len(expected) - 2,
            commands=commands,
            seconds=seconds,
            rate=commands / seconds,
            cpu=self.load,
            free_GiB=self.free,
            files_B=files,
            logs_B=commands * 2 * host.shape.size,
            **self.peaks,
        )
