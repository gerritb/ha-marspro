"""Configuration flow for Mars Pro integration."""
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector
from .const import CONF_HEATER, DOMAIN
from .api import MarsProAPI, AuthError


def _account_id(email: str) -> str:
    """Unique id of a config entry: one entry per Mars Pro account."""
    return email.strip().lower()


class MarsProConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Mars Pro."""

    VERSION = 1

    async def _async_login(self, email: str, password: str) -> tuple[MarsProAPI, list]:
        api = MarsProAPI(email, password)
        await self.hass.async_add_executor_job(api.login)
        devices = await self.hass.async_add_executor_job(api.fetch_devices)
        return api, devices

    async def async_step_user(self, user_input=None):
        """Handle the initial step."""
        errors = {}
        if user_input is not None:
            await self.async_set_unique_id(_account_id(user_input["email"]))
            self._abort_if_unique_id_configured()
            try:
                api, devices = await self._async_login(
                    user_input["email"], user_input["password"]
                )
            except AuthError:
                errors["base"] = "invalid_auth"
            except Exception:  # noqa: BLE001
                errors["base"] = "cannot_connect"
            else:
                if not devices:
                    errors["base"] = "no_devices"
                else:
                    return self.async_create_entry(
                        title=f"Mars Pro ({user_input['email']})",
                        data={
                            "email": user_input["email"],
                            "password": user_input["password"],
                            "mqtt_user": api.mqtt_user,
                            "mqtt_pwd": api.mqtt_pwd,
                        },
                    )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required("email"): str,
                vol.Required("password"): str,
            }),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]):
        """Start reauthentication (raised by ConfigEntryAuthFailed at setup)."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        """Ask for the new password of the same account."""
        entry = self._get_reauth_entry()
        errors = {}
        if user_input is not None:
            try:
                api = MarsProAPI(entry.data["email"], user_input["password"])
                await self.hass.async_add_executor_job(api.login)
            except AuthError:
                errors["base"] = "invalid_auth"
            except Exception:  # noqa: BLE001
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        "password": user_input["password"],
                        "mqtt_user": api.mqtt_user,
                        "mqtt_pwd": api.mqtt_pwd,
                    },
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required("password"): str}),
            description_placeholders={"email": entry.data["email"]},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return MarsProOptionsFlow()


class MarsProOptionsFlow(config_entries.OptionsFlow):
    """Options: the external heater whose setpoint the controller drives."""

    async def async_step_init(self, user_input=None):
        if user_input is not None:
            data = {k: v for k, v in user_input.items() if k == CONF_HEATER}
            if not data.get(CONF_HEATER):
                data.pop(CONF_HEATER, None)   # cleared: no heater coordination
            return self.async_create_entry(data=data)

        options = self.config_entry.options
        heater = options.get(CONF_HEATER)
        schema = vol.Schema({
            vol.Optional(
                CONF_HEATER,
                description={"suggested_value": heater} if heater else None,
            ): selector.EntitySelector(selector.EntitySelectorConfig(domain="climate")),
        })
        return self.async_show_form(step_id="init", data_schema=schema)
