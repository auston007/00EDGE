"""Fake game data that cycles through every position, for trying the screen without the game."""
import time

PHASES = [("ON_FOOT", None, ""), ("SEATED", "PILOT", "RSI_Perseus_Pilot_Seat_1"),
          ("SEATED", "GUNNER", "RSI_Perseus_Turret_Seat_2"), ("SEATED", "CREW", "RSI_Perseus_Support_Seat_3")]


def run(state, lock):
    state["server"] = {"region": "US East", "shard": "pub_use1b_00000000_000", "ip": "192.0.2.7", "port": "64000",
                       "build": "demo", "joined": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 4320))}
    t0 = time.time()
    while True:
        t = time.time() - t0
        loco, role, seat = PHASES[int(t // 8) % 4]
        actor_state = {"locomotion": "ACTOR_LOCOMOTION_STATE_" + loco, "seat_name": seat, "uec_balance": "1234567"}
        if role:
            actor_state["crew_role"] = "ACTOR_CREW_ROLE_" + role
        frame = {"actor": {"vitals": {"health": {"current": 88, "max": 100}, "hunger": {"current": 64, "max": 100},
                                      "thirst": {"current": 22, "max": 100}, "oxygen": {"current": 1, "max": 1},
                                      "heart_rate": 72}, "state": actor_state}}
        if role:
            ph = int(t // 4) % 3
            frame["vehicle"] = {"state": {"class_name": "RSI_Perseus", "lights_enabled": ph != 1,
                "doors": {"open_state": "DOOR_OPEN_STATE_CLOSED" if ph != 2 else "DOOR_OPEN_STATE_OPENED",
                          "lock_state": "DOOR_LOCK_STATE_LOCKED" if ph == 0 else "DOOR_LOCK_STATE_UNLOCKED"},
                "annunciators": {"pwr": "ANNUNCIATOR_STATE_NOMINAL", "wpn": "ANNUNCIATOR_STATE_NOMINAL", "thr": "ANNUNCIATOR_STATE_OFF",
                                 "shld": "ANNUNCIATOR_STATE_MINOR_FLASHING" if ph == 1 else "ANNUNCIATOR_STATE_NOMINAL",
                                 "cool": "ANNUNCIATOR_STATE_NOMINAL", "qdrv": "ANNUNCIATOR_STATE_OFF", "radr": "ANNUNCIATOR_STATE_NOMINAL",
                                 "prox": "ANNUNCIATOR_STATE_OFF", "hit": "ANNUNCIATOR_STATE_MAJOR_ON" if ph == 2 else "ANNUNCIATOR_STATE_OFF",
                                 "misl": "ANNUNCIATOR_STATE_OFF"},
                "power": {"powerplants": True, "engines": True, "weapons": ph != 2, "coolers": True, "life_support": True,
                          "gravity_generators": True, "sensors": ph != 1, "shield_generators": True, "shield_emitters": ph == 0},
                "flight": {
                    "state": {"is_landed": False, "gear": "VEHICLE_COMPONENT_DEPLOYMENT_STATE_DEPLOYED"},
                    "settings": {"ifcs_coupled": {"enabled": True, "active": True}, "ifcs_esp": {"enabled": True, "active": True}, "ifcs_gravity_compensation": {"enabled": True}, "ifcs_g_safe": {"enabled": True, "active": True}, "ifcs_cruise_mode": {"enabled": True}, "ifcs_speed_limiter": {"enabled": True, "active": True}, "ifcs_proximity_assist": {"enabled": True}},
                    "instruments": {"speed": 214.0, "hydrogen_fuel": 0.11, "quantum_fuel": 0.4, "altitude": 18450.0 + 40 * (t % 10),
                                    "radar_altitude": 4200.0, "vertical_speed_indicator": -3.5, "heading": (t * 9) % 360,
                                    "g_meter": {"current": 1.2, "max": 9.0}, "boost": {"engaged": ph == 2, "output": 0.5, "reserves": 0.8}}}}}
        if role:
            frame["weapons"] = {"preset_name": "Pilot", "preset_index": 1, "weapons": [{"name": "KLWE_LaserRepeater_S3_6001", "is_powered": True, "ready_to_fire": True, "contained_in_preset": True}, {"name": "BEHR_BallisticCannon_S2_6002", "is_powered": True, "ready_to_fire": False, "contained_in_preset": True}, {"name": "MRCK_S03_Rack_6003", "is_powered": True, "ready_to_fire": True, "contained_in_preset": False}], "countermeasures": [{"type": "COUNTERMEASURE_TYPE_DECOY", "amount": 12}, {"type": "COUNTERMEASURE_TYPE_NOISE", "amount": 0}]}
        with lock:
            state.update(frame=frame, frame_at=time.time(), link="demo data")
        time.sleep(0.2)
