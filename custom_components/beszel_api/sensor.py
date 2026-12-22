import re

from homeassistant.components.sensor import (
    SensorEntity,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.helpers.icon import icon_for_battery_level

from .const import DOMAIN, LOGGER

async def async_setup_entry(hass, entry, async_add_entities):
    data = hass.data[DOMAIN][entry.entry_id]
    coordinator = data["coordinator"]
    entities = []

    try:
        # Get systems and stats from coordinator data
        systems = coordinator.data['systems']
        stats_data = coordinator.data.get('stats', {})

        for system in systems:
            try:
                entities.append(BeszelCPUSensor(coordinator, system))
                entities.append(BeszelRAMSensor(coordinator, system))
                entities.append(BeszelRAMTotalSensor(coordinator, system))
                entities.append(BeszelDiskSensor(coordinator, system))
                entities.append(BeszelDiskTotalSensor(coordinator, system))
                entities.append(BeszelBandwidthSensor(coordinator, system))
                entities.append(BeszelNetworkReceiveSensor(coordinator, system))
                entities.append(BeszelNetworkSendSensor(coordinator, system))
                entities.append(BeszelUptimeSensor(coordinator, system))

                # Get stats for this system
                system_stats = stats_data.get(system.id, {})

                if system.info.get("dt") is not None:
                    entities.append(BeszelTemperatureSensor(coordinator, system))

                if system_stats and 'su' in system_stats:
                    entities.append(BeszelSWAPSensor(coordinator, system))

                if system_stats and 'g' in system_stats and isinstance(system_stats['g'], dict):
                    for gpu_key, gpu_data in system_stats['g'].items():
                        if isinstance(gpu_data, dict):
                            entities.append(BeszelGPUSensor(coordinator, system, gpu_key))

                # Create EFS sensors if EFS data is available
                if system_stats and 'efs' in system_stats and isinstance(system_stats['efs'], dict):
                    for disk_name in system_stats['efs'].keys():
                        entities.append(BeszelEFSDiskSensor(coordinator, system, disk_name))
                        entities.append(BeszelDiskTotalSensor(coordinator, system, disk_name))
                        LOGGER.info(f"Created EFS sensors for {system.name} - {disk_name}")

                # Create ZFS pool sensors if the agent reports pools (stats 'z')
                zfs_pools = system_stats.get('z') if system_stats else None
                if isinstance(zfs_pools, dict):
                    for pool_name, pool_data in zfs_pools.items():
                        if isinstance(pool_data, dict):
                            entities.append(BeszelZFSPoolUsageSensor(coordinator, system, pool_name))
                            entities.append(BeszelZFSPoolUsedSensor(coordinator, system, pool_name))
                            entities.append(BeszelZFSPoolSizeSensor(coordinator, system, pool_name))
                            LOGGER.info(f"Created ZFS pool sensors for {system.name} - {pool_name}")

                # Create battery sensor if data is available
                if system_stats and 'bat' in system_stats and isinstance(system_stats['bat'], list):
                    entities.append(BeszelBatterySensor(coordinator, system))

            except Exception as e:
                LOGGER.error(f"Failed to create sensors for system {system.name if hasattr(system, 'name') else 'unknown'}: {e}")
                continue

        LOGGER.info(f"Created {len(entities)} sensors total")
        async_add_entities(entities)
    except Exception as e:
        LOGGER.error(f"Failed to setup sensors: {e}")
        raise

class BeszelBaseSensor(CoordinatorEntity, SensorEntity):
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
    def stats_data(self):
        return self.coordinator.data.get('stats', {}).get(self._system_id, {})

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

class BeszelCPUSensor(BeszelBaseSensor):
    @property
    def unique_id(self):
        return f"beszel_{self._system_id}_cpu"

    @property
    def name(self):
        return f"{self.system.name} CPU" if self.system else None

    @property
    def icon(self):
        return "mdi:memory"

    @property
    def native_value(self):
        return self.system.info.get("cpu") if self.system else None

    @property
    def native_unit_of_measurement(self):
        return "%"

    @property
    def state_class(self):
        return SensorStateClass.MEASUREMENT


class BeszelGPUSensor(BeszelBaseSensor):
    def __init__(self, coordinator, system, gpu_key):
        super().__init__(coordinator, system)
        self._gpu_key = str(gpu_key)

    @property
    def gpu_data(self):
        gpu_stats = (self.stats_data or {}).get("g")
        if not isinstance(gpu_stats, dict):
            return {}
        data = gpu_stats.get(self._gpu_key, {})
        return data if isinstance(data, dict) else {}

    @property
    def unique_id(self):
        return f"beszel_{self._system_id}_gpu_{self._gpu_key}"

    @property
    def name(self):
        gpu_name = self.gpu_data.get("n")
        return gpu_name if gpu_name else f"GPU {self._gpu_key}"

    @property
    def icon(self):
        return "mdi:expansion-card"

    @property
    def available(self):
        if not super().available:
            return False
        gpu_usage = self.gpu_data.get("u") if self.gpu_data else None
        return gpu_usage is not None

    @property
    def native_value(self):
        return self.gpu_data.get("u") if self.system else None

    @property
    def native_unit_of_measurement(self):
        return "%"
    
    @property
    def suggested_display_precision(self):
        return 2

    @property
    def state_class(self):
        return SensorStateClass.MEASUREMENT

    @property
    def extra_state_attributes(self):
        gpu_data = self.gpu_data
        attributes = {
            "id": self._gpu_key,
            "name": self.name,
        }

        gpu_vram_total = gpu_data.get("mt")
        if gpu_vram_total is not None:
            attributes["vram_mb"] = gpu_vram_total

        gpu_memory_used = gpu_data.get("mu")
        if gpu_memory_used is not None:
            attributes["memory_used_mb"] = gpu_memory_used
        elif gpu_vram_total is not None:
            attributes["memory_used_mb"] = 0

        if gpu_vram_total:
            attributes["memory_percent"] = round((gpu_memory_used or 0) / gpu_vram_total * 100, 1)

        gpu_power = gpu_data.get("p")
        if gpu_power is not None:
            attributes["power_w"] = gpu_power

        gpu_package_power = gpu_data.get("pp")
        if gpu_package_power is not None:
            attributes["package_power_w"] = gpu_package_power

        temperatures = (self.stats_data or {}).get("t")
        gpu_name = gpu_data.get("n")
        if isinstance(temperatures, dict) and gpu_name and temperatures.get(gpu_name) is not None:
            attributes["temperature_c"] = temperatures[gpu_name]

        engines = gpu_data.get("e")
        if isinstance(engines, dict):
            for engine, value in engines.items():
                engine_key = re.sub(r"[^a-z0-9]+", "_", str(engine).lower()).strip("_")
                if engine_key:
                    attributes[f"engine_{engine_key}"] = value

        return attributes


class BeszelRAMSensor(BeszelBaseSensor):
    @property
    def unique_id(self):
        return f"beszel_{self._system_id}_ram"

    @property
    def name(self):
        return f"{self.system.name} RAM" if self.system else None

    @property
    def icon(self):
        return "mdi:chip"

    @property
    def native_value(self):
        return self.system.info.get("mp") if self.system else None

    @property
    def native_unit_of_measurement(self):
        return "%"

    @property
    def state_class(self):
        return SensorStateClass.MEASUREMENT

    @property
    def extra_state_attributes(self):
        """Total and Used RAM in GB"""

        attributes = {}
        attributes['ram_used_gb'] = self.stats_data.get("mu")
        attributes['ram_total_gb'] = self.stats_data.get("m")

        return attributes

class BeszelSWAPSensor(BeszelBaseSensor):
    @property
    def unique_id(self):
        return f"beszel_{self._system_id}_swap"

    @property
    def name(self):
        return f"{self.system.name} SWAP" if self.system else None

    @property
    def icon(self):
        return "mdi:chip"
    
    @property
    def available(self):
        if not super().available:
            return False
        swap_used = self.stats_data.get("su")
        swap_total = self.stats_data.get("s")
        return swap_used is not None and swap_total is not None and swap_total > 0

    @property
    def native_value(self):
        swap_used = self.stats_data.get("su")
        swap_total = self.stats_data.get("s")
        if self.available:
            return (swap_used / swap_total * 100)
        return None

    @property
    def native_unit_of_measurement(self):
        return "%"
    
    @property
    def suggested_display_precision(self):
        return 2

    @property
    def state_class(self):
        return SensorStateClass.MEASUREMENT

    @property
    def extra_state_attributes(self):
        """Total and Used SWAP in GB"""

        attributes = {}
        attributes['swap_used_gb'] = self.stats_data.get("su")
        attributes['swap_total_gb'] = self.stats_data.get("s")

        return attributes


class BeszelDiskSensor(BeszelBaseSensor):

    @property
    def unique_id(self):
        return f"beszel_{self._system_id}_disk"

    @property
    def name(self):
        return f"{self.system.name} Disk" if self.system else None

    @property
    def icon(self):
        return "mdi:harddisk"

    @property
    def native_value(self):
        return self.system.info.get("dp") if self.system else None

    @property
    def native_unit_of_measurement(self):
        return "%"

    @property
    def state_class(self):
        return SensorStateClass.MEASUREMENT

    @property
    def extra_state_attributes(self):
        """Total and Used DISK in GB"""

        attributes = {}
        attributes['disk_used_gb'] = self.stats_data.get("du")
        attributes['disk_total_gb'] = self.stats_data.get("d")

        return attributes


class BeszelBandwidthSensor(BeszelBaseSensor):
    @property
    def unique_id(self):
        return f"beszel_{self._system_id}_bandwidth"

    @property
    def name(self):
        return f"{self.system.name} Bandwidth" if self.system else None

    @property
    def icon(self):
        return "mdi:router-network"
    
    @property
    def available(self):
        if not super().available:
            return False
        bandwidth = self.system.info.get("bb") if self.system else None
        return bandwidth is not None

    @property
    def native_value(self):
        bandwidth = self.system.info.get("bb") if self.system else None
        return bandwidth / 1024000 if bandwidth is not None else None

    @property
    def device_class(self):
        return SensorDeviceClass.DATA_RATE

    @property
    def native_unit_of_measurement(self):
        return "MB/s"

    @property
    def state_class(self):
        return SensorStateClass.MEASUREMENT
    
    @property
    def suggested_display_precision(self):
        return 8


class BeszelNetworkReceiveSensor(BeszelBaseSensor):
    @property
    def unique_id(self):
        return f"beszel_{self._system_id}_network_receive"

    @property
    def name(self):
        return f"{self.system.name} Network Receive" if self.system else None

    @property
    def icon(self):
        return "mdi:download-network"

    @property
    def native_value(self):
        b_data = self.stats_data.get("b")
        return b_data[1] / 1024 if self.system and b_data else None

    @property
    def device_class(self):
        return SensorDeviceClass.DATA_RATE

    @property
    def native_unit_of_measurement(self):
        return "kB/s"

    @property
    def state_class(self):
        return SensorStateClass.MEASUREMENT

    @property
    def suggested_display_precision(self):
        return 2
        
class BeszelNetworkSendSensor(BeszelBaseSensor):
    @property
    def unique_id(self):
        return f"beszel_{self._system_id}_network_send"

    @property
    def name(self):
        return f"{self.system.name} Network Send" if self.system else None

    @property
    def icon(self):
        return "mdi:upload-network"

    @property
    def native_value(self):
        b_data = self.stats_data.get("b")
        return b_data[0] / 1024 if self.system and b_data else None

    @property
    def device_class(self):
        return SensorDeviceClass.DATA_RATE

    @property
    def native_unit_of_measurement(self):
        return "kB/s"

    @property
    def state_class(self):
        return SensorStateClass.MEASUREMENT

    @property
    def suggested_display_precision(self):
        return 2

class BeszelTemperatureSensor(BeszelBaseSensor):
    @property
    def unique_id(self):
        return f"beszel_{self._system_id}_temperature"

    @property
    def name(self):
        return f"{self.system.name} temperature" if self.system else None
    
    @property
    def available(self):
        if not super().available:
            return False
        temperature = self.system.info.get("dt") if self.system else None
        return temperature is not None

    @property
    def native_value(self):
        return self.system.info.get("dt") if self.system else None

    @property
    def device_class(self):
        return SensorDeviceClass.TEMPERATURE

    @property
    def native_unit_of_measurement(self):
        return "°C"

    @property
    def state_class(self):
        return SensorStateClass.MEASUREMENT

    @property
    def extra_state_attributes(self):
        temperatures = self.stats_data.get("t")

        attributes = {}
        for key, value in (temperatures or {}).items():
            attributes[f"temperature_{key}"] = value

        return attributes


class BeszelUptimeSensor(BeszelBaseSensor):
    @property
    def unique_id(self):
        return f"beszel_{self._system_id}_uptime"

    @property
    def name(self):
        return f"{self.system.name} uptime" if self.system else None

    @property
    def icon(self):
        return "mdi:sort-clock-descending"

    @property
    def device_class(self):
        return SensorDeviceClass.DURATION

    @property
    def native_value(self):
        return self.system.info.get("u") / 60 if self.system else None

    @property
    def suggested_display_precision(self):
        return 2

    @property
    def state_class(self):
        return SensorStateClass.TOTAL_INCREASING

    @property
    def native_unit_of_measurement(self):
        return "min"

class BeszelEFSDiskSensor(BeszelBaseSensor):
    def __init__(self, coordinator, system, disk_name):
        super().__init__(coordinator, system)
        self._disk_name = disk_name

    @property
    def unique_id(self):
        return f"beszel_{self._system_id}_efs_{self._disk_name}"

    @property
    def name(self):
        return f"{self.system.name} EFS {self._disk_name}" if self.system else None

    @property
    def icon(self):
        return "mdi:harddisk"

    @property
    def native_value(self):
        if not self.stats_data:
            return None

        efs_data = self.stats_data.get('efs', {})
        disk_data = efs_data.get(self._disk_name, {})

        total_space = disk_data.get('d')
        used_space = disk_data.get('du')

        # Calculate disk usage percentage
        if total_space and used_space and total_space > 0:
            return (used_space / total_space) * 100
        return None

    @property
    def native_unit_of_measurement(self):
        return "%"
    
    @property
    def suggested_display_precision(self):
        return 2

    @property
    def state_class(self):
        return SensorStateClass.MEASUREMENT

    @property
    def extra_state_attributes(self):
        """Return additional state attributes for the EFS disk."""
        if not self.stats_data:
            return {}

        efs_data = self.stats_data.get('efs', {})
        disk_data = efs_data.get(self._disk_name, {})

        return {
            "total_disk_space_gb": disk_data.get('d'),
            "disk_used_gb": disk_data.get('du'),
            "read_mb_s": disk_data.get('r'),
            "write_mb_s": disk_data.get('w'),
        }



class BeszelBatterySensor(BeszelBaseSensor):
    @property
    def unique_id(self):
        return f"beszel_{self._system_id}_battery"

    @property
    def name(self):
        return f"{self.system.name} Battery" if self.system else None

    @property
    def icon(self):
        if not self.stats_data and "bat" not in self.stats_data:
            return "mdi:battery-unknown"
        level, state = self.stats_data.get("bat")
        # https://github.com/henrygd/beszel/blob/4d05bfdff0ec90b68e820ad5dc32a5c4bccf8f0f/internal/site/src/lib/enums.ts#L41-L48
        charging = state == 3

        return icon_for_battery_level(level, charging)

    @property
    def device_class(self):
        return SensorDeviceClass.BATTERY

    @property
    def state_class(self):
        return SensorStateClass.MEASUREMENT

    @property
    def native_value(self):
        if not self.stats_data:
            return None
        return self.stats_data.get("bat")[0]

    @property
    def native_unit_of_measurement(self):
        return "%"


class BeszelRAMTotalSensor(BeszelBaseSensor):
    @property
    def unique_id(self):
        return f"beszel_{self._system_id}_ram_total"

    @property
    def name(self):
        return f"{self.system.name} RAM Total" if self.system else None

    @property
    def icon(self):
        return "mdi:chip"

    @property
    def native_value(self):
        if not self.stats_data:
            return None
        return self.stats_data.get("m")

    @property
    def device_class(self):
        return SensorDeviceClass.DATA_SIZE

    @property
    def native_unit_of_measurement(self):
        return "GB"

    @property
    def state_class(self):
        return SensorStateClass.MEASUREMENT


class BeszelDiskTotalSensor(BeszelBaseSensor):
    def __init__(self, coordinator, system, disk_name=None):
        super().__init__(coordinator, system)
        self._disk_name = disk_name

    @property
    def unique_id(self):
        suffix = f"_{self._disk_name}" if self._disk_name else ""
        return f"beszel_{self._system_id}_disk_total{suffix}"

    @property
    def name(self):
        label = f" {self._disk_name}" if self._disk_name else ""
        return f"{self.system.name} Disk Total{label}" if self.system else None

    @property
    def icon(self):
        return "mdi:harddisk"

    @property
    def native_value(self):
        if not self.stats_data:
            return None

        if self._disk_name:
            disk_data = self.stats_data.get("efs", {}).get(self._disk_name, {})
            if isinstance(disk_data, dict):
                return disk_data.get("d")
            return None

        return self.stats_data.get("d")

    @property
    def device_class(self):
        return SensorDeviceClass.DATA_SIZE

    @property
    def native_unit_of_measurement(self):
        return "GB"

    @property
    def state_class(self):
        return SensorStateClass.MEASUREMENT


class BeszelZFSPoolBaseSensor(BeszelBaseSensor):
    """Base for sensors of one ZFS pool, read from the latest system stats ('z').

    Beszel reports each pool as {"d": capacity GiB, "du": used GiB, "h": health,
    "rb": read, "wb": write}; rb/wb are omitted when zero.
    """

    _suffix = None
    _label = None

    def __init__(self, coordinator, system, pool_name):
        super().__init__(coordinator, system)
        self._pool_name = str(pool_name)

    @property
    def pool_data(self):
        pools = (self.stats_data or {}).get("z")
        if not isinstance(pools, dict):
            return {}
        data = pools.get(self._pool_name)
        return data if isinstance(data, dict) else {}

    @property
    def available(self):
        return super().available and bool(self.pool_data)

    @property
    def unique_id(self):
        return f"beszel_{self._system_id}_zfs_{self._pool_name}_{self._suffix}"

    @property
    def name(self):
        return f"{self.system.name} ZFS {self._pool_name} {self._label}" if self.system else None

    @property
    def icon(self):
        return "mdi:database"

    @property
    def state_class(self):
        return SensorStateClass.MEASUREMENT

    @property
    def extra_state_attributes(self):
        data = self.pool_data
        return {
            "pool": self._pool_name,
            "health": data.get("h"),
        }


class BeszelZFSPoolUsageSensor(BeszelZFSPoolBaseSensor):
    _suffix = "usage"
    _label = "Usage"

    @property
    def native_value(self):
        data = self.pool_data
        size, used = data.get("d"), data.get("du")
        if isinstance(size, (int, float)) and isinstance(used, (int, float)) and size > 0:
            return used / size * 100
        return None

    @property
    def native_unit_of_measurement(self):
        return "%"

    @property
    def suggested_display_precision(self):
        return 1


class BeszelZFSPoolUsedSensor(BeszelZFSPoolBaseSensor):
    _suffix = "used"
    _label = "Used"

    @property
    def native_value(self):
        return self.pool_data.get("du")

    @property
    def device_class(self):
        return SensorDeviceClass.DATA_SIZE

    @property
    def native_unit_of_measurement(self):
        return "GiB"

    @property
    def suggested_display_precision(self):
        return 1


class BeszelZFSPoolSizeSensor(BeszelZFSPoolBaseSensor):
    _suffix = "size"
    _label = "Size"

    @property
    def native_value(self):
        return self.pool_data.get("d")

    @property
    def device_class(self):
        return SensorDeviceClass.DATA_SIZE

    @property
    def native_unit_of_measurement(self):
        return "GiB"

    @property
    def suggested_display_precision(self):
        return 1
