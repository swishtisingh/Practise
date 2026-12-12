"""In-memory meeting room booking service and a runnable demonstration."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal, ROUND_CEILING
from typing import Callable, Dict, List, Optional


class RoomNotFound(Exception):
    """The requested room code is not registered."""


class InvalidSlot(Exception):
    """The requested time range violates booking time rules."""


class SlotUnavailable(Exception):
    """The requested room is already booked for part of the slot."""


class CapacityExceeded(Exception):
    """The room cannot hold the requested attendees."""


class NotOrganiser(Exception):
    """Only the booking organiser can cancel the booking."""


@dataclass
class Room:
    code: str
    capacity: int
    has_projector: bool


@dataclass
class Booking:
    booking_id: int
    room_code: str
    organiser: str
    start: datetime
    end: datetime
    attendees: int

    def __repr__(self) -> str:
        return (
            f"Booking(id={self.booking_id}, room={self.room_code!r}, "
            f"organiser={self.organiser!r}, start={self.start.isoformat()}, "
            f"end={self.end.isoformat()}, attendees={self.attendees})"
        )


class ChargePolicy(ABC):
    @abstractmethod
    def charge(self, booking: Booking) -> Decimal:
        """Return the charge for a booking as a Decimal amount in rupees."""


class InternalPolicy(ChargePolicy):
    def charge(self, booking: Booking) -> Decimal:
        return Decimal("0")


class ClientPolicy(ChargePolicy):
    def charge(self, booking: Booking) -> Decimal:
        duration = booking.end - booking.start
        seconds = Decimal(str(duration.total_seconds()))
        half_hour_blocks = (seconds / Decimal(1800)).to_integral_value(rounding=ROUND_CEILING)
        # Bill in half-hour units, but charge at least two units (one hour).
        billable_blocks = max(Decimal(2), half_hour_blocks)
        return billable_blocks * Decimal("250")


class BookingService:
    def __init__(self, clock: Optional[Callable[[], datetime]] = None):
        self._clock = clock or datetime.now
        self._rooms: Dict[str, Room] = {}
        self._bookings: Dict[int, Booking] = {}
        self._next_booking_id = 1

    @property
    def bookings(self) -> List[Booking]:
        return list(self._bookings.values())

    def add_room(self, room: Room) -> None:
        self._rooms[room.code] = room

    def book(
        self,
        room_code: str,
        organiser: str,
        start: datetime,
        end: datetime,
        attendees: int,
    ) -> Booking:
        room = self._rooms.get(room_code)
        if room is None:
            raise RoomNotFound(f"Unknown room: {room_code}")

        now = self._clock()
        if start >= end:
            raise InvalidSlot("start must be before end")
        if start.date() != end.date():
            raise InvalidSlot("booking must start and end on the same day")
        if start.time() < time(8, 0) or end.time() > time(20, 0):
            raise InvalidSlot("booking must be within 08:00–20:00")
        if start < now:
            raise InvalidSlot("booking cannot start in the past")
        if attendees < 0:
            raise InvalidSlot("attendees cannot be negative")
        if attendees > room.capacity:
            raise CapacityExceeded(
                f"{attendees} attendees exceed room capacity {room.capacity}"
            )
        if any(
            booking.room_code == room_code
            and start < booking.end
            and booking.start < end
            for booking in self._bookings.values()
        ):
            raise SlotUnavailable(f"Room {room_code} is already booked in that window")

        booking = Booking(
            booking_id=self._next_booking_id,
            room_code=room_code,
            organiser=organiser,
            start=start,
            end=end,
            attendees=attendees,
        )
        self._bookings[booking.booking_id] = booking
        self._next_booking_id += 1
        return booking

    def cancel(self, booking_id: int, requested_by: str) -> None:
        booking = self._bookings.get(booking_id)
        if booking is None:
            raise KeyError(f"Unknown booking id: {booking_id}")
        if booking.organiser != requested_by:
            raise NotOrganiser("Only the organiser can cancel this booking")
        del self._bookings[booking_id]

    def free_rooms(
        self,
        start: datetime,
        end: datetime,
        min_capacity: int,
        needs_projector: bool = False,
    ) -> List[Room]:
        if start >= end:
            raise InvalidSlot("start must be before end")
        available = [
            room
            for room in self._rooms.values()
            if room.capacity >= min_capacity
            and (not needs_projector or room.has_projector)
            and not any(
                booking.room_code == room.code
                and start < booking.end
                and booking.start < end
                for booking in self._bookings.values()
            )
        ]
        return sorted(available, key=lambda room: (room.capacity, room.code))


def _expect_failure(label, action, exception_type):
    try:
        action()
    except exception_type as exc:
        print(f"{label}: {type(exc).__name__}: {exc}")
    else:
        raise AssertionError(f"Demo failure path did not raise {exception_type.__name__}")


if __name__ == "__main__":
    now = datetime(2030, 5, 10, 8, 30)
    service = BookingService(clock=lambda: now)
    service.add_room(Room("R1", 8, True))
    service.add_room(Room("R2", 14, False))
    service.add_room(Room("R3", 20, True))

    slot_start = datetime(2030, 5, 10, 9, 0)
    first = service.book("R1", "Asha", slot_start, datetime(2030, 5, 10, 10, 0), 5)
    print("Successful booking:", first)
    adjacent = service.book(
        "R1", "Dev", datetime(2030, 5, 10, 10, 0), datetime(2030, 5, 10, 11, 40), 4
    )
    print("Adjacent booking (end/start boundary is allowed):", adjacent)
    print("Free rooms:", service.free_rooms(slot_start, datetime(2030, 5, 10, 10, 0), 5, True))

    _expect_failure(
        "Unknown room",
        lambda: service.book("RX", "Asha", slot_start, datetime(2030, 5, 10, 10, 0), 2),
        RoomNotFound,
    )
    _expect_failure(
        "Invalid start/end",
        lambda: service.book("R2", "Asha", slot_start, slot_start, 2),
        InvalidSlot,
    )
    _expect_failure(
        "Outside hours",
        lambda: service.book(
            "R2", "Asha", datetime(2030, 5, 10, 7, 30), datetime(2030, 5, 10, 8, 30), 2
        ),
        InvalidSlot,
    )
    _expect_failure(
        "Past start",
        lambda: service.book(
            "R2", "Asha", datetime(2030, 5, 10, 8, 0), datetime(2030, 5, 10, 8, 30), 2
        ),
        InvalidSlot,
    )
    _expect_failure(
        "Different day",
        lambda: service.book(
            "R2", "Asha", datetime(2030, 5, 10, 19, 0), datetime(2030, 5, 11, 9, 0), 2
        ),
        InvalidSlot,
    )
    _expect_failure(
        "Capacity",
        lambda: service.book("R1", "Asha", datetime(2030, 5, 10, 12, 0), datetime(2030, 5, 10, 13, 0), 9),
        CapacityExceeded,
    )
    _expect_failure(
        "Overlap",
        lambda: service.book("R1", "Asha", slot_start, datetime(2030, 5, 10, 9, 30), 2),
        SlotUnavailable,
    )
    _expect_failure(
        "Not organiser",
        lambda: service.cancel(first.booking_id, "Mira"),
        NotOrganiser,
    )

    client_booking = Booking(
        999, "R2", "Client", datetime(2030, 5, 10, 12, 0), datetime(2030, 5, 10, 13, 40), 3
    )
    print("Client charge for 1 hour 40 minutes:", ClientPolicy().charge(client_booking))
    print("Internal charge:", InternalPolicy().charge(first))
