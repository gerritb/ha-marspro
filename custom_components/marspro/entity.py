"""Shared base for every Mars Pro entity.

Two things every platform needs and none should re-implement:

* **Push, not polling.** Device frames arrive over MQTT every few seconds;
  `__init__.py` sends a dispatcher signal per device as soon as one lands, and
  entities write their state right then. With Home Assistant's default 30 s
  polling a pushed change could sit invisible for half a minute.
* **A refused write is an error the user sees.** The read-modify-write helper
  refuses to send a partial block when it could not read the current one
  (sending it would wipe the actuator's other settings). Returning quietly made
  the UI look as if the command had worked.
"""
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DOMAIN


def signal_device_update(serial: str) -> str:
    """Dispatcher signal sent whenever new data for `serial` is stored."""
    return f"{DOMAIN}_update_{serial}"


class MarsProEntity(Entity):
    """Push-updated entity bound to one device (needs `self._serial`)."""

    _attr_should_poll = False
    _serial: str

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_device_update(self._serial), self._handle_device_update
            )
        )

    @callback
    def _handle_device_update(self) -> None:
        self.async_write_ha_state()

    def _check_sent(self, sent: bool) -> None:
        """Raise when the command was not published, so the UI reports it."""
        if not sent:
            raise HomeAssistantError(
                f"Mars Pro: the command for {self.name} was not sent — no MQTT "
                "connection, or the device's current settings could not be read "
                "(sending without them would erase its other settings). Try "
                "again in a moment."
            )
