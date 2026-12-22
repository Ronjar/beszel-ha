import re
from datetime import datetime, timezone

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorDeviceClass,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util
from .const import DOMAIN, LOGGER, SMART_CURATED_ATTRIBUTES


def _to_local_time(value):
    """Convert a PocketBase timestamp to a plain local-time string.

    The PocketBase SDK strips the timezone suffix from date fields and returns a
    naive datetime holding UTC values, which Home Assistant then displays verbatim
    (e.g. 23:18 UTC instead of 09:18 local). Convert to the Home Assistant
    timezone so every user sees the time in their own timezone.
    """
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        except ValueError:
            return value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt_util.as_local(dt).strftime("%Y-%m-%d %H:%M:%S")


def _normalize_smart_name(name: str) -> str:
    normalized = name.strip()
    if "_" not in normalized:
        normalized = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", normalized)
        normalized = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", normalized)
    return (
        normalized.lower()
        .replace(" ", "_")
        .replace(".", "")
        .replace("-", "_")
        .replace("/", "_")
    )


def _curated_smart_attributes(attributes: list) -> dict:
    result = {}
    failed = []

    for attr in attributes:
        name = attr.get("n")
        if not name:
            continue
        if attr.get("wf"):
            failed.append(name)

        key = _normalize_smart_name(name)
        if key not in SMART_CURATED_ATTRIBUTES:
            continue

        raw_value = attr.get("rv")
        if raw_value is not None:
            result[f"smart_attr_{key}"] = raw_value

    if failed:
        result["smart_attr_failed"] = failed

    return result

async def async_setup_entry(hass, entry, async_add_entities):
    data = hass.data[DOMAIN][entry.entry_id]
    coordinator = data["coordinator"]
    entities = []

    try:
        # Get systems from coordinator data
        systems = coordinator.data['systems']
        smart_devices_data = coordinator.data.get('smart_devices', {})
        stats_data = coordinator.data.get('stats', {})

        for system in systems:
            try:
                # Add system status sensor
                entities.append(BeszelStatusBinarySensor(coordinator, system))
                
                # Create S.M.A.R.T. sensors for each disk
                system_smart_devices = smart_devices_data.get(system.id, [])
                for device in system_smart_devices:
                    entities.append(BeszelSmartBinarySensor(coordinator, system, device))
                    LOGGER.info(f"Created S.M.A.R.T. sensor for {system.name} - {device.get('name', 'unknown')}")

                # Create a health sensor for each ZFS pool the agent reports
                zfs_pools = (stats_data.get(system.id) or {}).get('z')
                if isinstance(zfs_pools, dict):
                    for pool_name, pool_data in zfs_pools.items():
                        if isinstance(pool_data, dict):
                            entities.append(BeszelZFSPoolHealthBinarySensor(coordinator, system, pool_name))

            except Exception as e:
                LOGGER.error(f"Failed to create binary sensors for system {system.name if hasattr(system, 'name') else 'unknown'}: {e}")
                continue

        LOGGER.info(f"Created {len(entities)} binary sensors total")
        async_add_entities(entities)
    except Exception as e:
        LOGGER.error(f"Failed to setup binary sensors: {e}")
        raise


class BeszelBaseBinarySensor(CoordinatorEntity, BinarySensorEntity):
    """Base class for Beszel binary sensors"""
    def __init__(self, coordinator, system):
        super().__init__(coordinator)
        self._system_id = system.id

    @property
    def system(self):
        systems = self.coordinator.data['systems']
        for s in systems:
            if s.id == self._system_id:
                return s
        return None

    @property
    def available(self):
        return super().available and self.system is not None

    @property
    def device_info(self):
        sys = self.system
        if sys is None:
            return None
        info = getattr(sys, "info", {})
        return {
            "identifiers": {(DOMAIN, sys.id)},
            "name": sys.name,
            "manufacturer": "Beszel",
            "model": info.get("m"),
            "sw_version": info.get("v"),
            "hw_version": info.get("k"),
        }


class BeszelStatusBinarySensor(BeszelBaseBinarySensor):
    @property
    def unique_id(self):
        return f"beszel_{self._system_id}_status"

    @property
    def name(self):
        return f"{self.system.name} Status" if self.system else None

    @property
    def is_on(self):
        return self.system.status == "up" if self.system else False

    @property
    def device_class(self):
        return BinarySensorDeviceClass.CONNECTIVITY


