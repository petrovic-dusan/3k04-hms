PAGE_SIZE = 20


class EventLog:
    # what counts as an event and how it is stamped; works while the HMS is offline
    def __init__(self, storage, clock):
        self.storage = storage
        self.clock = clock

    def record(self, kind, user_id=None, component=None, **details):
        self.storage.append_event(self.clock.now(), kind, user_id, component, details)

    def page(self, number):
        # newest first, PAGE_SIZE entries per page
        offset = (number - 1) * PAGE_SIZE
        return self.storage.read_events(offset, PAGE_SIZE), offset, self.storage.count_events()
