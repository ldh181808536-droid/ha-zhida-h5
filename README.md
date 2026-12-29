# ha-zhida-h5

Home Assistant companion integration for 桩到家 H5 sharing data.

It reuses the existing `zhida_charger` integration's live token and API client,
so it does not perform a second login and cannot invalidate the main charger's
session. Requires `athlon18/ha-zhida-charger` to be installed and configured.

Exposes:

- 共享状态 (`share_status`)
- 本月共享电量 (`shared_month_energy`)
- 本月共享收益 (`shared_month_fee`)
- 本月共享次数 (`shared_month_count`)