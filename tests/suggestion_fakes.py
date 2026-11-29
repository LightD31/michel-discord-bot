"""The suggestions of one guild in memory, for the command and route tests."""


class MemorySuggestions:
    def __init__(self):
        self.items = {}

    async def next_id(self):
        return len(self.items) + 1

    async def add(self, suggestion):
        self.items[suggestion.id] = suggestion
        return suggestion

    async def get(self, sugg_id):
        return self.items.get(sugg_id)

    async def set_message(self, sugg_id, message_id):
        self.items[sugg_id].message_id = message_id

    async def set_thread(self, sugg_id, thread_id):
        self.items[sugg_id].thread_id = thread_id

    async def list(self, status=None):
        found = [s for s in self.items.values() if status is None or s.status == status]
        return sorted(found, key=lambda s: -s.id)

    async def list_in(self, statuses, limit):
        found = [s for s in self.items.values() if s.status in statuses]
        return sorted(found, key=lambda s: -s.id)[:limit]

    async def decide(self, sugg_id, status, reason, decided_by, *, from_statuses):
        item = self.items.get(sugg_id)
        if item is None or item.status not in from_statuses:
            return None
        item.status, item.reason, item.decided_by = status, reason, decided_by
        return item.model_copy(deep=True)

    async def toggle_vote(self, sugg_id, user_id, direction):
        item = self.items.get(sugg_id)
        if item is None or item.status != "pending":
            return None
        if item.votes.get(user_id) == direction:
            del item.votes[user_id]
        else:
            item.votes[user_id] = direction
        return item.model_copy(deep=True)


__all__ = ["MemorySuggestions"]
