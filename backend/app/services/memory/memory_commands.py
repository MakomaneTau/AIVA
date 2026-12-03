import re

from app.services.memory.memory_service import MemoryService


class MemoryCommandService:
    list_command = re.compile(
        r"(?:please\s+)?(?:what do you remember(?: about me)?|"
        r"what have you remembered(?: about me)?|show me my memories|list my memories)\s*[.!?]*",
        re.IGNORECASE,
    )
    change_command = re.compile(
        r"(?:please\s+)?(?P<action>remember|forget)"
        r"(?:\s+that\b)?(?:\s+(?P<content>.+))?[.!?]*",
        re.IGNORECASE | re.DOTALL,
    )

    def __init__(self):
        self.memory = MemoryService()

    def handle_command(self, message: str) -> str | None:
        """Handle explicit memory commands and let other messages go to the model."""
        message = message.strip()
        if self.list_command.fullmatch(message):
            memories = self.memory.get_memories()
            if not memories:
                return "I don't have any saved memories yet."
            results = "\n".join(
                f"{index}. {item['content']} (Category: {item['category']})"
                for index, item in enumerate(memories, start=1)
            )
            return f"Here is what I currently remember:\n{results}"

        match = self.change_command.fullmatch(message)
        if match is None:
            return None

        action = match["action"].lower()
        content = (match["content"] or "").strip()
        if not content.strip(" .,!?:;"):
            return f"What would you like me to {action}?"

        if action == "remember":
            self.memory.save_memory(content)
            return f"I've saved that to memory: {content}"

        matches = self.memory.forget_matching_memory(content)
        if not matches:
            return f"I couldn't find a saved memory matching “{content}”."
        if len(matches) > 1:
            return f"More than one saved memory matches “{content}”. Please be more specific."
        return f"I've forgotten this memory: {matches[0]['content']}"
