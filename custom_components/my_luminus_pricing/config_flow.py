"""Config flows for our integration.
https://developers.home-assistant.io/docs/data_entry_flow_index/#labels--descriptions
"""

from __future__ import annotations
from collections.abc import Mapping
from typing import Any
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import (
    CONF_CHOOSE,
    CONF_DESCRIPTION,
    CONF_HOST,
    CONF_MINIMUM,
    CONF_NAME,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_SENSORS,
    CONF_USERNAME,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.selector import selector

from .utils import camel_to_snake_case
from .api import API, APIAuthError, APIConnectionError
from .const import (
    CONF_FIXED_FEE,
    CONF_FORMULA_UNIT,
    CONF_INDEX_TYPE,
    CONF_SOURCE,
    CONF_VAT_PERCENT,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    HTTP_TIMEOUT,
    MIN_SCAN_INTERVAL,
    SOURCE_FORMULA,
    SOURCE_LOGIN,
    USE_MOCK_DATA,
)
from .formula import (
    FORMULA_UNITS,
    INDEX_BELPEX_QUARTER,
    INDEX_TYPES,
    RATE_KEYS,
    UNIT_CENT_PER_KWH,
    FormulaError,
    UnsupportedIndexError,
    fetch_index_series,
    parse_formula,
    select_index_value,
)
from homeassistant.util import dt
import logging
import voluptuous as vol
#from .coordinator import LuminusCoordinator

_LOGGER = logging.getLogger(__name__)

# ----------------------------------------------------------------------------
# Adjust the data schema to the data that you need
# ----------------------------------------------------------------------------
STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME, description={"suggested_value": ""}): str,
        vol.Required(CONF_PASSWORD, description={"suggested_value": ""}): str,
    }
)

STEP_PASSWORD_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_PASSWORD): selector({"text": {"type": "password"}}),
    }
)

async def validate_input(hass: HomeAssistant, data: dict[str, Any]) -> dict[str, Any]:
    """Validate the user input allows us to connect.

    Data has the keys from STEP_USER_DATA_SCHEMA with values provided by the user.
    """
    try:
        # ----------------------------------------------------------------------------
        # If your api is not async, use the executor to access it
        # If you cannot connect, raise CannotConnect
        # If the authentication is wrong, raise InvalidAuth
        # ----------------------------------------------------------------------------
        api = API(data[CONF_USERNAME], data[CONF_PASSWORD], mock=USE_MOCK_DATA)
        await hass.async_add_executor_job(api.login)
    except APIAuthError as err:
        raise InvalidAuth from err
    except APIConnectionError as err:
        raise CannotConnect from err
    return {"title": f"Luminus - {data[CONF_USERNAME]}", "api": api}



def formula_schema(defaults: Mapping[str, Any]) -> vol.Schema:
    fields = {
        vol.Required(CONF_NAME, default=defaults.get(CONF_NAME, "Luminus")): str,
        vol.Required(CONF_INDEX_TYPE, default=defaults.get(CONF_INDEX_TYPE, INDEX_BELPEX_QUARTER)): selector({
            "select": {"options": INDEX_TYPES, "mode": "dropdown", "translation_key": "index_type_selector"}
        }),
        vol.Required(CONF_FORMULA_UNIT, default=defaults.get(CONF_FORMULA_UNIT, UNIT_CENT_PER_KWH)): selector({
            "select": {"options": FORMULA_UNITS, "mode": "dropdown", "translation_key": "formula_unit_selector"}
        }),
        vol.Required(CONF_VAT_PERCENT, default=defaults.get(CONF_VAT_PERCENT, 6)): selector({
            "number": {"min": 0, "max": 25, "step": 0.01, "mode": "box", "unit_of_measurement": "%"}
        }),
        vol.Optional(CONF_FIXED_FEE, description={"suggested_value": defaults.get(CONF_FIXED_FEE)}): selector({
            "number": {"min": 0, "step": 0.01, "mode": "box", "unit_of_measurement": "EUR/year"}
        }),
    }
    for rate_key in RATE_KEYS:
        fields[vol.Optional(rate_key, description={"suggested_value": defaults.get(rate_key)})] = str
    return vol.Schema(fields)


def validate_formulas(data: dict[str, Any], errors: dict[str, str]) -> dict[str, Any]:
    """Return the cleaned config data, filling errors for formulas that cannot be read."""
    cleaned = {key: value for key, value in data.items() if key not in RATE_KEYS}
    for rate_key in RATE_KEYS:
        text = (data.get(rate_key) or "").strip()
        if not text:
            continue
        try:
            parse_formula(text, data[CONF_INDEX_TYPE])
        except UnsupportedIndexError:
            errors[rate_key] = "unsupported_index"
        except FormulaError:
            errors[rate_key] = "invalid_formula"
        cleaned[rate_key] = text
    if not errors and not any(rate_key in cleaned for rate_key in RATE_KEYS):
        errors["base"] = "no_rates"
    return cleaned


