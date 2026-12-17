import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone, tzinfo
from heapq import nlargest
from itertools import groupby, islice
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
SPOKEN_FILLER = r"(?:hey )?(?:aiva|eva) |um |uh |okay |well "
SPOKEN_PREFIX = re.compile(rf"^(?:{SPOKEN_FILLER})+")
REQUEST_PREFIX = re.compile(rf"^(?:{SPOKEN_FILLER}|please |(?:can|could|will|would) you |tell me )+")
COUNT_WORDS = {
    word: count for count, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
        "fifteen sixteen seventeen eighteen nineteen twenty".split()
    )
}
UNITS = "|".join(word for word, count in COUNT_WORDS.items() if 1 <= count <= 9)
TENS = "twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety"
WORD_COUNT = rf"(?:{'|'.join(COUNT_WORDS)}|(?:{TENS})(?: (?:{UNITS}))?)"
COUNT = rf"(?:\d+|{WORD_COUNT}|(?:(?:{UNITS}) )?(?:hundred|thousand|million)(?: (?:and )?{WORD_COUNT})?)"
COUNTED_PROMPTS = re.compile(
    rf"(?:(?P<asked>what did i ask(?: you)?)(?: in| from)? |"
    rf"(?:what (?:are|were|was|is)|(?:show|list|read|give)(?: me)?) )?"
    rf"(?:my |the )?{PREVIOUS} (?P<count>(?:(?:minus|negative) )?{COUNT}) prompts?"
    rf"(?: in this {THREAD})?(?: please)?"
)
LAST_REQUEST = re.compile(rf"what did i ask(?: you)?(?: last)?(?: in this {THREAD})?(?: please)?")
FIRST_QUESTION = re.compile(
    rf"what (?:was|is) my first question(?: in this {THREAD})?(?: please)?"
)
PREVIOUS_RESPONSE = re.compile(
    rf"what (?:was|is) your {PREVIOUS} (?:response|answer|reply)(?: in this {THREAD})?(?: please)?"
)
YESTERDAY_REQUEST = re.compile(
    rf"what did i ask(?: you)?(?: (?P<active>in this {THREAD}))? yesterday"
    rf"(?: (?P<active_after>in this {THREAD}))?(?: please)?"
)
DISCUSSION_REQUEST = re.compile(r"what did we (?:discuss|talk) about (?P<topic>.+?)(?: please)?")
DISCUSSION_TIME = re.compile(
    r"(?:when|where|did) (?:did |have )?we (?:discuss(?:ed)?|talk(?:ed)? about|speak about)"
    r"(?: (?P<topic>.*?))?(?P<saved> in (?:a |an |the )?(?:previous|another|other|earlier|saved) (?:chat|conversation))?"
    r"(?: please)?"
)
HISTORY_REQUESTS = (
    DISCUSSION_TIME,
    TOPIC_REQUEST, LIST_REQUEST, TITLE_REQUEST, LATEST_REQUEST, CONTINUATION_REQUEST,
    COUNTED_PROMPTS, LAST_REQUEST, FIRST_QUESTION, PREVIOUS_RESPONSE, YESTERDAY_REQUEST, DISCUSSION_REQUEST,
)
QUESTION_OPENING = re.compile(
    r"(?:what|when|where|which|who|whom|whose|why|how(?! to\b)|am|are|is|was|were|"
    r"can|could|do|does|did|have|has|had|will|would|shall|should|may|might|must)\b"
)
REQUEST_OPENING = re.compile(
    r"(?:please|let's|i (?:want|need) you to|"
    r"add|calculate|check|compare|create|define|describe|explain|find|give|help|"
    r"list|make|read|review|rewrite|search|show|summari[sz]e|tell|translate|write)\b"
)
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


def _is_question(text: str) -> bool:
    opening = SPOKEN_PREFIX.sub("", _normalize(text))
    return "?" in normalize("NFKC", text) or QUESTION_OPENING.match(opening) is not None


def _is_question_or_request(text: str) -> bool:
    return _is_question(text) or REQUEST_OPENING.match(SPOKEN_PREFIX.sub("", _normalize(text))) is not None


def _is_visible_answer(content: str, metadata: str | None) -> bool:
    details = json.loads(metadata) if metadata else {}
    return bool(content.strip()) and not any(
        details.get(key) for key in ("interrupted", "tool_calls", "approval_request_id", "approval_id")
    )


def _stored_datetime(stamp: str) -> datetime:
    value = datetime.fromisoformat(stamp)
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _utc_timestamp(stamp: str) -> str:
    return _stored_datetime(stamp).astimezone(timezone.utc).isoformat(timespec="microseconds")


@dataclass(frozen=True)
class _SavedTurn:
    session_id: str
    title: str
    message_id: int
    created_at: str
    user: str
    assistant: str = ""
    assistant_created_at: str | None = None


