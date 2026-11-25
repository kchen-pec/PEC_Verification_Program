"""Populate collapsed alternatives only when the user opens their group."""


class DeferredTreeRows:

    def __init__(self, tree):
        self.tree = tree
        self.pending = {}
        tree.bind('<<TreeviewOpen>>', self._opened, add='+')

    def clear(self):
        self.pending.clear()

    def add(self, parent, label, populate, *, iid=None):
        options = {'iid': iid} if iid is not None else {}
        group = self.tree.insert(parent, 'end', text=label, **options)
        self.tree.insert(group, 'end', text='Expand to view PDFs')
        self.pending[group] = populate
        return group

    def load(self, group):
        populate = self.pending.pop(group, None)
        if populate is not None and self.tree.exists(group):
            self.tree.delete(*self.tree.get_children(group))
            populate(group)

    def _opened(self, _event):
        self.load(self.tree.focus())
