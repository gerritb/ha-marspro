"""Read-modify-write helpers for actuator commands.

The Mars Pro broker **replaces** the object at ``keyPath`` instead of merging it
into the stored configuration: any field absent from the command is removed from
the device. Measured on an iHub Pro on 2026-10-02 — turning a light off from
Home Assistant (which sent only ``{"mLevel": 0}``) deleted ``mOnOff`` from
``config.device.light``.

Consequence: a command must carry the **whole** actuator object. We read the
device configuration, apply only the intended change, and write the complete
object back. Fields the user never touched — ``modeType``, ``timePeriod``, speed
limits — then survive instead of being silently dropped.

When the device does not answer the configuration read in time we fall back to
the previous partial write rather than dropping the command: same observable
behaviour as before, minus the protection.
"""
import logging
import time

_LOGGER = logging.getLogger(__name__)

# How long to wait for the device's getConfigFile reply before writing anyway.
CONFIG_READ_TIMEOUT = 3.0

# The hub acknowledges a `setOutlet` in ~5 s (measured), and answers a
# `getDevSta` just as fast. Both are slower than a config read.
OUTLET_ACK_TIMEOUT = 10.0
STATE_READ_TIMEOUT = 6.0

# How long the relay takes to follow the command (327 W -> 0 W took ~10 s).
RELAY_SETTLE_DELAY = 10.0

# A controller applies a setConfigField with a delay (up to about a minute on
# an iHub), and until then a getConfigFile still returns the OLD block. Two
# quick writes to the same block — Auto speed off, then mode Manual, then a
# speed — used to read that stale block back and resend it, silently undoing
# the previous write. For this long after a write, the block we sent is
# treated as the truth for that keyPath: later writes build on it, and config
# replies are corrected with it until the device reports the same thing.
PENDING_WRITE_WINDOW = 90.0

# Clock used for pending writes (a seam for tests).
_monotonic = time.monotonic


def _config_root(reply: dict | None) -> dict:
    """Return the ``configFile`` mapping carried by a getConfigFile reply."""
    if not isinstance(reply, dict):
        return {}
    data = reply.get("data")
    if not isinstance(data, dict):
        return {}
    root = data.get("configFile", data)
    return root if isinstance(root, dict) else {}


def _object_at(reply: dict | None, key_path: list) -> dict | None:
    """Follow ``key_path`` into a configFile reply and copy the object found."""
    node = _config_root(reply)
    for key in key_path:
        if not isinstance(node, dict):
            return None
        node = node.get(key)
    return dict(node) if isinstance(node, dict) else None


def _cached_reply(state: dict, serial: str) -> dict | None:
    """Last getConfigFile message kept in memory for this device, if any."""
    live = state.get("live_data", {}).get(serial, {})
    reply = live.get("getConfigFile")
    return reply if isinstance(reply, dict) else None


def cached_block(state: dict, serial: str, key_path: list) -> dict | None:
    """Return a copy of one actuator block from the cached config, if known."""
    return _object_at(_cached_reply(state, serial), key_path)


def with_time_period(block: dict, index: int = 0, **fields) -> dict:
    """Copy of an actuator block with fields of `timePeriod[index]` changed.

    The light's Timer schedule is a list of periods
    (`{"enabled", "startTime", "endTime", "weekmask", "brightness"}`); only the
    requested fields of one entry change, every other entry and field stays.
    A missing list/entry is created as an enabled, every-day period.
    """
    new = dict(block)
    periods = [dict(p) if isinstance(p, dict) else {} for p in (block.get("timePeriod") or [])]
    while len(periods) <= index:
        periods.append({"enabled": 1, "weekmask": 127})
    periods[index].update({k: v for k, v in fields.items() if v is not None})
    new["timePeriod"] = periods
    return new


def time_period(block: dict | None, index: int = 0) -> dict | None:
    """Entry `index` of an actuator's Timer schedule, or None."""
    if not isinstance(block, dict):
        return None
    periods = block.get("timePeriod")
    if isinstance(periods, list) and len(periods) > index and isinstance(periods[index], dict):
        return periods[index]
    return None


def in_manual_mode(block: dict | None) -> bool:
    """True when an actuator block is known and in Manual mode.

    Manual is encoded by the *absence* of `modeType`. In Manual the controller
    runs at `mLevel` and ignores the automatic-mode settings (`maxSpeed`,
    `minSpeed`, Auto speed), so the entities for those are made unavailable
    rather than accepting values that silently do nothing.
    """
    return isinstance(block, dict) and "modeType" not in block


