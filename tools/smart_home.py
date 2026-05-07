import os
import re
from typing import Optional

import httpx

SDM_BASE = "https://smartdevicemanagement.googleapis.com/v1"


def _config() -> Optional[dict]:
    token = os.environ.get("SDM_TOKEN")
    project = os.environ.get("SDM_PROJECT_ID")
    if not token or not project:
        return None
    return {
        "token": token,
        "project": project,
        "light": os.environ.get("LIGHT_DEVICE_ID"),
        "thermostat": os.environ.get("THERMOSTAT_DEVICE_ID"),
    }


def _extract_int(text: str, units: tuple[str, ...]) -> Optional[int]:
    pattern = r"(\d+)\s*(?:" + "|".join(units) + r")?"
    match = re.search(pattern, text)
    return int(match.group(1)) if match else None


async def _command(device_id: str, command: str, params: dict | None = None) -> bool:
    cfg = _config()
    if cfg is None or not device_id:
        return False
    url = f"{SDM_BASE}/enterprises/{cfg['project']}/devices/{device_id}:executeCommand"
    headers = {"Authorization": f"Bearer {cfg['token']}"}
    payload = {"command": command, "params": params or {}}
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(url, headers=headers, json=payload)
    return resp.status_code == 200


async def _get_device(device_id: str) -> dict:
    cfg = _config()
    if cfg is None or not device_id:
        return {}
    url = f"{SDM_BASE}/enterprises/{cfg['project']}/devices/{device_id}"
    headers = {"Authorization": f"Bearer {cfg['token']}"}
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url, headers=headers)
    if resp.status_code != 200:
        return {}
    return resp.json().get("traits", {})


async def _set_light(on: Optional[bool] = None, brightness: Optional[int] = None) -> bool:
    cfg = _config()
    if cfg is None:
        return False
    device_id = cfg["light"]

    if on is not None:
        cmd = "sdm.devices.commands.OnOff.SetOn" if on else "sdm.devices.commands.OnOff.SetOff"
        if not await _command(device_id, cmd):
            return False

    if brightness is not None:
        return await _command(
            device_id,
            "sdm.devices.commands.Brightness.SetBrightness",
            {"brightness": brightness},
        )

    return True


async def _set_thermostat(temp_f: float) -> bool:
    cfg = _config()
    if cfg is None:
        return False
    temp_c = (temp_f - 32) * 5 / 9
    return await _command(
        cfg["thermostat"],
        "sdm.devices.commands.ThermostatTemperatureSetpoint.SetHeat",
        {"heatCelsius": round(temp_c, 1)},
    )


async def _get_thermostat_f() -> Optional[float]:
    cfg = _config()
    if cfg is None:
        return None
    traits = await _get_device(cfg["thermostat"])
    temp_c = traits.get("sdm.devices.traits.Temperature", {}).get("ambientTemperatureCelsius")
    if temp_c is None:
        return None
    return round(temp_c * 9 / 5 + 32, 1)


async def handle_smart_home(text: str) -> str:
    cfg = _config()
    if cfg is None:
        return "Smart home isn't configured. Set SDM_TOKEN and SDM_PROJECT_ID."

    text_lower = text.lower()

    if "lights" in text_lower or "light" in text_lower:
        if "off" in text_lower:
            return "Lights off" if await _set_light(on=False) else "Couldn't reach the lights"
        if "on" in text_lower:
            return "Lights on" if await _set_light(on=True) else "Couldn't reach the lights"
        if "dim" in text_lower or "%" in text or "percent" in text_lower:
            level = _extract_int(text_lower, ("%", "percent")) or 50
            level = max(1, min(100, level))
            return f"Lights at {level}%" if await _set_light(brightness=level) else "Couldn't reach the lights"
        return "Light command not recognized"

    if "thermostat" in text_lower or "temperature" in text_lower or "degrees" in text_lower:
        temp = _extract_int(text_lower, ("degrees", "°", "f", "fahrenheit"))
        if temp and ("set" in text_lower or "to" in text_lower):
            return f"Thermostat set to {temp}°F" if await _set_thermostat(temp) else "Couldn't reach the thermostat"
        current = await _get_thermostat_f()
        if current is None:
            return "Couldn't read the thermostat"
        return f"It's {current}°F right now"

    return "Smart home command not recognized"
