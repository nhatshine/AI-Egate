"""Session lifecycle regressions; synthetic identities, controlled time, no database."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event

import pytest
from app.core.config import Settings
from app.core.enums import ErrorCode, Result, SessionStatus
from app.core.errors import AppError
from app.core.security import hash_id_number
from app.db.repositories.identity_repo import IdentityRecord, InMemoryIdentityRepository
from app.db.repositories.session_repo import InMemorySessionLogRepository
from app.db.repositories.ticket_repo import InMemoryTicketRepository
from app.services import session
from app.services.rule_engine import IdentityInfo, TicketInfo
from app.services.verification_service import VerificationService
from app.services.vision_client import StubVisionClient
from app.services.wipe_service import wipe_demo_data


class Clock:
    now = datetime(2026, 11, 20, tzinfo=UTC)

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


class ObservedLock:
    """Wrap a real lock; signal only after a nonblocking acquisition fails.

    Unlike a pre-call 'started' event, contended proves another owner actually
    holds the lock. No production hooks, polling or sleep-based scheduling.
    """

    def __init__(self, lock):
        self.lock = lock
        self.contended = Event()

    def __enter__(self):
        if not self.lock.acquire(blocking=False):
            self.contended.set()
            self.lock.acquire()
        return self

    def __exit__(self, *_):
        self.lock.release()


def assert_available_from_another_thread(*locks):
    def probe():
        for lock in locks:
            acquired = lock.acquire(blocking=False)
            assert acquired, "exception leaked a lock owned by the request thread"
            lock.release()

    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(probe).result(timeout=5)


@pytest.fixture
def clock(monkeypatch):
    value = Clock()
    monkeypatch.setattr(session, "_now", lambda: value.now)
    monkeypatch.setattr(session, "get_settings", lambda: Settings(_env_file=None))
    session.clear_all_sessions()
    yield value
    session.clear_all_sessions()


def service_for(clock, logs=None):
    settings = Settings(_env_file=None, demo_now=clock.now)
    ticket = TicketInfo(
        "TEST", "TEST PERSON", hash_id_number("000000000001", settings.hmac_pepper),
        "CONFIRMED", clock.now + timedelta(hours=3), "ON_TIME",
    )
    logs = logs if logs is not None else InMemorySessionLogRepository()
    service = VerificationService(
        InMemoryTicketRepository([ticket]),
        InMemoryIdentityRepository([IdentityRecord("TEST", "TEST PERSON", "hash", "faces/test.npy")]),
        logs, settings,
    )
    return service, logs


def identity_ok(service):
    rec = session.create_session()
    service.submit_ticket(rec.session_id, "TEST")
    service.submit_identity(rec.session_id, IdentityInfo("000000000001", "TEST PERSON"), "TEST")
    return rec


def test_creation_uses_time_after_commit_lock_wait_exceeding_ttl(clock, monkeypatch):
    commit = ObservedLock(session._COMMIT_LOCK)
    monkeypatch.setattr(session, "_COMMIT_LOCK", commit)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with commit:
            worker = pool.submit(session.create_session)
            assert commit.contended.wait(5), "creation must actually wait on the commit lock"
            clock.advance(121)
        rec = worker.result(timeout=5)
    assert rec.created_at == clock.now
    assert rec.expires_at == clock.now + timedelta(seconds=120)
    assert session.get_state(rec.session_id).status is SessionStatus.CREATED
    clock.advance(120)
    assert session.get_state(rec.session_id).status is SessionStatus.CREATED
    clock.advance(0.000001)
    with pytest.raises(AppError) as error:
        session.get_state(rec.session_id)
    assert error.value.status_code == 410


def test_expired_access_releases_sensitive_payload_and_keeps_410(clock):
    service, _ = service_for(clock)
    rec = identity_ok(service)
    clock.advance(121)
    for _ in range(2):
        with pytest.raises(AppError) as error:
            session.get_session(rec.session_id)
        assert error.value.code is ErrorCode.SESSION_EXPIRED
        assert error.value.status_code == 410
    assert rec.identity is None
    assert rec.ticket is None
    assert rec.mock_identity_id is None


def test_face_crossing_deadline_cannot_publish_or_log(clock):
    service, logs = service_for(clock)
    rec = identity_ok(service)
    vision = StubVisionClient()
    service.submit_liveness(rec.session_id, [], vision)

    def late_score(*_):
        clock.advance(121)
        return 0.95

    vision.face_similarity = late_score
    with pytest.raises(AppError) as error:
        service.submit_face(rec.session_id, object(), vision, lambda _: None)
    assert error.value.code is ErrorCode.SESSION_EXPIRED
    assert logs.list_recent() == []
    assert rec.identity is None


def test_liveness_failure_crossing_deadline_is_expiry_not_business_fail(clock):
    service, logs = service_for(clock)
    rec = identity_ok(service)
    vision = StubVisionClient()

    def late_fail(*_):
        clock.advance(121)
        return False

    vision.liveness_passed = late_fail
    with pytest.raises(AppError) as error:
        service.submit_liveness(rec.session_id, [], vision)
    assert error.value.status_code == 410
    assert logs.list_recent() == []


def test_fixed_ttl_and_exact_deadline_are_unchanged(clock):
    service, _ = service_for(clock)
    rec = session.create_session()
    deadline = rec.expires_at
    clock.advance(60)
    service.submit_ticket(rec.session_id, "TEST")
    assert rec.expires_at == deadline
    clock.advance(60)
    assert session.cleanup_expired_sessions() == 0
    assert session.get_state(rec.session_id).status is SessionStatus.TICKET_OK
    clock.advance(0.000001)
    assert session.cleanup_expired_sessions() == 1
    with pytest.raises(AppError) as error:
        session.get_state(rec.session_id)
    assert error.value.status_code == 410


@pytest.mark.parametrize("fail", [None, "ticket"])
def test_done_result_survives_until_expiry_and_cleanup_keeps_history(clock, fail):
    service, logs = service_for(clock)
    rec = session.create_session()
    if fail:
        result = service.submit_ticket(rec.session_id, "MISSING").result
    else:
        result = session.finalize_mock(rec.session_id, None)
    history = logs.list_recent()
    clock.advance(120)
    assert session.cleanup_expired_sessions() == 0
    assert session.get_result(rec.session_id) == result
    clock.advance(1)
    assert session.cleanup_expired_sessions() == 1
    assert session.cleanup_expired_sessions() == 0
    with pytest.raises(AppError) as error:
        session.get_result(rec.session_id)
    assert error.value.status_code == 410
    assert rec.result is None
    assert logs.list_recent() == history


def test_sweep_reclaims_idle_payload_without_another_request(clock):
    service, _ = service_for(clock)
    rec = identity_ok(service)
    shared_ticket = rec.ticket
    clock.advance(121)
    fresh = session.create_session()
    assert session.cleanup_expired_sessions() == 1
    assert rec.identity is None and rec.ticket is None and rec.mock_identity_id is None
    assert shared_ticket.passenger_name == "TEST PERSON"  # repository object not mutated
    assert session.get_session(fresh.session_id) is fresh
    assert session.cleanup_expired_sessions() == 0
    assert session.clear_all_sessions() == 1  # tombstone is not an active payload
    with pytest.raises(AppError) as error:
        session.get_session(rec.session_id)
    assert error.value.status_code == 404


@pytest.mark.parametrize("step", ["ticket", "identity", "liveness", "face", "mock"])
def test_expired_session_cannot_start_any_step(clock, step):
    service, logs = service_for(clock)
    rec = session.create_session()
    vision = StubVisionClient()
    actions = {
        "ticket": lambda: service.submit_ticket(rec.session_id, "TEST"),
        "identity": lambda: service.submit_identity(rec.session_id, IdentityInfo(None, None)),
        "liveness": lambda: service.submit_liveness(rec.session_id, [], vision),
        "face": lambda: service.submit_face(rec.session_id, object(), vision, lambda _: None),
        "mock": lambda: session.finalize_mock(rec.session_id, None),
    }
    clock.advance(121)
    with pytest.raises(AppError) as error:
        actions[step]()
    assert error.value.status_code == 410
    assert logs.list_recent() == []


@pytest.mark.parametrize("late", [False, True])
def test_ai_error_releases_operation_and_retires_if_expired(clock, late):
    service, logs = service_for(clock)
    rec = identity_ok(service)
    vision = StubVisionClient()

    def broken(*_):
        if late:
            clock.advance(121)
        raise AppError(ErrorCode.LIVENESS_INSUFFICIENT_DATA, "synthetic", 422)

    vision.liveness_passed = broken
    with pytest.raises(AppError) as error:
        service.submit_liveness(rec.session_id, [], vision)
    assert error.value.status_code == 422
    assert logs.list_recent() == []
    if late:
        assert rec.identity is None
        with pytest.raises(AppError) as expired:
            session.get_state(rec.session_id)
        assert expired.value.status_code == 410
    else:
        assert session.get_state(rec.session_id).status is SessionStatus.IDENTITY_OK
        assert service.submit_liveness(rec.session_id, [], StubVisionClient()).status is (
            SessionStatus.LIVENESS_OK
        )


@pytest.mark.parametrize("late", [False, True])
def test_repository_add_error_propagates_and_releases_commit_and_operation(clock, late):
    class FailingLog(InMemorySessionLogRepository):
        fail_once = True

        def add(self, entry):
            if self.fail_once:
                self.fail_once = False
                if late:
                    clock.advance(121)
                raise AppError(ErrorCode.INTERNAL_ERROR, "synthetic repository add error", 503)
            super().add(entry)

    service, logs = service_for(clock, FailingLog())
    rec = identity_ok(service)
    vision = StubVisionClient()
    service.submit_liveness(rec.session_id, [], vision)
    with pytest.raises(AppError, match="synthetic repository add") as error:
        service.submit_face(rec.session_id, object(), vision, lambda _: None)
    assert error.value.status_code == 503
    assert logs.list_recent() == []
    assert_available_from_another_thread(session._COMMIT_LOCK, rec._operation_lock)
    if late:
        assert rec.identity is None and rec.ticket is None
        with pytest.raises(AppError) as expired:
            session.get_state(rec.session_id)
        assert expired.value.status_code == 410
        # An unrelated new session can still commit after the failed I/O.
        fresh = session.create_session()
        assert service.submit_ticket(fresh.session_id, "MISSING").result.result is Result.FAIL
    else:
        assert session.get_state(rec.session_id).status is SessionStatus.LIVENESS_OK
        assert service.submit_face(rec.session_id, object(), vision, lambda _: None).result.result is (
            Result.PASS
        )
    assert len(logs.list_recent()) == 1


@pytest.mark.parametrize("after_clear", [False, True])
def test_repository_clear_error_is_not_hidden_and_does_not_leave_wipe_locked(clock, after_clear):
    class FailingClearLog(InMemorySessionLogRepository):
        fail_once = True

        def clear(self):
            if self.fail_once:
                self.fail_once = False
                if after_clear:
                    super().clear()
                raise AppError(ErrorCode.INTERNAL_ERROR, "synthetic repository clear error", 503)
            return super().clear()

    service, logs = service_for(clock, FailingClearLog())
    historical = session.create_session()
    service.submit_ticket(historical.session_id, "MISSING")
    rec = identity_ok(service)
    with pytest.raises(AppError, match="synthetic repository clear") as error:
        wipe_demo_data(logs)
    assert error.value.status_code == 503
    assert_available_from_another_thread(session._COMMIT_LOCK, rec._operation_lock)
    assert rec.identity is None and rec.ticket is None
    with pytest.raises(AppError) as gone:
        session.get_state(rec.session_id)
    assert gone.value.status_code == 404
    # Wipe is not atomic across RAM and repository: do not claim rollback/success.
    assert len(logs.list_recent()) == (0 if after_clear else 1)
    fresh = session.create_session()
    service.submit_ticket(fresh.session_id, "MISSING")
    report = wipe_demo_data(logs)
    assert report.sessions_cleared == 1
    assert report.log_entries_cleared == (1 if after_clear else 2)
    assert logs.list_recent() == []
    assert wipe_demo_data(logs).sessions_cleared == 0


@pytest.mark.parametrize("retire", ["expiry", "wipe"])
def test_busy_ai_is_invalidated_and_scrubbed_on_exit_without_resurrection(clock, retire):
    service, logs = service_for(clock)
    rec = identity_ok(service)
    entered, release = Event(), Event()
    vision = StubVisionClient()

    def blocked(*_):
        entered.set()
        assert release.wait(5), "worker was not released"
        return False

    vision.liveness_passed = blocked
    with ThreadPoolExecutor(max_workers=2) as pool:
        worker = pool.submit(service.submit_liveness, rec.session_id, [], vision)
        try:
            assert entered.wait(5)
            # A different session can progress while AI is blocked.
            other = pool.submit(session.create_session).result(timeout=5)
            assert session.get_state(other.session_id).status is SessionStatus.CREATED
            outcome = pool.submit(service.submit_ticket, other.session_id, "TEST").result(timeout=5)
            assert outcome.status is SessionStatus.TICKET_OK
            if retire == "expiry":
                clock.advance(121)
                assert pool.submit(session.cleanup_expired_sessions).result(timeout=5) == 2
            else:
                report = pool.submit(wipe_demo_data, logs).result(timeout=5)
                assert report.sessions_cleared == 2
            # In-flight pin defers scrubbing, not logical invalidation.
            assert rec.identity is not None
            with pytest.raises(AppError) as error:
                session.get_state(rec.session_id)
            assert error.value.status_code == (410 if retire == "expiry" else 404)
        finally:
            release.set()
        with pytest.raises(AppError) as error:
            worker.result(timeout=5)
        assert error.value.status_code == (410 if retire == "expiry" else 404)
    assert rec.identity is None and rec.ticket is None
    assert logs.list_recent() == []


def test_same_session_concurrent_face_requests_publish_only_once(clock):
    service, logs = service_for(clock)
    rec = identity_ok(service)
    service.submit_liveness(rec.session_id, [], StubVisionClient())
    operation = ObservedLock(rec._operation_lock)
    rec._operation_lock = operation
    entered, release = Event(), Event()
    vision = StubVisionClient()
    calls = []

    def blocked(*_):
        calls.append(1)
        entered.set()
        assert release.wait(5)
        return 0.95

    vision.face_similarity = blocked

    def request():
        try:
            return service.submit_face(rec.session_id, object(), vision, lambda _: None)
        except AppError as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(request)
        try:
            assert entered.wait(5)
            second = pool.submit(request)
            assert operation.contended.wait(5), "second face request must contend while AI runs"
        finally:
            release.set()
        outcomes = [f.result(timeout=5) for f in (first, second)]
    assert len(calls) == 1
    assert len(logs.list_recent()) == 1
    assert sum(isinstance(x, AppError) and x.status_code == 409 for x in outcomes) == 1
    assert sum(not isinstance(x, AppError) and x.result.result is Result.PASS for x in outcomes) == 1


def test_accepted_log_io_can_finish_after_deadline_without_blocking_store(clock):
    entered, release = Event(), Event()

    class BlockingLog(InMemorySessionLogRepository):
        def add(self, entry):
            entered.set()
            assert release.wait(5)
            super().add(entry)

    service, logs = service_for(clock, BlockingLog())
    rec = session.create_session()
    with ThreadPoolExecutor(max_workers=2) as pool:
        worker = pool.submit(service.submit_ticket, rec.session_id, "MISSING")
        try:
            assert entered.wait(5)
            clock.advance(121)
            assert pool.submit(session.cleanup_expired_sessions).result(timeout=5) == 1
        finally:
            release.set()
        result = worker.result(timeout=5).result
    assert result.result is Result.FAIL
    assert len(logs.list_recent()) == 1
    assert rec.result is None
    with pytest.raises(AppError) as error:
        session.get_result(rec.session_id)
    assert error.value.status_code == 410


def test_wipe_orders_log_clear_after_accepted_io(clock, monkeypatch):
    entered, release = Event(), Event()
    commit = ObservedLock(session._COMMIT_LOCK)
    monkeypatch.setattr(session, "_COMMIT_LOCK", commit)
    order = []

    class BlockingLog(InMemorySessionLogRepository):
        def add(self, entry):
            entered.set()
            assert release.wait(5)
            super().add(entry)
            order.append("add")

        def clear(self):
            order.append("clear")
            return super().clear()

    service, logs = service_for(clock, BlockingLog())
    rec = session.create_session()

    with ThreadPoolExecutor(max_workers=2) as pool:
        worker = pool.submit(service.submit_ticket, rec.session_id, "MISSING")
        try:
            assert entered.wait(5)
            wiping = pool.submit(wipe_demo_data, logs)
            assert commit.contended.wait(5), "wipe must wait while accepted log I/O owns the lock"
        finally:
            release.set()
        assert worker.result(timeout=5).result.result is Result.FAIL
        assert wiping.result(timeout=5).log_entries_cleared == 1
    assert order == ["add", "clear"]
    assert logs.list_recent() == []
    assert wipe_demo_data(logs).sessions_cleared == 0


def test_wipe_barrier_covers_repository_clear_io_and_new_creation(clock, monkeypatch):
    clearing, release = Event(), Event()
    commit = ObservedLock(session._COMMIT_LOCK)
    monkeypatch.setattr(session, "_COMMIT_LOCK", commit)

    class BlockingClearLog(InMemorySessionLogRepository):
        def clear(self):
            clearing.set()
            assert release.wait(5)
            return super().clear()

    logs = BlockingClearLog()
    old = session.create_session()
    with ThreadPoolExecutor(max_workers=3) as pool:
        wiping = pool.submit(wipe_demo_data, logs)
        try:
            assert clearing.wait(5)
            creating = pool.submit(session.create_session)
            assert commit.contended.wait(5), "creation must wait until clear I/O finishes"
            # The commit barrier must not hold the store lock during clear I/O.
            assert pool.submit(session.cleanup_expired_sessions).result(timeout=5) == 0
            clock.advance(121)
        finally:
            release.set()
        assert wiping.result(timeout=5).sessions_cleared == 1
        fresh = creating.result(timeout=5)
    assert fresh.created_at == clock.now
    assert session.get_state(fresh.session_id).status is SessionStatus.CREATED
    with pytest.raises(AppError) as gone:
        session.get_state(old.session_id)
    assert gone.value.status_code == 404


def test_commit_waiter_rechecks_deadline_after_other_sessions_log_io(clock, monkeypatch):
    logging, release = Event(), Event()
    commit = ObservedLock(session._COMMIT_LOCK)
    monkeypatch.setattr(session, "_COMMIT_LOCK", commit)

    class BlockingLog(InMemorySessionLogRepository):
        def add(self, entry):
            logging.set()
            assert release.wait(5)
            super().add(entry)

    first_service, first_logs = service_for(clock, BlockingLog())
    service, logs = service_for(clock)
    rec = identity_ok(service)
    service.submit_liveness(rec.session_id, [], StubVisionClient())
    other = session.create_session()
    vision = StubVisionClient()

    def score(*_):
        return 0.95

    vision.face_similarity = score
    with ThreadPoolExecutor(max_workers=2) as pool:
        accepted = pool.submit(first_service.submit_ticket, other.session_id, "MISSING")
        try:
            assert logging.wait(5)
            waiter = pool.submit(service.submit_face, rec.session_id, object(), vision, lambda _: None)
            assert commit.contended.wait(5), "face result must reach the occupied acceptance lock"
            clock.advance(121)
        finally:
            release.set()
        assert accepted.result(timeout=5).result.result is Result.FAIL
        with pytest.raises(AppError) as error:
            waiter.result(timeout=5)
    assert error.value.status_code == 410
    assert logs.list_recent() == []
    assert len(first_logs.list_recent()) == 1
    assert rec.identity is None


def test_mutation_waiters_are_revalidated_after_expiry(clock):
    service, logs = service_for(clock)
    rec = identity_ok(service)
    operation = ObservedLock(rec._operation_lock)
    rec._operation_lock = operation
    entered, release = Event(), Event()
    vision = StubVisionClient()
    calls = []

    def blocked(*_):
        calls.append(1)
        entered.set()
        assert release.wait(5)
        return True

    vision.liveness_passed = blocked

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(service.submit_liveness, rec.session_id, [], vision)
        try:
            assert entered.wait(5)
            waiting = pool.submit(service.submit_liveness, rec.session_id, [], vision)
            assert operation.contended.wait(5), "second mutation must be pinned and contend"
            clock.advance(121)
            session.cleanup_expired_sessions()
        finally:
            release.set()
        for worker in (first, waiting):
            with pytest.raises(AppError) as error:
                worker.result(timeout=5)
            assert error.value.status_code == 410
    assert calls == [1]
    assert rec.identity is None
    assert logs.list_recent() == []


@pytest.mark.parametrize("operation", ["ticket", "identity"])
def test_async_routes_do_not_block_cleanup_heartbeat_on_session_lock(clock, operation):
    from app.api.v1 import qr, tickets

    service, _ = service_for(clock)
    rec = session.create_session()
    if operation == "identity":
        service.submit_ticket(rec.session_id, "TEST")
    held, release, heartbeat = Event(), Event(), Event()

    def hold_operation():
        with session.session_access(rec.session_id):
            held.set()
            assert release.wait(5)

    def observe_heartbeat():
        seen = heartbeat.wait(2)
        release.set()  # also releases a broken event loop, so failure cannot hang
        return seen

    async def scenario():
        async def request():
            if operation == "ticket":
                return await tickets.submit_ticket(
                    rec.session_id, service, StubVisionClient(), ticket_code="TEST", image=None
                )
            return await qr.submit_identity(
                rec.session_id, service, StubVisionClient(),
                qr_text="CCCD|TEST|000000000001|TEST PERSON|2000-01-01|M", image=None,
            )

        pending = asyncio.create_task(request())
        await asyncio.sleep(0)
        # Same loop that owns the periodic task must still get a turn.
        session.cleanup_expired_sessions()
        heartbeat.set()
        return await pending

    with ThreadPoolExecutor(max_workers=2) as pool:
        holder = pool.submit(hold_operation)
        try:
            assert held.wait(5)
            observer = pool.submit(observe_heartbeat)
            response = asyncio.run(scenario())
        finally:
            release.set()
        holder.result(timeout=5)
        assert observer.result(timeout=5), "session lock blocked the event loop/cleanup"
    assert response.status in {SessionStatus.TICKET_OK, SessionStatus.IDENTITY_OK}


def test_periodic_runner_reclaims_without_request_and_cancels(clock, monkeypatch):
    rec = session.create_session()
    clock.advance(121)
    ticks = []

    async def controlled_sleep(interval):
        ticks.append(interval)
        if len(ticks) == 2:
            assert rec.session_id not in session._STORE
            raise asyncio.CancelledError

    monkeypatch.setattr(session.asyncio, "sleep", controlled_sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(session.run_session_cleanup(0.25))
    assert ticks == [0.25, 0.25]


@pytest.mark.parametrize("interval", [0, -1, float("nan"), float("inf")])
def test_cleanup_interval_rejects_nonpositive_and_nonfinite_values(interval):
    with pytest.raises(ValueError):
        Settings(_env_file=None, session_cleanup_interval_seconds=interval)
