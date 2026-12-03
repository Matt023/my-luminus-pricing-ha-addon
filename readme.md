# My Luminus - Pricing (Unofficial add-on)

> This is a fork of [VinzzB/my-luminus-pricing-ha-addon](https://github.com/VinzzB/my-luminus-pricing-ha-addon), the original integration by [@VinzzB](https://github.com/VinzzB). The fork adds a login-free formula mode (see [Formula mode](#formula-mode-no-login)) and fixes for the login, reconfigure and re-authentication flows.

- Get gas and electricity prcing from your active contracts in My Luminus (only for variable or fixed rates).
- Adds a HA device for each EAN meter.
- Daily data refresh.
- Calculate energy consumption costs in your HA energy dashboards.

## Disclaimer
This library is provided without any warranty or support by Luminus. I do not take responsibility for any problems it may cause in all cases. Use it at your own risk.

## Installation
Using Hacs "Custom Repositories":
1. Add this repository as a custom repository in HACS (https://hacs.xyz/docs/faq/custom_repositories/)
2. Install My Luminus Pricing
3. Restart HA
4. Add "My Luminus - Pricing" integration in UI.
5. Enter your My Luminus username and password.
6. Assign EAN devices to areas

Manual:
1. Unpack files to HA /homeassistant/ folder
2. Restart HA
3. Add "My Luminus - Pricing" integration in UI.
4. Enter your My Luminus username and password.
5. Assign EAN devices to areas

## Formula mode (no login)
Since November 2026 the My Luminus login page shows a captcha, so the login mode can no longer sign in automatically.
Formula mode avoids the login completely: it applies the tariff formulas from your contract to the public index values on the [Luminus Business market page](https://my.luminusbusiness.be/market-info/en/indices-overview).

1. Add "My Luminus - Pricing" and choose **Calculate from my contract formula (no login)**.
2. Open your contract (Bijzondere voorwaarden / Conditions particulières) and find the section **Tariefformules / Formules tarifaires**.
3. Pick the index your formula uses:
   - **Belpex - quarterly average**: e.g. ComfyFlex contracts ("Uw tarief wordt elk kwartaal geïndexeerd"). The previous quarter's average is used.
   - **Belpex - monthly**: formulas with `Belpex RLP M`. The previous month's value is used.
   - **TTF day-ahead - quarterly average**: e.g. ComfyFlex Gas (`0,1000 x TTF DAHW + 0,0000 x TTF 1-0-3 + 1,6933`). The previous quarter's average is used.
   - **TTF day-ahead - monthly**: gas formulas with `TTF DAH RLP M`.
4. Paste the formula for each rate you have, exactly as printed, e.g. `0,1090 x Belpex + 0,0000 x Endex 1-0-3 + 4,1952`. Leave the other rates empty.
5. Choose the unit of the formula result: recent contracts use c€/kWh, older formulas such as `0.0010881 x Belpex RLP M + 0.014342` use EUR/kWh.
6. Keep VAT at 6% unless your contract says otherwise. Injection rates are calculated without VAT.

The integration refreshes the index every 6 hours and exposes the index value and period as extra sensors.

Limitations:
- Formula coefficients are printed rounded on the contract, so a calculated price can differ by about 0.01 c€/kWh from the printed price.
- The public monthly values are plain averages. For `RLP`-weighted indices the result is a close approximation.
- Terms with a non-zero forward index factor (`Endex 1-0-3`, `TTF 1-0-3`) are not supported.
- Electricity and gas are separate entries: add the integration once per contract.
- When your contract or formula changes, update it via **Reconfigure** on the integration.

## Configure energy cost in Energy dashboard settings
Configure your grid consumption and bind the costs of consumed energy with one of the exposed Luminus pricing entities.
