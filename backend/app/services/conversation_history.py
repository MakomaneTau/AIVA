import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from heapq import nlargest
from itertools import groupby
from sqlite3 import Connection
from unicodedata import normalize

from app.database.connection import get_db_connection
from app.services.memory.memory_commands import MemoryCommandService
from app.services.retrieval import search_terms


THREAD = r"(?:conversation|chat|thread)"
PREVIOUS = r"(?:previous|last|prior|earlier)"
PREVIOUS_THREAD = rf"{PREVIOUS} {THREAD}"
TOPIC_REQUEST = re.compile(
    rf"(?:(?:do you )?remember|find|search for|look up) "
    rf"(?:(?:a|the|our|that|my) )?(?:(?:{PREVIOUS}|saved|past) )?"
    rf"{THREAD} (?:about|on) (?P<topic>.+?)(?: please)?"
    r"|(?:do you )?remember (?:that|the) (?P<item>.+?) (?:that )?i asked you to .+"
)
LIST_REQUEST = re.compile(
    r"(?:and )?(?:(?:give|gave|show|get|read|list)(?: me)? )?"
    r"(?:a list of )?(?:(?:all|the|my|our) )*"
    r"(?:(?:previous|past|earlier|saved|prior|older) )?(?:conversations|chats|threads)"
    r"(?: (?:we|you|i)(?:'ve| have)? had)?(?: please)?"
)
TITLE_REQUEST = re.compile(rf"read (?:the )?{THREAD} (?:called|titled|named) (.+)")
LATEST_REQUEST = re.compile(
    rf"(?:(?:show|list|read|get|retrieve|recall)(?: me)? )?"
    rf"(?:(?:my|the|our) )?(?:{PREVIOUS_THREAD}|{PREVIOUS} prompts|"
    rf"(?:prompts|messages)(?: i (?:sent|made))? (?:from|in) (?:my |the |our )?{PREVIOUS_THREAD})"
    rf"|what did i (?:ask|say) (?:in|during) (?:my |the |our )?{PREVIOUS_THREAD}"
    rf"|(?:get|show|list)(?: me)? (?:the |my )?(?:chats|messages|prompts) from "
    rf"(?:the |my )?(?:other )?{PREVIOUS} (?:messages|chats|conversations)"
    rf"|i want (?:something )?(?:uh )?(?:my )?{PREVIOUS} prompts(?: (?:that )?i (?:made|sent))?"
)
CONTINUATION_REQUEST = re.compile(
    rf"(?:resume|continue) (?:(?:my|the|our|a) )?"
    rf"(?:(?P<which>latest|saved|{PREVIOUS}|most recent) )?{THREAD}"
    r"(?: (?:called|titled|named) (?P<title>.+?)| (?:about|on) (?P<topic>.+?)|"
    r" from (?:last time|earlier))?(?: please)?"
)
REQUEST_PREFIX = re.compile(r"^(?:hey (?:aiva|eva) |please |um |uh |can you |could you )+")
HISTORY_REQUESTS = (TOPIC_REQUEST, LIST_REQUEST, TITLE_REQUEST, LATEST_REQUEST, CONTINUATION_REQUEST)
FOLLOW_UP_WORDS = frozenset({
    "again", "ahead", "bye", "continue", "elaborate", "expand", "finish", "go", "going",
    "hello", "hey", "hi", "keep", "more", "next", "ok", "okay", "please", "proceed",
    "sure", "thank", "thanks", "then", "yes",
})


def _normalize(text: str) -> str:
    text = normalize("NFKC", text).casefold().replace("’", "'")
    return re.sub(r"[^\w'#+]+", " ", text).strip()


def _normalize_request(text: str) -> str:
    return REQUEST_PREFIX.sub("", _normalize(text))


def _is_command(text: str) -> bool:
    request = _normalize_request(text)
    return (
        any(pattern.fullmatch(request) for pattern in HISTORY_REQUESTS)
        or MemoryCommandService.list_command.fullmatch(text.strip()) is not None
        or MemoryCommandService.change_command.fullmatch(text.strip()) is not None
    )


@dataclass(frozen=True)
class _SavedTurn:
    session_id: str
    title: str
    message_id: int
    created_at: str
    user: str
    assistant: str = ""