class BeszelSmartBinarySensor(BeszelBaseBinarySensor):
    """Binary sensor for disk S.M.A.R.T. status with all data in attributes"""
    
    def __init__(self, coordinator, system, device_data):
        super().__init__(coordinator, system)
        self._device_id = device_data.get('id', '')
        self._device_name = device_data.get('name', '')  # e.g., /dev/sda
        
        # Create clean disk name for entity ID (remove /dev/ prefix)
        self._disk_name = self._device_name.replace('/dev/', '')

    @property
    def _smart_device_data(self):
        """Get current S.M.A.R.T. data for this device from coordinator"""
        smart_devices = self.coordinator.data.get('smart_devices', {})
        system_devices = smart_devices.get(self._system_id, [])
        for device in system_devices:
            if device.get('id') == self._device_id:
                return device
        return {}

    @property
    def unique_id(self):
        return f"beszel_{self._system_id}_{self._device_id}_smart"

    @property
    def name(self):
        device_data = self._smart_device_data
        model = device_data.get('model', self._disk_name)
        # Use short model name if available
        if model:
            # Take first part of model name
            short_model = model.split()[0] if ' ' in model else model
            return f"{self.system.name} {short_model} S.M.A.R.T." if self.system else None
        return f"{self.system.name} {self._disk_name} S.M.A.R.T." if self.system else None

    @property
    def is_on(self):
        """Return True if there's a problem (device_class PROBLEM shows 'on' when problem)"""
        device_data = self._smart_device_data
        if not device_data:
            return None
        
        state = device_data.get('state', '')
        # state is 'PASSED' or 'FAILED'
        return state != 'PASSED'

    @property
    def device_class(self):
        return BinarySensorDeviceClass.PROBLEM

    @property
    def icon(self):
        """Return icon based on status and disk type"""
        device_data = self._smart_device_data
        disk_type = device_data.get('type', '')
        
        if self.is_on:
            return "mdi:harddisk-remove"
        
        # Different icons for SSD vs HDD
        if 'nvme' in self._disk_name.lower() or disk_type == 'nvme':
            return "mdi:expansion-card"
        return "mdi:harddisk"

    @property
    def extra_state_attributes(self):
        """Return all S.M.A.R.T. data as attributes"""
        device_data = self._smart_device_data
        if not device_data:
            return {}

        attributes = {}
        
        # Temperature
        temp = device_data.get('temp')
        if temp is not None:
            attributes['temperature'] = temp
            attributes['temperature_unit'] = '°C'
        
        # Capacity (convert bytes to GB)
        capacity = device_data.get('capacity', 0)
        if capacity:
            attributes['capacity_gb'] = round(capacity / (1024**3), 2)
            attributes['capacity_tb'] = round(capacity / (1024**4), 2)
        
        # Power on hours
        hours = device_data.get('hours')
        if hours is not None:
            attributes['power_on_hours'] = hours
            attributes['power_on_days'] = round(hours / 24, 1)
        
        # Power cycles
        cycles = device_data.get('cycles')
        if cycles is not None:
            attributes['power_cycles'] = cycles
        
        # Device info
        model = device_data.get('model')
        if model:
            attributes['model'] = model
        
        serial = device_data.get('serial')
        if serial:
            attributes['serial'] = serial
        
        firmware = device_data.get('firmware')
        if firmware:
            attributes['firmware'] = firmware
        
        disk_type = device_data.get('type')
        if disk_type:
            attributes['type'] = disk_type
        
        # Device path
        attributes['device'] = self._device_name
        
        state = device_data.get('state', '')
        attributes['health_state'] = state

        updated = device_data.get('updated')
        if updated:
            attributes['updated'] = _to_local_time(updated)

        attributes.update(_curated_smart_attributes(device_data.get('attributes') or []))

        return attributes


class BeszelZFSPoolHealthBinarySensor(BeszelBaseBinarySensor):
    """Problem sensor for a ZFS pool: on when the pool's health isn't ONLINE."""

    def __init__(self, coordinator, system, pool_name):
        super().__init__(coordinator, system)
        self._pool_name = str(pool_name)

    @property
    def pool_data(self):
        stats = self.coordinator.data.get('stats', {}).get(self._system_id) or {}
        pools = stats.get('z')
        if not isinstance(pools, dict):
            return {}
        data = pools.get(self._pool_name)
        return data if isinstance(data, dict) else {}

    @property
    def available(self):
        return super().available and bool(self.pool_data.get('h'))

    @property
    def unique_id(self):
        return f"beszel_{self._system_id}_zfs_{self._pool_name}_health"

    @property
    def name(self):
        return f"{self.system.name} ZFS {self._pool_name} Health" if self.system else None

    @property
    def device_class(self):
        return BinarySensorDeviceClass.PROBLEM

    @property
    def icon(self):
        return "mdi:database-alert" if self.is_on else "mdi:database-check"

    @property
    def is_on(self):
        health = self.pool_data.get('h')
        if not health:
            return None
        return str(health).upper() != 'ONLINE'

    @property
    def extra_state_attributes(self):
        return {"pool": self._pool_name, "health_state": self.pool_data.get('h')}