def _store_cached_block(state: dict, serial: str, key_path: list, block: dict) -> None:
    """Write a just-sent block into the cached config so entities update now.

    The broker publishes no ``getConfigFile`` after a write (only a PUBACK), so
    without this the entity would keep displaying the old value until the next
    full config read. Mutating the cached reply is the same object the MQTT
    callback keeps in ``state["live_data"]``.
    """
    reply = _cached_reply(state, serial)
    if reply is None:
        return
    node = _config_root(reply)
    for key in key_path[:-1]:
        child = node.get(key)
        if not isinstance(child, dict):
            return
        node = child
    node[key_path[-1]] = dict(block)


def _pending(state: dict) -> dict:
    return state.setdefault("_pending_writes", {})


def _pending_block(state: dict, serial: str, key_path: list) -> dict | None:
    """The block last written at this keyPath, if still within the window."""
    entry = _pending(state).get((serial, tuple(key_path)))
    if entry is None:
        return None
    written_at, block = entry
    if _monotonic() - written_at > PENDING_WRITE_WINDOW:
        _pending(state).pop((serial, tuple(key_path)), None)
        return None
    return dict(block)


def apply_pending_writes(state: dict, serial: str, reply: dict) -> None:
    """Correct a getConfigFile reply with this device's not-yet-applied writes.

    Called for every config reply before it is cached. A pending block the
    device now reports identically is considered applied and forgotten; an
    expired one is dropped; any other replaces the stale block in the reply, so
    entities do not flip back to the old value while the device catches up.
    """
    pending = _pending(state)
    root = _config_root(reply)
    if not root:
        return
    now = _monotonic()
    for key in [k for k in pending if k[0] == serial]:
        written_at, block = pending[key]
        key_path = list(key[1])
        if now - written_at > PENDING_WRITE_WINDOW:
            pending.pop(key, None)
            continue
        if _object_at(reply, key_path) == block:
            pending.pop(key, None)  # applied: the device agrees
            continue
        node = root
        for part in key_path[:-1]:
            child = node.get(part)
            if not isinstance(child, dict):
                child = {}
                node[part] = child
            node = child
        node[key_path[-1]] = dict(block)


async def async_set_config_field(hass, state: dict, serial: str, model: str,
                                 key_path: list, changes: dict | None = None,
                                 drop: tuple = (), refresh: bool = True,
                                 require_current: bool = False,
                                 sub_key: str | None = None,
                                 strict: bool = False,
                                 transform=None) -> bool:
    """Write ``changes`` at ``keyPath`` while preserving every other field.

    ``drop`` names fields to remove, which is how "off" is expressed on this
    platform (a switched-off actuator has no ``mOnOff`` key at all).

    ``require_current`` refuses to publish when neither the device nor the cache
    provided the block. That matters for presence-encoded fields: writing an
    empty object would replace (and therefore wipe) the whole actuator.

    Returns True when the command was published, False when there is no
    connection to publish on, or when ``require_current`` blocked a blind write.

    ``sub_key`` applies ``changes``/``drop`` inside a nested mapping of the
    object (e.g. ``cycleTime`` of ``["device", "blower"]``) instead of at its
    top level. The write still goes to ``key_path`` with the whole object, the
    depth every other command uses, so the nested mapping's other fields and
    the object's other fields all survive.

    ``strict`` goes one step further than ``require_current``: the cached copy
    is not accepted either, only a fresh answer from the device (or our own
    write it has not reported back yet). Used for the alarm bands. Returns
    False when there is neither.
    """
    mqtt = state.get("mqtt")
    if mqtt is None:
        return False

    # 0. A write of ours to this block that the device may not have applied
    #    yet wins over anything the device reports (see PENDING_WRITE_WINDOW).
    current = _pending_block(state, serial, key_path)

    # 1. Read the live object. The device is the only source of truth: a cached
    #    copy can be stale if the value was changed from the vendor app.
    if current is None and refresh:
        reply = await mqtt.request(serial, model, "getConfigFile", {"pid": serial},
                                   timeout=CONFIG_READ_TIMEOUT)
        current = _object_at(reply, key_path)

    if strict and current is None:
        _LOGGER.warning(
            "Mars Pro: no configuration read from %s (keyPath=%s) — command "
            "not sent, to avoid overwriting the fields next to it.",
            serial, "/".join(str(k) for k in key_path),
        )
        return False

    # 2. Fall back to the copy kept in memory.
    if current is None:
        current = _object_at(_cached_reply(state, serial), key_path)

    # 3. Last resort: behave exactly as before (partial write) rather than
    #    refuse the command. The user asked for something; do it.
    if current is None:
        if require_current:
            _LOGGER.warning(
                "Mars Pro: no configuration read from %s (keyPath=%s) — refusing "
                "the command rather than replacing the block with a partial one.",
                serial, "/".join(str(k) for k in key_path),
            )
            return False
        _LOGGER.warning(
            "Mars Pro: no configuration read from %s (keyPath=%s) — sending a "
            "partial command, which may drop fields held by the device.",
            serial, "/".join(str(k) for k in key_path),
        )
        current = {}

    payload_object = dict(current)
    if sub_key is not None:
        inner = payload_object.get(sub_key)
        target = dict(inner) if isinstance(inner, dict) else {}
        payload_object[sub_key] = target
    else:
        target = payload_object
    target.update(changes or {})
    for field in drop:
        target.pop(field, None)
    if transform is not None:
        # Edits that are not a flat field change (e.g. one entry of a list),
        # applied to the freshly read object so nothing else is lost.
        payload_object = transform(payload_object)

    command = {
        "pid": serial,
        "keyPath": list(key_path),
        key_path[-1]: payload_object,
    }
    await hass.async_add_executor_job(
        mqtt.publish, serial, model, "setConfigField", command
    )
    _pending(state)[(serial, tuple(key_path))] = (_monotonic(), dict(payload_object))
    _store_cached_block(state, serial, key_path, payload_object)
    # Push the optimistic value to the entities now (set up in __init__.py;
    # kept as a plain callable so this module stays free of HA imports).
    if notify := state.get("_notify"):
        notify(serial)
    return True