class ConversationHistory:
    @staticmethod
    def _saved_chats(connection: Connection, exclude: str | None = None, *, with_prompts: bool = False):
        return connection.execute(
            """
            SELECT id, title, created_at, updated_at FROM conversations
            WHERE id IS NOT ? AND (NOT ? OR EXISTS (
                SELECT 1 FROM messages WHERE conversation_id = conversations.id AND role = 'user'
            ))
            ORDER BY updated_at DESC, id DESC
            """,
            (exclude, with_prompts),
        )

    def list_conversations(self) -> list[dict]:
        with get_db_connection() as connection:
            return [dict(row) for row in self._saved_chats(connection)]

    def previous_prompts(self, message: str, session_id: str) -> str | None:
        request = _normalize_request(message)
        if topic_match := TOPIC_REQUEST.fullmatch(request):
            return self.find_saved_prompts(topic_match["topic"] or topic_match["item"])

        selection = TITLE_REQUEST.fullmatch(request)
        listing = LIST_REQUEST.fullmatch(request)
        if not (selection or listing or LATEST_REQUEST.fullmatch(request)):
            return None

        with get_db_connection() as connection:
            chats = self._saved_chats(connection, session_id, with_prompts=True)
            if listing:
                entries = [f'{chat["updated_at"][:10]} — {chat["title"] or "Untitled"}' for chat in chats]
                if not entries:
                    return "There are no other saved conversations yet."
                return "\n".join([
                    "Your previous conversations, most recent first.",
                    *entries,
                    "Say ‘read the chat called’ followed by its title. For repeated titles, I’ll read the most recent.",
                ])

            if selection:
                conversation = next(
                    (chat for chat in chats if _normalize(chat["title"] or "Untitled") == selection[1]),
                    None,
                )
                if conversation is None:
                    return "I couldn't find a saved chat with that title. Say ‘previous conversations’ to hear the list."
                heading = f'Your prompts from “{conversation["title"] or "Untitled"}”'
            else:
                conversation = chats.fetchone()
                if conversation is None:
                    return "There are no other saved conversations with prompts yet."
                heading = f'Your prompts from the most recent other conversation, “{conversation["title"] or "Untitled"}”'

            prompts = connection.execute(
                """
                SELECT content FROM messages
                WHERE conversation_id = ? AND role = 'user' ORDER BY id
                """,
                (conversation["id"],),
            )
            return "\n".join([heading, *(f"{index}. {row['content']}" for index, row in enumerate(prompts, 1))])

    def resolve_continuation(self, message: str, session_id: str | None) -> tuple[str | None, str] | None:
        request = CONTINUATION_REQUEST.fullmatch(_normalize_request(message))
        if request is None:
            return None

        exclude = session_id if request["which"] in {"previous", "prior", "earlier"} else None
        if topic := request["topic"]:
            terms = set(search_terms(topic))
            with get_db_connection() as connection:
                titled_matches = [
                    chat for chat in self._saved_chats(connection, exclude, with_prompts=True)
                    if terms and terms.issubset(search_terms(chat["title"] or "Untitled"))
                ]
            exact = next((chat for chat in titled_matches if _normalize(chat["title"] or "Untitled") == topic), None)
            if exact or len(titled_matches) == 1:
                chat = exact or titled_matches[0]
                return chat["id"], f'Resumed “{chat["title"] or "Untitled"}”.'

            matches = self._search(topic, exclude, limit=2, strict=True, distinct="session_id")
            if len(titled_matches) > 1 or (len(matches) > 1 and matches[0][0] == matches[1][0]):
                return None, (
                    f'I found several saved conversations about “{topic}”. '
                    'Say “resume the chat called” followed by its title.'
                )
            if not matches:
                return None, f'I couldn’t find a saved conversation about “{topic}”.'
            _, turn = matches[0]
            return turn.session_id, f'Resumed “{turn.title}”.'

        with get_db_connection() as connection:
            chats = self._saved_chats(connection, exclude, with_prompts=True)
            if title := request["title"]:
                chat = next((row for row in chats if _normalize(row["title"] or "Untitled") == title), None)
                if chat is None:
                    return None, "I couldn't find a saved chat with that title. Say ‘previous conversations’ to hear the list."
            else:
                chat = chats.fetchone()
                if chat is None:
                    return None, "There are no matching saved conversations to resume yet."
            return chat["id"], f'Resumed “{chat["title"] or "Untitled"}”.'

    def find_saved_prompts(self, topic: str) -> str:
        matches = self._search(topic, None, limit=5, strict=True, distinct="user")
        if not matches:
            return f'I couldn’t find a saved prompt that mentions “{topic}”. Do you remember another word from it?'

        results = [f'Saved conversations about “{topic}”, best matches first.']
        terms = set(search_terms(topic))
        for _, turn in matches:
            prompt = self._preview(turn.user, terms, 320)
            results.append(f'{turn.title}, {turn.created_at[:10]} — “{prompt}”')
            if not terms.issubset(search_terms(turn.user)) and turn.assistant:
                results.append(f'AIVA replied “{self._preview(turn.assistant, terms, 320)}”')
        return "\n".join(results)

    def retrieve_relevant_turns(
        self,
        message: str,
        session_id: str,
        *,
        limit: int = 3,
        before_message_id: int | None = None,
    ) -> list[dict]:
        """Return relevant saved dialogue from outside the active prompt window."""
        matches = self._search(message, session_id, limit=limit, before_message_id=before_message_id)
        terms = set(search_terms(message)) - FOLLOW_UP_WORDS
        return [
            {
                "session_id": turn.session_id,
                "title": turn.title,
                "created_at": turn.created_at,
                "user": self._preview(turn.user, terms, 350),
                "assistant": self._preview(turn.assistant, terms, 450),
            }
            for _, turn in matches
        ]

    @staticmethod
    def _preview(text: str, terms: set[str], limit: int) -> str:
        encoded = text.encode("utf-8")
        if len(encoded) <= limit:
            return text
        match = next(
            (word for word in re.finditer(r"\S+", text) if not terms.isdisjoint(search_terms(word.group()))),
            None,
        )
        anchor = len(text[:match.start()].encode("utf-8")) if match else 0
        marker = " … "
        width = limit - 2 * len(marker.encode("utf-8"))
        start = min(max(0, anchor - width // 4), len(encoded) - width)
        end = start + width
        fragment = encoded[start:end].decode("utf-8", errors="ignore").strip()
        return f'{marker.lstrip() if start else ""}{fragment}{marker.rstrip() if end < len(encoded) else ""}'

    def _search(
        self,
        topic: str,
        exclude: str | None,
        *,
        limit: int,
        before_message_id: int | None = None,
        strict: bool = False,
        distinct: str | None = None,
    ) -> list[tuple[int, _SavedTurn]]:
        query_words = tuple(word for word in search_terms(topic) if strict or word not in FOLLOW_UP_WORDS)
        if not query_words or limit < 1:
            return []
        query_terms = set(query_words)
        minimum = len(query_terms) if strict else min(2, len(query_terms))
        phrase = f" {' '.join(query_words)} "

        def has_history_term(text):
            normalized = normalize("NFKC", text).casefold()
            return any(term in normalized for term in query_terms)

        def matches(connection):
            connection.create_function("has_history_term", 1, has_history_term)
            for turn in self._candidate_turns(connection, exclude, before_message_id):
                if not strict and not turn.assistant:
                    continue
                user_words = search_terms(turn.user)
                assistant_words = search_terms(turn.assistant)
                shared = query_terms.intersection(user_words + assistant_words)
                if len(shared) < minimum:
                    continue
                exact = any(phrase in f" {' '.join(words)} " for words in (user_words, assistant_words))
                score = 2 * len(shared) + int(exact)
                yield score, turn

        def rank(match):
            score, turn = match
            return score, turn.message_id

        with get_db_connection() as connection:
            found = matches(connection)
            if distinct:
                best = {}
                for match in found:
                    _, turn = match
                    key = _normalize_request(turn.user) if distinct == "user" else turn.session_id
                    if key not in best or rank(match) > rank(best[key]):
                        best[key] = match
                found = best.values()
            return nlargest(limit, found, key=rank)

    @staticmethod
    def _candidate_turns(
        connection: Connection, exclude: str | None, before_message_id: int | None
    ) -> Iterator[_SavedTurn]:
        # Retrieve complete text for candidate turns alone. Older messages are paired
        # by their preceding user prompt because they have no explicit turn ID.
        rows = connection.execute(
            """
            WITH turn_messages AS (
                SELECT id, COALESCE(turn_id, MAX(CASE WHEN role = 'user' THEN id END) OVER (
                    PARTITION BY conversation_id ORDER BY COALESCE(turn_id, id), id
                )) AS user_id
                FROM messages
                WHERE role IN ('user', 'assistant')
                  AND (conversation_id IS NOT ? OR COALESCE(turn_id, id) < ?)
            ), candidate_turns AS (
                SELECT DISTINCT t.user_id
                FROM turn_messages t JOIN messages m ON m.id = t.id
                WHERE t.user_id IS NOT NULL AND has_history_term(m.content)
            )
            SELECT t.user_id, m.role, m.conversation_id, m.content, m.created_at, m.metadata, c.title
            FROM turn_messages t
            JOIN candidate_turns candidate ON candidate.user_id = t.user_id
            JOIN messages m ON m.id = t.id
            JOIN conversations c ON c.id = m.conversation_id
            ORDER BY t.user_id, m.id
            """,
            (exclude, before_message_id),
        )
        for user_id, turn in groupby(rows, key=lambda row: row["user_id"]):
            user = next(turn)
            if user["role"] != "user" or _is_command(user["content"]):
                continue
            assistant = ""
            for row in turn:
                metadata = json.loads(row["metadata"]) if row["metadata"] else {}
                if not (metadata.get("interrupted") or metadata.get("tool_calls")) and row["content"].strip():
                    assistant = row["content"]
            yield _SavedTurn(
                user["conversation_id"], user["title"] or "Untitled", user_id,
                user["created_at"], user["content"], assistant,
            )
