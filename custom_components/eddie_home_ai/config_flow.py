import probatio as p
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from . import DOMAIN, call


class Flow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        return await self.form("user", user_input)

    async def async_step_reconfigure(self, user_input=None):
        return await self.form("reconfigure", user_input)

    async def form(self, step, data):
        errors = {}
        if data:
            try:
                await call(self.hass, data, "ping")
            except Exception:
                errors["base"] = "cannot_connect"
            else:
                if step == "reconfigure":
                    return self.async_update_reload_and_abort(
                        self._get_reconfigure_entry(), data_updates=data
                    )
                return self.async_create_entry(title="Eddie Home AI", data=data)
        return self.async_show_form(
            step_id=step,
            data_schema=p.Schema(
                {
                    p.Required("host", default="local-eddie-home-ai"): str,
                    p.Required("token"): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return Options()


class Options(config_entries.OptionsFlowWithReload):
    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=p.Schema(
                {
                    p.Required(
                        "local", default=self.config_entry.options.get("local", True)
                    ): bool
                }
            ),
        )
