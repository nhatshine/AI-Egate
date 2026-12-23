from datetime import datetime, timedelta

import pytest
from app.core.config import Settings
from app.core.enums import FailCode
from app.db.repositories.demo_data import DEMO_NOW, build_demo_data
from app.db.repositories.identity_repo import InMemoryIdentityRepository
from app.db.repositories.session_repo import InMemorySessionLogRepository
from app.db.repositories.ticket_repo import InMemoryTicketRepository
from app.services import session as session_service
from app.services.rule_engine import TicketInfo, check_ticket
from app.services.ticket_validator import CheckinWindow, validate_ticket
from app.services.verification_service import VerificationService

NOW = datetime(2026, 11, 20, 7, 0, 0)
WINDOW = CheckinWindow()
IN_WINDOW = NOW + timedelta(hours=3)  # cách giờ bay 3 giờ: trong cửa sổ làm thủ tục


def _check(flight_status, *, booking="CONFIRMED", departure=IN_WINDOW):
    return validate_ticket(booking, departure, NOW, WINDOW, flight_status=flight_status)


@pytest.mark.parametrize("status", ["CANCELLED", "cancelled", "  Cancelled ", "CANCELED"])
def test_cancelled_flight_makes_ticket_invalid(status):
    assert _check(status) is FailCode.TICKET_INVALID_STATUS


@pytest.mark.parametrize("status", ["ON_TIME", "DELAYED", "BOARDING"])
def test_allowed_flight_status_stays_valid(status):
    assert _check(status) is None


def test_cancelled_flight_takes_priority_over_time_window():
    too_early = NOW + timedelta(days=5)
    assert _check("CANCELLED", departure=too_early) is FailCode.TICKET_INVALID_STATUS
    assert _check("ON_TIME", departure=too_early) is FailCode.TICKET_TIME_INVALID


def test_cancelled_booking_and_cancelled_flight_give_same_code():
    assert _check("CANCELLED", booking="CANCELLED") is FailCode.TICKET_INVALID_STATUS


def test_old_four_argument_call_rejects_missing_flight_status():
    assert validate_ticket("CONFIRMED", IN_WINDOW, NOW, WINDOW) is FailCode.TICKET_INVALID_STATUS


def test_check_ticket_reads_flight_status_from_ticket():
    ticket = TicketInfo(
        ticket_id="T",
        passenger_name="A",
        id_number_hash="h",
        booking_status="CONFIRMED",
        departure_time=IN_WINDOW,
        flight_status="CANCELLED",
    )
    assert check_ticket(ticket, NOW, WINDOW) is FailCode.TICKET_INVALID_STATUS


def test_service_rejects_ticket_of_cancelled_flight():
    pepper = "p" * 32
    tickets, identities = build_demo_data(pepper)
    service = VerificationService(
        InMemoryTicketRepository(tickets),
        InMemoryIdentityRepository(identities),
        InMemorySessionLogRepository(),
        Settings(_env_file=None, hmac_pepper=pepper, demo_now=DEMO_NOW),
    )
    out = service.submit_ticket(session_service.create_session().session_id, "TK0006")
    assert out.result.fail_code is FailCode.TICKET_INVALID_STATUS
    assert out.result.fail_message == "Vé đã bị hủy hoặc không còn hiệu lực"