def check_index_available(index_type: str) -> None:
    select_index_value(fetch_index_series(None, HTTP_TIMEOUT), index_type, dt.now().date())


async def validate_settings(hass: HomeAssistant, data: dict[str, Any]) -> bool:
    """Validate meters config."""
    return True


class LuminusConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Example Integration."""

    VERSION = 1
    MINOR_VERSION = 2
    def __init__(self):
        _input_data: dict[str, Any]
        _title: str
        _reconfigure_flow: bool = False

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user choose between formula mode and My Luminus login."""
        return self.async_show_menu(step_id="user", menu_options=[SOURCE_FORMULA, SOURCE_LOGIN])

    async def async_step_formula(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Calculate prices from contract formulas and public index values, without logging in."""
        reconfigure = self.source == SOURCE_RECONFIGURE
        config_entry = (
            self.hass.config_entries.async_get_entry(self.context["entry_id"]) if reconfigure else None
        )
        errors: dict[str, str] = {}

        if user_input is not None:
            data = validate_formulas(user_input, errors)
            if not errors:
                try:
                    await self.hass.async_add_executor_job(check_index_available, data[CONF_INDEX_TYPE])
                except Exception:  # pylint: disable=broad-except
                    _LOGGER.exception("Could not fetch public index values")
                    errors["base"] = "index_unavailable"
            if not errors:
                data[CONF_SOURCE] = SOURCE_FORMULA
                if config_entry:
                    return self.async_update_reload_and_abort(
                        config_entry,
                        title=data[CONF_NAME],
                        data=data,
                        reason="reconfigure_successful",
                    )
                return self.async_create_entry(title=data[CONF_NAME], data=data)

        defaults = user_input if user_input is not None else (config_entry.data if config_entry else {})
        return self.async_show_form(
            step_id="formula",
            data_schema=formula_schema(defaults),
            errors=errors,
            last_step=True,
        )

    async def async_step_login(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the My Luminus login step."""

        errors: dict[str, str] = {}

        if user_input is not None:
            # The form has been filled in and submitted, so process the data provided.
            try:
                # ----------------------------------------------------------------------------
                # Validate that the setup data is valid and if not handle errors.
                # You can do any validation you want or no validation on each step.
                # The errors["base"] values match the values in your strings.json and translation files.
                # ----------------------------------------------------------------------------
                info = await validate_input(self.hass, user_input)
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except Exception:  # pylint: disable=broad-except
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"

            if "base" not in errors:
                # Validation was successful, so proceed to the next step.

                # ----------------------------------------------------------------------------
                # Setting our unique id here just because we have the info at this stage to do that
                # and it will abort early on in the process if alreay setup.
                # You can put this in any step however.
                # ----------------------------------------------------------------------------
                await self.async_set_unique_id(info.get("title"))
                self._abort_if_unique_id_configured()

                # Set our title variable here for use later
                self._title = info["title"]
                self._api = info["api"]
                self._reconfigure_flow = False
                # ----------------------------------------------------------------------------
                # You need to save the input data to a class variable as you go through each step
                # to ensure it is accessible across all steps.
                # ----------------------------------------------------------------------------
                self._input_data = user_input

                # Call the next step                
                #return self.async_create_entry(title=self._title, data=self._input_data)
                return await self.async_step_settings()

        # Show initial form.
        return self.async_show_form(
            step_id="login",
            data_schema=STEP_USER_DATA_SCHEMA,
            description_placeholders={"name": "Add Luminus integration"},
            errors=errors,
            last_step=False,  # Adding last_step True/False decides whether form shows Next or Submit buttons
        )

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the second step.

        Our second config flow step.
        Works just the same way as the first step.
        Except as it is our last step, we create the config entry after any validation.
        """

        errors: dict[str, str] = {}

        if user_input is not None:
            # The form has been filled in and submitted, so process the data provided.
            if not await validate_settings(self.hass, user_input):
                errors["base"] = "invalid_settings"

            if "base" not in errors:
                # ----------------------------------------------------------------------------
                # Validation was successful, so create the config entry.
                # ----------------------------------------------------------------------------
                
                #Convert dropdown selections back to camel case for use in tariff selection (json key).
                for meter in self.meters:
                    ean_nbr = meter['ean']
                    option = user_input[ean_nbr]
                    user_input[ean_nbr] = meter['meter_types'][option]
                    
                if self._reconfigure_flow:
                    config_entry = self.hass.config_entries.async_get_entry(
                        self.context["entry_id"]
                    )
                    self._reconfigure_flow = False
                    return self.async_update_reload_and_abort(
                        config_entry,
                        unique_id=config_entry.unique_id,
                        data={**self._input_data, **user_input},
                        reason="reconfigure_successful",
                    )
                else:
                    self._input_data.update(user_input)
                    return self.async_create_entry(title=self._title, data=self._input_data)

        # ----------------------------------------------------------------------------
        # Show settings form.  The step id always needs to match the bit after async_step_ in your method.
        # Set last_step to True here if it is last step.
        # ----------------------------------------------------------------------------
        # coordinator: LuminusCoordinator = self.hass.data[DOMAIN][
            # self.config_entry.entry_id
        # ].coordinator
         # coordinator.data
        
        dynamic_fields = {}
        meters = await self.hass.async_add_executor_job(self._api.get_meters)
        self.meters = meters['meters']
        for meter in meters['meters']:
            ean_nbr = meter['ean']
            energy_type = meter['energyType']
            meter_details = await self.hass.async_add_executor_job(self._api.get_meter, ean_nbr)
            seasonal_prices = meter_details.get('seasonalPrices', {})
            prices = meter_details.get('prices', {})
            if seasonal_prices:
                prices["seasonal"] = seasonal_prices
            
            product_name = meter_details['productName']
            defaultMeterType = self._input_data.get(ean_nbr) or ('seasonal' if seasonal_prices else meter_details.get('activeMeterType'))
            #Convert to snake case for HACS translation keys.
            meter_types = {}
            for meter_type, meter_prices in prices.items():
                meter_type_sc = camel_to_snake_case(meter_type)
                meter_types[meter_type_sc] = meter_type
            meter['meter_types'] = meter_types
            dynamic_fields[vol.Required(ean_nbr, default=camel_to_snake_case(defaultMeterType))] = selector({
                "select": {
                    "options": list(meter_types.keys()),
                    "mode": "dropdown",
                    "sort": True,
                    "translation_key": "meter_type_selector"
                }
            })
        
        return self.async_show_form(
            step_id="settings",
            data_schema=vol.Schema(dynamic_fields),
            errors=errors,
            last_step=True,
        )


    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add reconfigure step to allow to reconfigure a config entry.

        This methid displays a reconfigure option in the integration and is
        different to options.
        It can be used to reconfigure any of the data submitted when first installed.
        This is optional and can be removed if you do not want to allow reconfiguration.
        """
        config_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        if config_entry.data.get(CONF_SOURCE) == SOURCE_FORMULA:
            return await self.async_step_formula()

        errors: dict[str, str] = {}

        if user_input is not None:
            data = {**config_entry.data, CONF_PASSWORD: user_input[CONF_PASSWORD]}
            info = await self._async_validate_credentials(data, errors)
            if info:
                self._reconfigure_flow = True
                self._title = info["title"]
                self._api = info["api"]
                self._input_data = dict(data)
                return await self.async_step_settings()

        return self._show_password_form("reconfigure", config_entry, errors)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start re-authentication when Luminus rejects the stored credentials."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new password and update the config entry."""
        config_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        errors: dict[str, str] = {}

        if user_input is not None:
            data = {**config_entry.data, CONF_PASSWORD: user_input[CONF_PASSWORD]}
            if await self._async_validate_credentials(data, errors):
                return self.async_update_reload_and_abort(
                    config_entry,
                    data=data,
                    reason="reauth_successful",
                )

        return self._show_password_form("reauth_confirm", config_entry, errors)

    async def _async_validate_credentials(
        self, data: dict[str, Any], errors: dict[str, str]
    ) -> dict[str, Any] | None:
        try:
            return await validate_input(self.hass, data)
        except CannotConnect:
            errors["base"] = "cannot_connect"
        except InvalidAuth:
            errors["base"] = "invalid_auth"
        except Exception:  # pylint: disable=broad-except
            _LOGGER.exception("Unexpected exception")
            errors["base"] = "unknown"
        return None

    def _show_password_form(
        self, step_id: str, config_entry: ConfigEntry, errors: dict[str, str]
    ) -> ConfigFlowResult:
        return self.async_show_form(
            step_id=step_id,
            data_schema=STEP_PASSWORD_DATA_SCHEMA,
            description_placeholders={"username": config_entry.data[CONF_USERNAME]},
            errors=errors,
            last_step=step_id != "reconfigure",
        )

class CannotConnect(HomeAssistantError):
    """Error to indicate we cannot connect."""


class InvalidAuth(HomeAssistantError):
    """Error to indicate there is invalid auth."""
