"""Keep the latest progress and full lookup snapshot without losing results."""

from queue import Queue


class WorkerQueue(Queue):

    def _put(self, event):
        if event[0] in {'progress', 'lookup_partial'}:
            for index, pending in enumerate(self.queue):
                if pending[0] == event[0]:
                    self.queue[index] = event
                    # Queue.put counts the replacement as a new unfinished task.
                    self.unfinished_tasks -= 1
                    return
        super()._put(event)
