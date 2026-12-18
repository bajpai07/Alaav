import pytest
from alaav import states


def test_legal_transitions_exact_set():
    assert set(states.TRANSITIONS) == {
        ("HELD", "CONFIRMED"), ("HELD", "DECLINED"), ("HELD", "EXPIRED"), ("HELD", "CANCELLED"),
        ("CONFIRMED", "ARRIVED"), ("CONFIRMED", "RELEASED"), ("CONFIRMED", "CANCELLED"),
    }


@pytest.mark.parametrize("terminal", ["ARRIVED", "DECLINED", "EXPIRED", "RELEASED", "CANCELLED"])
def test_terminal_states_have_no_exits(terminal):
    assert not [t for t in states.TRANSITIONS if t[0] == terminal]


def test_acknowledged_is_cut():
    assert "ACKNOWLEDGED" not in states.HOLD_STATES


def test_every_transition_conserves_beds():
    for (_, _), spec in states.TRANSITIONS.items():
        assert spec.d_available + spec.d_held + spec.d_occupied == 0


def test_expiry_only_by_scheduler_and_shelter_actions_only_by_shelter():
    assert states.TRANSITIONS[("HELD", "EXPIRED")].roles == {"scheduler"}
    for to in ("CONFIRMED", "DECLINED"):
        assert states.TRANSITIONS[("HELD", to)].roles == {"shelter"}
