# Copyright (c) 2026 The Letterpress authors
# SPDX-License-Identifier: Apache-2.0
"""The time code of DCF77 on one wire: 1 while the carrier is reduced. Times are in ps, a trace is [(ps, level), ...].

minute(when, free, call, leap)   the bits of the minute that begins at `when` (UTC, a datetime): 59, or 60 with a leap second
wave(minutes, late)              the marks of these minutes in a row, after a silent second. shake: errors. spoil: a wrong one
read(trace)                      what a sender said: a list of Minutes, or Wrong. Checks marks, bits, calendar and order
minutes_of(start, count)         right minutes in a row, with both announcements
lines(bits)                      the fields that the sigrok decoder should print for a minute

Sources: [P] Piester and others, "Time and Frequency Broadcast with DCF77", 43rd PTTI meeting, 2011, pages 187 to 190.
[W] PTB, web page "DCF77 time code": the marks of a minute with a leap second, read as an extract of a search because the site
refuses automatic readers. The zone changes at 01:00 UTC on the last Sunday of March and October (directive 2000/84/EC)."""

import calendar
import sys
from collections import namedtuple
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from standards import need  # noqa: E402

MS, SECOND = 1_000_000_000, 1_000_000_000_000
ZERO, ONE = 100 * MS, 200 * MS                             # [P] page 188
SLACK = round(1e12 / 77_500)                               # one period of the carrier, 12.9 us. The source has no tolerance

Minute = namedtuple("Minute", "when bits free call leap")  # when: UTC at second 0. The bits tell the minute after it


def summer(utc):
    """Is it summer time? From 01:00 UTC on the last Sunday of March to that of October."""
    def last(month):
        day = 31 - datetime(utc.year, month, 31).isoweekday() % 7
        return datetime(utc.year, month, day, 1)
    return last(3) <= utc < last(10)


def bcd(value, count):
    word = value // 10 << 4 | value % 10
    return [word >> k & 1 for k in range(count)]


def minute(when, free=0, call=0, leap=False):
    told = when + timedelta(minutes=1)                     # what is encoded is the minute that follows, [P] page 188
    zone = summer(told)
    local = told + timedelta(hours=1 + zone)
    change = summer(when) != summer(when + timedelta(hours=1))
    soon = leap and when.minute + 60 * when.hour >= 23 * 60                    # the hour before, [P] page 189
    clock, hour = bcd(local.minute, 7), bcd(local.hour, 6)
    date = bcd(local.day, 6) + bcd(local.isoweekday(), 3) + bcd(local.month, 5) + bcd(local.year % 100, 8)
    bits = [0, *(free >> k & 1 for k in range(14)), call, int(change), int(zone), int(not zone), int(soon), 1]
    bits += [*clock, sum(clock) & 1, *hour, sum(hour) & 1, *date, sum(date) & 1]
    return bits + [0] if soon and when.hour == 23 and when.minute == 59 else bits                  # the 61st second, [W]


def minutes_of(start, count, rng=None, leap=None):
    """`leap`: the day at whose end a second is put in (a date)."""
    out = []
    for k in range(count):
        when = start + timedelta(minutes=k)
        free, call = (rng.randrange(1 << 14), rng.randrange(2)) if rng else (0, 0)
        out.append(Minute(when, minute(when, free, call, when.date() == leap), free, call, when.date() == leap))
    return out


def wave(minutes, start=0, late=0, shake=0, rng=None, silent=True, spoil=None):
    """Ends with the mark of the next second 0, so that the last minute is complete. late: how much longer every mark is."""
    seconds = [None] if silent else []
    for one in minutes:
        bits = list(getattr(one, "bits", one))
        seconds += bits + [None]
    seconds.append(0)
    middle = len(seconds) // 2
    middle += next(k for k in range(3) if None not in seconds[middle + k - 1 : middle + k + 2])
    trace = [(start - SECOND, 0)]
    for k, bit in enumerate(seconds):
        if bit is None and not (spoil == "mark 59" and k > middle):
            continue
        wobble = (lambda: rng.choice((-shake, shake))) if shake else (lambda: 0)
        begin = start + k * SECOND + (wobble() if trace[-1][0] > start else 0)
        length = (ONE if bit else ZERO) + late
        if k == middle:
            if spoil == "missing":
                continue
            length += {"length": 5 * SLACK, "half": 50 * MS}.get(spoil, 0)
            begin += 3 * SLACK if spoil == "place" else 0
        trace += [(round(begin), 1), (round(begin + length + wobble()), 0)]
    return trace


def number(bits):
    value = sum(b << k for k, b in enumerate(bits))
    need(value & 15 < 10 and value >> 4 < 10, f"{value:x} is no BCD number")
    return (value >> 4) * 10 + (value & 15)


