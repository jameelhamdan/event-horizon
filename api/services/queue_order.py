"""Order in which a worker serving several queues picks its next task."""

from kombu.utils.scheduling import priority_cycle


class LiveFirstCycle(priority_cycle):
    """heavy-live before any other queue, the rest in turn.

    Kombu's default takes turns between queues, so on a worker that serves
    several heavy-* queues every short job for today's articles waited behind a
    minutes-long backlog job. Its own 'priority' order can't be used: it gets
    the queues as a set, so their order is random.
    """

    def consume(self, n):
        return sorted(self.items[:n], key=lambda queue: queue != 'heavy-live')

    def rotate(self, last_used):
        if last_used in self.items:
            self.items.remove(last_used)
            self.items.append(last_used)
        return last_used
