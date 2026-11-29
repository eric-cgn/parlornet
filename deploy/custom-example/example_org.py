"""An example analytics provider (docs/analytics.md).

Copy this file into your custom directory (PARLOR_CUSTOM_DIR, /custom in the container) and the analytics
extension loads it at its next start. It appends each event to a file as one line of JSON. The lines carry
the site name example.org, which stands for your own domain.

A provider is a subclass of Provider. The stack calls handle() for every event, in the order the events came.
Anything that goes wrong in handle() is counted and logged, and does not touch any other provider or the game.
tick() comes about once a second, so a provider that batches can send what it holds. close() comes when the
extension stops.
"""
import json
import os

from adapters.providers import Provider

SITE = "example.org"
# The extension may write only in its data directory, which it names in PARLOR_ANALYTICS_DATA.
LOG = os.path.join(os.environ.get("PARLOR_ANALYTICS_DATA", "/data/analytics"), SITE + ".jsonl")


class ExampleOrg(Provider):
    name = "example.org"            # what the admin menus' Analytics screen calls this provider

    def __init__(self):
        self.out = open(LOG, "a", encoding="ascii")

    def handle(self, event):
        line = dict(event.as_dict(), site=SITE)     # as_dict() is a copy, so changing it harms nobody
        self.out.write(json.dumps(line, separators=(",", ":")) + "\n")

    def tick(self):
        self.out.flush()            # a batching provider would send what it holds here

    def close(self):
        self.out.close()
