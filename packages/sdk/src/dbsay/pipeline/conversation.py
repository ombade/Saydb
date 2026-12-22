"""Bounded history of one conversation, kept in the state store (LLD 9.1)."""

from dbsay.models import Turn
from dbsay.store.base import StateStore

MAX_TURNS = 10  # the rewrite reads the last six; a few more cost nothing


class Conversation:
    """Turns hold the standalone question and its SQL. Result rows are never kept."""

    def __init__(
        self,
        store: StateStore,
        connection_id: str,
        conversation_id: str,
        max_turns: int = MAX_TURNS,
    ) -> None:
        self._store = store
        self._connection_id = connection_id
        self._conversation_id = conversation_id
        self._max_turns = max_turns

    def history(self) -> list[Turn]:
        """The latest turns, oldest first."""
        return self._store.turns(self._connection_id, self._conversation_id, self._max_turns)

    def append(self, question: str, sql: str) -> None:
        self._store.save_turn(
            self._connection_id, self._conversation_id, Turn(question=question, sql=sql)
        )
