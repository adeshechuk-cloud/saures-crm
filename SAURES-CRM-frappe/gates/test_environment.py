"""Exercise the rendered declarations and reject drift without a Docker daemon."""
from copy import deepcopy
from unittest import TestCase

import environment


class EnvironmentTest(TestCase):
    def test_isolation(self):
        for profile in environment.PROFILES:
            config = environment.render(profile)
            environment.validate(config, profile)
            for path, change in [
                (("networks", "local"), {"internal": False}),
                (("volumes", "sites"), {"external": True}),
                (("volumes", "db-data"), {"name": "shared"}),
                (("services", "backend", "networks"), {"ingress": None}),
                (("services", "backend"), {"ports": [{}]}),
                (("services", "frontend", "ports", 0), {"host_ip": "0.0.0.0"}),
                (("services", "websocket", "environment"), {"SAURES_SITE": "wrong"}),
                (("services", "frontend", "volumes", 0), {"type": "bind"}),
                (("services", "backend", "volumes", 0), {"target": "/tmp"}),
                (("services", "frontend"), {"image": "other:latest"}),
                (("services", "reminders"), {"entrypoint": ["worker"]}),
                (("services", "reminders"), {"command": ["schedule"]}),
                (("services",), {"worker": {}}),
            ]:
                other = deepcopy(config)
                item = other
                for part in path:
                    item = item[part]
                item.update(change)
                with self.subTest(profile=profile, path=path), self.assertRaises(ValueError):
                    environment.validate(other, profile)