class ConversationHistory:
    def __init__(
        self, *, clock: Callable[[], datetime] | None = None, local_timezone: tzinfo | None = None
    ):
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._local_timezone = local_timezone

    @staticmethod
    def _saved_chats(
        connection: Connection,
        exclude: str | None = None,
        *,
        with_prompts: bool = False,
        before_message_id: int | None = None,
    ):
        return connection.execute(
            """
            SELECT id, title, created_at, updated_at FROM conversations
            WHERE id IS NOT :exclude AND (NOT :with_prompts OR EXISTS (
                SELECT 1 FROM messages WHERE conversation_id = conversations.id AND role = 'user'
                  AND (:before_message_id IS NULL OR id < :before_message_id)
            ))
            ORDER BY updated_at DESC, id DESC
            """,
            {"exclude": exclude, "with_prompts": with_prompts, "before_message_id": before_message_id},
        )

    def list_conversations(self) -> list[dict]:
        with get_db_connection() as connection:
            return [dict(row) for row in self._saved_chats(connection)]

    def previous_prompts(self, message: str, session_id: str, *, before_message_id: int) -> str | None:
        request = _normalize_request(message)
        if counted := COUNTED_PROMPTS.fullmatch(request):
            value = counted["count"]
            digits = value.lstrip("0")
            if value.isdecimal() and len(digits) <= 2 and not re.search(r"[-−]\s*\d", normalize("NFKC", message)):
                count = int(digits or "0")
            else:
                count = COUNT_WORDS.get(value, 0)
            if not 1 <= count <= 20:
                return "Ask for between 1 and 20 previous prompts."
            return self._recent_prompts(session_id, before_message_id, count, asked=bool(counted["asked"]))
        if LAST_REQUEST.fullmatch(request):
            return self._recent_prompts(session_id, before_message_id, 1, asked=True)
        if FIRST_QUESTION.fullmatch(request):
            with get_db_connection() as connection:
                rows = self._user_messages(connection, session_id, before_message_id)
                for row in rows:
                    if _is_question(row["content"]):
                        return f"Your first question in this conversation was:\n{row['content']}"
            return "There are no earlier questions in this conversation."
        if PREVIOUS_RESPONSE.fullmatch(request):
            return self._previous_response(session_id, before_message_id)
        if yesterday := YESTERDAY_REQUEST.fullmatch(request):
            active = session_id if yesterday["active"] or yesterday["active_after"] else None
            return self._yesterday(active, before_message_id)
        if timing := DISCUSSION_TIME.fullmatch(request):
            topic = timing["topic"] or ""
            if topic in {"", "it", "that", "this", "this before", "that before", "it before"}:
                return "I can't verify which discussion you mean. Which topic should I look up?"
            if timing["saved"]:
                return self._discussion(topic, before_message_id, exclude=session_id)
            return self._discussion(topic, before_message_id, active=session_id)
        if discussion := DISCUSSION_REQUEST.fullmatch(request):
            return self._discussion(discussion["topic"], before_message_id)
        if topic_match := TOPIC_REQUEST.fullmatch(request):
            return self.find_saved_prompts(
                topic_match["topic"] or topic_match["item"], before_message_id=before_message_id,
            )

        selection = TITLE_REQUEST.fullmatch(request)
        listing = LIST_REQUEST.fullmatch(request)
        if not (selection or listing or LATEST_REQUEST.fullmatch(request)):
            return None

        with get_db_connection() as connection:
            chats = self._saved_chats(connection, session_id, with_prompts=True, before_message_id=before_message_id)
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
                WHERE conversation_id = ? AND role = 'user' AND id < ? ORDER BY id
                """,
                (conversation["id"], before_message_id),
            )
            return "\n".join([heading, *(f"{index}. {row['content']}" for index, row in enumerate(prompts, 1))])

    @staticmethod
    def _user_messages(
        connection: Connection,
        session_id: str | None,
        before_message_id: int,
        *,
        newest_first: bool = False,
        date_range: tuple[str, str] | None = None,
    ):
        session_filter = "AND m.conversation_id = :session_id" if session_id is not None else ""
        date_filter = ""
        order = "m.id DESC" if newest_first else "m.id ASC"
        parameters = {"session_id": session_id, "before_message_id": before_message_id}
        if date_range is not None:
            connection.create_function("utc_timestamp", 1, _utc_timestamp, deterministic=True)
            date_filter = "AND utc_timestamp(m.created_at) >= :start AND utc_timestamp(m.created_at) < :end"
            order = "utc_timestamp(m.created_at), m.id"
            parameters.update(start=date_range[0], end=date_range[1])
        rows = connection.execute(
            f"""
            SELECT m.content, c.title
            FROM messages m JOIN conversations c ON c.id = m.conversation_id
            WHERE m.role = 'user' AND m.id < :before_message_id
              {session_filter}
              {date_filter}
            ORDER BY {order}
            """,
            parameters,
        )
        return (row for row in rows if row["content"].strip() and not _is_command(row["content"]))

    def _recent_prompts(self, session_id: str, before_message_id: int, count: int, *, asked: bool) -> str:
        with get_db_connection() as connection:
            rows = self._user_messages(connection, session_id, before_message_id, newest_first=True)
            prompts = list(islice(
                (row["content"] for row in rows if not asked or _is_question_or_request(row["content"])),
                count,
            ))
        if not prompts:
            return "There are no earlier questions or requests in this conversation." if asked else (
                "There are no earlier prompts in this conversation."
            )
        kind = "question or request" if len(prompts) == 1 else "questions or requests"
        if not asked:
            kind = "prompt" if len(prompts) == 1 else "prompts"
        return "\n".join([
            f"I found {len(prompts)} earlier {kind} in this conversation.",
            *(f"{index}. {prompt}" for index, prompt in enumerate(reversed(prompts), 1)),
        ])

    @staticmethod
    def _previous_response(session_id: str, before_message_id: int) -> str:
        with get_db_connection() as connection:
            rows = connection.execute(
                """
                SELECT a.content, a.metadata, u.content AS prompt
                FROM messages a
                LEFT JOIN messages u ON u.id = COALESCE(a.turn_id, (
                    SELECT id FROM messages
                    WHERE conversation_id = a.conversation_id AND role = 'user' AND id < a.id
                    ORDER BY id DESC LIMIT 1
                ))
                WHERE a.conversation_id = ? AND a.role = 'assistant' AND a.id < ?
                ORDER BY a.id DESC
                """,
                (session_id, before_message_id),
            )
            for row in rows:
                if _is_visible_answer(row["content"], row["metadata"]) and not _is_command(row["prompt"] or ""):
                    return f"My previous response in this conversation was:\n{row['content']}"
        return "There is no earlier completed response in this conversation."

    def _yesterday(self, session_id: str | None, before_message_id: int) -> str:
        today = self._clock().astimezone(self._local_timezone).date()
        yesterday = today - timedelta(days=1)
        # With no explicit zone, convert each naive midnight using the host's local rules for that date.
        date_range = tuple(
            datetime.combine(day, time.min, self._local_timezone)
            .astimezone(timezone.utc).isoformat(timespec="microseconds")
            for day in (yesterday, today)
        )
        with get_db_connection() as connection:
            matches = [
                f"{yesterday} — {row['title'] or 'Untitled'} — {row['content']}"
                for row in self._user_messages(connection, session_id, before_message_id, date_range=date_range)
                if _is_question_or_request(row["content"])
            ]
        if not matches:
            scope = "this conversation" if session_id is not None else "your saved chats"
            return f"I found no questions or requests from {yesterday} in {scope}."
        return "\n".join([f"Questions and requests from {yesterday}.", *matches])

    def _discussion(self, topic, before_message_id, *, active=None, exclude=None):
        matches = self._search(
            topic, exclude, limit=5, strict=True, before_message_id=before_message_id, discussion_session=active,
        )
        if active and not matches:
            return "I can't verify that discussion in this conversation."
        if not matches:
            return f"I couldn’t find a saved discussion about “{topic}”."
        terms = set(search_terms(topic))
        results = [f"Saved excerpts about “{topic}”."]
        for _, turn in matches:
            user_overlap = terms.intersection(search_terms(turn.user))
            assistant_overlap = terms.intersection(search_terms(turn.assistant))
            if len(assistant_overlap) > len(user_overlap):
                speaker, excerpt, stamp = "AIVA", turn.assistant, turn.assistant_created_at or turn.created_at
            else:
                speaker, excerpt, stamp = "You", turn.user, turn.created_at
            date = _stored_datetime(stamp).astimezone(self._local_timezone).date()
            results.append(f"{turn.title} — {date} — {speaker}: {self._preview(excerpt, terms, 320)}")
        return "\n".join(results)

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

    def find_saved_prompts(self, topic: str, *, before_message_id: int | None = None) -> str:
        matches = self._search(topic, None, limit=5, strict=True, distinct="user", before_message_id=before_message_id)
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
        matches = self._search(message, session_id, limit=limit, active_context_before_id=before_message_id)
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
        active_context_before_id: int | None = None,
        strict: bool = False,
        distinct: str | None = None,
        discussion_session: str | None = None,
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
            for turn in self._candidate_turns(connection, exclude, before_message_id, active_context_before_id):
                if discussion_session and (
                    turn.session_id != discussion_session or not turn.assistant
                    or re.search(r"\b(?:search|find|locate|list)\b", turn.user, re.I)
                    or turn.assistant.startswith(("I found no match for", "I found these workspace files."))
                ):
                    continue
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
        connection: Connection,
        exclude: str | None,
        before_message_id: int | None,
        active_context_before_id: int | None,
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
                  AND (? IS NULL OR id < ?)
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
            (before_message_id, before_message_id, exclude, active_context_before_id),
        )
        for user_id, turn in groupby(rows, key=lambda row: row["user_id"]):
            user = next(turn)
            if user["role"] != "user" or _is_command(user["content"]):
                continue
            assistant = ""
            assistant_created_at = None
            for row in turn:
                if _is_visible_answer(row["content"], row["metadata"]):
                    assistant = row["content"]
                    assistant_created_at = row["created_at"]
            yield _SavedTurn(
                user["conversation_id"], user["title"] or "Untitled", user_id,
                user["created_at"], user["content"], assistant, assistant_created_at,
            )
