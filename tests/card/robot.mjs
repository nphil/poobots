// A pretend robot for the card tests and the preview page, shaped like the Poobots firmware.

const DEVICE = "device-1";
const P = "plant_room_box";

const BASE = {
  [`sensor.${P}_status`]: "Ready",
  [`sensor.${P}_waste_drawer_level`]: ["60", { unit_of_measurement: "%" }],
  [`sensor.${P}_litter_level`]: ["62", { unit_of_measurement: "%" }],
  [`sensor.${P}_last_cat_weight`]: ["7.79", { unit_of_measurement: "lb" }],
  [`sensor.${P}_last_visit_weight`]: ["7.79", { unit_of_measurement: "lb" }],
  [`sensor.${P}_last_visit`]: { ago: 80 * 60 },
  [`sensor.${P}_last_visit_duration`]: ["47", { unit_of_measurement: "s" }],
  [`sensor.${P}_clean_cycles`]: "1263",
  [`sensor.${P}_days_until_drawer_full`]: "2.4",
  [`sensor.${P}_drawer_cycles_until_full`]: "12",
  [`sensor.${P}_cycles_since_drawer_full`]: "0",
  [`sensor.${P}_drawer_zone_left`]: "74",
  [`sensor.${P}_drawer_zone_center`]: "94",
  [`sensor.${P}_drawer_zone_right`]: "85",
  [`sensor.${P}_cycle_phase`]: "1",
  [`sensor.${P}_cycle_sub_status`]: "1",
  [`sensor.${P}_hall_sensor`]: "22",
  [`sensor.${P}_globe_motor_current`]: "0",
  [`sensor.${P}_hopper_motor_current`]: "0",
  [`sensor.${P}_live_scale_weight`]: ["0.0", { unit_of_measurement: "lb" }],
  [`sensor.${P}_supply_voltage`]: "14.7",
  [`sensor.${P}_last_cycle`]: { ago: 71 * 60 },
  [`sensor.${P}_last_cycle_result`]: "Completed",
  [`sensor.${P}_last_cycle_duration`]: "138",
  [`sensor.${P}_last_cycle_peak_current`]: "329",
  [`sensor.${P}_wi_fi_signal`]: "-60",
  [`sensor.${P}_last_restart`]: { ago: 21 * 3600 },
  [`sensor.${P}_mainboard_mcu_info`]: "10535.2560.4.4",
  [`sensor.${P}_fault`]: "None",
  [`sensor.${P}_hopper_status`]: "Ready",
  [`sensor.${P}_hopper_level`]: "85",
  [`binary_sensor.${P}_waste_drawer_full`]: "off",
  [`binary_sensor.${P}_bonnet`]: "on",
  [`binary_sensor.${P}_sleeping`]: "off",
  [`binary_sensor.${P}_weight_detected`]: "off",
  [`binary_sensor.${P}_curtain_detected`]: "off",
  [`binary_sensor.${P}_laser_dirty`]: "off",
  [`binary_sensor.${P}_scale_ready`]: "on",
  [`binary_sensor.${P}_usb_port_fault`]: "off",
  [`binary_sensor.${P}_hopper_empty`]: "off",
  [`binary_sensor.${P}_cleaning_overdue`]: "off",
  [`binary_sensor.${P}_mainboard_link`]: "on",
  [`switch.${P}_hopper`]: "on",
  [`switch.${P}_power`]: "on",
  [`switch.${P}_auto_cycle`]: "on",
  [`switch.${P}_smart_cat_detection`]: "on",
  [`switch.${P}_control_panel_lockout`]: "off",
  [`switch.${P}_sleep_schedule`]: "on",
  [`switch.${P}_usb_port_power`]: "off",
  [`time.${P}_sleep_start`]: "22:00:00",
  [`time.${P}_sleep_end`]: "07:00:00",
  [`number.${P}_clean_cycle_delay`]: ["7", { min: 3, max: 30, step: 1, unit_of_measurement: "min" }],
  [`number.${P}_night_light_brightness`]: ["25", { min: 0, max: 100, step: 5, unit_of_measurement: "%" }],
  [`number.${P}_panel_brightness_bright_room`]: ["50", { min: 0, max: 100, step: 5, unit_of_measurement: "%" }],
  [`number.${P}_panel_brightness_dark_room`]: ["40", { min: 0, max: 100, step: 5, unit_of_measurement: "%" }],
  [`number.${P}_panel_dims_below`]: ["40", { min: 1, max: 95, step: 1, unit_of_measurement: "%" }],
  [`number.${P}_panel_brightens_above`]: ["70", { min: 6, max: 100, step: 1, unit_of_measurement: "%" }],
  [`number.${P}_dispense_time`]: ["3", { min: 1, max: 20, step: 1, unit_of_measurement: "s" }],
  [`select.${P}_night_light_mode`]: ["Auto", { options: ["Off", "On", "Auto"] }],
  [`button.${P}_manual_cycle`]: "unknown",
  [`button.${P}_reset`]: "unknown",
  [`button.${P}_factory_reset`]: "unknown",
  [`button.${P}_cat_1_tracker_reset`]: "unknown",
  [`button.${P}_empty_litter`]: "unknown",
  [`button.${P}_replace_filter`]: "unknown",
  [`button.${P}_tare_scale`]: "unknown",
  [`button.${P}_dispense_litter`]: "unknown",
  [`button.${P}_restart_esp32`]: "unknown",
  [`update.${P}_firmware`]: ["off", { installed_version: "0.4.0", latest_version: "0.4.0" }],
};

