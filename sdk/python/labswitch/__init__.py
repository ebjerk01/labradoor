"""labswitch: the shared switch layer of Labradoor (stdlib only; import as `labswitch`).

One data model, one change engine and one HTTP API for every switch, whatever the brand. A brand is a DRIVER
(labswitch/drivers/<name>.py) that reads the device into the common model and applies the common changes; the engine
adds what every write needs (preview, guards, rollback timer, journal, audit text) and the HTTP layer serves it.
See docs/switches.md for the contract and docs/netmgmt-plan.md for where this is going.

    from labswitch import Engine, http_route
    from labswitch.drivers.routeros import RouterOS
    ENGINES = {"main": Engine("main", RouterOS(url, user, password), settings=lambda: CONF.settings)}
    code, obj, headers = http_route(ENGINES, method, path, body, claims)
"""
from .model import (CAPS_DEFAULT, SPEEDS, ChangeError, caps, current, port_by_id, normalize_changes,  # noqa: F401
                    plan_steps, step_text)
from .engine import Engine, Refused  # noqa: F401
from .http import http_route  # noqa: F401
