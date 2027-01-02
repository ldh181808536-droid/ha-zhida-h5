"""Constants for the Zhida H5 Share integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "zhida_h5"
SOURCE_DOMAIN: Final = "zhida_charger"
PLATFORMS: Final = ["sensor", "switch", "button"]

H5_API_BASE_URL: Final = "https://ehome.shzhida.com"
API_TIMEOUT: Final = 30
DEFAULT_SCAN_INTERVAL: Final = 300
IDLE_SCAN_RANGE_MINUTES: Final = (45, 75)  # 约 1 小时随机
FAST_POLL_INTERVAL_SECONDS: Final = 2
FAST_POLL_DURATION_SECONDS: Final = 30

# 共享开关受理后云端回报可能滞后：这段时间内保持乐观值，避免卡片闪回。
SETTLE_HOLD_SECONDS: Final = 8.0
SETTLE_TTL_SECONDS: Final = 60.0
SETTLE_MISMATCHES: Final = 2

CONF_SOURCE_ENTRY_ID: Final = "source_entry_id"
CONF_PILE_CODE: Final = "pile_code"
CONF_CORP_NO: Final = "corp_no"
CONF_PHONE: Final = "phone"
CONF_PILE_NAME: Final = "pile_name"

DEFAULT_CORP_NO: Final = "CO1524100773815"

SHARE_STATUS_NAMES: Final = {
    "01": "未共享",
    "02": "共享中",
    "03": "临时下线",
}
