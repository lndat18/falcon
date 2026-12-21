"""Kiểm thử trạng thái agent giữa các lần chạy."""

from falcon.agent.extraction.state import ChannelSummary, ShipmentState
from falcon.backend.shipments.parties import Channel


def test_pending_returns_only_unseen_ids_in_order() -> None:
    state = ShipmentState(code="AE-1", last_email_id=10)
    assert state.pending([12, 3, 10, 11]) == [11, 12]


def test_new_state_processes_everything() -> None:
    assert ShipmentState(code="AE-1").pending([2, 1]) == [1, 2]


def test_summary_for_missing_channel_is_empty() -> None:
    summary = ShipmentState(code="AE-1").summary_for(Channel.AGENCY)
    assert summary.channel is Channel.AGENCY and summary.summary == ""


def test_state_roundtrips_through_json() -> None:
    state = ShipmentState(
        code="AE-1",
        last_email_id=5,
        channels={Channel.SHIPPER: ChannelSummary(channel=Channel.SHIPPER, summary="ok")},
    )
    assert ShipmentState.model_validate_json(state.model_dump_json()) == state
