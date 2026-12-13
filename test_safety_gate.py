"""Standalone unittest suite for safety_gate."""

from __future__ import annotations

import copy
import unittest

import safety_gate


def _make_row(
    row_key: str,
    *,
    shop: str = "shop_a",
    room: str = "room_1",
    person_key: str = "p1",
    role: str = "host",
    actual_start: str | None = "2026-06-01T10:00:00+08:00",
    actual_end: str | None = "2026-06-01T12:00:00+08:00",
    sessions: list[str] | None = None,
    gmv: str | None = "1000.00",
) -> dict[str, object]:
    return {
        "row_key": row_key,
        "shop": shop,
        "room": room,
        "person_key": person_key,
        "role": role,
        "actual_start": actual_start,
        "actual_end": actual_end,
        "sessions": ["S001"] if sessions is None else sessions,
        "gmv": gmv,
    }


class TestSafetyGate(unittest.TestCase):
    def test_empty_rows_returns_empty_dict(self) -> None:
        self.assertEqual(safety_gate.check([]), {})

    def test_valid_adjacent_handovers_and_cross_shop_isolation(self) -> None:
        rows = [
            _make_row(
                "r1",
                shop="shop_a",
                room="room_1",
                person_key="alice",
                role="host",
                actual_start="2026-06-01T10:00:00+08:00",
                actual_end="2026-06-01T12:00:00+08:00",
                sessions=["S001"],
                gmv="5200.50",
            ),
            _make_row(
                "r2",
                shop="shop_a",
                room="room_1",
                person_key="bob",
                role="host",
                actual_start="2026-06-01T12:00:00+08:00",
                actual_end="2026-06-01T14:00:00+08:00",
                sessions=["S001"],
                gmv="3100.00",
            ),
            _make_row(
                "r3",
                shop="shop_a",
                room="room_1",
                person_key="carol",
                role="assistant",
                actual_start="2026-06-01T10:00:00+08:00",
                actual_end="2026-06-01T14:00:00+08:00",
                sessions=["S001"],
                gmv=None,
            ),
            _make_row(
                "r4",
                shop="shop_b",
                room="room_1",
                person_key="alice",
                role="host",
                actual_start="2026-06-01T10:30:00+08:00",
                actual_end="2026-06-01T13:00:00+08:00",
                sessions=["S901"],
                gmv="800.00",
            ),
        ]
        snapshot = copy.deepcopy(rows)
        self.assertEqual(safety_gate.check(rows), {})
        self.assertEqual(rows, snapshot)

    def test_person_overlap_cross_room_and_cross_role(self) -> None:
        rows = [
            _make_row(
                "cross_room_1",
                room="room_1",
                person_key="alice",
                role="host",
                actual_start="2026-06-01T10:00:00+08:00",
                actual_end="2026-06-01T12:00:00+08:00",
            ),
            _make_row(
                "cross_room_2",
                room="room_2",
                person_key="alice",
                role="host",
                actual_start="2026-06-01T11:30:00+08:00",
                actual_end="2026-06-01T13:00:00+08:00",
            ),
            _make_row(
                "cross_role_host",
                room="room_3",
                person_key="bob",
                role="host",
                actual_start="2026-06-01T14:00:00+08:00",
                actual_end="2026-06-01T16:00:00+08:00",
            ),
            _make_row(
                "cross_role_asst",
                room="room_3",
                person_key="bob",
                role="assistant",
                actual_start="2026-06-01T15:00:00+08:00",
                actual_end="2026-06-01T17:00:00+08:00",
                gmv=None,
            ),
        ]
        self.assertEqual(
            safety_gate.check(rows),
            {
                "cross_room_1": ["PERSON_OVERLAP"],
                "cross_room_2": ["PERSON_OVERLAP"],
                "cross_role_host": ["PERSON_OVERLAP"],
                "cross_role_asst": ["PERSON_OVERLAP"],
            },
        )

    def test_nested_intervals_host_overlap_marks_outer_and_all_disjoint_inners(self) -> None:
        rows = [
            _make_row(
                "outer",
                person_key="h1",
                actual_start="2026-06-01T09:00:00+08:00",
                actual_end="2026-06-01T18:00:00+08:00",
            ),
            _make_row(
                "inner_1",
                person_key="h2",
                actual_start="2026-06-01T10:00:00+08:00",
                actual_end="2026-06-01T11:00:00+08:00",
            ),
            _make_row(
                "inner_2",
                person_key="h3",
                actual_start="2026-06-01T13:00:00+08:00",
                actual_end="2026-06-01T14:00:00+08:00",
            ),
            _make_row(
                "after_adj",
                person_key="h4",
                actual_start="2026-06-01T18:00:00+08:00",
                actual_end="2026-06-01T20:00:00+08:00",
            ),
        ]
        self.assertEqual(
            safety_gate.check(rows),
            {
                "outer": ["HOST_OVERLAP"],
                "inner_1": ["HOST_OVERLAP"],
                "inner_2": ["HOST_OVERLAP"],
            },
        )

    def test_nested_intervals_person_overlap_across_rooms(self) -> None:
        rows = [
            _make_row(
                "p_outer",
                room="room_1",
                person_key="alice",
                actual_start="2026-06-01T09:00:00+08:00",
                actual_end="2026-06-01T17:00:00+08:00",
            ),
            _make_row(
                "p_inner_1",
                room="room_2",
                person_key="alice",
                actual_start="2026-06-01T10:00:00+08:00",
                actual_end="2026-06-01T11:00:00+08:00",
            ),
            _make_row(
                "p_inner_2",
                room="room_3",
                person_key="alice",
                actual_start="2026-06-01T14:00:00+08:00",
                actual_end="2026-06-01T15:00:00+08:00",
            ),
            _make_row(
                "p_clean_adj",
                room="room_2",
                person_key="alice",
                actual_start="2026-06-01T17:00:00+08:00",
                actual_end="2026-06-01T19:00:00+08:00",
            ),
        ]
        self.assertEqual(
            safety_gate.check(rows),
            {
                "p_outer": ["PERSON_OVERLAP"],
                "p_inner_1": ["PERSON_OVERLAP"],
                "p_inner_2": ["PERSON_OVERLAP"],
            },
        )

    def test_midnight_crossing_preserved_adjacent_allowed_and_overlap_caught(self) -> None:
        valid_rows = [
            _make_row(
                "night_1",
                room="room_1",
                person_key="alice",
                actual_start="2026-06-01T22:00:00+08:00",
                actual_end="2026-06-02T02:00:00+08:00",
                sessions=["S_NIGHT"],
            ),
            _make_row(
                "morning_adj",
                room="room_1",
                person_key="alice",
                actual_start="2026-06-02T02:00:00+08:00",
                actual_end="2026-06-02T04:00:00+08:00",
                sessions=["S_NIGHT"],
            ),
        ]
        self.assertEqual(safety_gate.check(valid_rows), {})

        overlap_rows = [
            _make_row(
                "night_utc",
                room="room_1",
                person_key="alice",
                actual_start="2026-06-01T14:00:00Z",
                actual_end="2026-06-01T18:00:00Z",
                sessions=["S_NIGHT"],
            ),
            _make_row(
                "next_day_overlap",
                room="room_2",
                person_key="alice",
                actual_start="2026-06-02T01:30:00+08:00",
                actual_end="2026-06-02T03:00:00+08:00",
                sessions=["S_NEXT"],
            ),
        ]
        self.assertEqual(
            safety_gate.check(overlap_rows),
            {
                "night_utc": ["PERSON_OVERLAP"],
                "next_day_overlap": ["PERSON_OVERLAP"],
            },
        )

    def test_assistant_credit_including_zero(self) -> None:
        rows = [
            _make_row("asst_zero", person_key="a1", role="assistant", sessions=["S1"], gmv="0"),
            _make_row("asst_zero_dec", person_key="a2", role="assistant", sessions=[], gmv="0.00"),
            _make_row("asst_pos", person_key="a3", role="assistant", sessions=["S1"], gmv="99.50"),
            _make_row("asst_null", person_key="a4", role="assistant", sessions=[], gmv=None),
        ]
        self.assertEqual(
            safety_gate.check(rows),
            {
                "asst_zero": ["ASSISTANT_CREDIT"],
                "asst_zero_dec": ["ASSISTANT_CREDIT"],
                "asst_pos": ["ASSISTANT_CREDIT"],
            },
        )

    def test_no_session_when_person_has_sales(self) -> None:
        rows = [
            _make_row("host_sales_no_sess", room="room_1", person_key="h1", sessions=[], gmv="120.00"),
            _make_row("host_zero_no_sess", room="room_2", person_key="h2", sessions=[], gmv="0.00"),
            _make_row("host_null_no_sess", room="room_3", person_key="h3", sessions=[], gmv=None),
            _make_row("host_blank_sess", room="room_4", person_key="h4", sessions=["  "], gmv="50"),
        ]
        self.assertEqual(
            safety_gate.check(rows),
            {
                "host_sales_no_sess": ["NO_SESSION"],
                "host_blank_sess": ["NO_SESSION"],
            },
        )

    def test_missing_handover_either_or_both_ends(self) -> None:
        rows = [
            _make_row("miss_start", person_key="h1", actual_start=None),
            _make_row("miss_end", person_key="h2", actual_end=None),
            _make_row("miss_both", person_key="h3", actual_start=None, actual_end=None),
            _make_row("valid_host", person_key="h4"),
        ]
        self.assertEqual(
            safety_gate.check(rows),
            {
                "miss_start": ["MISSING_HANDOVER"],
                "miss_end": ["MISSING_HANDOVER"],
                "miss_both": ["MISSING_HANDOVER"],
            },
        )

    def test_bad_time_reversed_equal_and_naive(self) -> None:
        rows = [
            _make_row(
                "reversed",
                person_key="h1",
                actual_start="2026-06-01T14:00:00+08:00",
                actual_end="2026-06-01T12:00:00+08:00",
            ),
            _make_row(
                "zero_len",
                person_key="h2",
                actual_start="2026-06-01T12:00:00+08:00",
                actual_end="2026-06-01T12:00:00+08:00",
            ),
            _make_row(
                "naive_tz",
                person_key="h3",
                actual_start="2026-06-01T10:00:00",
                actual_end="2026-06-01T12:00:00+08:00",
            ),
            _make_row(
                "tz_reversed",
                person_key="h4",
                actual_start="2026-06-01T16:00:00Z",
                actual_end="2026-06-01T23:00:00+08:00",
            ),
        ]
        self.assertEqual(
            safety_gate.check(rows),
            {
                "reversed": ["BAD_TIME"],
                "zero_len": ["BAD_TIME"],
                "naive_tz": ["BAD_TIME"],
                "tz_reversed": ["BAD_TIME"],
            },
        )

    def test_multiple_violations_deduplicated_and_sorted(self) -> None:
        rows = [
            _make_row(
                "combo_asst",
                room="room_1",
                person_key="alice",
                role="assistant",
                actual_start="2026-06-01T10:00:00+08:00",
                actual_end="2026-06-01T14:00:00+08:00",
                sessions=[],
                gmv="300.00",
            ),
            _make_row(
                "overlap_1",
                room="room_2",
                person_key="alice",
                role="host",
                actual_start="2026-06-01T11:00:00+08:00",
                actual_end="2026-06-01T12:00:00+08:00",
            ),
            _make_row(
                "overlap_2",
                room="room_3",
                person_key="alice",
                role="host",
                actual_start="2026-06-01T12:30:00+08:00",
                actual_end="2026-06-01T13:30:00+08:00",
            ),
        ]
        self.assertEqual(
            safety_gate.check(rows),
            {
                "combo_asst": ["ASSISTANT_CREDIT", "NO_SESSION", "PERSON_OVERLAP"],
                "overlap_1": ["PERSON_OVERLAP"],
                "overlap_2": ["PERSON_OVERLAP"],
            },
        )

    def test_empty_or_duplicate_row_key_raises_value_error(self) -> None:
        for bad_key in ("", "   ", None):
            with self.subTest(bad_key=bad_key):
                row = _make_row("ok")
                row["row_key"] = bad_key
                with self.assertRaises(ValueError):
                    safety_gate.check([row])

        dup_rows = [_make_row("dup_1", person_key="h1"), _make_row("dup_1", person_key="h2")]
        with self.assertRaises(ValueError):
            safety_gate.check(dup_rows)

    def test_input_rows_are_never_mutated_on_blocked_output(self) -> None:
        rows = [
            _make_row("r1", room="room_1", person_key="h1", sessions=[]),
            _make_row("r2", room="room_1", person_key="h2"),
        ]
        snapshot = copy.deepcopy(rows)
        result = safety_gate.check(rows)
        self.assertEqual(
            result,
            {
                "r1": ["HOST_OVERLAP", "NO_SESSION"],
                "r2": ["HOST_OVERLAP"],
            },
        )
        self.assertEqual(rows, snapshot)


if __name__ == "__main__":
    unittest.main()