async def async_set_outlet(hass, state: dict, serial: str, model: str,
                           on: bool, num: int = 0) -> bool:
    """Switch one of the hub's outlets — index 0 being the global master.

    The global master is **not** a configuration field. `outlet.masterOn` is
    read-only in the vendor app: its deserialiser stores the value and nothing
    ever writes it back, so a `setConfigField` on `["outlet"]` is accepted by
    the broker and silently ignored by the device. That is why the master
    switch never worked.

    The verified command is `setOutlet`, carrying an outlet index and the
    desired state. Measured on an iHub Pro (2026-10-26): the hub answers
    `code: 200` within ~5 s, `masterOn` flips in the same reply, and the relay
    itself follows ~5-10 s later (327 W → 0 W).

    Returns True when the command was published, False when there is no
    connection to publish on.
    """
    mqtt = state.get("mqtt")
    if mqtt is None:
        return False

    desired = 1 if on else 0
    reply = await mqtt.request(
        serial, model, "setOutlet",
        {"pid": serial, "num": num, "on": desired},
        timeout=OUTLET_ACK_TIMEOUT,
    )
    if reply is None:
        _LOGGER.warning(
            "Mars Pro: no setOutlet acknowledgement from %s within %.0fs "
            "(outlet %s -> %s) — the command may still have been applied.",
            serial, OUTLET_ACK_TIMEOUT, num, desired,
        )
        return True

    code = reply.get("code")
    if code not in (200, "200"):
        _LOGGER.warning("Mars Pro: %s refused setOutlet (outlet %s -> %s): code=%s msg=%s",
                        serial, num, desired, code, reply.get("msg"))
        return True

    # The acknowledgement already carries the new `masterOn`, but the entity
    # reads its state from the last getDevSta. Read it back so the switch does
    # not stay stuck on its old position until the next poll.
    await mqtt.request(serial, model, "getDevSta", {"pid": serial},
                       timeout=STATE_READ_TIMEOUT)

    # The relay itself closes a few seconds later, and the power sensor is only
    # refreshed by the 60 s poll: read the state once more after the settle
    # delay, so the consumption does not sit on its old value for a minute.
    if hass is not None:
        def _late_refresh() -> None:
            hass.async_create_task(
                mqtt.request(serial, model, "getDevSta", {"pid": serial},
                             timeout=STATE_READ_TIMEOUT)
            )

        hass.loop.call_later(RELAY_SETTLE_DELAY, _late_refresh)
    return True
