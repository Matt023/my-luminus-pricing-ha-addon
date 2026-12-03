"""Coordinator that calculates prices from contract formulas and public index values."""

from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt

from .const import (
    CONF_FIXED_FEE,
    CONF_FORMULA_UNIT,
    CONF_INDEX_TYPE,
    CONF_VAT_PERCENT,
    DOMAIN,
    FORMULA_SCAN_INTERVAL,
    HTTP_TIMEOUT,
)
from .coordinator import LuminusCoordinator
from .formula import (
    INDEX_TTF_MONTH,
    RATE_KEYS,
    calculate_price,
    fetch_index_series,
    parse_formula,
    select_index_value,
)

_LOGGER = logging.getLogger(__name__)


class LuminusFormulaCoordinator(LuminusCoordinator):
    """Calculates prices without logging in to My Luminus."""

    def __init__(self, hass: HomeAssistant, config_entry: ConfigEntry) -> None:
        DataUpdateCoordinator.__init__(
            self,
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=f"{DOMAIN} formula ({config_entry.title})",
            update_method=self.async_update_data,
            update_interval=timedelta(seconds=FORMULA_SCAN_INTERVAL),
        )
        self.config_data = config_entry.data
        self.device_id = f"formula_{config_entry.entry_id}"

    async def async_update_data(self) -> list[dict[str, Any]]:
        try:
            series = await self.hass.async_add_executor_job(fetch_index_series, None, HTTP_TIMEOUT)
            index = select_index_value(series, self.config_data[CONF_INDEX_TYPE], dt.now().date())
            data = [self._create_device(index.value, index.period)]
        except Exception as err:
            if self.data is None:
                raise UpdateFailed(f"Could not fetch public index values: {err}") from err
            _LOGGER.warning("Could not fetch public index values, keeping previous prices: %s", err)
            return self.data

        self.data = data
        return data

    def _create_device(self, index_value: float, index_period: str) -> dict[str, Any]:
        index_type = self.config_data[CONF_INDEX_TYPE]
        name = self.config_data[CONF_NAME]
        device: dict[str, Any] = {
            "device_id": self.device_id,
            "device_name": name,
            "display_name": name,
            "device_type": "Gas" if index_type == INDEX_TTF_MONTH else "Electricity",
            "product_name": name,
            "ean": None,
            "last_update": dt.utcnow(),
            "meter_type": index_type,
            "indexValue": index_value,
            "indexPeriod": index_period,
        }

        fixed_fee = self.config_data.get(CONF_FIXED_FEE)
        if fixed_fee:
            device["fixed"] = float(fixed_fee)

        for form_key, price_key in RATE_KEYS.items():
            text = self.config_data.get(form_key)
            if not text:
                continue
            device[price_key] = calculate_price(
                parse_formula(text, index_type),
                index_value,
                self.config_data[CONF_FORMULA_UNIT],
                float(self.config_data.get(CONF_VAT_PERCENT, 0)),
                injection=form_key.startswith("injection"),
            )
        return device
