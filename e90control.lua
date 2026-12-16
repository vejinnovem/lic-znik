-- E90 Control supplemental protocol. Install in mods/unpacked/e90control/lua/vehicle/protocols/
-- OutGauge remains enabled; this protocol adds signals not in standard OutGauge.
local function flag(v)
  if v == nil then return -1 end
  if type(v) == 'boolean' then return v and 1 or 0 end
  if type(v) == 'number' or type(v) == 'cdata' then
    local ok, n = pcall(tonumber, v)
    if ok and n ~= nil then return n > 0 and 1 or 0 end
  end
  return -1
end
-- Missing or unsupported signals remain -1, not false.
local function pick(a, b)
  local x = flag(a)
  if x < 0 then return flag(b) end
  return x
end
local function damage(name)
  if not damageTracker or type(damageTracker.getDamage) ~= 'function' then return -1 end
  local ok, value = pcall(damageTracker.getDamage, 'engine', name)
  if not ok then return -1 end
  return flag(value)
end
local resetSeq = 0
local function getStructDefinition()
  return [[
    unsigned int marker;
    int backlight;
    int fog;
    int left;
    int right;
    int abs_active;
    int check_engine;
    int engine_running;
    int esc_active;
    int esc_lamp;
    int tcs_active;
    int tcs_lamp;
    int radiator_leak;
    int impact_damage;
    int head_gasket;
    int reduced_torque;
    int engine_disabled;
    int hydrolocked;
    int hydrolocking;
    int engine_locked;
    int block_melted;
    int cylinder_damage;
    int overrev_mild;
    int overtorque_mild;
    int overrev_severe;
    int overtorque_severe;
    int oil_starvation;
    int piston_rings;
    int rod_bearings;
    int turbo_damage;
    int coolant_hot;
    int exhaust_broken;
    int damage_api;
    int engine_present;
    int device_disabled;
    int device_broken;
    int boost_mbar;
    int fuel_10ul;
    int odo_cm;
    int vehicle_id;
    int reset_seq;
  ]]
end
local function fillStruct(o, dtSim)
  local v = electrics.values
  o.marker = 0x39303945 -- E909 little endian
  o.backlight = flag(v.lights_state ~= nil and v.lights_state or v.lights)
  if o.backlight < 0 then o.backlight = flag(v.lowhighbeam) end
  o.fog = flag(v.fog)
  local hazard = flag(v.hazard_enabled)
  o.left = hazard == 1 and 1 or flag(v.signal_left_input)
  o.right = hazard == 1 and 1 or flag(v.signal_right_input)
  o.abs_active = flag(v.absActive)
  if o.abs_active < 0 then o.abs_active = flag(v.abs_active) end
  o.check_engine = flag(v.checkengine)
  if o.check_engine < 0 then o.check_engine = flag(v.check_engine) end
  o.engine_running = flag(v.engineRunning)
  o.esc_active = pick(v.escActive, v.esc_active)
  o.esc_lamp = flag(v.esc)
  o.tcs_active = pick(v.tcsActive, v.tcs_active)
  o.tcs_lamp = flag(v.tcs)
  o.radiator_leak = damage('radiatorLeak')
  o.impact_damage = damage('impactDamage')
  o.head_gasket = damage('headGasketDamaged')
  o.reduced_torque = damage('engineReducedTorque')
  o.engine_disabled = damage('engineDisabled')
  o.hydrolocked = damage('engineHydrolocked')
  o.hydrolocking = damage('engineIsHydrolocking')
  o.engine_locked = damage('engineLockedUp')
  o.block_melted = damage('blockMelted')
  o.cylinder_damage = damage('cylinderWallsMelted')
  o.overrev_mild = damage('mildOverrevDamage')
  o.overtorque_mild = damage('mildOverTorqueDamage')
  o.overrev_severe = damage('catastrophicOverrevDamage')
  o.overtorque_severe = damage('catastrophicOverTorqueDamage')
  o.oil_starvation = damage('oilStarvation')
  o.piston_rings = damage('pistonRingsDamaged')
  o.rod_bearings = damage('rodBearingsDamaged')
  o.turbo_damage = damage('turbochargerDamaged')
  o.coolant_hot = damage('coolantHot')
  o.exhaust_broken = damage('exhaustBroken')
  o.damage_api = 0
  if damageTracker and type(damageTracker.getDamage) == 'function' then
    local ok = pcall(damageTracker.getDamage, 'engine', 'radiatorLeak')
    o.damage_api = ok and 1 or 0
  end
  o.engine_present = -1
  o.device_disabled = -1
  o.device_broken = -1
  o.fuel_10ul = -1
  o.odo_cm = -1
  o.vehicle_id = -1
  o.reset_seq = resetSeq
  local capacity = tonumber(v.fuelCapacity)
  local volume = tonumber(v.fuelVolume)
  if volume == nil and capacity and capacity > 0 then
    local fraction = tonumber(v.fuel)
    if fraction and fraction >= 0 and fraction <= 1 then volume = fraction * capacity end
  end
  if volume and volume >= 0 and volume <= 21400 and (capacity == nil or capacity > 0) then
    o.fuel_10ul = math.floor(volume * 100000 + 0.5)
  end
  local odo = tonumber(v.odometer)
  if odo == nil then odo = tonumber(v.trip) end
  if odo and odo >= 0 and odo < math.huge then
    o.odo_cm = math.floor((odo % 20000000) * 100 + 0.5)
  end
  if obj then
    local ok, id = pcall(function() return obj:getID() end)
    if ok and tonumber(id) and tonumber(id) >= 0 and tonumber(id) <= 2147483647 then o.vehicle_id = tonumber(id) end
  end
  o.boost_mbar = -1
  local psi = tonumber(v.boost)
  if psi and psi == psi and psi >= 0 and psi <= 1450 then
    o.boost_mbar = math.floor(psi * 68.9475729 + 0.5)
  end
  if powertrain and type(powertrain.getDevice) == 'function' then
    local ok, device = pcall(powertrain.getDevice, 'mainEngine')
    if ok then
      o.engine_present = device ~= nil and 1 or 0
      if device then
        o.device_disabled = flag(device.isDisabled)
        o.device_broken = flag(device.isBroken)
      end
    end
  end
end
return {
  init = function() resetSeq = (resetSeq + 1) % 1000000000 end, reset = function() resetSeq = (resetSeq + 1) % 1000000000 end,
  getAddress = function() return '127.0.0.1' end,
  getPort = function() return 4444 end,
  getMaxUpdateRate = function() return 30 end,
  isPhysicsStepUsed = function() return false end,
  getStructDefinition = getStructDefinition, fillStruct = fillStruct
}
