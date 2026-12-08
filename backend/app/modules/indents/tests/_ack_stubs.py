"""The acknowledgement DOCUMENT layer, stubbed for mock-only receipt tests (2026-12-08).

`acknowledge_receipt` now saves an `ind_acknowledgements` row and asks whether the
project has a ladder before it applies anything. Tests about the RECEIPT RULES run
with no database, so they stub that layer to its "no ladder configured" answer, which
applies the receipt at once — exactly the path they were written against.
"""
from unittest.mock import AsyncMock

from app.modules.indents import acknowledgement_docs


def no_ladder(monkeypatch) -> None:
    monkeypatch.setattr(acknowledgement_docs, "_lock_indent", AsyncMock())
    monkeypatch.setattr(acknowledgement_docs, "open_for_indents", AsyncMock(return_value={}))
    monkeypatch.setattr(acknowledgement_docs, "next_number", AsyncMock(return_value="ACK-1"))
    monkeypatch.setattr(acknowledgement_docs.ladder, "role_of_position",
                        AsyncMock(return_value=None))
    monkeypatch.setattr(acknowledgement_docs.ladder, "find_ladder",
                        AsyncMock(return_value=None))
    monkeypatch.setattr(acknowledgement_docs, "write_audit", AsyncMock())
