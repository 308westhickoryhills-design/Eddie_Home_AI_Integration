async def async_get_config_entry_diagnostics(hass, entry):
    return {
        "state": entry.state.value,
        "local": entry.options.get("local", True),
        "version": entry.version,
    }