def when_of(bits):
    """Checks the bits of one minute. Gives the UTC of its second 0."""
    need(len(bits) in (59, 60), f"a minute with {len(bits)} marks")
    need(bits[0] == 0, "second 0 is not 0")
    need(bits[20] == 1, "second 20 is not 1")
    need(bits[17] != bits[18], "neither or both time zones")
    for a, b, name in ((21, 29, "minute"), (29, 36, "hour"), (36, 59, "date")):
        need(sum(bits[a:b]) % 2 == 0, f"wrong parity of the {name}")
    clock, hour, day = number(bits[21:28]), number(bits[29:35]), number(bits[36:42])
    weekday, month, year = number(bits[42:45]), number(bits[45:50]), number(bits[50:58])
    need(clock < 60 and hour < 24 and 1 <= month <= 12 and 1 <= day <= calendar.monthrange(2000 + year, month)[1], "no such time")
    local = datetime(2000 + year, month, day, hour, clock)
    need(local.isoweekday() == weekday, f"day {weekday} of the week for {local:%Y-%m-%d}")
    when = local - timedelta(hours=1 + bits[17], minutes=1)
    need(summer(when + timedelta(minutes=1)) == bool(bits[17]), "the wrong time zone for this date")
    need(bits[16] == (summer(when) != summer(when + timedelta(hours=1))), "A1 does not fit the change of the zone")
    hour_before = when.hour == 23 and (when.month, when.day) in ((6, 30), (12, 31))
    need(not bits[19] or hour_before, "A2 outside the hour before a leap second")
    need((len(bits) == 60) == bool(bits[19] and when.minute == 59), "the length of the minute does not fit A2")
    need(len(bits) == 59 or bits[59] == 0, "second 59 of a long minute is not 0")
    return when


def read(trace, slack=SLACK):
    """Only minutes between two silent seconds are read. The first mark sets the grid of seconds."""
    marks, up = [], None
    for ps, on in trace:
        if on and up is None:
            up = ps
        elif not on and up is not None:
            marks.append((up, ps - up))
            up = None
    need(len(marks) > 60, f"only {len(marks)} marks")
    seconds, first = {}, marks[0][0]
    for ps, length in marks:
        k = round((ps - first) / SECOND)
        off = ps - first - k * SECOND
        need(abs(off) <= slack, f"second {k} begins {off / 1e6:.1f} us beside its place")
        need(k not in seconds, f"two marks in second {k}")
        bit = int(length > 150 * MS)
        need(abs(length - (ONE if bit else ZERO)) <= slack, f"a mark of {length / MS:.3f} ms in second {k}")
        seconds[k] = bit
    empty = [k for k in range(max(seconds)) if k not in seconds]
    if trace[0][1] == 0 and first - trace[0][0] >= SECOND:
        empty.insert(0, -1)                                # a silent second was seen before the first mark
    need(len(empty) > 1, "no silent second at the end of a minute")
    need(max(seconds) - empty[-1] <= 60, "no silent second for more than a minute")
    out = []
    for a, b in zip(empty, empty[1:]):
        bits = [seconds[k] for k in range(a + 1, b)]
        when = when_of(bits)
        if out:
            step = when - out[-1].when
            need(step == timedelta(minutes=1), f"from one minute to the next the time goes on by {step}")
            need(bits[19] == out[-1].bits[19] or when.minute == 0, "A2 changes inside the hour")
        out.append(Minute(when, bits, sum(b << k for k, b in enumerate(bits[1:15])), bits[15], bool(bits[19])))
    return out


def lines(bits):
    told = when_of(bits) + timedelta(minutes=1)
    local = told + timedelta(hours=1 + bits[17])
    active = ("not ", "")
    out = [
        "Start of minute (always 0)", "Special bits: " + "".join(map(str, reversed(bits[1:15]))), f"Call bit: {active[bits[15]]}set",
        f"Summer time announcement: {active[bits[16]]}active", f"CEST: {active[bits[17]]}in effect", f"CET: {active[bits[18]]}in effect",
        f"Leap second announcement: {active[bits[19]]}active", "Start of encoded time (always 1)", f"Minutes: {local.minute}",
        "Minute parity: OK", f"Hours: {local.hour}", "Hour parity: OK", f"Day: {local.day}",
        f"Day of week: {local.isoweekday()} ({calendar.day_name[local.weekday()]})", f"Month: {local.month} ({calendar.month_name[local.month]})",
        f"Year: {local.year % 100}", "Date parity: OK",
    ]  # fmt: skip
    return out + ["Invalid DCF77 bit: 59"] if len(bits) == 60 else out