const s = (name) => `sensor.${P}_${name}`;
const b = (name) => `binary_sensor.${P}_${name}`;

export const SCENARIOS = {
  ready: {},
  cat: {
    [s("status")]: "Cat detected", [b("weight_detected")]: "on", [b("curtain_detected")]: "on",
    [s("live_scale_weight")]: ["7.8", { unit_of_measurement: "lb" }], [s("last_visit")]: { ago: 5 * 3600 },
  },
  waiting: { [s("status")]: ["Waiting to cycle", {}, 171], [s("last_visit")]: { ago: 171 } },
  cleaning: {
    [s("status")]: ["Clean cycle in progress", {}, 25], [s("cycle_phase")]: ["2", {}, 25], [s("cycle_sub_status")]: "3",
    [s("hall_sensor")]: "49", [s("globe_motor_current")]: "225",
  },
  dispensing: {
    [s("status")]: ["Clean cycle in progress", {}, 100], [s("cycle_phase")]: ["4", {}, 40], [s("cycle_sub_status")]: "3",
    [s("hall_sensor")]: "49", [s("globe_motor_current")]: "225", [s("hopper_status")]: "Running", [s("hopper_motor_current")]: "88",
  },
  paused: {
    [s("status")]: "Cycle interrupted", [s("cycle_phase")]: ["2", {}, 42], [s("cycle_sub_status")]: "4", [b("curtain_detected")]: "on",
  },
  drawerFull: {
    [b("waste_drawer_full")]: "on", [s("waste_drawer_level")]: "90", [s("cycles_since_drawer_full")]: "1",
    [s("days_until_drawer_full")]: "0", [s("drawer_cycles_until_full")]: "0", [s("drawer_zone_left")]: "117",
    [s("drawer_zone_center")]: "148", [s("drawer_zone_right")]: "130",
  },
  problems: {
    [b("cleaning_overdue")]: "on", [b("hopper_empty")]: "on", [s("hopper_status")]: "Needs refill", [s("hopper_level")]: "0",
    [b("laser_dirty")]: "on", [s("litter_level")]: "18", [`switch.${P}_auto_cycle`]: "off", [s("last_cycle_peak_current")]: "718",
    [s("last_cycle_result")]: "Stopped early",
  },
  bonnet: { [s("status")]: "Bonnet removed", [b("bonnet")]: "off", [s("fault")]: "Bonnet removed" },
  fault: { [s("status")]: "Fault detected", [s("fault")]: "Globe motor over-torque" },
  sleeping: { [s("status")]: "Sleeping", [b("sleeping")]: "on" },
  off: { [s("status")]: "Powered off", [`switch.${P}_power`]: "off" },
  offline: Object.fromEntries(Object.keys(BASE).map((id) => [id, "unavailable"])),
};

export function makeHass(scenario = "ready", { now = Date.now(), dark = true, calls = [] } = {}) {
  const states = {};
  const entities = {};
  for (const [id, raw] of Object.entries({ ...BASE, ...SCENARIOS[scenario] })) {
    const [state, attributes = {}, age = 3600] = Array.isArray(raw) ? raw : [raw];
    states[id] = {
      entity_id: id,
      state: typeof state === "object" ? new Date(now - state.ago * 1000).toISOString() : state,
      attributes: { ...(Array.isArray(BASE[id]) ? BASE[id][1] : {}), ...attributes },
      last_changed: new Date(now - age * 1000).toISOString(),
    };
    entities[id] = { entity_id: id, device_id: DEVICE, platform: "esphome" };
  }
  // Another ESPHome device in the house that must never be picked up.
  states["sensor.lamp_status"] = { entity_id: "sensor.lamp_status", state: "Ready", attributes: {}, last_changed: "" };
  entities["sensor.lamp_status"] = { entity_id: "sensor.lamp_status", device_id: "lamp", platform: "esphome" };
  return {
    states,
    entities,
    devices: { [DEVICE]: { name: "Poobot", name_by_user: null } },
    themes: { darkMode: dark },
    config: { components: ["poobots"] },
    callService: async (domain, service, data) => { calls.push([domain, service, data]); },
    callWS: async () => ({ markdown: "report", issue_url: "" }),
  };
}
